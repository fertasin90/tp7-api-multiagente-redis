import asyncio
from contextlib import AsyncExitStack
import json
from uuid import uuid4
import unittest

from fakeredis.aioredis import FakeRedis
import httpx
from langgraph.checkpoint.memory import InMemorySaver

from app.config import Settings
from app.main import create_app
from app.orchestrator.offline_demo import OfflineModels


QUESTION = 'Compará 120 envíos a CABA con un plazo máximo de 3 días hábiles'
TOKEN = 'token-exclusivo-de-pruebas'


class TestAPI(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stack = AsyncExitStack()
        await self.stack.__aenter__()
        self.redis = FakeRedis(decode_responses=False)
        self.memory = InMemorySaver()
        self.settings = Settings(api_token=TOKEN, observability_enabled=False)
        self.app = create_app(self.settings, redis_client=self.redis, checkpointer=self.memory)
        await self.stack.enter_async_context(self.app.router.lifespan_context(self.app))
        self.client = await self.stack.enter_async_context(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url='http://test',
            headers={'Authorization':'Bearer '+TOKEN}))

    async def asyncTearDown(self):
        await self.stack.aclose()
        await self.redis.aclose()

    async def submit(self, **fields):
        response = await self.client.post('/tasks',json={'question':QUESTION, **fields})
        self.assertEqual(response.status_code,202,response.text)
        return response.json()['job_id']

    async def until(self, job_id, statuses, timeout=8):
        async with asyncio.timeout(timeout):
            while True:
                response = await self.client.get('/tasks/'+job_id)
                self.assertEqual(response.status_code,200,response.text)
                job = response.json()
                if job['status'] in statuses:
                    return job
                await asyncio.sleep(.01)

    async def test_202_location_y_resultado_persistido(self):
        response = await self.client.post('/tasks',json={'question':QUESTION})
        self.assertEqual(response.status_code,202)
        job_id = response.json()['job_id']
        self.assertEqual(response.headers['location'],'/tasks/'+job_id)
        job = await self.until(job_id,{'SUCCEEDED','FAILED'})
        self.assertEqual(job['status'],'SUCCEEDED',job)
        self.assertEqual(job['result']['analysis']['recommended_ids'],['R-CABA'])
        self.assertTrue(await self.redis.exists('tp7:job:'+job_id))

    async def test_sin_token_es_401(self):
        response = await self.client.post('/tasks',json={'question':QUESTION},headers={'Authorization':''})
        self.assertEqual(response.status_code,401)

    async def test_modo_real_desactivado_no_consume(self):
        response = await self.client.post('/tasks',json={'question':QUESTION,'mode':'openai'})
        self.assertEqual(response.status_code,409)

    async def test_pregunta_vacia_y_campos_extra_no_entran(self):
        for body in ({'question':' '},{'question':QUESTION,'disable_approval':True}):
            with self.subTest(body=body):
                self.assertEqual((await self.client.post('/tasks',json=body)).status_code,422)

    async def test_identificadores_invalidos_y_desconocidos(self):
        self.assertEqual((await self.client.get('/tasks/no-es-uuid')).status_code,422)
        self.assertEqual((await self.client.get('/tasks/'+str(uuid4()))).status_code,404)

    async def test_sin_fuentes_termina_incomplete(self):
        job_id = await self.submit(question='Compará 120 envíos a Uruguay')
        job = await self.until(job_id,{'INCOMPLETE','FAILED'})
        self.assertEqual(job['status'],'INCOMPLETE')
        self.assertIn('URUGUAY',job['result']['answer'])

    async def test_hay_pausa_real_y_no_efecto_antes_de_aprobar(self):
        job_id = await self.submit(operation='reserve')
        job = await self.until(job_id,{'WAITING_APPROVAL','FAILED'})
        self.assertEqual(job['status'],'WAITING_APPROVAL',job)
        self.assertEqual(job['interrupt']['action'],'create_simulated_reservation')
        self.assertFalse(await self.redis.exists('tp7:reservation:'+job_id))
        await asyncio.sleep(.05)
        self.assertEqual((await self.client.get('/tasks/'+job_id)).json()['status'],'WAITING_APPROVAL')
        response = await self.client.post('/tasks/'+job_id+'/approve',json={'approved':True})
        self.assertEqual(response.status_code,202,response.text)
        final = await self.until(job_id,{'SUCCEEDED','FAILED'})
        self.assertEqual(final['status'],'SUCCEEDED',final)
        self.assertTrue(final['result']['reservation']['simulated'])
        self.assertTrue(await self.redis.exists('tp7:reservation:'+job_id))

    async def test_rechazo_no_crea_reserva(self):
        job_id = await self.submit(operation='reserve')
        await self.until(job_id,{'WAITING_APPROVAL'})
        response = await self.client.post('/tasks/'+job_id+'/approve',json={'approved':False})
        self.assertEqual(response.status_code,202)
        final = await self.until(job_id,{'REJECTED','FAILED'})
        self.assertEqual(final['status'],'REJECTED',final)
        self.assertFalse(await self.redis.exists('tp7:reservation:'+job_id))

    async def test_dos_aprobaciones_concurrentes_solo_una_se_acepta(self):
        job_id = await self.submit(operation='reserve')
        await self.until(job_id,{'WAITING_APPROVAL'})
        responses = await asyncio.gather(*(self.client.post('/tasks/'+job_id+'/approve',json={'approved':True}) for _ in range(2)))
        self.assertEqual(sorted(r.status_code for r in responses),[202,409])
        job = await self.until(job_id,{'SUCCEEDED','FAILED'})
        self.assertEqual(job['status'],'SUCCEEDED',job)
        keys = [key async for key in self.redis.scan_iter('tp7:reservation:*')]
        self.assertEqual(len(keys),1)

    async def test_aprobar_trabajo_terminado_o_no_pausado_es_409(self):
        job_id = await self.submit()
        await self.until(job_id,{'SUCCEEDED'})
        self.assertEqual((await self.client.post('/tasks/'+job_id+'/approve',json={'approved':True})).status_code,409)

    async def test_aprobacion_requiere_booleano_estricto(self):
        job_id = await self.submit(operation='reserve')
        await self.until(job_id,{'WAITING_APPROVAL'})
        response = await self.client.post('/tasks/'+job_id+'/approve',json={'approved':'true'})
        self.assertEqual(response.status_code,422)
        self.assertFalse(await self.redis.exists('tp7:reservation:'+job_id))

    async def test_reserva_idempotente(self):
        writer = self.app.state.store.write_reservation
        first = await writer('same-id',{'quantity':120})
        second = await writer('same-id',{'quantity':999})
        self.assertEqual(first,second)
        self.assertEqual(second['quantity'],120)


class TestWorkers(unittest.IsolatedAsyncioTestCase):
    async def test_cinco_trabajos_esperan_modelo_sin_bloquear_api(self):
        release = asyncio.Event()
        all_started = asyncio.Event()
        active = set()

        class Slow(OfflineModels):
            async def decide(self, context):
                active.add(id(self))
                if len(active)==5:
                    all_started.set()
                await release.wait()
                return await super().decide(context)

        redis = FakeRedis()
        app = create_app(Settings(api_token=TOKEN, observability_enabled=False),redis_client=redis,
                         checkpointer=InMemorySaver(),model_factory=lambda job:Slow())
        try:
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test',headers={'Authorization':'Bearer '+TOKEN}) as client:
                    responses = await asyncio.gather(*(client.post('/tasks',json={'question':QUESTION}) for _ in range(5)))
                    self.assertTrue(all(r.status_code==202 for r in responses))
                    await asyncio.wait_for(all_started.wait(),timeout=5)
                    health = await asyncio.wait_for(client.get('/health'),timeout=1)
                    self.assertEqual(health.status_code,200)
                    self.assertEqual(health.json()['workers'],5)
                    jobs = [r.json()['job_id'] for r in responses]
                    running = await asyncio.gather(*(app.state.store.get(job_id) for job_id in jobs))
                    self.assertTrue(all(job.status=='RUNNING' for job in running))
                    release.set()
                    async with asyncio.timeout(10):
                        while True:
                            current = await asyncio.gather(*(app.state.store.get(job_id) for job_id in jobs))
                            if all(job.status=='SUCCEEDED' for job in current):
                                break
                            await asyncio.sleep(.01)
        finally:
            release.set()
            await redis.aclose()

    async def test_error_worker_se_persiste_failed_sin_filtrar_mensaje(self):
        class Broken(OfflineModels):
            async def decide(self, context):
                raise RuntimeError('CANARIO_PRIVADO_NO_PUBLICAR')
        redis = FakeRedis()
        app = create_app(Settings(api_token=TOKEN,observability_enabled=False),redis_client=redis,
                         checkpointer=InMemorySaver(),model_factory=lambda job:Broken())
        try:
            async with app.router.lifespan_context(app):
                job = await app.state.store.create(__import__('app.schemas',fromlist=['TaskRequest']).TaskRequest(question=QUESTION))
                async with asyncio.timeout(5):
                    while (current:=await app.state.store.get(job.job_id)).status!='FAILED':
                        await asyncio.sleep(.01)
                self.assertNotIn('CANARIO_PRIVADO',current.model_dump_json())
                self.assertIn('RuntimeError',current.error)
                self.assertIsNotNone(current.finished_at)
        finally:
            await redis.aclose()

    async def test_pausa_y_aprobacion_sobreviven_recrear_api_con_memoria_inyectada(self):
        redis = FakeRedis()
        memory = InMemorySaver()
        settings = Settings(api_token=TOKEN,observability_enabled=False)
        try:
            first = create_app(settings,redis_client=redis,checkpointer=memory)
            async with first.router.lifespan_context(first):
                from app.schemas import TaskRequest
                job = await first.state.store.create(TaskRequest(question=QUESTION,operation='reserve'))
                async with asyncio.timeout(5):
                    while (await first.state.store.get(job.job_id)).status!='WAITING_APPROVAL':
                        await asyncio.sleep(.01)
            second = create_app(settings,redis_client=redis,checkpointer=memory)
            async with second.router.lifespan_context(second):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=second),base_url='http://test',headers={'Authorization':'Bearer '+TOKEN}) as client:
                    self.assertEqual((await client.post('/tasks/'+job.job_id+'/approve',json={'approved':True})).status_code,202)
                    async with asyncio.timeout(5):
                        while (current:=await second.state.store.get(job.job_id)).status!='SUCCEEDED':
                            await asyncio.sleep(.01)
                    self.assertTrue(current.result['reservation']['simulated'])
        finally:
            await redis.aclose()
