"""Diagnóstico local o de infraestructura. Nunca consulta a OpenAI."""

import argparse
import asyncio
from importlib import metadata
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import load_settings


async def infrastructure(settings):
    import httpx
    from redis.asyncio import Redis
    from langgraph.checkpoint.redis.aio import AsyncRedisSaver
    client = Redis.from_url(settings.redis_url.get_secret_value(), socket_connect_timeout=3, socket_timeout=3)
    try:
        await client.ping()
        async with AsyncRedisSaver.from_conn_string(settings.redis_url.get_secret_value(),
                checkpoint_prefix=settings.redis_prefix+":checkpoint",
                checkpoint_write_prefix=settings.redis_prefix+":checkpoint_write") as memory:
            await memory.asetup()
        print("Redis conectado; índices de checkpoints preparados.")
    except Exception as error:
        print(f"Redis pendiente: {type(error).__name__}. No se usó una simulación.")
        return 1
    finally:
        await client.aclose()
    try:
        base = settings.phoenix_endpoint.split('/v1/traces')[0]
        async with httpx.AsyncClient(timeout=5, follow_redirects=True) as web:
            response = await web.get(base + '/v1/projects')
            response.raise_for_status()
        print("API de Phoenix accesible. Esto no confirma todavía la recepción de trazas ni las capturas.")
    except Exception as error:
        print(f"Phoenix pendiente: {type(error).__name__}.")
        return 1
    return 0


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser()
    parser.add_argument('--servicios', action='store_true')
    args = parser.parse_args()
    settings = load_settings()
    print('Python:', sys.version.split()[0])
    for name in ('fastapi','redis','langgraph','langgraph-checkpoint-redis','arize-phoenix-otel','openinference-instrumentation-langchain'):
        print(name + ': ' + metadata.version(name))
    print('Clave OpenAI configurada:', bool(settings.api_key.get_secret_value()))
    print('Token de acceso configurado:', len(settings.api_token.get_secret_value()) >= 16)
    print('Modo OpenAI habilitado:', settings.enable_openai)
    print('Docker disponible en PATH:', bool(shutil.which('docker')))
    print('No se muestran secretos ni se consume API.')
    if args.servicios:
        return asyncio.run(infrastructure(settings))
    print('Para comprobar Redis y Phoenix: agregar --servicios.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
