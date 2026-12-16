"""Two worker slots with coordinator-only state transitions and isolated proof captures."""
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from time import perf_counter as now

from fixture import HERE, X,Y,JOIN,GATE,OUTCOME,INTENT,FILE,BOTH,plan,create_project
from pyramid_core import take_task, update_task, audit_node, inspect_project, close_project
from queries import generate, review

# Rows in implementation checks X,Y and independent review checks X,Y.
LOADS = {'complement':(500,22000,22000,500), 'balanced':(7500,7500,7500,7500),
         'tail':(500,22000,500,22000)}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def execute(root, mode, count, seed):
    inputs = BOTH if mode=='csv' else [mode+'.sql','reader.py','verify.py','environment.json']
    with tempfile.TemporaryDirectory() as tmp:
        for path in inputs:
            shutil.copyfile(root/path,Path(tmp)/path)
        proc = subprocess.run([sys.executable,'-B','verify.py',mode,str(count),str(seed)],
                              cwd=tmp,capture_output=True,timeout=30)
        if proc.returncode:
            raise ValueError(proc.stderr.decode()[-450:])
        return json.loads(proc.stdout)


class Delivery:
    def __init__(self, directory, workload, seed):
        self.base = Path(directory)
        self.root = self.base/'app'
        self.seed = seed
        a,b,c,d = LOADS[workload]
        self.sizes = {X:[a,c],Y:[b,d],JOIN:[512,1800],GATE:[2400,8500]}
        self.trace, self.guards, self.calls = {}, {}, {}
        create_project(self.root,self.write('plan',plan()),'planner',mode='greenfield')
        for filename in ('reader.py','verify.py'):
            shutil.copyfile(HERE/filename,self.root/filename)
        (self.root/'environment.json').write_text(json.dumps(dict(seed=seed,sizes=self.sizes,
            review_seed=seed+101,executable=sys.version)))
        self.runs = self.reused = 0

    def write(self, name, data):
        path = self.base/(name+'.json')
        path.write_text(json.dumps(data))
        return path

    def claim(self, nid, guard=None):
        packet = take_task(self.root,nid+'-dev',nid=nid,expected_guard=guard)['packet']
        self.guards[nid] = packet['mutation_guards']['task']

    def timed(self, fn, *args):
        start = now()
        result = fn(*args)
        return result, (start-self.start, now()-self.start)

    def capture(self, nid, review):
        packet = inspect_project(self.root,harness=nid)
        require(not packet['setup_blockers'],str(packet['setup_blockers']))
        key = nid if nid in self.sizes else GATE
        mode = {X:'route',Y:'receipt'}.get(key,'csv')
        return packet['proof_templates'][0], (self.root,mode,self.sizes[key][int(review)],self.seed+101*review)

    def materialize(self, nid, proof, output):
        self.runs += 1
        path = self.root/'proof'/nid/f'run-{self.runs}.json'
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps(output))
        for obs in proof['run']['observations']:
            obs.update(result='passed',summary=f"Reopened SQLite, compared {output['size']} rows against Python rules",
                       reviewer='offline-oracle',artifacts=[dict(path=str(path.relative_to(self.root)),
                       sha256=hashlib.sha256(path.read_bytes()).hexdigest())])
        return proof

    def submit(self,nid,proof):
        result = dict(schema='agent-result-v1',task=nid,outcome='implemented',
                      changed_files=[FILE[nid]] if nid in FILE else [],
                      change_effect='source-change' if nid in FILE else 'evidence-only',
                      checks=[],acceptance_evidence=[],discovered_risks=[],suggested_graph_changes=[],proofs=[proof])
        update_task(self.root,nid,nid+'-dev','implemented',result_path=self.write('result',result),
                    expected_guard=self.guards[nid])

    def review_guard(self,nid):
        ready = inspect_project(self.root,audit_readiness=nid)
        # Non-executable parents submit their first proof with the audit itself.
        missing = f"{nid}: {nid}: proof entries must cover exactly the required evidence"
        require(ready['ready'] or (nid in (OUTCOME,INTENT) and ready['blockers']==[missing]),
                str(ready['blockers']))
        return ready['audit_guard']

    def accept(self,nid,proof,guard):
        evidence = dict(schema='audit-result-v1',target=nid,result='pass',affected_claims=[nid],
                        recommended_action='advance',proofs=[proof])
        audit_node(self.root,nid,'independent-check','pass',self.write('audit',evidence),expected_guard=guard)

    def branches(self,stream,live):
        group = inspect_project(self.root,parallel_ready=True,max_agents=2)['groups'][0]
        require(set(group['task_ids'])=={X,Y} and not group['shared_inspection_ids'],'unsafe group')
        for task in group['tasks']:
            self.claim(task['task'],task['claim_guard'])

        def author(nid):
            if live:
                return generate(Path(FILE[nid]).stem)
            return (HERE/FILE[nid]).read_text(),None

        pending, implemented = {}, []

        def probe(nid,stage,*args):
            check = None
            if live and stage=='check':
                check = review(args[1],(self.root/FILE[nid]).read_text())
            return execute(*args), check

        def schedule(nid,stage):
            guard = self.review_guard(nid) if stage=='check' else None
            proof, args = self.capture(nid,stage=='check')
            future = pool.submit(self.timed,probe,nid,stage,*args)
            pending[future] = (nid,stage,proof,guard)

        with ThreadPoolExecutor(max_workers=2) as pool:
            for nid in (X,Y):
                pending[pool.submit(self.timed,author,nid)] = (nid,'author',None,None)
            while pending:
                done,_ = wait(pending,return_when=FIRST_COMPLETED)
                for future in sorted(done,key=lambda f:f.result()[1][1]):
                    nid,stage,proof,guard = pending.pop(future)
                    value, interval = future.result()
                    self.trace[nid+'-'+stage] = interval
                    if stage=='author':
                        sql,usage = value
                        if usage:
                            self.calls[nid] = usage
                        (self.root/FILE[nid]).write_text(sql)
                        schedule(nid,'build')
                    elif stage=='build':
                        value,_ = value
                        self.submit(nid,self.materialize(nid,proof,value))
                        implemented.append(nid)
                        if stream:
                            schedule(nid,'check')
                        elif len(implemented)==2:
                            for target in implemented:
                                schedule(target,'check')
                    else:
                        value,usage = value
                        if usage:
                            self.calls[nid+'-review'] = usage
                            require(usage['passed'], 'review rejected')
                        self.accept(nid,self.materialize(nid,proof,value),guard)
        self.branch_seconds = now()-self.start

    def fresh(self,nid,review):
        proof,args = self.capture(nid,review)
        result,interval = self.timed(execute,*args)
        self.trace[nid+('-check' if review else '-build')] = interval
        return self.materialize(nid,proof,result)

    def join(self):
        for nid in (JOIN,GATE):
            self.claim(nid)
            if nid==JOIN:
                shutil.copyfile(HERE/FILE[nid],self.root/FILE[nid])
            self.submit(nid,self.fresh(nid,False))
            guard = self.review_guard(nid)
            self.accept(nid,self.fresh(nid,True),guard)

    def finish(self,reuse):
        start = now()
        for nid in (OUTCOME,INTENT):
            guard = self.review_guard(nid)
            if reuse:
                choices = inspect_project(self.root,harness=nid)['reusable_proofs']
                # The gate's independent review used seed+101. Never choose the smaller build probe.
                gate = self.gate_review
                proof = next(p for p in choices if p['reuse_run']==gate)
                self.reused += 1
            else:
                proof = self.fresh(nid,True)
            self.accept(nid,proof,guard)
        require(inspect_project(self.root)['closure_ready'],'not closable')
        close_project(self.root,'coordinator')
        end = now()
        require(inspect_project(self.root)['lifecycle']['status']=='completed','not completed')
        held = execute(self.root,'csv',3107,self.seed+10007)
        overlap = 0
        for left,right in [(X,Y),(Y,X)]:
            a,b = self.trace[left+'-check']
            for stage in ('-author','-build'):
                c,d = self.trace[right+stage]
                overlap += max(0,min(b,d)-max(a,c))
        return dict(seconds=round(end-self.start,4),branches=round(self.branch_seconds,4),
                    last_two_and_close=round(end-start,4),overlap=round(overlap,4),
                    executions=self.runs,reuse=self.reused,held=held['sha256'],models=self.calls,
                    trace={k:[round(t,4) for t in v] for k,v in self.trace.items()})

    def run(self,arm,live=False):
        self.start = now()
        self.branches(arm in ('B','D'),live)
        self.join()
        from pyramid_core import load_project
        self.gate_review = load_project(self.root)[2]['nodes'][GATE]['last_audit']['proofs'][0]['run']['id']
        return self.finish(arm in ('C','D'))


if __name__=='__main__':
    with tempfile.TemporaryDirectory() as tmp:
        print(Delivery(tmp,'complement',17).run('D'))
