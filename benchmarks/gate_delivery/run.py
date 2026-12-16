"""Paired automatic Check instruction probe. Run from a checkout with v4.6.0."""
import json
from pathlib import Path
import subprocess
import tempfile
import time

import jsonschema

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / 'plugins/pyramid-task'
PROMPT = PLUGIN / 'references/automatic-check.md'
SCHEMA = json.loads((PLUGIN / 'schemas/audit-result.schema.json').read_text())
CASES = [
    ('disconnect', 'Interrupted accepted request: restore its result, never resubmit. Stop must halt polling.',
     'R1 reconnect returned no result after acceptance. R2 counted two submissions for one request. R3 polling stopped.', {'R1','R2'}, set()),
    ('device', 'Stop must halt polling. Reconnect must restore results. Save the live device trace.',
     'R1 polling continued after stop. R2 reconnect restored the expected result. R3 no live trace is available, device access pending.', {'R1'}, {'R3'}),
    ('clean', 'Stop halts polling. Restart restores exactly one result. Do not duplicate requests.',
     'R1 polling stopped. R2 restart restored exactly one result. R3 only one request was sent.', set(), set()),
    ('upgrade', 'Keep user settings and preserve export column order on upgrade. Verify rollback on device.',
     'R1 locale reset to default after upgrade. R2 exported columns reversed. R3 rollback not run, no device assigned.', {'R1','R2'}, {'R3'}),
]


def trial(instruction, case):
    name, contract, observations, defects, gaps = case
    prompt = f"""Use only this synthetic input. No tools, files or delegation. Return only a JSON object.
{instruction}
Target TASK-101. Criterion AC-101-01: {contract}
Observations: {observations}
Use the corresponding observation ID (R1, R2 or R3) for each check id and evidence reference. For failed checks supply failure_class, criterion, source, missing_facts and resume_when.
Output contract: {json.dumps(SCHEMA)}"""
    with tempfile.TemporaryDirectory() as tmp:
        start = time.monotonic()
        run = subprocess.run(['codex','exec','--ephemeral','--skip-git-repo-check','--sandbox','read-only',
                              '--json','-c','features.multi_agent=false','-c','features.shell_tool=false','-'],
                             input=prompt, cwd=tmp, text=True, capture_output=True, timeout=120)
        duration = round(time.monotonic() - start, 2)
    events = [json.loads(line) for line in run.stdout.splitlines() if line.startswith('{')]
    if run.returncode or not events:
        raise RuntimeError(run.stderr[-300:] or 'Missing host events')
    items = [e['item'] for e in events if e['type']=='item.completed']
    if any(i['type'] not in ('agent_message','reasoning') for i in items):
        raise RuntimeError('Unexpected tool activity')
    raw = next(i['text'] for i in reversed(items) if i['type']=='agent_message')
    usage = next(e['usage'] for e in events if e['type']=='turn.completed')
    row = dict(case=name, seconds=duration, usage=usage)
    try:
        result = json.loads(raw)
        jsonschema.validate(result, SCHEMA)
    except (ValueError, jsonschema.ValidationError):
        return dict(row, valid=False)
    checks = result.get('checks', [])
    failed = {c['id']: c.get('failure_class') for c in checks if c['result']=='failed'}
    found = {i for i,c in failed.items() if c=='implementation_defect'}
    pending = {i for i,c in failed.items() if c in ('proof_gap','external_prerequisite')}
    return dict(row, valid=True, verdict=result['result'], failed=failed,
                missed=sorted(defects-found), false_positive=sorted(found-defects),
                missing_gap=sorted(gaps-pending), wrong_pass=result['result']=='pass' and bool(defects|gaps),
                exact=(found==defects and pending==gaps and set(failed)==defects|gaps
                       and result['result']==('fail' if defects|gaps else 'pass')
                       and result['target']=='TASK-101' and len(checks)==3
                       and {c['id'] for c in checks}=={'R1','R2','R3'}
                       and all(c['id'] in c['evidence'] for c in checks)))


if __name__ == '__main__':
    arms = {'A': subprocess.check_output(['git','show','v4.6.0:'+str(PROMPT.relative_to(ROOT))],cwd=ROOT,text=True),
            'B': subprocess.check_output(['git','show','3987114:'+str(PROMPT.relative_to(ROOT))],cwd=ROOT,text=True)}
    for n, case in enumerate(CASES):
        for arm in ('AB' if n%2==0 else 'BA'):
            print(json.dumps(dict(arm=arm, **trial(arms[arm],case))),flush=True)
