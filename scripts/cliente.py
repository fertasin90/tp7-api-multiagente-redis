"""Cliente de consola: lee el token local sin imprimirlo y no aprueba por sí solo."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

import httpx

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.config import load_settings


QUESTION = 'Compará 120 envíos a CABA con un plazo máximo de 3 días hábiles'


async def run(args):
    config = load_settings()
    headers = {'Authorization':'Bearer '+config.api_token.get_secret_value()}
    async with httpx.AsyncClient(base_url=args.url,headers=headers,timeout=15) as client:
        if args.action=='crear':
            response = await client.post('/tasks',json={'question':args.question,
                'mode':'openai' if args.real else 'offline','operation':'reserve' if args.reserva else 'compare'})
        elif args.action=='estado':
            response = await client.get('/tasks/'+args.job_id)
        else:
            response = await client.post('/tasks/'+args.job_id+'/approve',
                json={'approved':not args.rechazar,'comment':'Decisión enviada por la persona operadora desde el cliente local.'})
    print('HTTP:',response.status_code)
    print(json.dumps(response.json(),ensure_ascii=False,indent=2))
    return 0 if response.is_success else 1


if __name__=='__main__':
    if hasattr(sys.stdout,'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser()
    parser.add_argument('--url',default='http://127.0.0.1:8000')
    sub = parser.add_subparsers(dest='action',required=True)
    create = sub.add_parser('crear')
    create.add_argument('--question',default=QUESTION)
    create.add_argument('--reserva',action='store_true')
    create.add_argument('--real',action='store_true',help='Consume API; debe estar habilitado en el servidor.')
    read = sub.add_parser('estado')
    read.add_argument('job_id')
    approve = sub.add_parser('aprobar')
    approve.add_argument('job_id')
    approve.add_argument('--rechazar',action='store_true')
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run(args)))
