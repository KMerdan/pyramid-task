"""Check paired sample completeness, overlap, output equality and elapsed-time effects."""
from collections import defaultdict
import json
from statistics import median
from trial import HERE, X, Y, JOIN, GATE, OUTCOME, INTENT, LOADS, require


def validate(rows, live):
    groups = defaultdict(dict)
    outputs = {}
    for row in rows:
        arm = row['arm']
        seed = row['seed']
        group = groups[row['load'],seed]
        require(arm not in group and row['live']==live, 'duplicate arm or wrong experiment')
        group[arm] = row
        if row['status']!='verified':
            continue
        require(outputs.setdefault(seed,row['held'])==row['held'],'different post-close output')
        reuse = arm in 'CD'
        require((row['executions'],row['reuse'])==((8,2) if reuse else (10,0)),'proof count')
        trace = row['trace']
        require(len(trace)==row['executions']+2,'missing measurement')
        spans = []
        for label,(start,end) in trace.items():
            require(0<=start<=end<=row['seconds'],'invalid span')
            spans += [(start,1),(end,-1)]
        active = 0
        for _,delta in sorted(spans):
            active += delta
            require(active<=2,'too many workers')
        for task in (X,Y):
            require(trace[task+'-author'][1]<=trace[task+'-build'][0] and
                    trace[task+'-build'][1]<=trace[task+'-check'][0],'check preceded implementation')
            require(trace[task+'-check'][1]<=trace[JOIN+'-build'][0],'premature join')
        require(trace[JOIN+'-check'][1]<=trace[GATE+'-build'][0],'premature gate')
        if arm in 'AC':
            require(row['overlap']==0,'batch check overlapped build')
        if live:
            require(len(row['models'])==4 and all(row['models'][n+'-review']['passed'] for n in (X,Y)),
                    'missing live review')
        if not reuse:
            require(trace[GATE+'-check'][1]<=trace[OUTCOME+'-check'][0]<=trace[INTENT+'-check'][0],
                    'invalid parent order')
    loads = ['complement'] if live else LOADS
    require(set(groups)=={(load,seed) for load in loads for seed in [17,43,89,137]},'missing pair')
    require(all(set(g)==set('CD' if live else 'ABCD') for g in groups.values()),'missing arm')
    return groups


def report(rows, live):
    groups = validate(rows,live)
    for arm in ('CD' if live else 'ABCD'):
        trials = [r for r in rows if r['arm']==arm and r['status']=='verified']
        usage = [call['usage'] for r in trials for call in r['models'].values()]
        print(arm,len(trials), 'verified', {key:round(median(r[key] for r in trials),4)
              for key in ('seconds','branches','last_two_and_close','overlap')} if trials else {},
              'positive overlap',sum(r['overlap']>0 for r in trials),
              'total uncached + output',sum(u['input_tokens']-u.get('cached_input_tokens',0)
                                            +u['output_tokens'] for u in usage))
    for load in (['all'] if live else [*LOADS,'all']):
        for a,b in (['CD'] if live else ['AB','CD','AC','BD','AD']):
            effects = [100*(1-g[b]['seconds']/g[a]['seconds']) for (work,_),g in groups.items()
                       if load in ('all',work) and g[a]['status']==g[b]['status']=='verified']
            if effects:
                print(load,a+b,round(median(effects),2),sum(v>0 for v in effects),'/',len(effects),
                      'range',round(min(effects),2),round(max(effects),2))


def refresh_report(rows):
    changes = {'route':[Y], 'receipt':[X], 'environment':[], 'regression':[Y]}
    expected = {(k,s) for k in changes for s in (17,43,89,137)}
    require(len(rows)==len(expected) and {(r['kind'],r['seed']) for r in rows}==expected, 'refresh coverage')
    effects = defaultdict(list)
    for r in rows:
        a, b = r['all'], r['selective']
        require(not a['reused'] and b['reused']==changes[r['kind']], 'incorrect reuse')
        failures = [X,JOIN,GATE] if r['kind']=='regression' else []
        require(a['rejected']==b['rejected']==failures, 'incorrect rejection')
        require(a['results']==b['results'] and set(a['results'])=={X,Y,JOIN,GATE}-set(failures), 'different proof')
        effects[r['kind']].append(100*(1-b['seconds']/a['seconds']))
    return effects


if __name__=='__main__':
    for part in ('fixed','live'):
        report([json.loads(line) for line in (HERE/(part+'.jsonl')).read_text().splitlines()],part=='live')

    refresh = refresh_report([json.loads(line) for line in (HERE/'refresh.jsonl').read_text().splitlines()])
    for kind, effects in refresh.items():
        print(kind,round(median(effects),2),sum(v>0 for v in effects),'/',len(effects))
