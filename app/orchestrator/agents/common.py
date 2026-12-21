"""Subgrafo ReAct acotado, independiente para cada intento de cada especialista."""

import json
from typing import Literal

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

from app.orchestrator.contexts import pack


class SpecialistState(MessagesState):
    calls: int
    tool_rounds: int
    error: str


async def run_specialist(role, prompt, context, tools, models, max_chars):
    """No recibe el estado padre ni su historial, solamente su contexto proyectado."""
    tool_node = ToolNode(tools, handle_tool_errors=True)

    async def model_node(state):
        if state.get("calls", 0) >= 3 or state.get("tool_rounds", 0) >= 2:
            return {"error": "El especialista alcanzó el límite de llamadas.",
                    "messages": [AIMessage(content="Límite del especialista alcanzado.")]}
        messages = [SystemMessage(content=prompt), *state["messages"]]
        pack({"messages": [m.content for m in messages]}, max_chars)
        answer = await models.specialist(role, messages, tools)
        if len(answer.tool_calls) > 1:
            return {"error": "Solo se permite una herramienta por turno del especialista.", "messages": [AIMessage(content="Salida de herramientas inválida.")]}
        return {"messages": [answer], "calls": state.get("calls", 0) + 1}

    async def execute_tools(state):
        update = await tool_node.ainvoke(state)
        return {**update, "tool_rounds": state.get("tool_rounds", 0) + 1}

    def after_model(state) -> Literal["tools", "stop"]:
        if state.get("error"):
            return "stop"
        return "tools" if tools_condition(state) == "tools" else "stop"

    builder = StateGraph(SpecialistState)
    builder.add_node("model", model_node)
    builder.add_node("tools", execute_tools)
    builder.add_edge(START, "model")
    builder.add_conditional_edges("model", after_model, {"tools": "tools", "stop": END})
    builder.add_edge("tools", "model")
    result = await builder.compile().ainvoke(
        {"messages": [HumanMessage(content=context)], "calls": 0, "tool_rounds": 0, "error": ""},
        {"recursion_limit": 10},
    )
    calls = []
    payloads = []
    for message in result["messages"]:
        if isinstance(message, AIMessage):
            calls.extend({"name": call["name"], "args": call["args"], "id": call["id"]} for call in message.tool_calls)
        if isinstance(message, ToolMessage) and message.status != "error":
            try:
                payloads.append(json.loads(message.content))
            except (json.JSONDecodeError, TypeError):
                pass
    if result["error"]:
        raise ValueError(result["error"])
    if not payloads:
        raise ValueError("El especialista no obtuvo un resultado válido de su herramienta.")
    # Solo los datos de la herramienta, no los números reescritos por el modelo.
    return payloads[-1], calls
