"""Proyecciones de contexto: listas explícitas de campos, nunca todo el State."""

import json

from app.orchestrator.state import ResearchResult, TaskSpec


class ContextTooLarge(ValueError):
    pass


def pack(payload: dict, max_chars: int) -> str:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    if len(text) > max_chars:
        # No truncamos números o fuentes a mitad de un JSON.
        raise ContextTooLarge("El contexto seleccionado excede el límite; reducí el alcance de la solicitud.")
    return text


def researcher_context(state: dict, max_chars: int) -> str:
    task = TaskSpec.model_validate(state["task"])
    return pack({"task": task.model_dump(), "instruction": state["instruction"],
                 "feedback": state.get("specialist_errors", {}).get("researcher", "")}, max_chars)


def analyst_context(state: dict, max_chars: int) -> str:
    task = TaskSpec.model_validate(state["task"])
    research = ResearchResult.model_validate(state["research"])
    return pack({"task": task.model_dump(), "research": research.model_dump(),
                 "instruction": state["instruction"],
                 "feedback": state.get("specialist_errors", {}).get("analyst", "")}, max_chars)


def supervisor_context(state: dict) -> str:
    # Tampoco el supervisor recibe mensajes antiguos o las trazas completas.
    return pack({"question": state["question"], "task": state.get("task"),
                 "research": state.get("research"), "analysis": state.get("analysis"),
                 "specialist_errors": state.get("specialist_errors", {}),
                 "attempts": state["attempts"], "supervisor_rounds": state["supervisor_rounds"]}, 30000)
