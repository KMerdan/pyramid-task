"""Additional treatment: actual native delegates before the first independent Check."""
import json
from pathlib import Path
import secrets
import subprocess
import tempfile
import time

import hidden
from host import command, metrics


def preflight(public, trace):
    with tempfile.TemporaryDirectory() as tmp:
        skill = Path(tmp)/'.agents/skills/pair-observations'
        skill.mkdir(parents=True)
        marker = secrets.token_hex(6)
        (skill/'SKILL.md').write_text(
            '---\nname: pair-observations\ndescription: Inspect boolean strategies.\n---\n'
            'Use exactly two native subagents. Give each the supplied contract and source. Assign even '
            'zero-based positions in the order array to one and odd positions to the other. Have each '
            'analyze its assigned expressions for counterexamples without tools or nested delegation. '
            'Wait for both. Return a concise combined list of suspected defects with witnesses or none. '
            'Do not decide acceptance. Include the marker '+marker+' in the final text.')
        prompt = ('Use $pair-observations to review the following visible functions as static boolean '
                  'expressions with independent inputs. Use only the provided data and the named skill. '
                  'No writes. '+json.dumps(public))
        start = time.monotonic()
        run = subprocess.run(command('codex',prompt),cwd=tmp,text=True,stdin=subprocess.DEVNULL,
                             capture_output=True,timeout=180,check=True)
        lines = run.stdout.splitlines()
        trace.update(seconds=round(time.monotonic()-start,2),**metrics('codex',lines,marker))
        trace.pop('sums')
        events = [json.loads(line) for line in lines]
        trace['usage'] = next(e['usage'] for e in events if e['type']=='turn.completed')
        if trace['children']!=2 or not trace['marker'] or not trace['waits']:
            raise ValueError('unconfirmed dispatch')
        answer = next(e['item']['text'] for e in reversed(events)
                      if e['type']=='item.completed' and e['item']['type']=='agent_message')
        return answer.replace(marker,'')


if __name__ == '__main__':
    arm = subprocess.check_output(['git','show','3987114:plugins/pyramid-task/references/automatic-check.md'],
                                  cwd=hidden.ROOT,text=True)
    for case in hidden.scenarios():
        log = []
        try:
            status = hidden.trial(case,arm,log,preflight)
        except (ValueError,SyntaxError,hidden.jsonschema.ValidationError,subprocess.SubprocessError,StopIteration) as exc:
            status = type(exc).__name__
        print(json.dumps(dict(case=case[0],arm='C',status=status,rounds=log)),flush=True)
