"""Configuración del TP7: secretos excluidos de representaciones y salidas."""

import os
from pathlib import Path
import re

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator


ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    api_key: SecretStr = Field(default=SecretStr(""), exclude=True, repr=False)
    api_token: SecretStr = Field(default=SecretStr(""), exclude=True, repr=False)
    model: str = "gpt-4o-mini"
    enable_openai: bool = False
    redis_url: SecretStr = Field(default=SecretStr("redis://127.0.0.1:6379/0"), exclude=True, repr=False)
    redis_prefix: str = "tp7"
    worker_count: int = Field(default=5, ge=1, le=10)
    task_timeout_seconds: int = Field(default=180, ge=5, le=600)
    job_ttl_seconds: int = Field(default=604800, ge=3600)
    queue_max_length: int = Field(default=10000, ge=10, le=100000)
    max_supervisor_rounds: int = Field(default=6, ge=1, le=12)
    max_refinements_per_agent: int = Field(default=1, ge=0, le=2)
    recursion_limit: int = Field(default=20, ge=1, le=60)
    max_specialist_context_chars: int = Field(default=12000, ge=1000, le=30000)
    observability_enabled: bool = True
    phoenix_project: str = "tp7-orquestador"
    phoenix_endpoint: str = "http://127.0.0.1:6006/v1/traces"

    @field_validator("model", "redis_prefix", "phoenix_project")
    @classmethod
    def safe_name(cls, value):
        if not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,100}", value) or value.startswith("sk-"):
            raise ValueError("Nombre de configuración inválido.")
        return value


ENV_FIELDS = {
    "OPENAI_API_KEY": "api_key", "OPENAI_MODEL": "model", "API_TOKEN": "api_token",
    "ENABLE_OPENAI": "enable_openai", "REDIS_URL": "redis_url", "REDIS_PREFIX": "redis_prefix",
    "WORKER_COUNT": "worker_count", "TASK_TIMEOUT_SECONDS": "task_timeout_seconds",
    "JOB_TTL_SECONDS": "job_ttl_seconds", "QUEUE_MAX_LENGTH": "queue_max_length",
    "MAX_SUPERVISOR_ROUNDS": "max_supervisor_rounds", "MAX_REFINEMENTS_PER_AGENT": "max_refinements_per_agent",
    "RECURSION_LIMIT": "recursion_limit", "MAX_SPECIALIST_CONTEXT_CHARS": "max_specialist_context_chars",
    "OBSERVABILITY_ENABLED": "observability_enabled", "PHOENIX_PROJECT_NAME": "phoenix_project",
    "PHOENIX_COLLECTOR_ENDPOINT": "phoenix_endpoint",
}


def load_settings():
    values = dotenv_values(ROOT / ".env", interpolate=False)
    selected = {}
    for env_name, field_name in ENV_FIELDS.items():
        # Las direcciones pueden cambiar dentro de Docker Compose. Las claves
        # del .env propio tienen prioridad frente a variables ajenas del host.
        value = os.getenv(env_name) if env_name in {"REDIS_URL", "PHOENIX_COLLECTOR_ENDPOINT"} else None
        if value is None:
            value = values.get(env_name) if env_name in values else os.getenv(env_name)
        if value is not None:
            selected[field_name] = value
    try:
        return Settings(**selected)
    except ValidationError as error:
        names = [str(item['loc'][0]) if item['loc'] else 'configuración' for item in error.errors(include_input=False)]
        raise RuntimeError('Configuración inválida; revisar: ' + ', '.join(names)) from None
