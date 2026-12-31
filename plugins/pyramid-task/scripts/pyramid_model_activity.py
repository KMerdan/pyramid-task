"""Private, best-effort stage attempts. Neither routing nor proof depends on this store."""
from __future__ import annotations

import os
import re
import secrets
import sqlite3
import stat
from contextlib import closing
from functools import wraps

from pyramid_errors import PyramidError
from pyramid_files import load_json, utc_now
from pyramid_model_policy import OPERATIONS, ROLES
from pyramid_state import canonical_sha256
from pyramid_usage import collection_enabled, usage_path
from pyramid_worker_usage import FIELDS, SCAN_LIMIT, SOURCE, capture_usage, valid_counts

LIMIT = 50
REFERENCE = "pyramid-attempt-ref-v1"
_HEX = re.compile("[a-f0-9]{64}")
_ERRORS = (OSError, sqlite3.Error, ValueError, RuntimeError, OverflowError)
_ACCEPTED = {
    "plan.created": "plan", "plan.replanned": "replan", "task.expanded": "expand",
    "task.implemented": "work", "audit.pass": "audit", "audit.fail": "audit", "audit.pending": "audit",
}


def _scope(root):
    # A copy or replacement at this path must not inherit another checkout's attempts.
    info = root.stat()
    return canonical_sha256(["worktree", str(root), info.st_dev, info.st_ino])


def _plan(scope, plan_id):
    return canonical_sha256(["plan", scope, plan_id]) if plan_id else None


def _result(scope, receipt):
    return canonical_sha256(["result", scope, receipt["binding"], receipt["output_sha256"]])


def _path(create):
    path = usage_path().with_name("model-activity.sqlite3")
    if create:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
    try:
        info = path.lstat()
    except FileNotFoundError:
        if not create:
            return None
        raise
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Unsafe activity store")
    if info.st_size:
        # SQLite header bytes 18 and 19 are the file write/read versions.
        # A WAL database can create -wal and -shm even in mode=ro. This store
        # only uses the rollback journal, so reject other formats before opening.
        with path.open("rb") as data:
            if data.read(20)[18:20] != b"\x01\x01":
                raise ValueError("Unsupported activity journal")
    return path


def _store(row):
    # Commit before dispatch, release the database for the duration of the call.
    # Repeating an update after an uncertain write never increments a counter.
    with closing(sqlite3.connect(_path(True), timeout=0.1)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            db.execute("""CREATE TABLE attempts (
                attempt_id TEXT PRIMARY KEY, scope TEXT, plan_ref TEXT, operation TEXT, role TEXT,
                kind TEXT, parent_attempt_id TEXT, started_at TEXT, status TEXT, result_ref TEXT,
                receipt_ref TEXT, input INTEGER, output INTEGER)""")
            db.execute("CREATE INDEX by_plan ON attempts(scope, plan_ref)")
            db.execute("PRAGMA user_version=1")
        elif version != 1:
            raise ValueError("Unknown activity version")
        db.execute("""INSERT INTO attempts VALUES (
            :attempt_id, :scope, :plan_ref, :operation, :role, :kind, :parent_attempt_id,
            :started_at, :status, :result_ref, :receipt_ref, :input, :output)
            ON CONFLICT(attempt_id) DO UPDATE SET plan_ref=excluded.plan_ref,
                status=excluded.status, result_ref=excluded.result_ref,
                receipt_ref=excluded.receipt_ref, output=excluded.output""", row)
        if "total_tokens" in row:
            # Keep the v1 attempts columns intact for older writers. Publication can
            # save one attempt repeatedly, but never adds another measured turn.
            db.execute("""CREATE TABLE IF NOT EXISTS codex_usage (
                attempt_id TEXT PRIMARY KEY, input_tokens INTEGER NOT NULL, cached_input_tokens INTEGER NOT NULL,
                output_tokens INTEGER NOT NULL, reasoning_output_tokens INTEGER NOT NULL, total_tokens INTEGER NOT NULL)""")
            db.execute("""INSERT INTO codex_usage VALUES (:attempt_id, :input_tokens, :cached_input_tokens,
                :output_tokens, :reasoning_output_tokens, :total_tokens) ON CONFLICT(attempt_id) DO NOTHING""", row)


def _estimate(text):
    return (len(text.encode("utf-8")) + 3) // 4 if isinstance(text, str) else None


class Attempts:
    """One chain per dispatch. Only explicit in-process retries have a parent."""

    def __init__(self, worker, operation):
        self.worker = worker
        self.operation = operation
        self.rows = []
        self.current = None
        self.saved = False

    def __enter__(self):
        return self

    def __exit__(self, error, *_):
        if error is not None and self.current is not None:
            self.current["status"] = "failed"
            self._save(self.current)

    @staticmethod
    def _save(row):
        try:
            _store(row)
            return True
        except _ERRORS:
            return False

    def __call__(self, selection, prompt, project, *, kind="request"):
        self.current = None
        if not collection_enabled():
            return self.worker(selection, prompt, project)
        try:
            scope = _scope(project)
            estimates = os.environ.get("PYRAMID_TEXT_ESTIMATES", "").lower() in ("on", "1", "true")
            row = dict(scope=scope, plan_ref=_plan(scope, selection.get("plan_id")),
                       operation=self.operation, role=selection["role"], kind=kind,
                       attempt_id=secrets.token_hex(32), started_at=utc_now(), status="started",
                       parent_attempt_id=self.rows[-1]["attempt_id"] if self.rows else None,
                       result_ref=None, receipt_ref=None, input=_estimate(prompt) if estimates else None, output=None)
        except _ERRORS:
            # Lost identity must not accidentally attribute this call to its parent.
            return self.worker(selection, prompt, project)
        self.current = row
        self.rows.append(row)
        self.saved = self._save(row)
        # Never catch a worker exception as a storage failure or dispatch it twice.
        with capture_usage() as measured:
            text, observation = self.worker(selection, prompt, project)
        row.update(measured)
        row["status"] = "returned"
        if estimates:
            try:
                row["output"] = _estimate(text)
            except UnicodeError:
                pass
        self.saved = self._save(row) or self.saved
        return text, observation

    def reference(self):
        if self.current is not None and self.saved:
            return {"schema": REFERENCE, "attempt_id": self.current["attempt_id"]}

    def published(self, receipt):
        if self.current is None:
            return
        try:
            # The plan ID is unknown until initial planning yields a validated candidate.
            scope = self.current["scope"]
            plan = _plan(scope, receipt["binding"]["plan_id"])
            self.current.update(status="published", result_ref=_result(scope, receipt),
                                receipt_ref=canonical_sha256(receipt))
            for row in self.rows:
                row["plan_ref"] = plan
                self._save(row)
        except _ERRORS:
            pass


def observe_dispatch(dispatch):
    """Observe existing dispatch boundaries, including validation and publication failures."""
    @wraps(dispatch)
    def observed(paths, operation, *args, worker, **kwargs):
        with Attempts(worker, operation) as attempts:
            result = dispatch(paths, operation, *args, worker=attempts, **kwargs)
        if "model_run" in result:
            attempts.published(result["model_run"])
        return result
    return observed


def _hex(value):
    return isinstance(value, str) and bool(_HEX.fullmatch(value))


def _attempt(row):
    """Project only bounded values even if a local database is damaged."""
    allowed = OPERATIONS if row["plan_ref"] else ("plan", "assess")
    if (not _hex(row["attempt_id"]) or row["operation"] not in allowed or row["role"] not in ROLES
            or (row["plan_ref"] is None and (row["role"] != "plan" or row["status"] == "published"))
            or (row["operation"] == "assess" and row["kind"] != "request")
            or row["kind"] not in ("request", "context_retry", "repair")
            or row["status"] not in ("started", "failed", "returned", "published")
            or not isinstance(row["started_at"], str)
            or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:]{8}(?:\.[0-9]{1,6})?Z", row["started_at"])
            or any(row[k] is not None and not _hex(row[k])
                   for k in ("parent_attempt_id", "result_ref", "receipt_ref"))
            or any(row[k] is not None and (type(row[k]) is not int or row[k] < 0) for k in ("input", "output"))
            or (row["status"] == "published") != (row["result_ref"] is not None)
            or (row["status"] == "published") != (row["receipt_ref"] is not None)):
        return None
    estimate = (dict(method="utf8_bytes_div_4", input=row["input"], output=row["output"])
                if row["input"] is not None else None)
    return {**{k: row[k] for k in ("attempt_id", "operation", "role", "kind", "parent_attempt_id",
                                   "started_at", "status", "result_ref")},
            "provenance": "worker", "text_estimate": estimate}


def _read(scope, plan_ref):
    path = _path(False)
    if path is None:
        return {}, False, False, None
    attempts, partial, truncated = {}, False, False
    usage = dict.fromkeys(FIELDS, 0)
    turns = 0
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
        db.row_factory = sqlite3.Row
        if db.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise ValueError("Unknown activity version")
        measured = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='codex_usage'").fetchone()
        join = "LEFT JOIN codex_usage USING(attempt_id)" if measured else ""
        rows = db.execute(f"""SELECT * FROM attempts {join} WHERE scope=? AND plan_ref IS ?
                              ORDER BY attempts.rowid DESC LIMIT ?""", (scope, plan_ref, SCAN_LIMIT + 1))
        for i, row in enumerate(rows):
            if i == SCAN_LIMIT:
                partial = truncated = True
                break
            item = _attempt(row)
            if item is None or item["attempt_id"] in attempts:
                partial = True
                continue
            attempts[item["attempt_id"]] = (item, row["receipt_ref"])
            if measured and any(row[k] is not None for k in FIELDS):
                if item["status"] == "started" or not valid_counts(row):
                    partial = True
                    continue
                turns += 1
                for key in FIELDS:
                    usage[key] += row[key]
    return attempts, partial, truncated, dict(usage, source=SOURCE, turns=turns) if turns else None


def _accepted(receipt, scope, plan_id, attempts):
    binding = receipt.get("binding")
    if (receipt.get("schema") != "pyramid-model-run-v1" or not isinstance(binding, dict)
            or binding.get("plan_id") != plan_id or binding.get("operation") not in OPERATIONS
            or binding.get("role") not in ROLES or not _hex(receipt.get("output_sha256"))):
        return None
    result_ref = _result(scope, receipt)
    ref = receipt.get("attempt")
    linked = None
    if isinstance(ref, dict) and ref.get("schema") == REFERENCE and _hex(ref.get("attempt_id")):
        item, digest = attempts.get(ref["attempt_id"], (None, None))
        if (item and item["status"] == "published" and item["result_ref"] == result_ref
                and item["operation"] == binding["operation"] and item["role"] == binding["role"]
                and digest == canonical_sha256(receipt)):
            linked = item["attempt_id"]
    return dict(operation=binding["operation"], role=binding["role"], result_ref=result_ref,
                attempt_id=linked, provenance="linked" if linked else "unlinked")


def activity_summary(paths, plan, state):
    """Read the caller's validated plan and committed receipts. Never acquire a project lock."""
    scope = _scope(paths["root"])
    plan_id = plan["plan_id"] if plan else None
    plan_ref = _plan(scope, plan_id)
    unavailable = False
    try:
        attempts, partial, truncated, usage = _read(scope, plan_ref)
    except (*_ERRORS, IndexError):
        attempts, partial, truncated, unavailable, usage = {}, False, False, True, None
    results = {}
    if plan:
        try:
            for index, path in enumerate(paths["events"].glob("*.json")):
                if index >= SCAN_LIMIT:
                    partial = truncated = True
                    break
                if path.resolve() != path or not path.is_file() or path.stat().st_size > 4 * 1024 * 1024:
                    partial = True
                    continue
                event = load_json(path)
                if event.get("plan_id", plan_id) != plan_id or event["graph_version"] > state["graph_version"]:
                    partial = True
                    continue
                receipt = event["payload"].get("model_run")
                if receipt is None:
                    continue
                result = _accepted(receipt, scope, plan_id, attempts) if isinstance(receipt, dict) else None
                if result is None or _ACCEPTED.get(event.get("type")) != result["operation"]:
                    partial = True
                    continue
                key = result["result_ref"]
                if key in results and results[key] != result:
                    result.update(attempt_id=None, provenance="unlinked")
                    partial = True
                results[key] = result
        except (OSError, PyramidError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
            partial = True
    unlinked = sum(r["attempt_id"] is None for r in results.values())
    status = ("unavailable" if unavailable else "partial" if partial or unlinked
              else "available" if attempts or results else "empty")
    return dict(schema="pyramid-model-activity-v1", status=status, plan_ref=plan_ref,
                attempt_count=None if unavailable else len(attempts), result_count=len(results),
                unlinked_count=unlinked, truncated=truncated or max(len(attempts), len(results)) > LIMIT,
                attempts=[item for item, _ in attempts.values()][:LIMIT],
                results=[results[key] for key in sorted(results)[:LIMIT]],
                **({"worker_usage": usage} if usage else {}))
