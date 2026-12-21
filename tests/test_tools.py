"""Fuentes, contratos e importes verificables; sin API."""

import unittest

from pydantic import ValidationError

from app.orchestrator.state import TaskSpec
from app.orchestrator.tools import analyst_tool, calculate_costs, format_ars, load_catalog, research_tool, research_zone


class TestTools(unittest.TestCase):
    def test_catalogo_valida_seis_tarifas_y_extractos(self):
        self.assertEqual(len(load_catalog()["quotes"]), 6)

    def test_recuperacion_filtra_destino_y_conserva_fuentes(self):
        result = research_tool(TaskSpec(zone="CABA", shipments=120)).invoke({"zone": "Capital Federal"})
        self.assertEqual({q["quote_id"] for q in result["quotes"]}, {"H-CABA", "R-CABA", "E-CABA"})
        self.assertTrue(all(q["source"] and q["excerpt"] for q in result["quotes"]))

    def test_destino_sin_fuentes_no_inventa_cobertura(self):
        self.assertEqual(research_zone("Uruguay").quotes, [])

    def test_herramienta_impide_cambiar_destino(self):
        with self.assertRaises(ValueError):
            research_tool(TaskSpec(zone="CABA", shipments=120)).invoke({"zone": "GBA"})

    def test_calculo_exacto_mas_barato_no_es_elegible(self):
        task = TaskSpec(zone="CABA", shipments=120, max_delivery_days=3)
        result = analyst_tool(task, research_zone("CABA")).invoke({"quote_ids": ["H-CABA", "R-CABA", "E-CABA"]})
        self.assertEqual([r["total_cents"] for r in result["rows"]], [54000000, 52800000, 43200000])
        self.assertEqual(result["recommended_ids"], ["R-CABA"])
        self.assertFalse(result["rows"][2]["eligible"])
        self.assertEqual(result["rows"][1]["total_ars"], "528.000,00 ARS")

    def test_sin_plazo_gana_ecoruta(self):
        result = calculate_costs(TaskSpec(zone="GBA", shipments=120), research_zone("GBA"), ["H-GBA", "R-GBA", "E-GBA"])
        self.assertEqual(result.recommended_ids, ["E-GBA"])

    def test_ninguno_cumple_plazo(self):
        result = calculate_costs(TaskSpec(zone="CABA", shipments=120, max_delivery_days=1), research_zone("CABA"), ["H-CABA", "R-CABA", "E-CABA"])
        self.assertEqual(result.recommended_ids, [])

    def test_empate_conserva_ambos_proveedores(self):
        result = calculate_costs(TaskSpec(zone="CABA", shipments=100, max_delivery_days=3), research_zone("CABA"), ["H-CABA", "R-CABA", "E-CABA"])
        self.assertEqual(result.recommended_ids, ["H-CABA", "R-CABA"])

    def test_ids_omitidos_inventados_y_duplicados_se_rechazan(self):
        for ids in (["H-CABA"], ["H-CABA", "R-CABA", "INVENTADO"], ["H-CABA", "R-CABA", "E-CABA", "E-CABA"]):
            with self.subTest(ids=ids), self.assertRaises(ValueError):
                calculate_costs(TaskSpec(zone="CABA", shipments=120), research_zone("CABA"), ids)

    def test_datos_manipulados_no_entran_al_calculo(self):
        research = research_zone("CABA")
        research.quotes[0].unit_cents = 1
        with self.assertRaises(ValueError):
            calculate_costs(TaskSpec(zone="CABA", shipments=120), research, ["H-CABA", "R-CABA", "E-CABA"])

    def test_formato_centavos_sin_perdida_de_unidades(self):
        self.assertEqual(format_ars(2375000), "23.750,00 ARS")
        self.assertEqual(format_ars(101), "1,01 ARS")

    def test_cantidad_invalida_se_rechaza(self):
        for value in (0, -1, 1.5, True, 100001):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                TaskSpec(zone="CABA", shipments=value)


if __name__ == "__main__":
    unittest.main()
