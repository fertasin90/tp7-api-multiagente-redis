"""Lee métricas de cinco tareas reales ya capturadas por Phoenix; no consume IA."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import httpx

ROOT = Path(__file__).resolve().parents[1]
COST = 'prompt { tokens cost } completion { tokens cost } total { tokens cost }'

def query(client, text, variables):
    response = client.post('/graphql', json={'query':text, 'variables':variables})
    response.raise_for_status()
    result = response.json()
    if result.get('errors'):
        raise RuntimeError('Phoenix no pudo resolver la consulta de métricas.')
    return result['data']['getProjectByName']

def run(args):
    report = json.loads(Path(args.report).read_text(encoding='utf-8'))
    jobs = report['jobs']
    if report['mode'] != 'openai' or len(jobs) != 5 or any(j['status'] != 'SUCCEEDED' for j in jobs):
        raise ValueError('Se requieren cinco tareas OpenAI exitosas y ya realizadas.')
    with httpx.Client(base_url=args.phoenix, timeout=30) as client:
        metrics = query(client, 'query($name:String!){getProjectByName(name:$name){id name '
            'traceCount recordCount p95:latencyMsQuantile(probability:0.95) costSummary {'
            + COST + '}}}', {'name':args.project})
        if not metrics or metrics['traceCount'] != 5:
            raise ValueError('El proyecto debe contener solamente las cinco ejecuciones del lote.')
        response = client.get(f'/v1/projects/{args.project}/spans', params={'parent_id':'null','limit':10})
        response.raise_for_status()
        roots = response.json()['data']
        if len(roots) != 5 or any(s['name'] != 'task.execute' or
                s['attributes'].get('metadata.batch_id') != report['batch_id'] for s in roots):
            raise ValueError('Las raíces de Phoenix no coinciden con el lote indicado.')
        if {s['context']['trace_id'] for s in roots} != {j['trace_id'] for j in jobs}:
            raise ValueError('Los identificadores de trazas no coinciden.')
        executions = []
        node_usage = {role:{'llm_calls':0,'prompt_tokens':0,'completion_tokens':0,'llm_ms_sum':0.0}
                      for role in ['supervisor','researcher','analyst']}
        for job in jobs:
            detail = query(client, 'query($name:String!,$trace:ID!){getProjectByName(name:$name){'
                'trace(traceId:$trace){traceId latencyMs numSpans costSummary {' + COST
                + '}}}}', {'name':args.project,'trace':job['trace_id']})['trace']
            executions.append({'job_id':job['job_id'], **detail})
            response = client.get(f'/v1/projects/{args.project}/spans',
                                  params={'trace_id':job['trace_id'],'limit':1000})
            response.raise_for_status()
            page = response.json()
            if page.get('next_cursor'):
                raise ValueError('La traza requiere más de una página; no se resume parcialmente.')
            spans = page['data']
            by_id = {s['context']['span_id']:s for s in spans}
            for span in spans:
                if span['span_kind'] != 'LLM':
                    continue
                parent = by_id.get(span['parent_id'])
                while parent and parent['name'] not in node_usage:
                    parent = by_id.get(parent['parent_id'])
                if not parent:
                    raise ValueError('Una llamada LLM no se puede atribuir a un especialista.')
                usage = node_usage[parent['name']]
                attrs = span['attributes']
                usage['llm_calls'] += 1
                usage['prompt_tokens'] += attrs.get('llm.token_count.prompt',0)
                usage['completion_tokens'] += attrs.get('llm.token_count.completion',0)
                usage['llm_ms_sum'] += (datetime.fromisoformat(span['end_time'])
                    - datetime.fromisoformat(span['start_time'])).total_seconds()*1000
        counted = sum(u['prompt_tokens']+u['completion_tokens'] for u in node_usage.values())
        if counted != metrics['costSummary']['total']['tokens']:
            raise ValueError('Los tokens por nodo no coinciden con el total de Phoenix.')
    evidence = {'batch_id':report['batch_id'], 'captured_at':datetime.now(timezone.utc).isoformat(),
        'phoenix_project':args.project, 'openai_calls_by_this_script':0,
        'note':'Valores consultados a Phoenix, sin alterarlos. No sustituyen las capturas del dashboard.',
        'phoenix_metrics':metrics, 'executions':executions, 'nodes_from_original_spans':node_usage,
        'node_latency_note':'Suma de duración de llamadas LLM de cada nodo en cinco trabajos concurrentes; no es tiempo fin a fin.'}
    output = ROOT/'evidence'/f"phoenix-{report['batch_id']}.json"
    output.write_text(json.dumps(evidence,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print('Ejecuciones:',metrics['traceCount'])
    print('p95 de Phoenix:',metrics['p95'],'ms')
    print('Costo estimado total de Phoenix:',metrics['costSummary']['total']['cost'],'USD')
    print('Dashboard:',args.phoenix+'/projects/'+metrics['id']+'/metrics')
    print('Evidencia:',output)

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report')
    parser.add_argument('--project',required=True)
    parser.add_argument('--phoenix',default='http://127.0.0.1:6006')
    run(parser.parse_args())
