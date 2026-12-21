"""Router dinámico con rúbrica, revisión acotada y condición de parada externa."""

import asyncio

from app.orchestrator.contexts import supervisor_context
from app.orchestrator.state import Contribution, SupervisorDecision
from app.orchestrator.tools import normalize_zone
from app.orchestrator.validation import inspect_evidence


def make_supervisor(models, settings):
    async def supervisor(state):
        rounds = state["supervisor_rounds"] + 1
        if state.get("stop_reason"):
            return {"next_agent": "incomplete"}
        if rounds > settings.max_supervisor_rounds:
            return {"next_agent": "incomplete", "stop_reason": "Se alcanzó el máximo de rondas del supervisor.",
                    "contributions": [Contribution(agent="supervisor", action="limite",
                        detail="Cierre sin nueva llamada al modelo.").model_dump()]}

        decision = SupervisorDecision.model_validate(await models.decide(supervisor_context(state)))
        task = state.get("task")
        if task is None and decision.task is not None:
            task = decision.task.model_copy(update={"zone": normalize_zone(decision.task.zone)}).model_dump()
        elif task is not None and decision.task is not None:
            proposed = decision.task.model_copy(update={"zone": normalize_zone(decision.task.zone)}).model_dump()
            if proposed != task:
                return {"next_agent": "incomplete", "stop_reason": "El supervisor intentó cambiar los parámetros de una tarea ya fijada.",
                        "supervisor_rounds": rounds}

        working = {**state, "task": task}
        issues = await asyncio.to_thread(inspect_evidence, working)
        route = decision.next_agent
        reason = decision.reason
        instruction = decision.instruction
        if "task" in issues:
            route, reason = "incomplete", issues["task"]
        elif "coverage" in issues:
            route, reason = "incomplete", issues["coverage"]
        elif route == "synthesis" and issues:
            # Una conclusión prematura vuelve al especialista responsable.
            route = "researcher" if "researcher" in issues else "analyst"
            reason = "La rúbrica rechazó la finalización: " + issues[route]
            instruction = issues[route]
        elif route == "analyst" and "researcher" in issues:
            route, reason, instruction = "researcher", "Primero se necesitan fuentes válidas.", issues["researcher"]

        attempts = dict(state["attempts"])
        if route in attempts:
            if attempts[route] >= 1 + settings.max_refinements_per_agent:
                route, reason = "incomplete", "Se agotaron las revisiones permitidas para el especialista solicitado."
            else:
                attempts[route] += 1
        errors = {**state.get("specialist_errors", {}),
                  **{key: value for key, value in issues.items() if key in {"researcher", "analyst"}}}
        return {"task": task, "next_agent": route, "instruction": instruction,
                "supervisor_rounds": rounds, "attempts": attempts, "specialist_errors": errors,
                "stop_reason": reason if route == "incomplete" else "",
                "contributions": [Contribution(agent="supervisor", action=route, detail=reason).model_dump()]}
    return supervisor
