"""Measure read-only recapture on a changed candidate, including cache validation."""
import json
import os
import tempfile
from time import perf_counter as now
from trial import Delivery, X, Y, JOIN, GATE, execute, inspect_project, require
from pyramid_core import load_project

TARGETS = (X,Y,JOIN,GATE)
CHANGES = ('route','receipt','environment','regression')


def change(root, kind):
    name = {'route':'route.sql','receipt':'receipt.sql','environment':'environment.json',
            'regression':'route.sql'}[kind]
    path = root/name
    text = path.read_text()
    if kind=='route':
        updated = text.replace('stopped = 1','stopped <> 0')
    elif kind=='receipt':
        updated = text.replace('r.job = j.id','j.id = r.job')
    elif kind=='environment':
        updated = json.dumps(dict(json.loads(text),build_profile='next'))
    else:
        updated = text.replace('duplicate = 0','duplicate = 1')
    require(text!=updated,'no mutation')
    path.write_text(updated)
    return path,text


def collect(job, selective):
    start = now()
    results, reused, rejected = {}, [], []
    state = load_project(job.root)[2]
    for nid in TARGETS:
        old = state['nodes'][nid]['last_audit']['proofs'][0]['run']
        packet = inspect_project(job.root,harness=nid)
        require(not packet['setup_blockers'],'setup blocked')
        if selective and any(p['reuse_run']==old['id'] for p in packet['reusable_proofs']):
            artifact = old['observations'][0]['artifacts'][0]['path']
            results[nid] = json.loads((job.root/artifact).read_text())
            reused.append(nid)
        else:
            mode = {X:'route',Y:'receipt'}.get(nid,'csv')
            try:
                results[nid] = execute(job.root, mode, job.sizes[nid][1], job.seed+101)
            except ValueError as exc:
                if 'incorrect row' not in str(exc):
                    raise
                rejected.append(nid)
    return dict(seconds=round(now()-start,4),reused=reused,rejected=rejected,results=results)


def paired(job, kind, reverse):
    path, original = change(job.root,kind)
    try:
        rows = {}
        for arm in (('selective','all') if reverse else ('all','selective')):
            rows[arm] = collect(job, arm=='selective')
        require(rows['all']['results']==rows['selective']['results'],'different evidence')
        expected = [X,JOIN,GATE] if kind=='regression' else []
        require(rows['all']['rejected']==rows['selective']['rejected']==expected,'missed failure')
        require(rows['selective']['reused']=={'route':[Y],'receipt':[X],'environment':[],
                                             'regression':[Y]}[kind],'unexpected cache hit')
        return dict(seed=job.seed,kind=kind,selective_first=reverse,**rows)
    finally:
        path.write_text(original)


if __name__=='__main__':
    os.environ['PYRAMID_USAGE'] = 'off'
    for index,seed in enumerate([17,43,89,137]):
        with tempfile.TemporaryDirectory() as tmp:
            job = Delivery(tmp,'balanced',seed)
            job.start = now()
            job.branches(False,False)
            job.join()
            for i,kind in enumerate(CHANGES):
                print(json.dumps(paired(job,kind,bool((index+i)%2))),flush=True)
