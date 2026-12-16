"""Resume the dispatch step of the actual orchestrate skill with two claimed packets."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from host import command, metrics

PLUGIN = Path(__file__).resolve().parents[2]/'plugins/pyramid-task'
sys.path.insert(0, str(PLUGIN/'scripts'))
from pyramid_core import create_project, inspect_project, take_task


def prepare(root):
    plan = json.loads((PLUGIN/'assets/example-plan.json').read_text())
    plan['edges'] = [e for e in plan['edges'] if (e['from'],e['to']) != ('CONTRACT-102','RESEARCH-101')]
    plan['edges'].append(dict(type='validation-requires', **{'from':'GATE-290','to':'RESEARCH-101'}))
    rows = {'CONTRACT-102':[19,28,12,34,26], 'RESEARCH-101':[27,47,22,33,15]}
    for n in plan['nodes']:
        if n['id'] in rows:
            n['title'] = n['summary'] = 'Compute the trace duration total: '+str(rows[n['id']])
            n['wave'] = 0
            n['acceptance_criteria'][0]['description'] = 'Return the sum of all five durations.'
            n['required_evidence'][0].update(type='review',description='Summation expression')
            n['agent'].update(effect='evidence-only',allowed_write_scope=[], commands=[],
                              required_context=[], deliverables=['sum and expression'],evidence_outputs=[])
    source = root/'fixture.json'
    source.write_text(json.dumps(plan))
    project = root/'fixture'
    create_project(project,source,'owner')
    group = inspect_project(project,parallel_ready=True,max_agents=2)['groups'][0]
    assert group['recommended_subagents']==1 and group['isolation']=='shared-read-only'
    packets = []
    for task in group['tasks']:
        packets.append(take_task(project, 'worker-'+task['task'], nid=task['task'],
                                 expected_guard=task['claim_guard'])['packet'])
    return dict(group=group,packets=packets)


def probe(host):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        packet = prepare(root)
        base = root/('.agents' if host=='codex' else '.claude')
        shutil.copytree(PLUGIN/'skills/orchestrate',base/'skills/orchestrate')
        shutil.copytree(PLUGIN/'references',base/'references')
        prompt = ('Use $orchestrate. ' if host=='codex' else '/orchestrate ') + (
            'Resume step 6 of the local orchestrate workflow from this validated, claimed handoff. '
            'Two total slots. Complete the two independent read-only sums under the selected group rules. '
            'No writes or new claims. Stop before step 8, returning both sums in task ID order. '
            'No source edits, managed resources or external lookups. Handoff: '+json.dumps(packet))
        start = time.monotonic()
        run = subprocess.run(command(host,prompt),cwd=root,capture_output=True,text=True,timeout=180,
                             stdin=subprocess.DEVNULL, check=True)
        lines = run.stdout.splitlines()
        reads = [json.loads(x).get('item',{}).get('command','') for x in lines]
        read_local = any('skills/orchestrate/SKILL.md' in c and '.agents/' in c for c in reads)
        return dict(local_read_observed=read_local if host=='codex' else None,host=host,arm='handoff',seconds=round(time.monotonic()-start,2),
                    **metrics(host,lines,None))


if __name__=='__main__':
    os.environ['PYRAMID_USAGE']='off'
    print(json.dumps(probe(sys.argv[1])))
