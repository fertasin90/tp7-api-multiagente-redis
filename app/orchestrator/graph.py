"""Grafo jerárquico asíncrono: el supervisor es el único router entre especialistas."""

from typing import Literal
import asyncio

from langchain_core.messages import AIMessage
from langgraph.graph import END, START, StateGraph

from app.orchestrator.agents.analyst_agent import make_analyst
from app.orchestrator.agents.research_agent import make_researcher
from app.orchestrator.agents.supervisor import make_supervisor
from app.orchestrator.contexts import ContextTooLarge
from app.orchestrator.state import AnalysisResult, Contribution, OrchestratorState, ResearchResult
from app.orchestrator.validation import inspect_evidence
from app.hitl import make_approval_node, make_reservation_node, route_after_approval
from app.observability import traced_node


def route_supervisor(state: OrchestratorState) -> Literal["researcher", "analyst", "synthesis", "incomplete"]:
    return state["next_agent"]


def guarded_specialist(node, role):
    async def guarded(state):
        try:
            return await node(state)
        except ContextTooLarge:
            return {"stop_reason": "El contexto seleccionado excedió el límite configurado.",
                    "contributions": [Contribution(agent=role, action="limite_contexto", detail="Sin llamada al modelo con contexto excesivo.").model_dump()]}
        # Los errores de ejecución se propagan al worker, que persiste FAILED.
        # ContextTooLarge es un cierre de negocio controlado, no una excepción de red.
    return guarded


def render_answer(state):
    research = ResearchResult.model_validate(state["research"])
    analysis = AnalysisResult.model_validate(state["analysis"])
    lines = ["Comparación con tarifas ficticias de prueba (ARS, paquetes estándar de hasta 1 kg).",
             f"Destino: {analysis.zone}. Envíos mensuales: {analysis.shipments}.",
             "Plazo: " + (f"hasta {analysis.max_delivery_days} días hábiles desde el despacho." if analysis.max_delivery_days is not None else "sin restricción solicitada."),
             "", "| Proveedor | Costo mensual | Plazo máximo hábil | Cumple plazo |", "| --- | ---: | ---: | --- |"]
    for row in analysis.rows:
        lines.append(f"| {row.provider} | {row.total_ars} | {row.delivery_days} días | {'Sí' if row.eligible else 'No'} |")
    recommended = [r for r in analysis.rows if r.quote_id in analysis.recommended_ids]
    if recommended:
        names = ", ".join(r.provider for r in recommended)
        lines.extend(["", f"Menor costo que cumple el plazo: {names}, por {recommended[0].total_ars} al mes."])
    else:
        lines.extend(["", "Ningún proveedor documentado cumple el plazo solicitado; no hay una opción elegible."])
    lines.extend(["", "Cálculo: cantidad de envíos × tarifa por envío + abono mensual (una vez).", "", "Fuentes verificadas:"])
    for quote in research.quotes:
        lines.append(f"- [{quote.quote_id}] {quote.source}: {quote.excerpt}")
    return "\n".join(lines)


async def synthesis(state):
    # Segunda barrera antes de publicar; no delegar números finales al LLM.
    if await asyncio.to_thread(inspect_evidence, state):
        return await incomplete({**state, "stop_reason": "La validación final detectó evidencia insuficiente o inconsistente."})
    answer = render_answer(state)
    return {"final_answer": answer, "task_completed": True,
            "messages": [AIMessage(content=answer, name="synthesis")],
            "contributions": [Contribution(agent="synthesis", action="finalizar", detail="Fuentes y cálculos revalidados antes de responder.").model_dump()]}


async def incomplete(state):
    reason = state.get("stop_reason") or "No se obtuvo evidencia suficiente."
    answer = "No puedo completar la comparación: " + reason + " No se inventaron tarifas ni resultados."
    return {"final_answer": answer, "task_completed": False,
            "messages": [AIMessage(content=answer, name="incomplete")],
            "contributions": [Contribution(agent="incomplete", action="cerrar", detail=reason).model_dump()]}


def build_graph(models, settings, checkpointer=None, *, specialist_nodes=None, reservation_writer=None):
    supervisor = make_supervisor(models, settings)

    async def safe_supervisor(state):
        return await supervisor(state)

    async def no_writer(job_id, payload):
        raise RuntimeError("No se configuró el almacenamiento de reservas.")

    custom = specialist_nodes or {}
    builder = StateGraph(OrchestratorState)
    builder.add_node("supervisor", traced_node("supervisor")(safe_supervisor))
    builder.add_node("researcher", traced_node("researcher")(guarded_specialist(custom.get("researcher", make_researcher(models, settings)), "researcher")))
    builder.add_node("analyst", traced_node("analyst")(guarded_specialist(custom.get("analyst", make_analyst(models, settings)), "analyst")))
    builder.add_node("approval", traced_node("approval")(make_approval_node()))
    builder.add_node("reservation", traced_node("reservation")(make_reservation_node(reservation_writer or no_writer)))
    builder.add_node("synthesis", traced_node("synthesis")(synthesis))
    builder.add_node("incomplete", traced_node("incomplete")(incomplete))
    builder.add_edge(START, "supervisor")
    builder.add_conditional_edges("supervisor", route_supervisor,
        {"researcher": "researcher", "analyst": "analyst", "synthesis": "synthesis", "incomplete": "incomplete"})
    builder.add_edge("researcher", "supervisor")
    builder.add_edge("analyst", "approval")
    builder.add_conditional_edges("approval", route_after_approval,
        {"reservation": "reservation", "supervisor": "supervisor"})
    builder.add_edge("reservation", "supervisor")
    builder.add_edge("synthesis", END)
    builder.add_edge("incomplete", END)
    return builder.compile(checkpointer=checkpointer)
