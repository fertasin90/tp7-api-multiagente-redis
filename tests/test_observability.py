"""Exportador en memoria: prueba instrumentación, no evidencia del dashboard."""

import unittest

from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from openinference.instrumentation.langchain import LangChainInstrumentor
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.observability import AgentSpanProcessor, traced_model_call, traced_node


class TestAgentSpanProcessor(unittest.TestCase):
    def test_polling_no_contamina_trazas_pero_conserva_llm_y_nodos(self):
        exporter = InMemorySpanExporter()
        provider = TracerProvider()
        provider.add_span_processor(AgentSpanProcessor(SimpleSpanProcessor(exporter)))
        tracer = provider.get_tracer('prueba-local')
        try:
            with tracer.start_as_current_span('GET /tasks/id'):
                pass
            with tracer.start_as_current_span('task.execute', attributes={'openinference.span.kind':'CHAIN'}):
                with tracer.start_as_current_span('supervisor', attributes={'openinference.span.kind':'AGENT'}):
                    with tracer.start_as_current_span('ChatOpenAI', attributes={'openinference.span.kind':'LLM'}):
                        pass
                with tracer.start_as_current_span('buscar_tarifas', attributes={'openinference.span.kind':'TOOL'}):
                    pass
            self.assertTrue(provider.force_flush())
            spans = exporter.get_finished_spans()
            self.assertEqual({s.name for s in spans}, {'task.execute','supervisor','ChatOpenAI','buscar_tarifas'})
            root = next(s for s in spans if s.name=='task.execute')
            self.assertTrue(all(s.context.trace_id == root.context.trace_id for s in spans))
        finally:
            provider.shutdown()


class TestObservability(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.exporter = InMemorySpanExporter()
        cls.provider = TracerProvider()
        cls.provider.add_span_processor(SimpleSpanProcessor(cls.exporter))
        trace.set_tracer_provider(cls.provider)

    async def asyncSetUp(self):
        self.exporter.clear()
        LangChainInstrumentor().instrument(tracer_provider=self.provider)

    async def asyncTearDown(self):
        LangChainInstrumentor().uninstrument()

    async def test_llamada_modelo_tiene_span_llm_y_tokens_del_fixture(self):
        model = FakeMessagesListChatModel(responses=[AIMessage(content='Respuesta local',
            usage_metadata={'input_tokens':20,'output_tokens':4,'total_tokens':24},
            response_metadata={'model_name':'modelo-ficticio-de-test'})])

        @traced_model_call('test.model.call')
        async def call():
            return await model.ainvoke('Pregunta de prueba sin API')

        result = await call()
        self.assertEqual(result.content,'Respuesta local')
        spans = self.exporter.get_finished_spans()
        self.assertTrue(any(s.name=='test.model.call' for s in spans))
        llm = next(s for s in spans if s.attributes.get('openinference.span.kind')=='LLM')
        self.assertEqual(llm.attributes['llm.token_count.prompt'],20)
        self.assertEqual(llm.attributes['llm.token_count.completion'],4)
        self.assertIsNotNone(llm.parent)

    async def test_wrapper_de_nodo_no_registra_excepcion_privada(self):
        @traced_node('nodo-con-error')
        async def fail():
            raise RuntimeError('CANARIO_PRIVADO')
        with self.assertRaises(RuntimeError):
            await fail()
        span = next(s for s in self.exporter.get_finished_spans() if s.name=='nodo-con-error')
        self.assertNotIn('CANARIO_PRIVADO',str(span.attributes)+str(span.events)+str(span.status.description))
        self.assertEqual(span.status.description,'RuntimeError')
