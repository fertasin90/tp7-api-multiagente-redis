"""Se ejecuta solo contra Redis real; jamás reemplaza Redis por un doble."""

import os
from uuid import uuid4
import unittest

from langgraph.checkpoint.redis.aio import AsyncRedisSaver
from langgraph.types import Command
from redis.asyncio import Redis

from app.config import load_settings
from app.graph import build_graph
from app.orchestrator.offline_demo import OfflineModels
from app.orchestrator.state import initial_state
from app.schemas import TaskRequest
from app.store import JobStore


@unittest.skipUnless(os.getenv('RUN_REDIS_TESTS')=='1','Requiere Redis 8 real y RUN_REDIS_TESTS=1; no verificado con una simulación.')
class TestRedisReal(unittest.IsolatedAsyncioTestCase):
    async def test_checkpoint_real_reabre_y_reanuda_una_aprobacion(self):
        settings = load_settings()
        url = settings.redis_url.get_secret_value()
        prefix = 'tp7-test-'+uuid4().hex
        redis = Redis.from_url(url)
        store = JobStore(redis,settings.model_copy(update={'redis_prefix':prefix}))
        await store.setup()
        job_id = str(uuid4())
        config = {'configurable':{'thread_id':job_id},'recursion_limit':20}
        options = {'checkpoint_prefix':prefix+':checkpoint','checkpoint_write_prefix':prefix+':checkpoint_write',
                   'ttl':{'default_ttl':60,'refresh_on_read':False}}
        try:
            async with AsyncRedisSaver.from_conn_string(url,**options) as memory:
                await memory.asetup()
                graph = build_graph(OfflineModels(),settings,memory,reservation_writer=store.write_reservation)
                state = {**initial_state('Compará 120 envíos a CABA con un plazo máximo de 3 días'),
                         'job_id':job_id,'operation':'reserve','approval_result':'pending','reservation_result':None}
                paused = await graph.ainvoke(state,config)
                self.assertTrue(paused.get('__interrupt__'))
                self.assertFalse(await redis.exists(prefix+':reservation:'+job_id))
            async with AsyncRedisSaver.from_conn_string(url,**options) as reopened:
                await reopened.asetup()
                graph = build_graph(OfflineModels(),settings,reopened,reservation_writer=store.write_reservation)
                result = await graph.ainvoke(Command(resume={'approved':True,'comment':'Prueba de integración'}),config)
                self.assertTrue(result['task_completed'])
                self.assertTrue(await redis.exists(prefix+':reservation:'+job_id))
        finally:
            # Solo claves con un prefijo aleatorio creado por esta prueba.
            keys = [key async for key in redis.scan_iter(prefix+'*')]
            if keys:
                await redis.delete(*keys)
            await redis.aclose()
