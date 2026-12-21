"""Contratos del estado y de los resultados. No contienen claves ni clientes API."""

from operator import add
from typing import Annotated, Literal

from langgraph.graph import MessagesState
from langgraph.types import Overwrite
from langchain_core.messages import HumanMessage, RemoveMessage
from langgraph.graph.message import REMOVE_ALL_MESSAGES
from pydantic import BaseModel, ConfigDict, Field


Route = Literal["researcher", "analyst", "synthesis", "incomplete"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TaskSpec(StrictModel):
    """Alcance explícito: no se asumen cantidades, destinos ni plazos faltantes."""

    zone: str = Field(min_length=1, max_length=60)
    shipments: int = Field(ge=1, le=100000, strict=True)
    max_delivery_days: int | None = Field(default=None, ge=1, le=30, strict=True)


class Quote(StrictModel):
    quote_id: str
    provider: str
    zone: str
    unit_cents: int = Field(ge=0, strict=True)
    monthly_fee_cents: int = Field(ge=0, strict=True)
    delivery_days: int = Field(ge=1, strict=True)
    source: str
    excerpt: str


class ResearchResult(StrictModel):
    zone: str
    quotes: list[Quote]
    catalog_version: str
    fictional: Literal[True] = True


class CostRow(StrictModel):
    quote_id: str
    provider: str
    total_cents: int = Field(ge=0, strict=True)
    total_ars: str
    delivery_days: int
    eligible: bool
    source: str


class AnalysisResult(StrictModel):
    shipments: int
    zone: str
    max_delivery_days: int | None
    rows: list[CostRow]
    recommended_ids: list[str]
    formula: str = "envíos × tarifa_unitaria_centavos + abono_mensual_centavos"


class SupervisorDecision(StrictModel):
    next_agent: Route
    task: TaskSpec | None
    instruction: str = Field(min_length=1, max_length=1000)
    reason: str = Field(min_length=1, max_length=500)


class Contribution(StrictModel):
    agent: str
    action: str
    detail: str
    tool_calls: list[dict] = Field(default_factory=list)
    input_chars: int = 0


class OrchestratorState(MessagesState):
    """Cada nodo devuelve cambios parciales; contributions se acumula por reducer.

    supervisor: task, route, instruction, rounds, attempts, stop_reason.
    researcher: research, specialist_errors. analyst: analysis, specialist_errors.
    synthesis/incomplete: final_answer, task_completed.
    messages: solo pregunta y respuesta pública; no se reenvía a especialistas.
    """

    question: str
    task: dict | None
    next_agent: Route
    instruction: str
    research: dict | None
    analysis: dict | None
    specialist_errors: dict[str, str]
    supervisor_rounds: int
    attempts: dict[str, int]
    contributions: Annotated[list[dict], add]
    stop_reason: str
    final_answer: str
    task_completed: bool
    job_id: str
    operation: Literal["compare", "reserve"]
    approval_result: Literal["pending", "approved", "rejected"]
    reservation_result: dict | None


def initial_state(question: str) -> dict:
    """Una nueva solicitud limpia resultados anteriores, incluso con el mismo hilo.

    Redis conserva checkpoints históricos. La nueva ejecución no hereda el
    historial bruto ni conclusiones correspondientes a otra pregunta.
    """
    if not question.strip() or len(question) > 2000:
        raise ValueError("La pregunta debe tener entre 1 y 2000 caracteres.")
    return {
        "question": question.strip(),
        "messages": [RemoveMessage(id=REMOVE_ALL_MESSAGES), HumanMessage(content=question.strip())],
        "task": None, "next_agent": "researcher", "instruction": "",
        "research": None, "analysis": None, "specialist_errors": {},
        "supervisor_rounds": 0, "attempts": {"researcher": 0, "analyst": 0},
        "contributions": Overwrite([]), "stop_reason": "", "final_answer": "",
        "task_completed": False,
    }
