"""Pyramid-owned files, atomic replacements, supported-format locks and clock adapters.

No command/facade import. This is the existing per-file publication protocol;
it neither invents a transaction engine nor provides history durability.
"""
from __future__ import annotations
import hashlib
import json
import os
import tempfile
import uuid
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from pyramid_errors import PyramidError
from pyramid_assurance_contracts import PROJECT_FORMAT_VERSION
try:
    import fcntl
except ImportError:  # pragma: no cover - existing Windows fallback
    fcntl = None

UNSUPPORTED_LEGACY_PROJECT = (
    "Unsupported legacy Pyramid project: .pyramid/project.json is missing. "
    "This runtime requires project format V3 and no longer provides V2/V2.1 migration. "
    "Preserve the existing data; if this is a damaged V3 project, restore its original "
    "manifest from backup rather than creating a replacement."
)

def utc_now(*, clock=datetime) -> str:
    return clock.now(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_time(value: str | None, *, clock=datetime) -> datetime | None:
    if not value:
        return None
    try:
        return clock.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_json(text: str) -> Any:
    """Refuse half a character. JSON can contain one, but no saved file and no digest can."""
    data = json.loads(text)
    if "\\ud" in text or "\\uD" in text:  # An escape can name it.
        text = json.dumps(data, ensure_ascii=False)
    text.encode("utf-8")
    return data


def nested_too_deeply(value: Any, limit: int = 100) -> bool:
    """Python reads lists and objects some hundred levels deeper than it can copy or save them. No result needs that."""
    level = [value]
    for _ in range(limit):
        level = [item for value in level for item in
                 (value.values() if isinstance(value, dict) else value if isinstance(value, list) else ())]
        if not level:
            return False
    return True


def load_json(path: Path) -> dict[str, Any]:
    try:
        data = parse_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise PyramidError(f"Missing file: {path}") from exc
    except (ValueError, RecursionError) as exc:  # Also invalid UTF-8 and numbers beyond the digit limit.
        raise PyramidError(f"Invalid JSON in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise PyramidError(f"Expected a JSON object in {path}")
    return data


def present(path: Path) -> bool:
    """Since Python 3.14 `exists` also says no when nobody can tell. This raises the error."""
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def listed(folder: Path, suffix: str = "") -> list[Path]:
    """The files of a folder that can be missing. `glob` also finds nothing in one that cannot be read."""
    try:
        return [folder / name for name in sorted(os.listdir(folder)) if name.endswith(suffix)]
    except FileNotFoundError:
        return []


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False, sort_keys=False)
            handle.write("\n")
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise


def project_paths(project: str | Path) -> dict[str, Path]:
    root = Path(project).expanduser().resolve()
    meta = root / ".pyramid"
    return {
        "root": root,
        "meta": meta,
        "plan": meta / "plan.json",
        "state": meta / "state.json",
        "project": meta / "project.json",
        "head": meta / "head.json",
        "baseline": meta / "baseline.json",
        "assurance": meta / "assurance.json",
        "graph": meta / "graph.json",
        "ready": meta / "ready.json",
        "events": meta / "events",
        "handoffs": meta / "handoffs",
        "reports": meta / "reports",
        "dossiers": meta / "dossiers",
        "archives": meta / "archives",
        "history": meta / "history",
        "history_index": meta / "history" / "index.json",
        "lock": meta / "lock",
        "reselection": meta / "model-runs/reselection.pending.json",
        "docs": root / "docs" / "tasks",
        "html": meta / "pyramid.html",
    }


def require_supported_project(paths: dict[str, Path]) -> None:
    """Reject unsupported current/archive formats before any filesystem mutation."""
    if not paths["plan"].exists():
        return
    if not paths["project"].exists():
        raise PyramidError(UNSUPPORTED_LEGACY_PROJECT)
    manifest = load_json(paths["project"])
    if manifest.get("format_version") != PROJECT_FORMAT_VERSION:
        raise PyramidError(f"Unsupported Pyramid project format; this runtime requires V{PROJECT_FORMAT_VERSION}")


def _check_locked_project(paths: dict[str, Path]) -> None:
    if (paths["meta"] / "local-v1/switch.json").exists():
        raise PyramidError("Incomplete storage transaction. Run storage recover")
    require_supported_project(paths)


@contextmanager
def project_lock(paths: dict[str, Path], *, recovery=False):
    # Existing lock files let us wait for an in-progress V3 reset/restore before
    # checking its manifest. Reject lock-less legacy data without creating files.
    if not recovery and not paths["lock"].exists():
        require_supported_project(paths)
    paths["meta"].mkdir(parents=True, exist_ok=True)
    with paths["lock"].open("a+", encoding="utf-8") as handle:
        if fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            if not recovery:
                if present(paths["meta"] / "rule-publication.pending.json"):
                    from pyramid_rule_transaction import recover_locked
                    recover_locked(paths)
                _check_locked_project(paths)
                if paths["reselection"].exists():
                    from pyramid_reselect_transaction import recover_locked
                    recover_locked(paths)
            yield
        finally:
            if fcntl is not None:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def require_no_reselection(paths):
    """For readers that never lock, wait or write. A damaged marker is unfinished too.

    A denied read raises. Since Python 3.14 pathlib would answer False for it.
    """
    if present(paths["meta"] / "rule-publication.pending.json"):
        raise PyramidError("Interrupted project rule publication. Run validate to recover it.")
    try:
        os.lstat(paths["reselection"])
    except (FileNotFoundError, NotADirectoryError):
        return
    raise PyramidError("Unfinished model change. Run validate to recover it")


def recover_reselection(paths):
    """A reader seeing a pending write waits for its writer or recovers on lock acquisition."""
    if paths["reselection"].exists() or present(paths["meta"] / "rule-publication.pending.json"):
        with project_lock(paths):
            pass


def history_access_error(error: OSError) -> PyramidError:
    if isinstance(error, (FileNotFoundError, NotADirectoryError)):
        return PyramidError("Missing or moved Pyramid project. Check --project and retry at the current root.")
    return PyramidError(f"Cannot read history ({error.strerror or type(error).__name__}). "
                        "Check --project and access permissions.")


def _check_history_directories(history: Path) -> None:
    # Path.exists and glob can hide permission failures as missing ledger files.
    for folder in (history, history / "records"):
        try:
            folder.stat()
        except FileNotFoundError:
            break
        if not os.access(folder, os.R_OK | os.X_OK):
            raise PyramidError("Cannot read history. Check --project and directory permissions.")


@contextmanager
def history_read(project: str | Path):
    """Share the writer's lock without creating it, including on a moved checkout."""
    try:
        paths = project_paths(project)
        meta = paths["meta"].stat()
        try:
            lock = paths["lock"].open("rb")
        except FileNotFoundError:
            # V3 copies can omit the lock. A first writer creates it before publishing.
            lock = nullcontext()
        with lock as handle:
            if handle is not None and fcntl is not None:
                fcntl.flock(handle.fileno(), fcntl.LOCK_SH)

            def check_location():
                if handle is None:
                    same_lock = not paths["lock"].exists()
                else:
                    same_lock = os.path.samestat(os.fstat(handle.fileno()), paths["lock"].stat())
                if not same_lock or not os.path.samestat(meta, paths["meta"].stat()):
                    raise PyramidError("Project changed during history read. Check --project and retry.")

            check_location()
            try:
                _check_locked_project(paths)
                if paths["reselection"].exists():
                    raise PyramidError("Pending model change. Run validate with the same --project to recover, then retry history.")
                _check_history_directories(paths["history"])
                if not paths["plan"].exists() and not paths["history"].exists():
                    raise PyramidError("No Pyramid plan or history at --project. Check the project root.")
                yield paths
            finally:
                check_location()
    except OSError as error:
        raise history_access_error(error) from error


def write_projection_text(path: Path, content: str) -> bool:
    """Skip identical generated bytes, never skip computing current truth."""
    encoded = content.encode('utf-8')
    if path.is_file() and path.read_bytes() == encoded:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f'.{path.name}.', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(encoded)
        os.replace(temp_name, path)
    except Exception:
        Path(temp_name).unlink(missing_ok=True)
        raise
    return True


def write_projection_json(path: Path, data: Any, *, writer=write_projection_text) -> bool:
    return writer(path, json.dumps(data, indent=2, ensure_ascii=False) + '\n')


def _event_id(*, clock=datetime) -> str:
    stamp = clock.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return f"EVENT-{stamp}-{uuid.uuid4().hex[:8].upper()}"


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _handoff_identifier(nid: str, *, clock=datetime) -> str:
    stamp = clock.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return f"HANDOFF-{nid}-{stamp}-{uuid.uuid4().hex[:8].upper()}"
