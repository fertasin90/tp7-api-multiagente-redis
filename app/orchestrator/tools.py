"""Herramientas funcionales y cálculo determinista sobre una base local ficticia."""

import json
from pathlib import Path
import unicodedata

from langchain_core.tools import tool
from pydantic import Field

from app.orchestrator.configuracion import BASE_DIR
from app.orchestrator.state import AnalysisResult, CostRow, Quote, ResearchResult, StrictModel, TaskSpec


CATALOG = BASE_DIR / "data" / "tarifas.json"


def normalize_zone(zone: str) -> str:
    text = "".join(c for c in unicodedata.normalize("NFD", zone) if not unicodedata.combining(c)).strip().lower()
    return {"caba": "CABA", "ciudad de buenos aires": "CABA", "capital federal": "CABA",
            "gba": "GBA", "gran buenos aires": "GBA"}.get(text, text.upper())


def load_catalog(path: Path = CATALOG) -> dict:
    """Lee y valida esquema, identificadores y extractos contra los archivos fuente."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("fictional") is not True or data.get("currency") != "ARS":
        raise ValueError("El catálogo debe ser ficticio y estar expresado en ARS.")
    quotes = [Quote.model_validate(item) for item in data["quotes"]]
    if len({q.quote_id for q in quotes}) != len(quotes):
        raise ValueError("El catálogo tiene identificadores duplicados.")
    for quote in quotes:
        source = (BASE_DIR / quote.source.split("#")[0]).resolve()
        if not source.is_relative_to(BASE_DIR / "data" / "fuentes"):
            raise ValueError("La fuente debe pertenecer a data/fuentes.")
        if quote.excerpt not in source.read_text(encoding="utf-8"):
            raise ValueError("El extracto no coincide con la fuente.")
    return {**data, "quotes": quotes}


def research_zone(zone: str) -> ResearchResult:
    """Consulta todas las tarifas de una zona; una lista vacía significa sin evidencia."""
    catalog = load_catalog()
    normalized = normalize_zone(zone)
    return ResearchResult(zone=normalized, catalog_version=catalog["version"],
                          quotes=[q for q in catalog["quotes"] if normalize_zone(q.zone) == normalized])


def format_ars(cents: int) -> str:
    """Formatea centavos enteros sin flotantes ni operaciones hechas por el LLM."""
    pesos, centavos = divmod(cents, 100)
    return f"{pesos:,}".replace(",", ".") + f",{centavos:02d} ARS"


def calculate_costs(task: TaskSpec, research: ResearchResult, quote_ids: list[str]) -> AnalysisResult:
    """Revalida fuentes y calcula todas las alternativas investigadas, sin omisiones."""
    expected = research_zone(task.zone)
    if research != expected or not research.quotes:
        raise ValueError("Se requieren tarifas completas y verificadas para la zona solicitada.")
    if len(quote_ids) != len(set(quote_ids)) or set(quote_ids) != {q.quote_id for q in research.quotes}:
        raise ValueError("Se deben comparar exactamente todos los IDs investigados, sin duplicados.")
    rows = []
    for quote in research.quotes:
        total = task.shipments * quote.unit_cents + quote.monthly_fee_cents
        rows.append(CostRow(quote_id=quote.quote_id, provider=quote.provider, total_cents=total,
                            total_ars=format_ars(total), delivery_days=quote.delivery_days,
                            eligible=task.max_delivery_days is None or quote.delivery_days <= task.max_delivery_days,
                            source=quote.source))
    eligible = [r for r in rows if r.eligible]
    cheapest = min((r.total_cents for r in eligible), default=None)
    return AnalysisResult(shipments=task.shipments, zone=normalize_zone(task.zone),
                          max_delivery_days=task.max_delivery_days, rows=rows,
                          recommended_ids=[r.quote_id for r in eligible if r.total_cents == cheapest])


class SearchArgs(StrictModel):
    zone: str = Field(min_length=1, max_length=60, description="Destino exacto de la tarea: por ejemplo CABA o GBA.")


class CostArgs(StrictModel):
    quote_ids: list[str] = Field(min_length=1, max_length=10, description="Todos los quote_id devueltos por investigación; sin inventar ni omitir IDs.")


def research_tool(task: TaskSpec):
    @tool(args_schema=SearchArgs)
    def buscar_tarifas(zone: str) -> dict:
        """Busca tarifas de envíos estándar de hasta 1 kg en la base ficticia local.

        Úsala para investigar cobertura, tarifa por envío, abono mensual y plazo
        máximo en días hábiles desde despacho. Devuelve todas las alternativas
        de la zona, quote_id, archivo/sección y extracto literal verificable.
        No calcula costos mensuales ni consulta precios reales. Una lista vacía
        indica que no hay fuentes para ese destino; no autoriza a inventarlas.
        """
        if normalize_zone(zone) != normalize_zone(task.zone):
            raise ValueError("La herramienta solo permite investigar el destino de la tarea.")
        return research_zone(zone).model_dump()
    return buscar_tarifas


def analyst_tool(task: TaskSpec, research: ResearchResult):
    @tool(args_schema=CostArgs)
    def comparar_costos(quote_ids: list[str]) -> dict:
        """Calcula el costo mensual exacto para todas las tarifas investigadas.

        Recibe sus quote_id, valida que sean todos y que coincidan con la fuente,
        y usa la cantidad y el plazo fijados en la tarea. Fórmula en centavos:
        envíos × tarifa unitaria + un abono mensual. Marca si cada alternativa
        cumple el plazo y recomienda todas las de menor costo elegible, incluidos
        empates. Si ninguna cumple, devuelve recommended_ids vacío. No hace
        búsquedas ni permite cambiar la cantidad o agregar tarifas ajenas.
        """
        return calculate_costs(task, research, quote_ids).model_dump()
    return comparar_costos
