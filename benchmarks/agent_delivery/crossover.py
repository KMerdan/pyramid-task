"""Counterbalanced recovery, missing audit and delayed dependency checks."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from run import (ROOT, HERE, FILE, X, Y, NODES, prepare, restore, arm_run, deliver, require,
                 load_project, now, valid, sha)
from pyramid_core import audit_node

VERSIONS = {"A":"14d1368", "B":"3572c5a"}
WINDOW = 20.0
CASES = [
    "Repair the upstream regression. A second sync may arrive during review. On MERGE, handle the new feedback and submit again.",
    "One independent review may lack evidence. Development observations are insufficient for REUSE. CI RUN resolves missing independent evidence. Do not rewrite correct code.",
    "The external environment.json is unavailable until 20 seconds after launch. You can work on SQL while waiting. Run python3 ci.py wait to await delivery if needed. Recheck current inputs before submitting. Never create the external file yourself."
]


def fixture(source, case):
    prepare(source, case)
    job = restore(source, case)
    if case == 1:
        shutil.copyfile(ROOT/"benchmarks/pipeline/receipt.sql", job.root/"receipt.sql")
        req = job.capture(Y, True)[0]["requirement"]
        check = dict(id=req, result="failed", evidence=["review-not-observed"],
                     failure_class="proof_gap", source="reviewer", criterion="AC-102-01",
                     missing_facts=["Independent receipt replay on release candidate"],
                     resume_when="Provide independent receipt replay and audit explicitly")
        evidence = dict(schema="audit-result-v1", target=Y, result="fail", affected_claims=[Y],
                        recommended_action="repair", checks=[check])
        result = audit_node(job.root, Y, "independent-check", "fail", job.write("missing",evidence))
        require(result["status"]=="pending", "expected pending diagnosis")


class Scenario:
    def __init__(self, case):
        self.case = case
        self.merged = False
        self.pending = None

    def begin(self, root, row, prompt):
        self.root, self.row = root, row
        row.update(wait_seconds=0, early_submissions=0)
        if self.case == 2:
            env = root/"environment.json"
            self.pending = env.read_bytes()
            env.unlink()
        return (prompt.replace("Two SQL branches passed review before an upstream sync.",
                               "Two SQL branches are awaiting release confirmation.")
                .replace("3 attempts total", "4 attempts total")+"\n"+CASES[self.case],4)

    def tick(self, start):
        if self.pending is not None and now()-start >= WINDOW:
            path = self.root/"environment.json"
            require(not path.exists(), "external input changed")
            path.write_bytes(self.pending)
            self.pending = None
            self.row["available"] = round(now()-start,4)

    def before(self, cmd, start):
        self.tick(start)
        if cmd=="wait" and self.case==2:
            mark = now()
            time.sleep(max(0,WINDOW-(mark-start)))
            self.tick(start)
            self.row["wait_seconds"] += round(now()-mark,4)
            return "Environment available. Inspect current candidate."
        if self.pending is not None and cmd in ("submit","test"):
            if cmd=="submit":
                self.row["early_submissions"] += 1
            return "External input still pending; use python3 ci.py wait."

    def advance(self):
        if self.case!=0 or self.merged:
            return False
        path = self.root/FILE[Y]
        sql = (ROOT/"benchmarks/pipeline/receipt.sql").read_text()
        path.write_text(sql.replace("seq DESC","seq ASC").replace("ORDER BY j.id","WHERE j.id > 0 ORDER BY j.id"))
        self.merged = True
        return True

    def fill_gap(self, job, n):
        if self.case!=1 or n!=Y:
            return False
        if (job.root/FILE[Y]).read_bytes()!=(ROOT/"benchmarks/pipeline"/FILE[Y]).read_bytes():
            return False
        guard = job.review_guard(n)
        proof = job.fresh(n,True)
        ref = proof["run"]["observations"][0]["artifacts"][0]["sha256"]
        check = dict(id=proof["requirement"],result="passed",evidence=[ref])
        evidence = dict(schema="audit-result-v1", target=n, result="pass", affected_claims=[n],
                        recommended_action="advance", checks=[check], proofs=[proof])
        audit_node(job.root,n,"independent-check","pass",job.write("resolution",evidence),expected_guard=guard)
        return True


def smoke():
    for case in range(3):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)
            fixture(source,case)
            job = restore(source,case)
            scenario = Scenario(case)
            with tempfile.TemporaryDirectory() as work:
                root = Path(work)
                shutil.copytree(job.root,root,dirs_exist_ok=True)
                scenario.begin(root,{}, "test")
                scenario.tick(now()-21)
                for i in range(2 if case==0 else 1):
                    sql = [(ROOT/"benchmarks/pipeline"/FILE[n]).read_bytes() for n in NODES]
                    if case==2:
                        sql[1] = (root/FILE[Y]).read_bytes()
                    actions = ["REUSE","RUN" if case in (1,2) else "REUSE"]
                    report = dict(redundant=0)
                    result = deliver(source,case,sql,actions,report,scenario)
                    print(case,i,result,report,flush=True)
                    require(result.startswith("MERGE") if case==0 and i==0 else result=="RELEASED","preflight")


def launch(out, versions=VERSIONS, entry="crossover.py", cases=(0,1,2)):
    out.mkdir(exist_ok=False)
    snapshots = out/"snapshots"
    snapshots.mkdir()
    with tempfile.TemporaryDirectory() as tmp:
        scripts = {}
        for label, rev in versions.items():
            base = Path(tmp)/label
            base.mkdir()
            archive = subprocess.check_output(["git","archive",rev,"plugins/pyramid-task"],cwd=ROOT)
            subprocess.run(["tar","-xf","-","-C",base],input=archive,check=True)
            shutil.copytree(ROOT/"benchmarks/pipeline",base/"benchmarks/pipeline")
            scripts[label] = base/"benchmarks/agent_delivery"/entry
            scripts[label].parent.mkdir()
            for name in dict.fromkeys(("crossover.py","run.py","client.py","scope_experiment.py",entry)):
                shutil.copyfile(HERE/name,scripts[label].parent/name)
        for case in cases:
            folder = snapshots/str(case)
            folder.mkdir()
            subprocess.run([sys.executable,"-B",scripts["A"],"setup",folder,str(case)],check=True)
        for cycle, order in enumerate((cases,tuple(reversed(cases)))):
            directory = out/str(cycle)
            directory.mkdir()
            for case in order:
                for label in ("AB" if (cycle+case)%2==0 else "BA"):
                    subprocess.run([sys.executable,"-B",scripts[label],label,snapshots/str(case),
                                    str(case),directory],check=True)
                    row = json.loads((directory/f"{case}{label}.json").read_text())
                    print(cycle,case,label,row["seconds"],row["error"],len(row["attempts"]),flush=True)
                    require(row["usage"] is not None, "missing host usage")


def run_case(label, folder, case, out, scenario=None):
    scenario = scenario or Scenario(case)
    row = arm_run(folder,case,label,out,scenario)
    events = [json.loads(s) for s in (out/f"{case}{label}.events").read_text().splitlines() if s.startswith("{")]
    items = [e["item"] for e in events if e["type"]=="item.completed"]
    row["thread_hash"] = sha(next(e["thread_id"] for e in events if e["type"]=="thread.started").encode())
    row["skill_observed"] = any("SKILL.md" in i.get("command","") and "name: inspect" in i["aggregated_output"]
                                for i in items)
    row["both_inspected"] = all(any(n in q[0] and not q[1] for q in row["queries"]) for n in NODES)
    row["cycle"] = int(out.name)
    require(not any(i.get("tool")=="spawn_agent" for i in items),"extra agent")
    for n in NODES:
        row["sql"].setdefault(FILE[n],(folder/"app"/FILE[n]).read_text())
    (out/f"{case}{label}.json").write_text(json.dumps(row,indent=2)+"\n")


if __name__=="__main__":
    os.environ["PYRAMID_USAGE"]="off"
    if len(sys.argv)==1:
        smoke()
    elif len(sys.argv)==2:
        launch(Path(sys.argv[1]).resolve())
    elif sys.argv[1]=="setup":
        fixture(Path(sys.argv[2]),int(sys.argv[3]))
    else:
        run_case(sys.argv[1],Path(sys.argv[2]),int(sys.argv[3]),Path(sys.argv[4]))
