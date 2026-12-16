"""Recompute hidden errors for every saved patch without contacting a host."""
from collections import Counter
import json
from pathlib import Path

from hidden import errors, scenarios

HERE = Path(__file__).resolve().parent
CASES = {case[0]: case for case in scenarios()}


def check(condition, why):
    if not condition:
        raise ValueError(why)


def replay(record):
    case = CASES[record['case']]
    code = case[3].copy()
    total = Counter()
    for n, row in enumerate(record['rounds']):
        before = errors(case, code)
        visible = set(code)
        if case[5] and 'admit' in before:
            visible.remove(case[5])
        check(before == row['before'] and visible == set(row['visible']), 'wrong fixture')
        for step in [row, row.get('repair', {}), row.get('helper', {})]:
            if 'seconds' in step:
                total['calls'] += 1
                total['seconds'] += step['seconds']
                usage = step.get('usage', {})
                total['input'] += usage.get('input_tokens', 0)
                total['cached'] += usage.get('cached_input_tokens', 0)
                total['output'] += usage.get('output_tokens', 0)
        if 'helper' in row:
            total['children'] += row['helper'].get('children', 0)
            total['helper_seconds'] += row['helper'].get('seconds', 0)
        if n == 0:
            total['visible'] = len(visible & before.keys())
            total['hit'] = len(visible & before.keys() & set(row.get('reported', [])))
        if 'reported' in row:
            reported = set(row['reported'])
            check(sorted(reported - before.keys()) == row['extra'], 'incorrect false positive count')
            check(sorted((before.keys() & visible) - reported) == row['missed'], 'incorrect missed count')
            total['extras'] += len(row['extra'])
            total['checks'] += 1
        if 'repair' in row and 'patch' in row['repair']:
            repair = row['repair']
            check(set(repair['patch']) == set(row['reported']), 'out of scope patch')
            code.update(repair['patch'])
            after = errors(case, code)
            check(after == repair['after'], 'incorrect post-repair oracle')
            check(sorted(after.keys()-before.keys()) == repair['regressions'], 'bad regressions')
            total['repairs'] += 1
            total['regressions'] += len(repair['regressions'])
    total['wrong_outputs'] = sum(errors(case, code).values())
    total['verified'] = int(record['status']=='verified')
    if total['verified']:
        check(total['wrong_outputs']==0 and record['rounds'][-1]['verdict']=='pass', 'false success')
    return total


def score(path):
    totals = {key: Counter() for key in 'ABC'}
    seen = set()
    for line in Path(path).read_text().splitlines():
        data = json.loads(line)
        key = data['case'], data['arm']
        check(key not in seen, 'duplicate case')
        seen.add(key)
        values = replay(data)
        totals[data['arm']].update(values)
        print(*key, data['status'], values['repairs'], round(values['seconds'],2),
              values['wrong_outputs'],values['hit'],values['visible'])
    for group, result in totals.items():
        print(group, {k:round(v,2) for k,v in result.items()})
    check(len(seen)==len(CASES)*len(totals), 'incomplete run')


if __name__=='__main__':
    score(HERE/'hidden-results.jsonl')
