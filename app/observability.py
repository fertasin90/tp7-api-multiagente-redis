"""Trazas activas OpenInference/OTLP; los costos los calcula Phoenix a partir del LLM."""

from contextlib import contextmanager
from functools import wraps
import json

from opentelemetry import trace
from opentelemetry.sdk.trace import SpanProcessor
from opentelemetry.trace import Status, StatusCode


class AgentSpanProcessor(SpanProcessor):
    """Exporta la ejecución y sus nodos, sin mezclar el polling HTTP en el p95.

    Conserva las llamadas LLM, herramientas, cadenas y agentes reales.
    Los registros HTTP continúan disponibles en los logs de Uvicorn.
    """

    def __init__(self, delegate):
        self.delegate = delegate

    def on_start(self, span, parent_context=None):
        self.delegate.on_start(span, parent_context=parent_context)

    def on_end(self, span):
        if span.attributes.get("openinference.span.kind") in {"LLM", "CHAIN", "AGENT", "TOOL", "RETRIEVER"}:
            self.delegate.on_end(span)

    def shutdown(self):
        self.delegate.shutdown()

    def force_flush(self, timeout_millis=30000):
        return self.delegate.force_flush(timeout_millis)


def setup_observability(settings):
    if not settings.observability_enabled:
        return None
    from phoenix.otel import BatchSpanProcessor, register
    from openinference.instrumentation.langchain import LangChainInstrumentor
    provider = register(project_name=settings.phoenix_project,
                        endpoint=settings.phoenix_endpoint,
                        protocol="http/protobuf", batch=False, verbose=False)
    # API pública de Phoenix: reemplaza y cierra el procesador por defecto.
    provider.add_span_processor(AgentSpanProcessor(BatchSpanProcessor(
        endpoint=settings.phoenix_endpoint, protocol="http/protobuf")))
    LangChainInstrumentor().instrument(tracer_provider=provider)
    return provider


def traced_node(name):
    def decorate(function):
        @wraps(function)
        async def wrapped(*args, **kwargs):
            tracer = trace.get_tracer("tp7.nodes")
            with tracer.start_as_current_span(name, attributes={"openinference.span.kind": "AGENT"},
                                              record_exception=False, set_status_on_exception=False) as span:
                try:
                    return await function(*args, **kwargs)
                except Exception as error:
                    span.set_status(Status(StatusCode.ERROR, type(error).__name__))
                    raise
        return wrapped
    return decorate


def traced_model_call(role):
    """Wrapper CHAIN; el instrumentor añade el hijo LLM con modelo y tokens reales.

    No marcamos este wrapper como LLM para evitar duplicar costos en el panel.
    """
    def decorate(function):
        @wraps(function)
        async def wrapped(*args, **kwargs):
            with trace.get_tracer("tp7.models").start_as_current_span(
                role, attributes={"openinference.span.kind": "CHAIN"},
                record_exception=False, set_status_on_exception=False) as span:
                try:
                    return await function(*args, **kwargs)
                except Exception as error:
                    span.set_status(Status(StatusCode.ERROR, type(error).__name__))
                    raise
        return wrapped
    return decorate


@contextmanager
def execution_span(job):
    metadata = {"job_id": job.job_id, "batch_id": job.request.batch_id,
                "mode": job.request.mode, "phase": job.phase}
    with trace.get_tracer("tp7.worker").start_as_current_span(
        "task.execute", attributes={"openinference.span.kind": "CHAIN", "metadata": json.dumps(metadata),
                                   "input.value": job.request.question, "input.mime_type": "text/plain"},
        record_exception=False, set_status_on_exception=False) as span:
        yield span


async def flush_traces(provider):
    # force_flush del SDK es sync; nunca bloquear el event loop con el exportador.
    if provider is not None:
        import asyncio
        await asyncio.to_thread(provider.force_flush, timeout_millis=10000)
