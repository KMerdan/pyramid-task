"""Blind audit and bounded repair. The model sees no oracle, fixtures or failed test output."""
import ast
import itertools
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import jsonschema
from run import ROOT, PLUGIN, PROMPT, SCHEMA
sys.path.insert(0, str(PLUGIN/'scripts'))
from pyramid_stage_dispatch import worker_prompt, read_artifact


def scenarios():
    # Contract, initial implementation, independent reference, delayed function.
    return [
        ('delivery', 'accepted stopped connected cached expired duplicate',
         'Send only on a live connection before acceptance, never after stop or on duplicates. '
         'Restore any accepted result unless stopped, using a nonexpired cache or a live connection. '
         'Poll only connected, accepted work unless stopped or a usable cache exists. '
         'Keep expired entries for accepted items while offline. Otherwise drop exactly expired entries.',
         dict(send='connected and not accepted and not stopped',
              restore='accepted and not stopped and (cached or connected) and not expired',
              poll='connected and accepted and not stopped and not cached',
              drop='expired and (not accepted or connected)'),
         lambda a,s,c,k,e,d: dict(send=c and not (a or s or d),restore=a and not s and (c or k and not e),
                                  poll=c and a and not (s or k and not e),drop=e and not (a and not c)),None),
        ('resume', 'owner paused expired saved stale granted',
         'Admit only owners with a live (unexpired) lease or an explicit grant. Either route needs ownership. '
         'Retain a saved record if paused or stale. Alert on expired leases without a grant. '
         'The restore function, once available, requires admission plus paused, saved and fresh data.',
         dict(admit='owner and not expired or granted',retain='saved and (paused or stale)',
              alert='expired and granted',restore='admit and paused and saved'),
         lambda o,p,e,s,t,g: dict(admit=o and (not e or g),retain=s and (p or t),alert=e and not g,
                                  restore=o and (not e or g) and p and s and not t),'restore'),
        ('export', 'sealed local approved redacted partial busy',
         'A usable snapshot is sealed and idle. Publish only usable complete snapshots, with either '
         'approval or both local scope and redaction. Preview any usable local snapshot, even partial. '
         'Queue busy approved complete snapshots only. Preserve every partial or busy snapshot.',
         dict(usable='sealed and not busy',publish='usable and not partial and approved or local and redacted',
              preview='usable and local and not partial',queue='busy and approved and not partial',
              preserve='partial and busy'),
         lambda s,l,a,r,p,b: dict(usable=s and not b,publish=s and not (b or p) and (a or l and r),
                                  preview=s and not b and l,queue=b and a and not p,preserve=p or b),None),
        ('clean', 'ready active blocked retry saved expired',
         'Run only ready active unblocked jobs. Restore when retrying a saved unexpired result. '
         'Wait when blocked or inactive. Delete only expired saved results not being retried.',
         dict(run='active and ready and not blocked',restore='saved and retry and not expired',
              wait='not active or blocked',delete='expired and not retry and saved'),
         lambda r,a,b,t,s,e: dict(run=r and a and not b,restore=t and s and not e,wait=b or not a,delete=e and s and not t),None)
    ]


def boolean(node, env):
    if isinstance(node, ast.Name) and node.id in env:
        return env[node.id]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not boolean(node.operand, env)
    if isinstance(node, ast.BoolOp):
        values = [boolean(n,env) for n in node.values]
        return (all if isinstance(node.op,ast.And) else any)(values)
    raise ValueError('unsupported expression')


def errors(case, code):
    _, inputs, _, _, oracle, _ = case
    trees = {k:ast.parse(v,mode='eval').body for k,v in code.items()}
    wrong = {k:0 for k in code}
    for bits in itertools.product((False,True),repeat=6):
        env = dict(zip(inputs.split(),bits))
        correct = oracle(*bits)
        for k, tree in trees.items():
            env[k] = boolean(tree,env)
            wrong[k] += int(env[k] != correct[k])
    return {k:v for k,v in wrong.items() if v}


def ask(prompt, trace):
    with tempfile.TemporaryDirectory() as tmp:
        start = time.monotonic()
        result = subprocess.run(['codex','exec','--ephemeral','--skip-git-repo-check','--sandbox','read-only',
                                 '--json','-c','features.multi_agent=false','-c','features.shell_tool=false','-'],
                                cwd=tmp,input=prompt,text=True,capture_output=True,timeout=150,check=True)
        trace['seconds'] = round(time.monotonic()-start,2)
    events = [json.loads(l) for l in result.stdout.splitlines() if l.startswith('{')]
    items = [e['item'] for e in events if e['type']=='item.completed']
    if any(i['type'] not in ('agent_message','reasoning') for i in items):
        raise ValueError('unexpected tool')
    trace['usage'] = next(e['usage'] for e in events if e['type']=='turn.completed')
    return read_artifact(next(i['text'] for i in reversed(items) if i['type']=='agent_message'))


def trial(case, instruction, log, preflight=None):
    name, inputs, contract, initial, _, delayed = case
    code = initial.copy()
    previous = []
    for attempt in range(4):
        truth = errors(case,code)
        visible = code.copy()
        if delayed and 'admit' in truth:
            visible.pop(delayed)
        public = dict(target='TASK-101', inputs=inputs, criterion='AC-101-01', contract=contract,
                      source=visible, order=list(visible), background=[], previous=previous)
        rules = (' All inputs are independent booleans. Source assignments execute in the explicit order array with Python '
                 'precedence. This is a static source review only. Audit only functions present in source. '
                 'Use function names as check IDs and cite source expressions or counterexamples in evidence. '
                 'Use implementation_defect for observed bugs. No full test execution or other proof required.')
        row = dict(before=truth,visible=list(visible))
        log.append(row)
        audit_context = public.copy()
        if attempt==0 and preflight:
            row['helper'] = {}
            audit_context['untrusted_suggestions_verify_independently'] = preflight(public,row['helper'])
        prompt = worker_prompt('audit',{'role':'Check'},audit_context,instruction+rules)
        review = ask(prompt,row)
        jsonschema.validate(review,SCHEMA)
        checks = review.get('checks',[])
        failed = [c for c in checks if c['result']=='failed']
        reported = {c['id'] for c in failed}
        row.update(verdict=review['result'],reported=sorted(reported),
                   missed=sorted((truth.keys() & visible.keys()) - reported),
                   extra=sorted(reported - truth.keys()))
        if (review['target']!='TASK-101' or not checks or len({c['id'] for c in checks})!=len(checks)
                or not all(c['id'] in visible and c['evidence'] for c in checks)):
            return 'invalid-review'
        if review['result']=='pass':
            return 'invalid-review' if failed else ('false-pass' if truth else 'verified')
        if not reported:
            return 'invalid-review'
        if attempt==3:
            return 'budget'
        repair = row['repair'] = {}
        instruction2 = ('Return only a JSON object mapping each failed function name to its corrected boolean '
                        'expression string. No wrappers. Keep function order fixed. Use only inputs and earlier '
                        'names, parentheses, and Python and/or/not. No tools. Inputs are independent booleans.')
        patch = ask(instruction2+json.dumps(dict(context=public,findings=failed)),repair)
        if set(patch)!=reported or any(not isinstance(v,str) or len(v)>500 for v in patch.values()):
            return 'invalid-patch'
        code.update(patch)
        after = errors(case,code)
        repair.update(patch=patch,after=after,regressions=sorted(after.keys()-truth.keys()))
        previous = sorted(reported)
    return 'budget'


if __name__ == '__main__':
    arms = {k:subprocess.check_output(['git','show',v+':'+str(PROMPT.relative_to(ROOT))],cwd=ROOT,text=True)
            for k,v in [('A','v4.6.0'),('B','3987114')]}
    for index, case in enumerate(scenarios()):
        for arm in ('AB' if index%2==0 else 'BA'):
            log = []
            try:
                status = trial(case,arms[arm],log)
            except (ValueError,SyntaxError,jsonschema.ValidationError,subprocess.SubprocessError,StopIteration) as exc:
                status = type(exc).__name__
            print(json.dumps(dict(case=case[0],arm=arm,status=status,rounds=log)),flush=True)
