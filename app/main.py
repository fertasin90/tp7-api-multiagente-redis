"""POST devuelve 202 sin esperar al LLM. El trabajo vive en Redis y los workers."""

from contextlib import AsyncExitStack, asynccontextmanager
import secrets
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from langgraph.checkpoint.redis.aio import AsyncRedisSaver
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.config import load_settings
from app.observability import flush_traces, setup_observability
from app.schemas import ApprovalRequest, TaskRequest
from app.store import JobStore, StateConflict
from app.worker import WorkerPool


bearer = HTTPBearer(auto_error=False)


def create_app(settings=None, *, redis_client=None, checkpointer=None, model_factory=None):
    @asynccontextmanager
    async def lifespan(api):
        config = settings or load_settings()
        if len(config.api_token.get_secret_value()) < 16:
            raise RuntimeError("Configurá API_TOKEN con al menos 16 caracteres en el .env privado.")
        async with AsyncExitStack() as stack:
            redis = redis_client or Redis.from_url(config.redis_url.get_secret_value(), socket_connect_timeout=5,
                                                   socket_timeout=5, decode_responses=False)
            if redis_client is None:
                stack.push_async_callback(redis.aclose)
            await redis.ping()
            memory = checkpointer
            if memory is None:
                memory = await stack.enter_async_context(AsyncRedisSaver.from_conn_string(
                    config.redis_url.get_secret_value(),
                    ttl={"default_ttl": config.job_ttl_seconds // 60 + 1440, "refresh_on_read": False},
                    checkpoint_prefix=config.redis_prefix + ":checkpoint",
                    checkpoint_write_prefix=config.redis_prefix + ":checkpoint_write"))
                await memory.asetup()
            provider = setup_observability(config)
            store = JobStore(redis, config)
            await store.setup()
            pool = WorkerPool(store, memory, config, model_factory=model_factory)
            api.state.settings, api.state.store, api.state.pool = config, store, pool
            await pool.start()
            try:
                yield
            finally:
                await pool.stop()
                await flush_traces(provider)
                if provider is not None:
                    import asyncio
                    await asyncio.to_thread(provider.shutdown)

    api = FastAPI(title="TP7 — API del orquestador", version="0.1.0", lifespan=lifespan)

    async def require_auth(request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        expected = request.app.state.settings.api_token.get_secret_value()
        if credentials is None or not secrets.compare_digest(credentials.credentials, expected):
            raise HTTPException(401, "Falta un token de acceso válido.", headers={"WWW-Authenticate": "Bearer"})

    @api.get("/health")
    async def health(request: Request):
        try:
            await request.app.state.store.redis.ping()
            alive = sum(not task.done() for task in request.app.state.pool.tasks)
            return {"status": "ok", "redis": "ok", "workers": alive}
        except RedisError:
            raise HTTPException(503, "Redis no está disponible.")

    @api.post("/tasks", status_code=202, dependencies=[Depends(require_auth)])
    async def submit(body: TaskRequest, request: Request, response: Response):
        config = request.app.state.settings
        if body.mode == "openai" and (not config.enable_openai or not config.api_key.get_secret_value()):
            raise HTTPException(409, "El modo OpenAI no está habilitado en el servidor.")
        try:
            job = await request.app.state.store.create(body)
        except StateConflict as error:
            raise HTTPException(429, str(error))
        except RedisError:
            raise HTTPException(503, "No se pudo encolar; Redis no está disponible.")
        response.headers["Location"] = f"/tasks/{job.job_id}"
        return {"job_id": job.job_id, "status": job.status, "status_url": f"/tasks/{job.job_id}"}

    @api.get("/tasks/{job_id}", dependencies=[Depends(require_auth)])
    async def get_task(job_id: UUID, request: Request):
        try:
            job = await request.app.state.store.get(str(job_id))
        except RedisError:
            raise HTTPException(503, "Redis no está disponible.")
        if job is None:
            raise HTTPException(404, "No existe ese trabajo o venció su retención.")
        return job

    @api.post("/tasks/{job_id}/approve", status_code=202, dependencies=[Depends(require_auth)])
    async def approve(job_id: UUID, body: ApprovalRequest, request: Request):
        try:
            job = await request.app.state.store.transition(str(job_id), {"WAITING_APPROVAL"}, enqueue=True,
                status="PENDING", phase="resume", approval=body.model_dump(), interrupt=None)
        except KeyError:
            raise HTTPException(404, "No existe ese trabajo.")
        except StateConflict as error:
            raise HTTPException(409, str(error))
        except RedisError:
            raise HTTPException(503, "No se pudo guardar la aprobación; Redis no está disponible.")
        return {"job_id": job.job_id, "status": job.status, "approved": body.approved}

    return api


app = create_app()
