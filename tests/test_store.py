import asyncio
from datetime import datetime, timedelta, timezone
import unittest

from fakeredis.aioredis import FakeRedis

from app.config import Settings
from app.schemas import TaskRequest
from app.store import JobStore, StateConflict


class TestStore(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.redis = FakeRedis()
        self.store = JobStore(self.redis,Settings(observability_enabled=False))
        await self.store.setup()

    async def asyncTearDown(self):
        await self.redis.aclose()

    async def test_estado_y_mensaje_se_encolan_juntos(self):
        job = await self.store.create(TaskRequest(question='Compará 120 envíos a CABA'))
        message = await self.store.next_message('consumer')
        self.assertEqual(message[1],job.job_id)
        self.assertEqual((await self.store.get(job.job_id)).status,'PENDING')

    async def test_dos_workers_no_reclaman_el_mismo_job(self):
        job = await self.store.create(TaskRequest(question='Compará 120 envíos a CABA'))
        outcomes = await asyncio.gather(*(self.store.transition(job.job_id,{'PENDING'},status='RUNNING') for _ in range(2)), return_exceptions=True)
        self.assertEqual(sum(isinstance(item,StateConflict) for item in outcomes),1)
        self.assertEqual((await self.store.get(job.job_id)).status,'RUNNING')

    async def test_transicion_invalida_no_modifica_estado(self):
        job = await self.store.create(TaskRequest(question='Compará 120 envíos a CABA'))
        with self.assertRaises(StateConflict):
            await self.store.transition(job.job_id,{'WAITING_APPROVAL'},status='PENDING',enqueue=True)
        self.assertEqual(await self.redis.xlen(self.store.stream),1)

    async def test_ack_elimina_mensaje_y_conserva_job(self):
        job = await self.store.create(TaskRequest(question='Compará 120 envíos a CABA'))
        message_id,_ = await self.store.next_message('consumer')
        await self.store.acknowledge(message_id)
        self.assertEqual(await self.redis.xlen(self.store.stream),0)
        self.assertIsNotNone(await self.store.get(job.job_id))

    async def test_ttl_del_trabajo_se_configura(self):
        job = await self.store.create(TaskRequest(question='Compará 120 envíos a CABA'))
        ttl = await self.redis.ttl(self.store.key(job.job_id))
        self.assertGreater(ttl,3600)
        self.assertLessEqual(ttl,604800)

    async def test_recuperacion_running_abandonado_termina_failed(self):
        job = await self.store.create(TaskRequest(question='Compará 120 envíos a CABA'))
        message_id,_ = await self.store.next_message('old-consumer')
        await self.store.transition(job.job_id,{'PENDING'},status='RUNNING')
        await self.redis.xclaim(self.store.stream,self.store.group,'old-consumer',min_idle_time=0,
            message_ids=[message_id],idle=400000)
        await self.store.recover_abandoned('new-consumer')
        self.assertEqual((await self.store.get(job.job_id)).status,'FAILED')

    async def test_recuperacion_pending_abandonado_se_puede_ejecutar(self):
        job = await self.store.create(TaskRequest(question='Compará 120 envíos a CABA'))
        message_id,_ = await self.store.next_message('old-consumer')
        await self.redis.xclaim(self.store.stream,self.store.group,'old-consumer',min_idle_time=0,
            message_ids=[message_id],idle=400000)
        recovered = await self.store.recover_abandoned('new-consumer')
        self.assertEqual(recovered[1],job.job_id)
        self.assertEqual((await self.store.get(job.job_id)).status,'PENDING')


class TestConfig(unittest.TestCase):
    def test_settings_oculta_credenciales_en_salida(self):
        settings = Settings(api_key='CANARIO_OPENAI',api_token='CANARIO_ACCESO',redis_url='redis://:CANARIO_REDIS@localhost:6379')
        self.assertNotIn('CANARIO',repr(settings))
        self.assertNotIn('CANARIO',settings.model_dump_json())

    def test_limites_y_nombres_invalidos_se_rechazan(self):
        for changes in ({'worker_count':0},{'redis_prefix':'../../secreto'},{'model':'sk-test'}, {'recursion_limit':0}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                Settings(**changes)
