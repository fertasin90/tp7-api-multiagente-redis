"""Workers asíncronos: consumen Redis Streams y persisten incluso los fallos."""

import asyncio
from datetime import datetime
import logging
from time import perf_counter
from uuid import uuid4

from langgraph.types import Command
from opentelemetry.trace import Status, StatusCode

from app.graph import build_graph
from app.observability import execution_span
from app.orchestrator.models import OpenAIModels
from app.orchestrator.offline_demo import OfflineModels
from app.orchestrator.state import initial_state
from app.schemas import utcnow
from app.store import StateConflict


logger = logging.getLogger("tp7.worker")


class WorkerPool:
    def __init__(self, store, checkpointer, settings, *, model_factory=None):
        self.store = store
        self.checkpointer = checkpointer
        self.settings = settings
        self.model_factory = model_factory
        self.tasks = []
        self.process_id = uuid4().hex

    async def start(self):
        self.tasks = [asyncio.create_task(self.loop(f"{self.process_id}-{i}"), name=f"tp7-worker-{i}")
                      for i in range(self.settings.worker_count)]

    async def stop(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks.clear()

    async def loop(self, consumer):
        while True:
            try:
                message = await self.store.recover_abandoned(consumer)
                if message is None:
                    message = await self.store.next_message(consumer)
                if message:
                    await self.process(*message)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                # Si Redis cae, no fingir que se pudo persistir FAILED; el mensaje
                # permanece pendiente para recuperación al restablecer el servicio.
                logger.error("Worker sin completar operación: %s", type(error).__name__)
                await asyncio.sleep(1)

    async def process(self, message_id, job_id):
        job = await self.store.get(job_id)
        if job is None:
            await self.store.acknowledge(message_id)
            return
        enqueued_at = job.updated_at
        try:
            job = await self.store.transition(job_id, {"PENDING"}, status="RUNNING", started_at=utcnow())
        except StateConflict:
            await self.store.acknowledge(message_id)
            return
        begin = perf_counter()
        models = None
        try:
            with execution_span(job) as span:
                trace_id = f"{span.get_span_context().trace_id:032x}"
                queue_ms = max(0, (datetime.fromisoformat(job.started_at) - datetime.fromisoformat(enqueued_at)).total_seconds() * 1000)
                await self.store.transition(job_id, {"RUNNING"}, trace_id=trace_id, queue_ms=queue_ms)
                try:
                    async with asyncio.timeout(self.settings.task_timeout_seconds):
                        if self.model_factory:
                            models = self.model_factory(job)
                        else:
                            models = await asyncio.to_thread(OpenAIModels, self.settings) if job.request.mode == "openai" else OfflineModels()
                        graph = await asyncio.to_thread(build_graph, models, self.settings, self.checkpointer,
                                                       reservation_writer=self.store.write_reservation)
                        config = {"configurable": {"thread_id": job_id}, "recursion_limit": self.settings.recursion_limit}
                        if job.phase == "resume":
                            graph_input = Command(resume=job.approval)
                        else:
                            graph_input = {**initial_state(job.request.question), "job_id": job_id,
                                           "operation": job.request.operation, "approval_result": "pending",
                                           "reservation_result": None}
                        result = await graph.ainvoke(graph_input, config)
                    elapsed = (perf_counter() - begin) * 1000
                    if result.get("__interrupt__"):
                        payload = result["__interrupt__"][0].value
                        await self.store.transition(job_id, {"RUNNING"}, status="WAITING_APPROVAL",
                                                    interrupt=payload, execution_ms=elapsed, usage=job.usage + models.usage)
                        span.set_attribute("output.value", "WAITING_APPROVAL")
                    else:
                        status = "REJECTED" if result.get("approval_result") == "rejected" else ("SUCCEEDED" if result.get("task_completed") else "INCOMPLETE")
                        public_result = {"answer": result.get("final_answer", ""), "task_completed": result.get("task_completed", False),
                            "task": result.get("task"), "research": result.get("research"), "analysis": result.get("analysis"),
                            "contributions": result.get("contributions", []), "reservation": result.get("reservation_result"),
                            "usage": job.usage + models.usage}
                        await self.store.transition(job_id, {"RUNNING"}, status=status, result=public_result,
                            interrupt=None, finished_at=utcnow(), execution_ms=elapsed, usage=job.usage + models.usage)
                        span.set_attribute("output.value", status)
                except Exception as error:
                    span.set_status(Status(StatusCode.ERROR, type(error).__name__))
                    raise
        except asyncio.CancelledError:
            await asyncio.shield(self.store.transition(job_id, {"RUNNING"}, status="FAILED", finished_at=utcnow(),
                error="El servidor se detuvo durante la ejecución; no se reintentó la API automáticamente."))
            raise
        except Exception as error:
            await self.store.transition(job_id, {"RUNNING"}, status="FAILED", finished_at=utcnow(),
                execution_ms=(perf_counter() - begin) * 1000,
                usage=job.usage + (models.usage if models is not None else []),
                error=f"Falló la ejecución ({type(error).__name__}). Revisá conexión y configuración; no se muestran datos privados.")
        await self.store.acknowledge(message_id)
