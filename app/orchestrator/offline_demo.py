"""Doble explícito para demo/tests SIN LLM; ejecuta el grafo y herramientas reales.

No se presenta como evidencia de decisiones de OpenAI. Las preguntas admitidas
en este modo son limitadas; la demo real utiliza OpenAIModels.
"""

import json
import re
from uuid import uuid4

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.orchestrator.state import SupervisorDecision, TaskSpec


class OfflineModels:
    mode = "offline-double"

    def __init__(self):
        self.usage = []
        self.contexts = []

    async def decide(self, context):
        data = json.loads(context)
        self.contexts.append(("supervisor", data))
        task = data["task"]
        if task is None:
            question = data["question"]
            count = re.search(r"(\d+)\s+env[ií]os", question, re.I)
            zone = next((z for z in ("CABA", "GBA", "Uruguay") if re.search(rf"\b{z}\b", question, re.I)), None)
            days = re.search(r"(?:m[aá]ximo(?: de)?|hasta)\s+(\d+)\s+d[ií]as", question, re.I)
            if count and zone:
                task = TaskSpec(zone=zone, shipments=int(count[1]), max_delivery_days=int(days[1]) if days else None).model_dump()
        if task is None:
            route = "incomplete"
        elif not data["research"]:
            route = "researcher"
        elif not data["analysis"]:
            route = "analyst"
        else:
            route = "synthesis"
        return SupervisorDecision(next_agent=route, task=task,
            instruction={"researcher": "Buscá todas las tarifas para el destino de la tarea.",
                         "analyst": "Compará todos los costos mensuales y el plazo de entrega.",
                         "synthesis": "Presentá los resultados validados con sus fuentes.",
                         "incomplete": "Indicá qué datos faltan para comparar."}[route],
            reason=f"Doble local: ruta {route} según los campos presentes.")

    async def specialist(self, role, messages, tools):
        context = json.loads(next(m.content for m in messages if isinstance(m, HumanMessage)))
        self.contexts.append((role, context))
        if any(isinstance(m, ToolMessage) for m in messages):
            return AIMessage(content="Resultado de la herramienta recibido; se entrega al supervisor.")
        args = {"zone": context["task"]["zone"]} if role == "researcher" else {"quote_ids": [q["quote_id"] for q in context["research"]["quotes"]]}
        return AIMessage(content="", tool_calls=[{"name": tools[0].name, "args": args, "id": "local-" + uuid4().hex}])
