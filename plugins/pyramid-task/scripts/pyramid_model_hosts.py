"""Local host adapters. Model calls happen only through the explicit run operation."""
from __future__ import annotations

import json
import queue
import subprocess
import threading
import time
from contextlib import contextmanager

from pyramid_errors import PyramidError
from pyramid_review import check_size
from pyramid_worker_usage import codex_total, current_usage


class HostStream:
    def __init__(self, process):
        self.process = process
        self.lines = queue.Queue(maxsize=100)
        self.closed = threading.Event()
        self.request_id = 0
        self.deadline = time.monotonic() + 60
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            for line in self.process.stdout:
                if not self._enqueue(line):
                    break
        finally:
            self._enqueue(None)

    def _enqueue(self, item):
        while not self.closed.is_set():
            try:
                self.lines.put(item, timeout=0.2)
                return True
            except queue.Full:
                continue
        return False

    def send(self, obj):
        self.process.stdin.write(json.dumps(obj) + "\n")
        self.process.stdin.flush()

    def receive(self):
        try:
            line = self.lines.get(timeout=max(0, self.deadline - time.monotonic()))
        except queue.Empty as exc:
            raise PyramidError("Model host timed out before confirming completion") from exc
        if line is None:
            raise PyramidError("Model host exited before confirming completion; check host login and availability")
        message = json.loads(line)
        if not isinstance(message, dict):
            raise PyramidError("Invalid host protocol message")
        return message

    def rpc(self, method, params, on_event=None):
        self.request_id += 1
        self.send({"id": self.request_id, "method": method, "params": params})
        while True:
            msg = self.receive()
            if "method" in msg:
                if on_event:
                    on_event(msg)
                if "id" in msg:
                    raise PyramidError("Model worker requested an interactive capability")
            elif msg.get("id") == self.request_id:
                if "error" in msg:
                    raise PyramidError(f"{method}: {msg['error'].get('message', 'request failed')}")
                return msg["result"]


@contextmanager
def connection(host, cwd, model=None):
    if host == "codex":
        command = ["codex", "app-server", "--stdio"]
    else:
        command = ["claude", "-p", "--verbose", "--input-format", "stream-json",
                   "--output-format", "stream-json", "--no-session-persistence",
                   "--tools", "", "--strict-mcp-config"]
        if model:
            command += ["--model", model]
    try:
        proc = subprocess.Popen(command, cwd=cwd, text=True, encoding="utf-8", bufsize=1,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    except OSError as exc:
        raise PyramidError(f"Cannot start {host}: {exc}") from exc
    stream = HostStream(proc)
    try:
        if host == "codex":
            stream.rpc("initialize", {"clientInfo": {"name": "pyramid_task", "version": "1"},
                                      "capabilities": {}})
            stream.send({"method": "initialized"})
        yield stream
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise PyramidError(f"{host} protocol failure: {exc}") from exc
    finally:
        stream.closed.set()
        try:
            proc.stdin.close()
        except BrokenPipeError:
            pass
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdout.close()


def catalog(stream, host):
    if host == "claude":
        stream.send({"type": "control_request", "request_id": "model-menu",
                     "request": {"subtype": "initialize", "hooks": {}}})
        while True:
            msg = stream.receive()
            response = msg.get("response", {})
            if msg.get("type") == "control_response" and response.get("request_id") == "model-menu":
                if response.get("subtype") != "success":
                    raise PyramidError("Claude could not initialize the model menu")
                return [{"label": m["displayName"], "value": m["value"], "default": m["value"] == "default",
                         "resolved": m.get("resolvedModel") or (m["value"] if m["value"].startswith("claude-") else None)}
                        for m in response["response"]["models"]]
    models = []
    params = {"includeHidden": False}
    cursors = set()
    while True:
        page = stream.rpc("model/list", params)
        models.extend({"label": m["displayName"], "value": m["model"], "default": m["isDefault"]}
                      for m in page["data"] if not m["hidden"])
        cursor = page.get("nextCursor")
        if not cursor:
            return models
        if cursor in cursors:
            raise PyramidError("Codex returned a repeated model catalog cursor")
        cursors.add(cursor)
        params["cursor"] = cursor


def _codex_turn(stream, model, prompt, cwd):
    # Disable installed tool providers in this worker. The coordinating host retains
    # the user's normal permission workflow for applying patches and running proofs.
    config = stream.rpc("config/read", {"cwd": str(cwd)})["config"]
    overrides = {"features.apps": False, "features.plugins": False, "features.shell_tool": False,
                 "features.multi_agent": False, "features.multi_agent_v2": False, "web_search": "disabled"}
    for name in (config.get("mcp_servers") or {}):
        overrides["mcp_servers." + name + ".enabled"] = False
    thread = stream.rpc("thread/start", {"cwd": str(cwd), "model": model, "ephemeral": True,
                        "sandbox": "read-only", "approvalPolicy": "never", "config": overrides,
                        "developerInstructions": "Return the requested JSON object. Use the supplied task context. Do not use tools or dispatch other agents."})
    if thread["model"] != model:
        raise PyramidError(f"Codex selected {thread['model']} instead of {model}")
    metadata = thread["thread"]
    session = metadata["id"]
    events = []
    # A resumed or persistent thread's totals may include other turns.
    usage = current_usage() if metadata.get("ephemeral", True) is True and not metadata.get("turns") else None

    def observe(message):
        p = message.get("params", {})
        method = message["method"]
        if method == "thread/tokenUsage/updated":
            if usage is not None and isinstance(p, dict) and p.get("threadId") == session:
                # turn/start may deliver notifications before it returns the turn ID.
                events.append((method, dict(turnId=p.get("turnId"), counts=codex_total(p.get("tokenUsage")))))
            return
        if p.get("threadId") != session:
            return
        if method == "thread/settings/updated" and p["threadSettings"]["model"] != model:
            raise PyramidError("Codex changed the worker model during the turn")
        if method == "model/rerouted":
            raise PyramidError(f"Codex rerouted {model} to {p.get('toModel')}")
        if method in ("item/completed", "turn/completed"):
            events.append((method, p))

    started = stream.rpc("turn/start", {"threadId": session, "model": model,
                         "input": [{"type": "text", "text": prompt}]}, observe)
    turn = started["turn"]["id"]
    answer = None
    measured = None
    index = 0
    while True:
        while index < len(events):
            method, p = events[index]
            index += 1
            if method == "thread/tokenUsage/updated" and p.get("turnId") == turn:
                # This fresh thread runs exactly one turn. Updates replace its cumulative total.
                measured = p["counts"]
            elif method == "item/completed" and p.get("turnId") == turn:
                item = p["item"]
                if item["type"] == "agentMessage":
                    answer = item["text"]
                elif item["type"] not in ("reasoning", "userMessage", "plan", "contextCompaction"):
                    raise PyramidError(f"Unexpected worker item: {item['type']}")
            elif method == "turn/completed" and p["turn"]["id"] == turn:
                if p["turn"]["status"] != "completed" or not answer:
                    raise PyramidError(f"Codex turn did not complete with output: {p['turn'].get('error')}")
                if measured and all(isinstance(v, str) and v for v in (session, turn)):
                    usage.update(measured)
                return answer, {"session": session, "turn": turn, "requested": model, "effective": thread["model"]}
        msg = stream.receive()
        if "method" in msg and "id" in msg:
            raise PyramidError("Unexpected interactive request from Codex worker")
        if "method" in msg:
            observe(msg)


def _claude_turn(stream, model, prompt, resolved):
    stream.send({"type": "user", "message": {"role": "user", "content": prompt},
                 "parent_tool_use_id": None, "session_id": ""})
    session = effective = None
    observed = set()
    while True:
        msg = stream.receive()
        kind, subtype = msg.get("type"), msg.get("subtype")
        if kind == "system" and subtype == "init":
            effective = msg["model"].removesuffix("[1m]")
            session = msg["session_id"]
            if effective != resolved.removesuffix("[1m]"):
                raise PyramidError(f"Claude selected {effective} instead of {resolved}")
        elif kind == "system" and subtype in ("model_refusal_fallback", "model_fallback"):
            raise PyramidError("Claude reported a model fallback")
        elif kind == "assistant":
            if not session or msg.get("session_id") != session:
                raise PyramidError("Claude assistant message belongs to an unexpected session")
            if any(c.get("type") == "tool_use" for c in msg["message"]["content"]):
                raise PyramidError("Unexpected tool call from Claude worker")
            observed.add(msg["message"]["model"].removesuffix("[1m]"))
        elif kind == "control_request":
            raise PyramidError("Unexpected interactive request from Claude worker")
        elif kind == "result":
            if subtype != "success" or msg.get("is_error"):
                raise PyramidError("Claude did not complete successfully: " + str(msg.get("result", subtype))[:400])
            if not session or msg.get("session_id") != session or not effective or observed != {effective}:
                raise PyramidError(f"Claude assistant model did not match the initialized session model {effective}")
            return msg["result"], {"session": session, "turn": msg["uuid"], "requested": model, "effective": effective}


def available_models(host, cwd):
    with connection(host, cwd) as stream:
        return catalog(stream, host)


def run_worker(selection, prompt, cwd):
    host, model = selection["host"], selection["model"]
    check_size(host, prompt)
    with connection(host, cwd, model) as stream:
        entry = next((m for m in catalog(stream, host) if m["value"] == model), None)
        if entry is None:
            raise PyramidError(f"Selected {host} model is unavailable: {model}")
        stream.deadline = time.monotonic() + 1200
        if host == "codex":
            return _codex_turn(stream, model, prompt, cwd)
        if entry.get("resolved") != selection["resolved"]:
            raise PyramidError(f"The Claude picker value {model} now resolves to a different model")
        return _claude_turn(stream, model, prompt, selection["resolved"])
