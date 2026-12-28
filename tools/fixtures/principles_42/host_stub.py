"""Speak the two local CLI host protocols without invoking a model service."""
import json
import os
from pathlib import Path
import sys


SESSION = "fixture-session"
TURN = "fixture-turn"
ROLES = ("plan", "execute", "check", "advise")


def send(message):
    print(json.dumps(message), flush=True)


def respond(host, model, prompt):
    header, context = prompt.rsplit("\nStage context:\n", 1)
    role = json.loads(context)["role"]
    if role != model.rsplit("-", 1)[-1]:
        raise ValueError("Worker context and model role do not match")
    with Path(os.environ["BASELINE_42_CAPTURE"]).open("a", encoding="utf-8") as output:
        output.write(json.dumps({
            "host": host, "model": model, "role": role, "argv": sys.argv[2:],
            "context_bytes": len(context.encode("utf-8")), "prompt_bytes": len(prompt.encode("utf-8")),
            "prompt": header + "\nStage context:\n" + context,
        }) + "\n")
    if role == "check":
        sys.exit(73)  # The fixture captures the request and never issues an audit verdict.
    return Path(os.environ["BASELINE_42_REPLY"]).read_text(encoding="utf-8")


def codex():
    if sys.argv[2:] != ["app-server", "--stdio"]:
        raise ValueError("Unexpected Codex arguments")
    for line in sys.stdin:
        request = json.loads(line)
        method, params = request["method"], request.get("params", {})
        if method == "initialized":
            continue
        if method == "initialize":
            result = {}
        elif method == "model/list":
            result = {"data": [
                {"displayName": role, "model": f"fixture-{role}", "hidden": False, "isDefault": role == "plan"}
                for role in ROLES
            ]}
        elif method == "config/read":
            result = {"config": {}}
        elif method == "thread/start":
            result = {"thread": {"id": SESSION}, "model": params["model"]}
        elif method == "turn/start":
            answer = respond("codex", params["model"], params["input"][0]["text"])
            send({"id": request["id"], "result": {"turn": {"id": TURN}}})
            send({"method": "item/completed", "params": {
                "threadId": SESSION, "turnId": TURN, "item": {"type": "agentMessage", "text": answer},
            }})
            send({"method": "turn/completed", "params": {
                "threadId": SESSION, "turn": {"id": TURN, "status": "completed"},
            }})
            continue
        else:
            raise ValueError(f"Unexpected Codex method: {method}")
        send({"id": request["id"], "result": result})


def claude():
    model = sys.argv[sys.argv.index("--model") + 1]
    for line in sys.stdin:
        request = json.loads(line)
        if request["type"] == "control_request":
            send({"type": "control_response", "response": {
                "request_id": request["request_id"], "subtype": "success",
                "response": {"models": [
                    {"displayName": role, "value": f"claude-fixture-{role}"} for role in ROLES
                ]},
            }})
        elif request["type"] == "user":
            answer = respond("claude", model, request["message"]["content"])
            send({"type": "system", "subtype": "init", "model": model, "session_id": SESSION})
            send({"type": "assistant", "session_id": SESSION, "message": {"model": model, "content": []}})
            send({"type": "result", "subtype": "success", "session_id": SESSION, "uuid": TURN, "result": answer})
            return
        else:
            raise ValueError("Unexpected Claude request")


if __name__ == "__main__":
    {"codex": codex, "claude": claude}[sys.argv[1]]()
