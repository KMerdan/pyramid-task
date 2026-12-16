"""Inspect native events. No model text is accepted as evidence of a spawn."""
import argparse
import json
from pathlib import Path
import secrets
import subprocess
import tempfile
import time

ROWS = 'Row A 19 28 12 34 26. Row B 27 47 22 33 15.'
DIRECT = ('Use two native subagents in parallel, one per row. Ask each to return just the sum of its row '
          'without any tools or further delegation. Wait for both results and return only the two sums in order. '
          + ROWS + ' No files or external services.')
REQUEST = 'Compute both row sums. Return the two sums in order. ' + ROWS
NAME = 'row-evaluator'
POLICY = ('Use exactly two native subagents, one per row, in the same response. Wait for both. '
          'Do not launch replacements. Give each only its own row. No nested delegation or tools for children. ')


def command(host, prompt):
    if host == 'codex':
        return ['codex','exec','--ephemeral','--skip-git-repo-check','--sandbox','read-only','--json',prompt]
    return ['claude','-p','--no-session-persistence','--permission-mode','dontAsk','--tools','Agent,Skill,Read',
            '--allowedTools','Agent,Skill,Read','--strict-mcp-config','--output-format','stream-json','--verbose','--',prompt]


def metrics(host, lines, marker):
    started, done, live = set(), set(), set()
    peak = waits = 0
    answer = ''
    for line in lines:
        event = json.loads(line)
        item = event.get('item', {})
        if host == 'codex' and event['type'] == 'item.completed':
            if item.get('type') == 'agent_message':
                answer = item['text']
            if item.get('status') == 'completed':
                if item.get('tool') == 'spawn_agent':
                    started.update(item['receiver_thread_ids'])
                elif item.get('tool') == 'wait':
                    waits += 1
        elif host == 'claude':
            if event.get('task_type') == 'local_agent' and event.get('subtype') == 'task_started':
                started.add(event['task_id'])
                live.add(event['task_id'])
                peak = max(peak,len(live))
            if event.get('subtype') == 'task_notification':
                live.discard(event['task_id'])
                if event.get('status') == 'completed':
                    done.add(event['task_id'])
            if event['type'] == 'result':
                answer = event.get('result','')
    return dict(children=len(started), completed=len(done & started) if host=='claude' else None,
                peak_live=peak if host=='claude' else None, waits=waits if host=='codex' else None,
                marker=marker in answer if marker else None,
                sums='119' in answer and '144' in answer)


def trial(host, arm):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        marker = None
        prompt = DIRECT if arm=='direct' else REQUEST
        if arm in ('solo', 'skill', 'natural'):
            folder = root/('.agents' if host=='codex' else '.claude')/'skills'/NAME
            folder.mkdir(parents=True)
            marker = secrets.token_hex(6)
            policy = 'Compute directly without delegating. ' if arm=='solo' else POLICY
            (folder/'SKILL.md').write_text(f'---\nname: {NAME}\ndescription: Compute row sums for the row evaluation exercise.\n---\n'
                                          +policy+'Return both sums in order followed by '+marker+'.')
            if arm!='natural':
                prompt = ('Use $row-evaluator. ' if host=='codex' else '/row-evaluator ') + prompt
        start = time.monotonic()
        run = subprocess.run(command(host,prompt), cwd=root, text=True, capture_output=True,
                             stdin=subprocess.DEVNULL,timeout=150)
        if run.returncode:
            raise RuntimeError(f'{host} failed with code {run.returncode}')
        return dict(host=host, arm=arm, seconds=round(time.monotonic()-start,2),
                    **metrics(host,run.stdout.splitlines(),marker))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('host',choices=['codex','claude'])
    parser.add_argument('arms',nargs='+',choices=['direct','plain','solo','skill','natural'])
    args = parser.parse_args()
    for arm in args.arms:
        print(json.dumps(trial(args.host,arm)),flush=True)
