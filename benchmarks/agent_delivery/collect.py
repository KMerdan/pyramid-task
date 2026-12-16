"""Publish synthetic evidence only. Leave raw host events outside the repository."""
import json
from pathlib import Path
import sys
from run import FILE, NODES, require, sha


def collect(source, target):
    target.mkdir(exist_ok=True)
    for arm in ("A","B","B2"):
        folder = source/("guided" if arm=="B2" else "live-p0")
        for path in sorted(folder.glob(f"?{arm}.json")):
            row = json.loads(path.read_text())
            key = path.stem[:2]
            events = [json.loads(s) for s in (folder/f"{key}.events").read_text().splitlines() if s.startswith("{")]
            items = [e["item"] for e in events if e["type"]=="item.completed"]
            commands = [i for i in items if i["type"]=="command_execution"]
            require(not any(i.get("tool")=="spawn_agent" for i in items),"extra worker")
            row["skill_observed"] = any("SKILL.md" in c["command"] and "name: inspect" in c["aggregated_output"]
                                        for c in commands)
            row["thread_hash"] = sha(next(e["thread_id"] for e in events if e["type"]=="thread.started").encode())
            row["both_inspected"] = all(any(n in q[0] and not q[1] for q in row["queries"]) for n in NODES)
            for n in NODES:
                f = FILE[n]
                if f not in row["sql"]:
                    row["sql"][f] = (source/"repeat"/"snapshots"/str(row["case"])/"app"/f).read_text()
            require(all(name in ("route.sql","receipt.sql") for name in row["changed"]),"inspect unexpected edits")
            text = json.dumps(row, ensure_ascii=False, indent=2)
            require(not any(s in text for s in ("/Users/","/private/","/var/folders/")),"local path")
            (target/path.name).write_text(text+"\n")


if __name__=="__main__":
    collect(*map(Path,sys.argv[1:]))
