"""V3 project with two independent SQL branches, a CSV join and a shared release proof."""
from pathlib import Path
import json
import sqlite3
import sys

HERE = Path(__file__).resolve().parent
PLUGIN = HERE.parents[1]/'plugins/pyramid-task'
sys.path.insert(0,str(PLUGIN/'scripts'))
from pyramid_core import create_project
from queries import REQUESTS

X,Y,JOIN,GATE,OUTCOME,INTENT = 'RESEARCH-101','CONTRACT-102','TASK-201','GATE-290','OUTCOME-010','INTENT-001'
FILE = {X:'route.sql', Y:'receipt.sql', JOIN:'export.py'}
BOTH = ['route.sql','receipt.sql','export.py','reader.py','verify.py','environment.json']


def plan():
    p = json.loads((PLUGIN/'assets/example-plan.json').read_text())
    p['schema_version'] = 2
    p['title'] = p['intent']['statement'] = 'Recover jobs and export latest receipts after restart'
    p['intent']['assumptions'] = []
    p['intent']['constraints'] = ['Preserve IDs, ordering and receipt text.']
    for row,text in zip(p['intent']['success_evidence'],['Never resend accepted jobs','Export the most recent receipt']):
        row['description'] = text
    p['decisions'] = []
    p['evidence'] = []
    for node in p['nodes']:
        nid = node['id']
        if nid in (X,Y):
            node.update(kind='implementation',wave=0,workstream=FILE[nid].split('.')[0])
        info = REQUESTS.get(FILE.get(nid,'').split('.')[0],p['title'])
        node['title'] = FILE.get(nid,p['title'])
        node['summary'] = info
        node['acceptance_criteria'] = [dict(id=node['acceptance_criteria'][0]['id'],description=info)]
        inputs = BOTH if nid not in (X,Y) else [FILE[nid],'verify.py','reader.py','environment.json']
        ev = node['required_evidence'][0]
        ev.update(description=info,type='integration-test')
        criteria = [node['acceptance_criteria'][0]['id']]
        if nid in (OUTCOME,INTENT):
            ev['verification'] = dict(criteria=criteria,reuse=GATE+'/EVREQ-290-01')
        else:
            mode = {X:'route',Y:'receipt'}.get(nid,'csv')
            ev['verification'] = dict(criteria=criteria,method='command',
                procedure='python3 -B verify.py '+mode+' SIZE SEED per environment.json for '+nid,
                inputs=inputs,observations=['external','internal'],
                not_applicable={'visual':'Headless database and CSV tool'},
                environment=f'Python {sys.version.split()[0]} SQLite {sqlite3.sqlite_version}')
        if nid in FILE or nid==GATE:
            node['agent'].update(required_context=['environment.json'],allowed_write_scope=[FILE[nid]] if nid in FILE else [],
                effect='source-change' if nid in FILE else 'evidence-only',evidence_outputs=['proof/'+nid+'/**'],
                commands=[],deliverables=[info],non_goals=['No network'])
    p['edges'] = [e for e in p['edges'] if e['type'] not in ('requires','contract-requires')]
    p['edges'] += [dict({'from':JOIN,'to':n,'type':'integration-requires'}) for n in (X,Y)]
    return p
