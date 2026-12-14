"""Optional Docker host. The coordinator runtime never imports this module."""
from __future__ import annotations

from dataclasses import dataclass
import json
import re
import subprocess
import uuid

from pyramid_errors import PyramidError
from pyramid_local import fingerprint
from pyramid_resource_contract import digest, require, token
from pyramid_resources import command, host_teardown

KINDS = {"container", "network", "image", "volume"}
LABEL = "io.pyramid.resource"


@dataclass(frozen=True)
class Binding:
    """Private host record. Persist in the host trust store, outside the projection."""
    engine: str
    kind: str
    native_id: str
    tag: str | None = None
    distribution_digest: str | None = None
    rebuild: str | None = None

    @property
    def identity(self):
        return fingerprint(["docker", self.engine, self.kind, self.native_id])


class DockerCLI:
    """Pin one approved context and engine. Query only selected objects."""
    def __init__(self, context, approved_engine):
        require(context and approved_engine, "An approved engine and context are required")
        self.context = token(context)
        self.approved = approved_engine

    def _call(self, *args):
        try:
            result = subprocess.run(["docker", "--context", self.context, *args],
                                    capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError) as error:
            raise PyramidError("Docker unavailable") from error
        require(result.returncode == 0, "Docker observation unavailable")
        return result.stdout.strip()

    def engine(self):
        actual = self._call("info", "--format", "{{.ID}}")
        require(actual and actual == self.approved, "Unexpected engine")
        return actual

    def inspect(self, kind, native_id):
        self.engine()
        require(kind in KINDS and native_id and not native_id.startswith("-"))
        data = json.loads(self._call(kind, "inspect", native_id))[0]
        refs = []
        if kind == "container":
            require(isinstance((data.get("State") or {}).get("Running"), bool), "Missing state")
        if kind == "network":
            require(isinstance(data.get("Containers"), dict), "Missing network references")
        if kind == "image":
            refs = self._call("container", "ls", "--all", "--quiet", "--filter",
                              "ancestor=" + native_id).splitlines()
        elif kind == "network":
            refs = list(data.get("Containers") or {})
        labels = (data.get("Config") or {}).get("Labels") or data.get("Labels") or {}
        return dict(native_id=data.get("Id", data.get("Name")), kind=kind,
                    label=labels.get(LABEL), references=refs,
                    running=(data.get("State") or {}).get("Running", False),
                    tags=data.get("RepoTags") or [], digests=data.get("RepoDigests") or [])

    def remove(self, binding):
        require(self.engine() == binding.engine and binding.kind in ("container", "image", "network"))
        target = binding.tag if binding.kind == "image" else binding.native_id
        require(target and not target.startswith("-"))
        self._call(binding.kind, "rm", target)

    def outcome(self, binding, rid):
        require(self.engine() == binding.engine)
        args = ["ls", "--quiet", "--no-trunc", "--filter"]
        if binding.kind == "container":
            ids = self._call("container", *args, "id=" + binding.native_id, "--all")
        elif binding.kind == "network":
            ids = self._call("network", *args, "id=" + binding.native_id)
        else:
            # A failed inspect alone is never proof of absence.
            tags = self._call("image", "ls", "--no-trunc", "--quiet", "--filter",
                              "reference=" + binding.tag)
            if tags:
                return "still-referenced"
            ids = self._call("image", "ls", "--all", "--no-trunc", "--quiet",
                             "--filter", "label=" + LABEL + "=" + token(rid))
            if binding.native_id in ids.splitlines():
                return "untagged"
            return "removed"
        return "still-referenced" if ids else "removed"


def request(root, action, actor, rid, guard, **values):
    return command(root, action, dict(operation_id=uuid.uuid4().hex, actor=actor,
                                     expected=guard, resource_id=rid, values=values))


def reserve(root, actor, rid, kind, guard, *, scope, ownership, recovery,
            task=None, execution=None, rebuild=None):
    require(kind in KINDS, "Unsupported Docker kind")
    if kind == "volume":
        require(recovery in ("unique", "unknown"), "Protect volume data")
    if recovery == "rebuild":
        digest(rebuild)
    return request(root, "register", actor, rid, guard, kind="docker." + kind,
                   ownership=ownership, recovery=recovery, scope=scope, task=task,
                   execution=execution, reason="environment", evidence=rebuild)


def live(engine, binding):
    require(engine.engine() == binding.engine and binding.kind in KINDS, "Changed Docker engine")
    if binding.kind == "volume":
        # A volume name cannot identify a recreated volume. Always protect it.
        raise PyramidError("Persistent volume requires separate owner review")
    require(re.fullmatch(r"(?:sha256:)?[0-9a-f]{64}", binding.native_id), "Full ID required")
    data = engine.inspect(binding.kind, binding.native_id)
    require(data["native_id"] == binding.native_id and data["kind"] == binding.kind,
            "Mismatched Docker identity")
    return data


def hold(root, actor, rid, guard, engine, binding):
    data = live(engine, binding)
    result = command(root, "inspect")
    require(result["status"] == "current" and result["expected"] == guard, "Changed registration")
    item = next((r for r in result["claims"]["resources"] if r["id"] == rid), None)
    require(item and item["kind"] == "docker." + binding.kind, "Changed Docker kind")
    if item["ownership"].startswith("created-"):
        require(data["label"] == rid, "Creation label mismatch")
    return request(root, "hold", actor, rid, guard, identity=binding.identity)


def retire(root, actor, rid, expected, engine, binding, *, exclusive, authorized,
           proof, rebuild_verified=False):
    """Require operator-controlled exclusion for the entire check/action/receipt."""
    require(exclusive is True, "Native exclusion unavailable")
    digest(proof)

    def remove(item):
        data = live(engine, binding)
        require(item["kind"] == "docker." + binding.kind and data["label"] == rid,
                "Ownership mismatch")
        require(not data["references"] and data["running"] is False, "Still referenced")
        if binding.kind == "image":
            require(item["scope"] == "task" and item["recovery"] == "rebuild"
                    and rebuild_verified is True and item["evidence"] == digest(binding.rebuild),
                    "Unverified rebuild inputs")
            require(binding.tag and data["tags"] == [binding.tag], "Other or changed image tags")
            require(data["digests"] == ([binding.distribution_digest]
                                       if binding.distribution_digest else []),
                    "Distribution references changed")
        else:
            require(binding.kind in ("container", "network") and item["recovery"] == "disposable",
                    "Persistent environment")
        engine.remove(binding)
        status = engine.outcome(binding, rid)
        require(status == "removed", "Docker outcome requires review: " + status)
        return dict(absent=True, identity=binding.identity, evidence=fingerprint([status, proof]))

    return host_teardown(root, rid=rid, actor=actor, expected=expected, identity=binding.identity,
                         authorization=authorized, handoff=True, check_and_remove=remove)
