"""Rúbrica ejecutable: la decisión del LLM nunca saltea fuentes ni cálculos."""

from pydantic import ValidationError

from app.orchestrator.state import AnalysisResult, ResearchResult, TaskSpec
from app.orchestrator.tools import calculate_costs, normalize_zone, research_zone


def inspect_evidence(state: dict) -> dict[str, str]:
    issues = {}
    if not state.get("task"):
        return {"task": "Faltan destino y/o cantidad explícitos en la solicitud."}
    try:
        task = TaskSpec.model_validate(state["task"])
    except ValidationError:
        return {"task": "Los parámetros de la tarea no son válidos."}
    if not state.get("research"):
        return {"researcher": "Falta una investigación válida con fuentes."}
    try:
        research = ResearchResult.model_validate(state["research"])
        expected = research_zone(task.zone)
        if research != expected:
            issues["researcher"] = "La investigación omite, contradice o agrega tarifas no presentes en las fuentes."
        elif not research.quotes:
            issues["coverage"] = f"No hay tarifas documentadas para {normalize_zone(task.zone)}."
    except (ValidationError, ValueError):
        issues["researcher"] = "La investigación no cumple el esquema o las fuentes verificables."
    if issues:
        return issues
    if not state.get("analysis"):
        return {"analyst": "Falta comparar todos los costos y el plazo mediante la herramienta."}
    try:
        analysis = AnalysisResult.model_validate(state["analysis"])
        expected_analysis = calculate_costs(task, research, [q.quote_id for q in research.quotes])
        if analysis != expected_analysis:
            issues["analyst"] = "El análisis difiere del cálculo verificable, omite alternativas o incumple el plazo."
    except (ValidationError, ValueError):
        issues["analyst"] = "El análisis no cumple el esquema o las cuentas verificables."
    return issues
