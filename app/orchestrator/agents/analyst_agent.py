"""Especialista en cómputo; solo puede operar con fuentes investigadas."""

from app.orchestrator.agents.common import run_specialist
from app.orchestrator.contexts import analyst_context
from app.orchestrator.state import AnalysisResult, Contribution, ResearchResult, TaskSpec
from app.orchestrator.tools import analyst_tool


PROMPT = """Sos el analista. Recibís task, tarifas verificables e instrucción.
Usá comparar_costos con todos los quote_id de research, sin omitir ninguno.
No cambies la cantidad ni el plazo. No hagas cuentas mentalmente ni busques
nuevas fuentes. Después de obtener el resultado, resumí que calculaste el
costo mensual y verificaste el plazo. Si no hay elegibles, decilo sin proponer
un proveedor que incumpla. Un resultado correcto no necesita otra llamada.
"""


def make_analyst(models, settings):
    async def analyst(state):
        context = analyst_context(state, settings.max_specialist_context_chars)
        task = TaskSpec.model_validate(state["task"])
        research = ResearchResult.model_validate(state["research"])
        payload, calls = await run_specialist("analyst", PROMPT, context,
                                             [analyst_tool(task, research)], models,
                                             settings.max_specialist_context_chars)
        analysis = AnalysisResult.model_validate(payload)
        errors = {k: v for k, v in state.get("specialist_errors", {}).items() if k != "analyst"}
        return {"analysis": analysis.model_dump(), "specialist_errors": errors,
                "contributions": [Contribution(agent="analyst", action="calcular_costos",
                    detail=f"{len(analysis.rows)} alternativas calculadas en centavos enteros.",
                    tool_calls=calls, input_chars=len(context)).model_dump()]}
    return analyst
