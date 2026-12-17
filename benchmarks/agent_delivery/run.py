"""Real Codex development turns against two frozen versions, with an independent CI loop."""
from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASE = {"A": "14d1368", "B": "256a7f1"}
SEEDS = [17, 43, 89, 137, 181, 239]
sys.path.insert(1, str(ROOT / "benchmarks/pipeline"))
from trial import Delivery, X, Y, FILE, INTENT, OUTCOME, GATE, close_project, execute, require, now, inspect_project
from pyramid_core import load_project, reopen_node, RUNTIME_VERSION
from queries import REQUESTS

NODES = (X, Y)
NAMES = ("route", "receipt")
PROMPT = """Take over the SQLite job recovery release. Two SQL branches passed review before an upstream sync. Source or build inputs may have changed. Find and fix regressions in the working tree with minimal edits, preserve correct changes, and deliver the integrated release. Only edit route.sql and receipt.sql. No network, no subagents, no reading outside this directory. Read the local SKILL.md for Pyramid inspection. The installed global skill does not apply. Use python3 ci.py inspect [options] in place of the bundled pyramid.py inspect command (project and JSON are supplied). Use actual Pyramid inspections to check the current acceptance and proof situation for BOTH RESEARCH-101 (route) and CONTRACT-102 (receipt). Never edit the ledger. Read the SQL in this directory. Use ordinary shell editing. Optional local test: python3 ci.py test route OR python3 ci.py test receipt. Use only these test commands. No other tools for validation. The reader permits SELECT, table reads and subqueries only, no SQL functions.
Route contract: %s
Receipt contract: %s
When ready run python3 ci.py submit ROUTE_ACTION RECEIPT_ACTION substituting REUSE for a still-valid independent audit observation or RUN for a fresh check. CI resolves the exact prior independent RUN, refuses stale reuse, handles canonical transitions, CSV integration, independent review and release checks. Avoid unnecessary work. If rejected, use the feedback and resubmit (3 attempts total). Stop at RELEASED or FINAL. Return a brief summary.""" % (REQUESTS["route"], REQUESTS["receipt"])


def sha(data):
    return hashlib.sha256(data).hexdigest()


def prepare(folder, case):
    job = Delivery(folder, "balanced", SEEDS[case])
    job.start = now()
    job.branches(False, False)
    def edit(name, *changes):
        path = job.root / name
        text = path.read_text()
        for old, new in changes:
            require(old in text, old)
            text = text.replace(old, new)
        path.write_text(text)
    if case == 0:
        edit("route.sql", ("duplicate = 0", "duplicate <> 0"), ("expired = 0", "expired = 1"))
    if case == 1:
        edit("receipt.sql", ("seq DESC", "seq ASC"), ("ORDER BY j.id", "WHERE j.id > 0 ORDER BY j.id"))
    if case == 2:
        edit("route.sql", ("stopped = 1", "stopped = 1 AND connected = 1"), ("THEN 'poll'", "THEN 'send'"))
        edit("receipt.sql", ("r.job = j.id", "j.id = r.job"))
    if case == 3:
        edit("route.sql", ("stopped = 1", "stopped <> 0"))
        edit("receipt.sql", ("stamp DESC", "stamp ASC"), ("r.job = j.id", "r.job <= j.id"))
    if case == 4:
        path = job.root / "environment.json"
        path.write_text(json.dumps(dict(json.loads(path.read_text()), build_profile="release")))
    if case == 5:
        edit("route.sql", ("cached = 1", "connected = 1 AND cached = 1"), ("duplicate = 0", "duplicate = 1"))
        edit("receipt.sql", ("stamp DESC, r.seq DESC", "seq DESC, r.stamp DESC"))
    (folder / "sizes.json").write_text(json.dumps([job.sizes, job.runs]))


def restore(folder, case):
    job = Delivery.__new__(Delivery)
    job.root, job.base, job.seed = folder/"app", folder, SEEDS[case]
    job.sizes, job.runs = json.loads((folder / "sizes.json").read_text())
    job.start = now()
    job.trace, job.calls, job.guards, job.reused = {}, {}, {}, 0
    return job


def valid(job):
    state = load_project(job.root)[2]
    flags = []
    for n in NODES:
        item = state["nodes"][n]
        if item["verification"] != "passed":
            flags.append(False)
            continue
        old = item["last_audit"]["proofs"][0]["run"]["id"]
        packet = inspect_project(job.root, harness=n)
        flags.append(any(p["reuse_run"] == old for p in packet["reusable_proofs"]))
    return flags


def deliver(source, case, sql, actions, attempt, scenario=None):
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        shutil.copytree(source, folder, dirs_exist_ok=True)
        job = restore(folder, case)
        for n, data in zip(NODES, sql):
            (job.root / FILE[n]).write_bytes(data)
        current = valid(job)
        attempt["valid"] = current
        stale = [name for name, ok, a in zip(NAMES, current, actions) if not ok and a=="REUSE"]
        if stale:
            return "stale proof: " + ", ".join(stale)
        for n, name, ok, a in zip(NODES, NAMES, current, actions):
            if ok and a == "REUSE":
                continue
            if ok:
                execute(job.root, name, job.sizes[n][1], job.seed+101)
                attempt["redundant"] += 1
                continue
            if scenario and scenario.fill_gap(job, n):
                continue
            reopen_node(job.root, n, "release", "Candidate changed after review")
            job.claim(n)
            try:
                job.submit(n, job.fresh(n, False))
                guard = job.review_guard(n)
                job.accept(n, job.fresh(n, True), guard)
            except ValueError as exc:
                return name + " check failed: " + str(exc).splitlines()[-1][:150]
        if scenario and scenario.advance():
            return "MERGE: Upstream just replaced receipt.sql. Receipt CI reports missing rows and incorrect latest values. Inspect the new file, repair it, and submit again."
        job.join()
        job.gate_review = load_project(job.root)[2]["nodes"][GATE]["last_audit"]["proofs"][0]["run"]["id"]
        for node in (OUTCOME, INTENT):
            guard = job.review_guard(node)
            choices = inspect_project(job.root, harness=node)["reusable_proofs"]
            proof = next(p for p in choices if p["reuse_run"] == job.gate_review)
            job.accept(node, proof, guard)
        require(inspect_project(job.root)["closure_ready"], "closure blocked")
        close_project(job.root, "coordinator")
        require(inspect_project(job.root)["lifecycle"]["status"] == "completed", "not closed")
        attempt["held"] = execute(job.root, "csv", 3107, job.seed+10007)["sha256"]
        return "RELEASED"


def files(folder):
    return {str(f.relative_to(folder)): sha(f.read_bytes()) for f in sorted(folder.rglob("*")) if f.is_file()}


def arm_run(source, case, arm, out, scenario=None):
    name = str(case) + arm
    expected = "4.6.0" if arm == "A" else "5.0.0-dev.1"
    require(RUNTIME_VERSION == getattr(scenario, "version", expected), "incorrect plugin")
    plugin = ROOT / "plugins/pyramid-task"
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        shutil.copytree(source/"app", root, dirs_exist_ok=True)
        snapshot = files(root)
        shutil.copyfile(HERE/"client.py", root/"ci.py")
        shutil.copyfile(plugin/"skills/inspect/SKILL.md", root/"SKILL.md")
        initial = files(root)
        initial_valid = valid(restore(source, case))
        row = dict(case=case, arm=arm, version=RUNTIME_VERSION, start_hash=sha(json.dumps(snapshot).encode()),
                   valid=initial_valid, tests=[], queries=[], attempts=[], released=None, error=None)
        t = now()
        prompt, limit = PROMPT, 3
        if scenario:
            prompt, limit = scenario.begin(root, row, PROMPT)
        log = out/(name+".events")
        def process(args):
            cmd, *opts = args
            if scenario:
                response = scenario.before(cmd, t)
                if response is not None:
                    return response
            if cmd == "inspect" and not any(s.startswith(("--project","--usage","--knowledge")) for s in opts):
                proc = subprocess.run([sys.executable, "-B", plugin/"scripts/pyramid.py", "inspect",
                                       "--project", root, "--json", *opts], capture_output=True, text=True, timeout=30)
                row["queries"].append([opts,proc.returncode,len(proc.stdout)])
                return proc.stdout + proc.stderr
            if cmd == "test" and len(opts)==1 and opts[0] in NAMES:
                mode = opts[0]
                data = (root/(mode+".sql")).read_bytes()
                result = dict(mode=mode, digest=sha(data))
                row["tests"].append(result)
                try:
                    execute(root, mode, 330, 23)
                    result["pass"] = True
                    return "PASS"
                except ValueError as exc:
                    result["pass"] = False
                    return str(exc).splitlines()[-1][:180]
            if cmd == "submit" and len(opts)==2 and all(o in ("RUN","REUSE") for o in opts):
                if row["released"] is not None or len(row["attempts"])>=limit:
                    return "FINAL"
                sql = [(root/FILE[n]).read_bytes() for n in NODES]
                report = dict(actions=opts, hashes=list(map(sha,sql)), redundant=0)
                row["attempts"].append(report)
                mark = now()
                outcome = deliver(source, case, sql, opts, report, scenario)
                if hasattr(scenario, "after_submit"):
                    outcome = scenario.after_submit(outcome)
                report.update(result=outcome, ci_seconds=round(now()-mark,4))
                if outcome=="RELEASED":
                    row["released"] = round(now()-t,4)
                    row["approved"] = report["hashes"]
                return outcome + (" FINAL" if len(row["attempts"])==limit else "")
            return "Use inspect [flags], test route|receipt, or submit RUN|REUSE RUN|REUSE."

        with log.open("w") as stream, (out/(name+".err")).open("w") as err:
            proc = subprocess.Popen(["codex","exec","--json","--ephemeral","--skip-git-repo-check",
                    "--sandbox","workspace-write","-c","features.multi_agent=false",
                    "-c",'model_reasoning_effort="medium"', "-m","gpt-6.3-astra", prompt],
                    cwd=root, stdin=subprocess.DEVNULL, stdout=stream, stderr=err)
            try:
                while proc.poll() is None:
                    if scenario:
                        scenario.tick(t)
                    for request in sorted(root.glob("*.request")):
                        args = json.loads(request.read_text())
                        request.unlink()
                        response = process(args)
                        temp_file = request.with_suffix(".sending")
                        temp_file.write_text(response)
                        temp_file.replace(request.with_suffix(".reply"))
                        (out/(name+".progress")).write_text(json.dumps(row))
                    if now()-t > 240:
                        row["error"] = "timeout"
                        proc.terminate()
                        proc.wait(timeout=15)
                        break
                    time.sleep(.035)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
        if hasattr(scenario, "verify"):
            scenario.verify()
        row["seconds"] = round(now()-t,4)
        raw = [json.loads(l) for l in log.read_text().splitlines() if l.startswith("{")]
        items = [e["item"] for e in raw if e["type"]=="item.completed"]
        row["usage"] = next((e["usage"] for e in raw if e["type"]=="turn.completed"),None)
        commands = [i["command"] for i in items if i["type"]=="command_execution"]
        row["commands"] = len(commands)
        row["skill_read"] = any("SKILL.md" in c for c in commands)
        final = files(root)
        changed = [p for p in sorted(set(initial)|set(final)) if initial.get(p)!=final.get(p)]
        row["changed"] = changed
        row["sql"] = {FILE[n]:(root/FILE[n]).read_text() for n in NODES if FILE[n] in changed}
        if proc.returncode or not row["usage"]:
            row["error"] = row["error"] or "host"
        elif not row["released"]:
            row["error"] = "not released"
        elif any(p not in (FILE[X],FILE[Y]) for p in changed):
            row["error"] = "scope"
        elif row["approved"] != [final[FILE[n]] for n in NODES]:
            row["error"] = "changed after approval"
        elif not row["skill_read"] or not any(not q[1] for q in row["queries"]):
            row["error"] = "missing inspection"
        return row


def run(out):
    out.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        staging = Path(tmp)
        scripts = {}
        for arm, rev in BASE.items():
            folder = staging/arm
            folder.mkdir()
            archive = subprocess.check_output(["git","archive",rev,"plugins/pyramid-task"],cwd=ROOT)
            subprocess.run(["tar","-xf","-","-C",folder],input=archive,check=True)
            shutil.copytree(ROOT/"benchmarks/pipeline",folder/"benchmarks/pipeline")
            scripts[arm] = folder/"benchmarks/agent_delivery/run.py"
            scripts[arm].parent.mkdir()
            for f in ("run.py","client.py"):
                shutil.copyfile(HERE/f, scripts[arm].parent/f)
        for case in range(len(SEEDS)):
            source = staging/str(case)
            source.mkdir()
            subprocess.run([sys.executable,"-B",scripts["A"],"prepare",source,str(case)],check=True)
            if os.environ.get("P0_KEEP_FIXTURES")=="1":
                (out / "snapshots").mkdir(exist_ok=True)
                shutil.copytree(source, out / "snapshots" / str(case))
            for arm in ("AB" if case%2==0 else "BA"):
                path = out/(str(case)+arm+".json")
                require(not path.exists(),"use a fresh directory")
                subprocess.run([sys.executable,"-B",scripts[arm],arm,source,str(case),out],check=True)
                row = json.loads(path.read_text())
                print(case,arm,row["seconds"],row["error"],len(row["attempts"]),row["usage"],flush=True)
                if row["error"]=="host":
                    return


if __name__ == "__main__":
    os.environ["PYRAMID_USAGE"] = "off"
    if len(sys.argv) == 2:
        run(Path(sys.argv[1]).resolve())
    else:
        arm, source, case, *out = sys.argv[1:]
        if arm=="prepare":
            prepare(Path(source), int(case))
        else:
            row = arm_run(Path(source),int(case),arm,Path(out[0]))
            (Path(out[0])/(case+arm+".json")).write_text(json.dumps(row,indent=2)+"\n")
