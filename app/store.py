"""Estado y cola durables en Redis. Las transiciones usan WATCH/MULTI/EXEC."""

import json
from uuid import uuid4

from redis.exceptions import ResponseError, WatchError

from app.schemas import Job, TaskRequest, utcnow


class StateConflict(ValueError):
    pass


class JobStore:
    def __init__(self, redis, settings):
        self.redis = redis
        self.settings = settings
        self.prefix = settings.redis_prefix
        self.stream = f"{self.prefix}:queue"
        self.group = f"{self.prefix}:workers"

    def key(self, job_id):
        return f"{self.prefix}:job:{job_id}"

    async def setup(self):
        try:
            await self.redis.xgroup_create(self.stream, self.group, id="0", mkstream=True)
        except ResponseError as error:
            if "BUSYGROUP" not in str(error):
                raise

    async def create(self, request: TaskRequest):
        if await self.redis.xlen(self.stream) >= self.settings.queue_max_length:
            raise StateConflict("La cola alcanzó su capacidad; intentá más tarde.")
        job = Job(job_id=str(uuid4()), status="PENDING", request=request)
        async with self.redis.pipeline(transaction=True) as pipe:
            pipe.set(self.key(job.job_id), job.model_dump_json(), ex=self.settings.job_ttl_seconds)
            pipe.xadd(self.stream, {"job_id": job.job_id})
            await pipe.execute()
        return job

    async def get(self, job_id):
        raw = await self.redis.get(self.key(job_id))
        return Job.model_validate_json(raw) if raw else None

    async def transition(self, job_id, expected, *, enqueue=False, **changes):
        key = self.key(job_id)
        for _ in range(8):
            async with self.redis.pipeline(transaction=True) as pipe:
                try:
                    await pipe.watch(key)
                    raw = await pipe.get(key)
                    if raw is None:
                        raise KeyError(job_id)
                    job = Job.model_validate_json(raw)
                    if job.status not in expected:
                        raise StateConflict(f"El trabajo está en {job.status}; esa transición no está permitida.")
                    updated = Job.model_validate({**job.model_dump(), **changes, "updated_at": utcnow()})
                    pipe.multi()
                    pipe.set(key, updated.model_dump_json(), ex=self.settings.job_ttl_seconds)
                    if enqueue:
                        pipe.xadd(self.stream, {"job_id": job_id})
                    await pipe.execute()
                    return updated
                except WatchError:
                    continue
        raise StateConflict("Hubo una actualización concurrente; consultá el estado antes de reintentar.")

    async def next_message(self, consumer):
        batches = await self.redis.xreadgroup(self.group, consumer, {self.stream: ">"}, count=1, block=1000)
        if not batches:
            return None
        message_id, values = batches[0][1][0]
        return message_id, values[b"job_id"].decode()

    async def acknowledge(self, message_id):
        async with self.redis.pipeline(transaction=True) as pipe:
            pipe.xack(self.stream, self.group, message_id)
            pipe.xdel(self.stream, message_id)
            await pipe.execute()

    async def recover_abandoned(self, consumer):
        """Sin reintentos ciegos de LLM: un RUNNING abandonado termina en FAILED.

        Los mensajes PENDING se vuelven a entregar sin perder la cola. Se usan
        2×timeout como edad mínima para no interrumpir un worker vivo.
        """
        claimed = await self.redis.xautoclaim(self.stream, self.group, consumer,
                    min_idle_time=self.settings.task_timeout_seconds * 2000,
                    start_id="0-0", count=1)
        for message_id, values in claimed[1]:
            job_id = values[b"job_id"].decode()
            job = await self.get(job_id)
            if job and job.status == "RUNNING":
                try:
                    await self.transition(job_id, {"RUNNING"}, status="FAILED", finished_at=utcnow(),
                        error="El worker anterior dejó de responder; no se repitieron llamadas de API automáticamente.")
                except StateConflict:
                    pass
                await self.acknowledge(message_id)
            elif job and job.status == "PENDING":
                # Es un mensaje de inicio aún no reclamado por un worker.
                return message_id, job_id
            else:
                await self.acknowledge(message_id)
        return None

    async def write_reservation(self, job_id, payload):
        """Operación de ejemplo con efecto persistente: SET NX hace el efecto idempotente."""
        key = f"{self.prefix}:reservation:{job_id}"
        record = {"reservation_id": "SIM-" + job_id, "simulated": True, **payload}
        await self.redis.set(key, json.dumps(record, ensure_ascii=False), nx=True,
                             ex=self.settings.job_ttl_seconds)
        return json.loads(await self.redis.get(key))
