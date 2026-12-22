"""Conflictos inyectados: grafo y herramientas reales, modelos dobles sin API.

El modelo intenta finalizar antes de tiempo. La rúbrica del supervisor debe
detectar el dato inconsistente, pedir su corrección o cerrar de forma acotada.
"""

import json
import unittest

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.config import Settings
from app.graph import build_graph
from app.orchestrator.agents.analyst_agent import make_analyst
from app.orchestrator.agents.research_agent import make_researcher
from app.orchestrator.offline_demo import OfflineModels
from app.orchestrator.state import initial_state
from app.orchestrator.tools import research_zone
from app.orchestrator.validation import inspect_evidence


QUESTION = 'Compará 120 envíos a CABA con un plazo máximo de 3 días hábiles'


class PrematureModels(OfflineModels):
    """Doble adverso: propone synthesis en cuanto hay una investigación."""

    async def decide(self, context):
        decision = await super().decide(context)
        data = json.loads(context)
        if data['research']:
            return decision.model_copy(update={
                'next_agent': 'synthesis',
                'instruction': 'Publicá la respuesta.',
                'reason': 'Propuesta prematura inyectada para comprobar la rúbrica.'})
        return decision


def state_for(operation='compare'):
    return {**initial_state(QUESTION), 'job_id':'conflicto-de-prueba',
            'operation':operation, 'approval_result':'pending', 'reservation_result':None}


def routes(state):
    return [c['action'] for c in state['contributions'] if c['agent']=='supervisor']


class TestGraphConflicts(unittest.IsolatedAsyncioTestCase):
    async def test_tarifa_ajena_a_la_base_se_corrige_antes_de_finalizar(self):
        models = PrematureModels()
        settings = Settings(observability_enabled=False)
        real_researcher = make_researcher(models, settings)
        calls = 0

        async def wrong_once(state):
            nonlocal calls
            calls += 1
            result = await real_researcher(state)
            if calls == 1:
                # Conserva el esquema; contradice el valor de la fuente.
                result['research']['quotes'][0]['unit_cents'] = 1
            return result

        graph = build_graph(models, settings, specialist_nodes={'researcher':wrong_once})
        result = await graph.ainvoke(state_for(), {'recursion_limit':20})

        self.assertTrue(result['task_completed'])
        self.assertEqual(routes(result), ['researcher','researcher','analyst','synthesis'])
        self.assertEqual(calls, 2)
        self.assertEqual(result['research'], research_zone('CABA').model_dump())
        self.assertEqual(result['analysis']['recommended_ids'], ['R-CABA'])
        self.assertIn('528.000,00 ARS', result['final_answer'])
        self.assertEqual(inspect_evidence(result), {})
        self.assertTrue(any('tarifas no presentes' in context['feedback']
            for role, context in models.contexts if role=='researcher'))
        self.assertEqual(models.usage, [])

    async def test_analisis_inconsistente_se_corrige_antes_de_pedir_aprobacion(self):
        models = PrematureModels()
        settings = Settings(observability_enabled=False)
        real_analyst = make_analyst(models, settings)
        calls = 0
        writes = []

        async def wrong_once(state):
            nonlocal calls
            calls += 1
            result = await real_analyst(state)
            if calls == 1:
                result['analysis']['rows'][0]['total_cents'] = 1
                result['analysis']['rows'][0]['total_ars'] = '0,01 ARS'
                result['analysis']['recommended_ids'] = ['H-CABA']
            return result

        async def writer(job_id, payload):
            writes.append(payload)
            return {'simulated':True, 'reservation_id':'SIM-CONFLICTO', **payload}

        graph = build_graph(models, settings, InMemorySaver(),
                            specialist_nodes={'analyst':wrong_once}, reservation_writer=writer)
        config = {'configurable':{'thread_id':'conflicto-analista'}, 'recursion_limit':20}
        paused = await graph.ainvoke(state_for('reserve'), config)

        self.assertTrue(paused.get('__interrupt__'))
        self.assertEqual(calls, 2)
        self.assertEqual(routes(paused), ['researcher','analyst','analyst'])
        self.assertEqual(inspect_evidence(paused), {})
        self.assertEqual(paused['__interrupt__'][0].value['recommended_ids'], ['R-CABA'])
        self.assertEqual(writes, [])
        self.assertFalse(paused['task_completed'])
        self.assertTrue(any('cálculo verificable' in context['feedback']
            for role, context in models.contexts if role=='analyst'))

        # Aprobación externa simulada explícitamente dentro del test.
        final = await graph.ainvoke(Command(resume={'approved':True,
            'comment':'Decisión externa simulada de la prueba'}), config)
        self.assertTrue(final['task_completed'])
        self.assertEqual(routes(final), ['researcher','analyst','analyst','synthesis'])
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0]['recommended_ids'], ['R-CABA'])
        self.assertNotIn('0,01 ARS', final['final_answer'])
        self.assertEqual(inspect_evidence(final), {})

    async def test_conflicto_persistente_cierra_sin_publicar_ni_reservar(self):
        models = PrematureModels()
        settings = Settings(observability_enabled=False)
        real_researcher = make_researcher(models, settings)
        calls = 0
        writes = []

        async def always_wrong(state):
            nonlocal calls
            calls += 1
            result = await real_researcher(state)
            result['research']['quotes'][0]['unit_cents'] = 1
            return result

        async def writer(job_id, payload):
            writes.append(payload)
            return {'simulated':True}

        graph = build_graph(models, settings, specialist_nodes={'researcher':always_wrong},
                            reservation_writer=writer)
        result = await graph.ainvoke(state_for('reserve'), {'recursion_limit':20})

        self.assertFalse(result['task_completed'])
        self.assertFalse(result.get('__interrupt__'))
        self.assertEqual(routes(result), ['researcher','researcher','incomplete'])
        self.assertEqual(calls, 2)
        self.assertEqual(result['attempts']['analyst'], 0)
        self.assertIsNone(result['analysis'])
        self.assertEqual(writes, [])
        self.assertIn('Se agotaron las revisiones', result['final_answer'])
        self.assertNotIn('Menor costo que cumple', result['final_answer'])


if __name__ == '__main__':
    unittest.main()
