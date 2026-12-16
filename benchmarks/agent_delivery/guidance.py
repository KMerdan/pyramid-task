"""Post-hoc sensitivity test. Only the inspect skill's first paragraph changes."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from run import BASE, ROOT, HERE, SEEDS, files, sha, require


def run(snapshots, original, out):
    out.mkdir(exist_ok=False)
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        archive = subprocess.check_output(["git","archive",BASE["B"],"plugins/pyramid-task"],cwd=ROOT)
        subprocess.run(["tar","-xf","-","-C",stage],input=archive,check=True)
        shutil.copytree(ROOT/"benchmarks/pipeline",stage/"benchmarks/pipeline")
        script = stage/"benchmarks/agent_delivery/run.py"
        script.parent.mkdir()
        for f in ("run.py","client.py"):
            shutil.copyfile(HERE/f, script.parent/f)
        skill = stage/"plugins/pyramid-task/skills/inspect/SKILL.md"
        text = skill.read_text()
        old = next(s for s in text.splitlines() if s.startswith("For current intent progress"))
        skill.write_text(text.replace(old,(HERE/"guidance.txt").read_text().strip()))
        for case in reversed(range(len(SEEDS))):
            source = snapshots/str(case)
            expected = json.loads((original/f"{case}B.json").read_text())
            require(expected["start_hash"]==sha(json.dumps(files(source/"app")).encode()),"snapshot mismatch")
            subprocess.run([sys.executable,"-B",script,"B",source,str(case),out],check=True)
            path = out / f"{case}B.json"
            row = json.loads(path.read_text())
            row["arm"] = "B2"
            path.rename(out/f"{case}B2.json")
            (out/f"{case}B2.json").write_text(json.dumps(row,indent=2)+"\n")
            print(case,row["error"],row["seconds"],len(row["queries"]),flush=True)


if __name__=="__main__":
    run(*(Path(x).resolve() for x in sys.argv[1:]))
