"""Copy a complete versioned runtime outside the disposable plugin cache.

Also used verbatim as the standalone entry point. Load no plugin modules until
the pinned copy has been checked. This detects drift, not malicious local edits.
"""
import hashlib
import json
from pathlib import Path
import shutil
import sys


PARTS = ("scripts", "schemas", "references", "assets", "hosts", "skills", ".codex-plugin", ".claude-plugin")
SUFFIXES = {"scripts": {".py"}, "schemas": {".json"}, "references": {".md"},
            "hosts": {".py"}, "skills": {".md", ".yaml"}, "assets": {".json", ".html", ".js"},
            ".claude-plugin": {".json"}, ".codex-plugin": {".json"}}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def inventory(root):
    files = {}
    for name in PARTS:
        folder = root / name
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError(f"Incomplete pinned runtime component {name}")
        for path in sorted(folder.rglob("*")):
            if path.is_symlink():
                raise ValueError("Unexpected link in pinned runtime")
            if not path.is_file() or path.suffix not in SUFFIXES[name]:
                continue
            if name.startswith(".") and path.name != "plugin.json":
                continue
            files[path.relative_to(root).as_posix()] = digest(path.read_bytes())
    required = ("scripts/pyramid.py", "scripts/pyramid_runtime_pin.py", "schemas/audit-result.schema.json",
                "schemas/agent-result.schema.json", "references/automatic-check.md")
    if not all(key in files for key in required):
        raise ValueError("Incomplete pinned runtime")
    return files


def content_digest(files):
    return digest(json.dumps(files, sort_keys=True, separators=(",", ":")).encode())


def manifest(root, project, version, project_format, files):
    for host in (".codex-plugin", ".claude-plugin"):
        info = json.loads((root / host / "plugin.json").read_text(encoding="utf-8"))
        if info.get("name") != "pyramid-task" or info.get("version") != version:
            raise ValueError("Pinned runtime version mismatch")
    return {"schema": "pyramid-runtime-pin-v1", "runtime_version": version,
            "project_format": project_format, "project_sha256": digest(str(project).encode()),
            "content_sha256": content_digest(files)}


def check_project(project, project_format):
    path = project / ".pyramid" / "project.json"
    if path.exists() or (project / ".pyramid" / "plan.json").exists():
        if not path.is_file() or json.loads(path.read_text(encoding="utf-8")).get("format_version") != project_format:
            raise ValueError("Project format does not match pinned runtime")


def pin_runtime(project, directory):
    from pyramid_assurance_contracts import PROJECT_FORMAT_VERSION, RUNTIME_VERSION
    from pyramid_errors import PyramidError
    from pyramid_files import write_json
    source = Path(__file__).resolve().parents[1]
    target = Path(directory).expanduser().resolve()
    if target.is_relative_to(project) or target.is_relative_to(source) or target.exists():
        raise PyramidError("Choose a new pinned runtime directory outside the project and plugin")
    try:
        check_project(project, PROJECT_FORMAT_VERSION)
        files = inventory(source)
        expected = manifest(source, project, RUNTIME_VERSION, PROJECT_FORMAT_VERSION, files)
        target.mkdir(mode=0o700)
        root = target / "plugin"
        for name in files:
            dest = root / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / name, dest)
        if manifest(root, project, RUNTIME_VERSION, PROJECT_FORMAT_VERSION, inventory(root)) != expected:
            raise ValueError("Runtime changed during copy. Inspect the selected version.")
        write_json(target / "runtime.json", expected)
        # The entry point is published last. Never switch an existing pin.
        launcher = target / "pinned.py"
        shutil.copyfile(root / "scripts/pyramid_runtime_pin.py", launcher)
        return {**expected, "entry": str(launcher)}
    except (ValueError, AttributeError) as exc:
        raise PyramidError(f"Cannot prepare pinned runtime: {exc}") from exc


def launch():
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    root = folder / "plugin"
    try:
        saved = json.loads((folder / "runtime.json").read_text(encoding="utf-8"))
        if root.is_symlink():
            raise ValueError("Unexpected link in pinned runtime")
        files = inventory(root)
        if content_digest(files) != saved["content_sha256"]:
            raise ValueError("Pinned runtime files changed")
        sys.path.insert(0, str(root / "scripts"))
        import pyramid
        from pyramid_assurance_contracts import PROJECT_FORMAT_VERSION, RUNTIME_VERSION
        args = pyramid.build_parser().parse_args()
        if not getattr(args, "project", None):
            raise ValueError("Pinned runtime requires its original --project")
        project = Path(args.project).expanduser().resolve()
        if manifest(root, project, RUNTIME_VERSION, PROJECT_FORMAT_VERSION, files) != saved:
            raise ValueError("Pinned runtime identity or project mismatch")
        check_project(project, PROJECT_FORMAT_VERSION)
    except (OSError, KeyError, TypeError, ValueError, AttributeError, ImportError) as exc:
        print(json.dumps({"ok": False, "error": f"Pinned runtime unavailable: {exc}"}))
        return 2
    return pyramid.main()


if __name__ == "__main__":
    raise SystemExit(launch())
