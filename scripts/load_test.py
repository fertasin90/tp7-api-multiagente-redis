"""Cinco POST concurrentes contra una API real. El modo OpenAI consume saldo."""

import argparse
import asyncio
import json
import math
from pathlib import Path
from time import perf_counter
from uuid import uuid4
import sys

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.config import load_settings


QUESTION = 'Investigá las tarifas para 120 envíos mensuales a CABA. Compará el costo mensual con un plazo máximo de 3 días hábiles desde el despacho y citá las fuentes.'


async def run(args):
    settings = load_settings()
    batch = 'load-' + uuid4().hex[:12]
    headers = {'Authorization': 'Bearer ' + settings.api_token.get_secret_value()}
    async with httpx.AsyncClient(base_url=args.url, headers=headers, timeout=15) as client:
        async def one(index):
            started = perf_counter()
            response = await client.post('/tasks', json={'question': QUESTION, 'mode': 'openai' if args.real else 'offline',
                'operation': 'compare', 'batch_id': batch})
            response.raise_for_status()
            assert response.status_code == 202
            submission_ms = (perf_counter()-started)*1000
            job_id = response.json()['job_id']
            deadline = started + 240
            while perf_counter() < deadline:
                read = await client.get('/tasks/'+job_id)
                read.raise_for_status()
                job = read.json()
                if job['status'] in {'SUCCEEDED','FAILED','INCOMPLETE','REJECTED'}:
                    return {'index':index, 'job_id':job_id, 'status':job['status'], 'submission_ms':submission_ms,
                            'end_to_end_ms':(perf_counter()-started)*1000, 'execution_ms':job['execution_ms'],
                            'trace_id':job['trace_id'], 'usage':job['usage']}
                await asyncio.sleep(0.2)
            raise TimeoutError('El cliente agotó el tiempo de espera; revisar estado del job.')
        jobs = await asyncio.gather(*(one(index) for index in range(1,6)))
    latencies = sorted(job['end_to_end_ms'] for job in jobs)
    report = {'batch_id':batch, 'mode':'openai' if args.real else 'offline', 'concurrent_requests':5,
        'client_p95_end_to_end_ms':latencies[math.ceil(.95*len(latencies))-1],
        'client_p95_method':'nearest-rank; con n=5 coincide con el máximo; incluye cola y polling',
        'jobs':jobs, 'dashboard_evidence_pending':True,
        'note':'El costo por ejecución y el p95 del dashboard se capturan en Phoenix. Este JSON no los sustituye.'}
    output = ROOT/'evidence'/f'{batch}.json'
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print('Lote:',batch)
    for job in jobs:
        print(job['job_id'],job['status'],f"POST {job['submission_ms']:.1f} ms",'traza',job['trace_id'])
    print('p95 del cliente:',round(report['client_p95_end_to_end_ms'],2),'ms')
    print('Reporte:',output)
    print('Pendiente: capturar costo por ejecución y p95 en Phoenix para este mismo lote.')
    return 0 if all(job['status']=='SUCCEEDED' for job in jobs) else 1


if __name__ == '__main__':
    if hasattr(sys.stdout,'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser()
    parser.add_argument('--real',action='store_true',help='Consume API; requiere ENABLE_OPENAI=true en el servidor.')
    parser.add_argument('--url',default='http://127.0.0.1:8000')
    args = parser.parse_args()
    print('Carga REAL: consume saldo de OpenAI.' if args.real else 'Carga offline: API/Redis reales, modelos simulados, sin saldo de OpenAI.')
    raise SystemExit(asyncio.run(run(args)))
