"""Comprueba campos entregados, no solo instrucciones de buena conducta al LLM."""

import json
import unittest

from app.orchestrator.contexts import ContextTooLarge, analyst_context, pack, researcher_context, supervisor_context
from app.orchestrator.state import TaskSpec, initial_state
from app.orchestrator.tools import research_zone


def example_state():
    return {**initial_state("Pregunta actual"), "task": TaskSpec(zone="CABA", shipments=120).model_dump(),
            "instruction": "Consultar la tarifa de la tarea.", "research": research_zone("CABA").model_dump(),
            "messages": ["CANARIO_HISTORIAL"], "contributions": [{"detail": "CANARIO_AUDITORIA"}],
            "metadata": "CANARIO_METADATO", "analysis": {"private": "CANARIO_ANALISIS"},
            "specialist_errors": {"researcher": "feedback propio", "analyst": "CANARIO_FEEDBACK_AJENO"}}


class TestContexts(unittest.TestCase):
    def test_investigador_recibe_solo_sus_campos(self):
        text = researcher_context(example_state(), 12000)
        self.assertEqual(set(json.loads(text)), {"task", "instruction", "feedback"})
        self.assertNotIn("CANARIO", text)

    def test_analista_no_recibe_historial_auditoria_ni_narracion_ajena(self):
        state = example_state()
        state["research"]["untrusted_narration"] = "CANARIO_NARRACION"
        # Un resultado que agrega campos ajenos no cumple el contrato.
        with self.assertRaises(ValueError):
            analyst_context(state, 12000)
        del state["research"]["untrusted_narration"]
        text = analyst_context(state, 12000)
        self.assertNotIn("CANARIO_HISTORIAL", text)
        self.assertNotIn("CANARIO_AUDITORIA", text)
        self.assertNotIn("CANARIO_ANALISIS", text)
        self.assertNotIn("CANARIO_METADATO", text)
        self.assertEqual(set(json.loads(text)), {"task", "research", "instruction", "feedback"})

    def test_supervisor_no_recibe_historial_bruto(self):
        text = supervisor_context(example_state())
        self.assertNotIn("CANARIO_HISTORIAL", text)
        self.assertNotIn("CANARIO_AUDITORIA", text)
        self.assertNotIn("CANARIO_METADATO", text)

    def test_contexto_excesivo_no_se_trunca_silenciosamente(self):
        with self.assertRaises(ContextTooLarge):
            pack({"texto": "á" * 1200}, 1000)

    def test_unicode_se_conserva(self):
        text = pack({"texto": "Rápido Sur 🚚"}, 100)
        self.assertEqual(json.loads(text)["texto"], "Rápido Sur 🚚")


if __name__ == "__main__":
    unittest.main()
