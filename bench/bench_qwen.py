#!/usr/bin/env python3
"""Streaming raw-prompt benchmark for Qwen / vLLM Production Stack.
Uses /v1/completions for KV-aware routing; also usable for roundrobin and
prefixaware comparisons. Raw prompts are not model chat templates.
Install aiohttp. Use --concurrency for closed-loop or --rate for seeded Poisson arrivals.
Latency fields ending _ms are milliseconds. Prometheus snapshots assume isolated traffic.
--router labels results only. It does not configure the router.
"""
import argparse
import asyncio
import csv
import json
import math
import random
import statistics
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

import aiohttp

TOPICS = ["GPU memory", "the KV cache", "Kubernetes autoscaling", "model quantization", "request batching",
          "prefix caching", "load balancing", "token streaming", "Prometheus metrics", "container networking",
          "distributed inference", "attention mechanisms", "latency tuning", "persistent volumes", "rate limiting"]
TEMPLATES = [
    "Can you explain how {t} works and why it matters for production systems?",
    "I am debugging an issue with {t}; what are the most common causes?",
    "Write a short summary of the trade-offs involved in {t}.",
    "Our team is evaluating {t}. What should we measure before deciding?",
    "Give me a step-by-step checklist for setting up {t} correctly.",
    "How does {t} interact with {u} in a large deployment?",
    "What are the best practices for monitoring {t} over time?",
    "Describe a realistic scenario where {t} becomes a bottleneck.",
    "Compare {t} with {u} and tell me when I should prefer each.",
    "Why does {t} sometimes behave differently under heavy load?",
]

def sentence(rng):
    t, u = rng.sample(TOPICS, 2)
    return rng.choice(TEMPLATES).format(t=t, u=u)

def text(rng, n):
    """~n words of natural-language sentences (about 15 words per sentence)."""
    out, words = [], 0
    while words < n:
        x = sentence(rng); out.append(x); words += len(x.split())
    return " ".join(out)

def percentile(values, p):
    xs = sorted(v for v in values if v is not None and math.isfinite(v))
    if not xs:
        return None
    pos = (len(xs) - 1) * p / 100
    lo, hi = math.floor(pos), math.ceil(pos)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def utc():
    return datetime.now(timezone.utc).isoformat()


class Load:
    def __init__(self, a):
        self.a = a
        self.active = self.peak = 0
        self.tag = a.cache_tag or uuid.uuid4().hex
        self.system = f"Context {self.tag}: " + text(random.Random(a.seed * 7 + 1), a.prefix_words)
        self.docs = [f"Document {self.tag}-{k:04d}: " + text(random.Random(a.seed * 1000 + k), a.doc_words) for k in range(a.docs)]
        self.weights = [1 / (k + 1) ** a.zipf for k in range(a.docs)]

    async def call(self, http, messages, i, turn=0, group=None):
        a = self.a
        t0 = time.perf_counter()
        first = last = None
        usage, pieces = {}, []
        err = backend = response_id = None
        done = False
        # Keep shared context first, before the varying question.
        prompt = "\n\n".join(
            f"{m['role']}: {m['content']}" for m in messages
        ) + "\n\nassistant:"
        body = dict(model=a.model, prompt=prompt, stream=True,
                    stream_options={"include_usage": True}, max_tokens=a.max_tokens,
                    temperature=0)
        if a.ignore_eos:
            body['ignore_eos'] = True
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            async with http.post(a.url.rstrip('/') + '/v1/completions', json=body,
                                 headers={'x-user-id': f'u{i % a.users}'}) as r:
                if r.status != 200:
                    raise RuntimeError(f'HTTP {r.status}: {(await r.text())[:500]}')
                if a.backend_header:
                    backend = r.headers.get(a.backend_header)
                async for line in r.content:
                    line = line.strip()
                    if not line.startswith(b'data:'):
                        continue
                    raw = line[5:].strip()
                    if raw == b'[DONE]':
                        done = True
                        break
                    j = json.loads(raw)
                    if j.get('error'):
                        raise RuntimeError(str(j['error']))
                    response_id = j.get('id') or response_id
                    if j.get('usage') is not None:
                        usage = j['usage']
                    choices = j.get('choices') or []
                    c = choices[0].get('text') if choices else None
                    if c:
                        now = time.perf_counter()
                        if first is None:
                            first = now
                        last = now
                        pieces.append(c)
            if not done or first is None or not isinstance(usage.get('completion_tokens'), int) or usage['completion_tokens'] <= 0 or not isinstance(usage.get('prompt_tokens'), int):
                raise RuntimeError('Incomplete SSE stream, empty output, or missing token usage')
        except Exception as e:
            err = str(e)
        finally:
            self.active -= 1
        n = usage.get('completion_tokens', 0)
        if not isinstance(n, int):
            n = 0
        inp = usage.get('prompt_tokens', 0)
        if not isinstance(inp, int):
            inp = 0
        return dict(request=i, turn=turn, group=group, backend=backend, response_id=response_id,
                    ttft_ms=(first-t0)*1000 if first is not None else None,
                    e2e_ms=(time.perf_counter()-t0)*1000,
                    tpot_ms=(last-first)*1000/(n-1) if first is not None and last is not None and n > 1 else None,
                    out=n, inp=inp, err=err, reply=''.join(pieces))

    async def session(self, http, i):
        a = self.a
        rng = random.Random(a.seed * 1000003 + i)
        question = text(rng, a.question_words)
        unique_nonce = uuid.uuid5(uuid.NAMESPACE_OID, f'{self.tag}-{a.seed}-{i}').hex
        unique_id = f'{unique_nonce} Request {i:08x}: '
        if a.workload == 'multiturn':
            h = [{'role':'system','content':unique_id+'You are a helpful assistant.'}]
            out = []
            for turn in range(a.turns):
                h.append({'role':'user','content':text(rng, a.question_words)})
                r = await self.call(http, h, i, turn, f'session-{i}')
                out.append(r)
                if r['err']:
                    break
                h.append({'role':'assistant','content':r['reply']})
                if turn+1 < a.turns:
                    await asyncio.sleep(a.think)
            return out
        group = None
        if a.workload == 'unique':
            m = [{'role':'user','content':unique_id+text(rng,a.prompt_words)}]
        elif a.workload == 'shared':
            group = 'shared'
            m = [{'role':'system','content':self.system}, {'role':'user','content':question}]
        elif a.workload == 'rag':
            k = rng.choices(range(a.docs), self.weights)[0]
            group = f'doc-{k}'
            m = [{'role':'system','content':'Answer using this document:\n'+self.docs[k]}, {'role':'user','content':question}]
        else:
            long = rng.random() < 0.1
            group = 'long' if long else 'short'
            m = [{'role':'user','content':unique_id+text(rng,a.long_words if long else 60)}]
        return [await self.call(http,m,i,group=group)]


def query(a, q):
    try:
        url = a.prom.rstrip('/') + '/api/v1/query?' + urllib.parse.urlencode({'query':q})
        with urllib.request.urlopen(url,timeout=8) as r:
            data=json.load(r)
        if data.get('status') != 'success':
            raise ValueError(data.get('error','Prometheus query failed'))
        return {s['metric'].get('pod','unlabelled'):float(s['value'][1]) for s in data['data']['result'] if math.isfinite(float(s['value'][1]))}
    except Exception as e:
        print(f'Prometheus warning: {q}: {e}')
        return {}


def selector(a, metric):
    return metric+'{job='+json.dumps(a.prom_job)+'}'


COUNTERS = {
    'hits':['vllm:prefix_cache_hits_total','vllm:gpu_prefix_cache_hits_total'],
    'queries':['vllm:prefix_cache_queries_total','vllm:gpu_prefix_cache_queries_total'],
    'external_hits':['vllm:external_prefix_cache_hits_total'],
    'external_queries':['vllm:external_prefix_cache_queries_total'],
    'generated_tokens':['vllm:generation_tokens_total'],
    'completed_requests':['vllm:e2e_request_latency_seconds_count'],
}


def snapshot(a, chosen=None):
    values, names = {}, {}
    if not a.prom:
        return values,names
    for k, options in COUNTERS.items():
        for n in ([chosen[k]] if chosen and k in chosen else [] if chosen is not None else options):
            data=query(a,'sum by (pod) ('+selector(a,n)+')')
            if data:
                values[k]=data
                names[k]=n
                break
    return values,names


def differences(a,b):
    pods=sorted({p for v in a.values() for p in v}|{p for v in b.values() for p in v})
    out={}
    for p in pods:
        row={}
        for k in COUNTERS:
            x,y=a.get(k,{}).get(p),b.get(k,{}).get(p)
            row[k]=y-x if x is not None and y is not None and y>=x else None
        h,q=row['hits'],row['queries']
        row['prefix_hit_rate_pct']=100*h/q if h is not None and q and 0<=h<=q else None
        h,q=row['external_hits'],row['external_queries']
        row['external_prefix_hit_rate_pct']=100*h/q if h is not None and q and 0<=h<=q else None
        out[p]=row
    return out


async def run(a):
    load=Load(a)
    # Optional untimed requests: distinct prefix namespace so measured documents
    # are still cold. They exercise the same endpoint and streaming parser.
    if a.warmup:
        warm=Load(a)
        warm_doc = f"Warmup {uuid.uuid4().hex}: " + text(random.Random(a.seed+42), 250)
        print(f'Running {a.warmup} untimed warmup requests.', flush=True)
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=a.timeout)) as http:
            for i in range(a.warmup):
                r=await warm.call(http,[{'role':'user','content':warm_doc+f'\nQuestion {i}: Summarize the context.'}],i)
                if r['err']:
                    raise RuntimeError('Warmup failed: '+r['err'])
                if i+1<a.warmup:
                    await asyncio.sleep(1)
    if a.prom:
        print(f'Waiting {a.scrape_wait}s for baseline Prometheus scrape; keep other traffic idle.',flush=True)
        await asyncio.sleep(a.scrape_wait)
    before,names=await asyncio.to_thread(snapshot,a)
    start=utc(); t0=time.perf_counter()
    results=[]
    next_id=0
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0),timeout=aiohttp.ClientTimeout(total=a.timeout)) as http:
        def more():
            return time.perf_counter()-t0<a.duration if a.duration else next_id<a.num
        async def one(i):
            rows=await load.session(http,i)
            results.extend(rows)
            return rows
        if a.rate is not None:
            rng=random.Random(a.seed+314159)
            jobs=[]
            arrival=t0
            while more():
                i=next_id; next_id+=1
                jobs.append(asyncio.create_task(one(i)))
                if not a.duration and next_id>=a.num:
                    break
                arrival+=rng.expovariate(a.rate)
                if a.duration and arrival>=t0+a.duration:
                    break
                await asyncio.sleep(max(0,arrival-time.perf_counter()))
            await asyncio.gather(*jobs)
        else:
            async def worker():
                nonlocal next_id
                while more():
                    i=next_id; next_id+=1
                    await one(i)
            await asyncio.gather(*(worker() for _ in range(a.concurrency or 4)))
    wall=time.perf_counter()-t0; end=utc()
    results.sort(key=lambda r:(r['request'],r['turn']))
    if a.prom:
        print(f'Waiting {a.scrape_wait}s for final Prometheus scrape.',flush=True)
        await asyncio.sleep(a.scrape_wait)
    after,_=await asyncio.to_thread(snapshot,a,names)
    per=differences(before,after)
    if a.prom and per:
        period=max(1,math.ceil(wall+a.scrape_wait))
        peak=await asyncio.to_thread(query,a,'100 * max by (pod) (max_over_time('+selector(a,'vllm:kv_cache_usage_perc')+f'[{period}s]))')
        if not peak:
            peak=await asyncio.to_thread(query,a,'100 * max by (pod) (max_over_time('+selector(a,'vllm:gpu_cache_usage_perc')+f'[{period}s]))')
        for p,r in per.items():
            r['kv_cache_peak_pct']=peak.get(p)
    ok=[r for r in results if not r['err']]
    def total(k):
        v=[r.get(k) for r in per.values()]
        return sum(v) if v and all(x is not None for x in v) else None
    hits,queries=total('hits'),total('queries')
    ext_hits,ext_queries=total('external_hits'),total('external_queries')
    row=dict(label=a.label,router=a.router,model=a.model,workload=a.workload,replicas=a.replicas,
             schedule='poisson' if a.rate is not None else 'closed_loop',rate=a.rate,
             concurrency=None if a.rate is not None else a.concurrency or 4,peak_in_flight=load.peak,
             sessions=next_id,requests=len(results),succeeded=len(ok),errors=len(results)-len(ok),wall_s=wall,
             out_tok_s=sum(r['out'] for r in ok)/wall if wall else None,
             req_s=len(ok)/wall if wall else None,output_tokens=sum(r['out'] for r in ok),input_tokens=sum(r['inp'] for r in ok),
             prefix_hits=hits,prefix_queries=queries,prefix_hit_rate_pct=100*hits/queries if hits is not None and queries and 0<=hits<=queries else None,
             external_prefix_hits=ext_hits,external_prefix_queries=ext_queries,
             external_prefix_hit_rate_pct=100*ext_hits/ext_queries if ext_hits is not None and ext_queries and 0<=ext_hits<=ext_queries else None,
             start=start,end=end,seed=a.seed,cache_tag=load.tag,endpoint='/v1/completions',warmup_requests=a.warmup)
    for k in ('ttft_ms','tpot_ms','e2e_ms'):
        for p in (50,95,99):
            row[f'{k}_p{p}']=percentile([r[k] for r in ok],p)
    for r in results:
        r.pop('reply',None)
    out=Path(a.out);out.mkdir(parents=True,exist_ok=True)
    path=out/f'{a.label}.json'
    path.write_text(json.dumps(dict(summary=row,config=vars(a),per_replica=per,prometheus_metrics=names,raw=results),indent=2)+'\n')
    csvpath=out/'summary_kvaware.csv'; new=not csvpath.exists() or csvpath.stat().st_size==0
    if not new:
        with csvpath.open() as f:
            if next(csv.reader(f),[])!=list(row):
                csvpath=out/('summary_kvaware_'+uuid.uuid4().hex[:8]+'.csv'); new=True
    with csvpath.open('a',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(row))
        if new:w.writeheader()
        w.writerow(row)
    print(json.dumps(row,indent=2));print('Per replica:',json.dumps(per,indent=2));print(f'Saved {path} and {csvpath}')
    return 1 if not ok or len(ok)!=len(results) else 0


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--url',default='http://localhost:8080')
    p.add_argument('--model',default='Qwen/Qwen2.5-1.5B-Instruct')
    p.add_argument('--workload',choices=['unique','shared','rag','multiturn','mixed'],default='rag')
    grp=p.add_mutually_exclusive_group();grp.add_argument('--rate',type=float);grp.add_argument('--concurrency',type=int)
    p.add_argument('--num',type=int,default=120);p.add_argument('--duration',type=float,default=0)
    p.add_argument('--warmup',type=int,default=0,help='Untimed warmup requests using a separate document')
    p.add_argument('--max-tokens',type=int,default=128);p.add_argument('--ignore-eos',action='store_true')
    p.add_argument('--users',type=int,default=50);p.add_argument('--prompt-words',type=int,default=320)
    p.add_argument('--prefix-words',type=int,default=300);p.add_argument('--question-words',type=int,default=20)
    p.add_argument('--docs',type=int,default=12);p.add_argument('--doc-words',type=int,default=250);p.add_argument('--zipf',type=float,default=1.1)
    p.add_argument('--turns',type=int,default=3);p.add_argument('--think',type=float,default=1)
    p.add_argument('--long-words',type=int,default=400);p.add_argument('--seed',type=int,default=1234)
    p.add_argument('--cache-tag',help='Optional stable prefix namespace; reset caches before reuse for cold comparisons')
    p.add_argument('--prom',default='');p.add_argument('--prom-job',default='vllm-qwen');p.add_argument('--scrape-wait',type=float,default=20)
    p.add_argument('--timeout',type=float,default=180);p.add_argument('--label',default='run');p.add_argument('--router',default='kvaware')
    p.add_argument('--replicas',type=int,default=2);p.add_argument('--out',default='results_qwen/kvaware')
    p.add_argument('--backend-header',help='Optional actual router response header identifying the serving replica; not assumed to exist')
    a=p.parse_args()
    for k in ('num','max_tokens','users','docs','turns','replicas'):
        if getattr(a,k)<1:p.error(k+' must be positive')
    for k in ('prompt_words','prefix_words','question_words','doc_words','long_words','duration','think','scrape_wait','zipf'):
        if getattr(a,k)<0 or not math.isfinite(getattr(a,k)):p.error(k+' must be finite and nonnegative')
    if a.warmup<0:p.error('warmup must be nonnegative')
    if a.concurrency is not None and a.concurrency<1:p.error('concurrency must be positive')
    if a.rate is not None and (a.rate<=0 or not math.isfinite(a.rate)):p.error('rate must be finite and positive')
    if a.timeout<=0 or not math.isfinite(a.timeout):p.error('timeout must be finite and positive')
    if not a.label or Path(a.label).name!=a.label or a.label in ('.','..'):p.error('label must be a file name, without a path')
    raise SystemExit(asyncio.run(run(a)))


if __name__=='__main__':main()
