"""La reserva simulada requiere aprobación externa antes de persistir su efecto."""

import asyncio
from typing import Literal

from langgraph.types import interrupt

from app.orchestrator.state import Contribution
from app.orchestrator.validation import inspect_evidence


def make_approval_node():
    async def approval_node(state):
        if state.get("operation") != "reserve" or await asyncio.to_thread(inspect_evidence, state):
            return {"approval_result": "pending"}
        eligible = state["analysis"]["recommended_ids"]
        if not eligible:
            return {}
        # El nodo vuelve a empezar al reanudar. Antes de interrupt no hay efectos.
        answer = interrupt({"action": "create_simulated_reservation", "job_id": state["job_id"],
            "task": state["task"], "recommended_ids": eligible,
            "message": "Esta operación crea una reserva de prueba en Redis. Requiere aprobación humana."})
        approved = isinstance(answer, dict) and answer.get("approved") is True
        if not approved:
            return {"approval_result": "rejected", "stop_reason": "La persona revisora rechazó la reserva simulada.",
                    "contributions": [Contribution(agent="human", action="reject", detail="No se creó la reserva.").model_dump()]}
        return {"approval_result": "approved",
                "contributions": [Contribution(agent="human", action="approve", detail="Aprobación recibida mediante el endpoint externo.").model_dump()]}
    return approval_node


def route_after_approval(state) -> Literal["reservation", "supervisor"]:
    return "reservation" if state.get("approval_result") == "approved" else "supervisor"


def make_reservation_node(writer):
    async def reservation_node(state):
        if state.get("approval_result") != "approved":
            raise ValueError("La reserva requiere aprobación.")
        if await asyncio.to_thread(inspect_evidence, state):
            raise ValueError("Las fuentes o cálculos cambiaron; no se puede ejecutar la reserva aprobada.")
        payload = {"task": state["task"], "recommended_ids": state["analysis"]["recommended_ids"]}
        record = await writer(state["job_id"], payload)
        return {"reservation_result": record,
                "contributions": [Contribution(agent="reservation", action="persist", detail="Reserva ficticia persistida de forma idempotente.").model_dump()]}
    return reservation_node
