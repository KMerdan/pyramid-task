"""Byte-preserving independent archive members and bounded reads."""
from __future__ import annotations

from base64 import b64encode
import hashlib
import io
import os
from pathlib import Path
import re
import stat
import tempfile
import unicodedata
import zipfile

from pyramid_files import _file_sha256
from pyramid_local import fingerprint, instance, read_local, sync_dir
from pyramid_storage_plan import LOCAL, MAX_BYTES, MAX_FILES, archive_id, ensure, pin, space

MAX_MANIFEST = 64 << 20
MAX_INLINE = 1 << 20


def package(root, name):
    folder = root / LOCAL / "packs" / archive_id(name)
    ensure(folder.resolve() == folder, "Indirect package path")
    return folder


def validate_entries(entries):
    ensure(isinstance(entries, list) and 0 < len(entries) <= MAX_FILES, "Invalid member count")
    total, seen, directories = 0, set(), {""}
    for row in entries:
        ensure(isinstance(row, dict) and row.keys() == {"path", "size", "mode", "directory", "sha256"},
               "Invalid member")
        rel = row["path"]
        ensure(isinstance(rel, str) and len(rel.encode()) <= 4096 and "\\" not in rel and ":" not in rel
               and all(ord(c) >= 32 for c in rel)
               and all(s not in ("", ".", "..") and not s.endswith((" ", ".")) for s in rel.split("/"))
               and not rel.startswith((".pyramid/local-v1", ".pyramid/resource-claims.json",
                                      ".pyramid/archives/", ".git/")), "Unsafe member path")
        key = unicodedata.normalize("NFC", rel).casefold()
        ensure(key not in seen and rel.rpartition("/")[0] in directories,
               "Duplicate or unparented member")
        seen.add(key)
        ensure(type(row["mode"]) is int and 0 <= row["mode"] <= 0o777
               and type(row["size"]) is int and row["size"] >= 0
               and type(row["directory"]) is bool, "Invalid member metadata")
        if row["directory"]:
            ensure(row["sha256"] is None and row["size"] == 0, "Invalid directory")
            directories.add(rel)
        else:
            ensure(isinstance(row["sha256"], str) and re.fullmatch("[0-9a-f]{64}", row["sha256"]),
                   "Invalid file hash")
        total += row["size"]
        ensure(total <= MAX_BYTES, "Expansion exceeds budget")
    return total


def encode(source, path, entries, checkpoint):
    validate_entries(entries)
    with path.open("xb") as stream:
        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as z:
            for item in entries:
                checkpoint()
                if item["directory"]:
                    continue
                info = zipfile.ZipInfo(item["path"])
                info.compress_type = zipfile.ZIP_DEFLATED
                info.create_system = 3
                info.external_attr = (stat.S_IFREG | item["mode"]) << 16
                with (source / item["path"]).open("rb") as src, z.open(info, "w", force_zip64=True) as dst:
                    remaining = item["size"]
                    while remaining:
                        chunk = src.read(min(1 << 20, remaining))
                        ensure(chunk, "Source shortened")
                        dst.write(chunk)
                        remaining -= len(chunk)
                    ensure(not src.read(1), "Source grew")
        stream.flush()
        os.fsync(stream.fileno())


def metadata(root, name, folder=None):
    folder = folder or package(root, name)
    entry = read_local(folder / "catalog.json")
    manifest = read_local(folder / "manifest.json", MAX_MANIFEST)
    ensure(entry["schema"] == "pyramid-pack-catalog-v1" and entry["instance"] == instance(root)
           and entry["manifest_sha256"] == fingerprint(manifest)
           and manifest["schema"] == "pyramid-pack-manifest-v1"
           and entry["archive_id"] == manifest["archive"]["archive_id"] == name
           and manifest["archive"]["previous_status"] == "completed"
           and manifest["source_sha256"] == fingerprint(manifest["members"]), "Invalid package binding")
    validate_entries(manifest["members"])
    return entry, manifest


def contents(root, name, *, folder=None, destination=None, member=None, sink=None,
             checkpoint=lambda: None):
    """Verify the complete ZIP or stream just one member against the external manifest."""
    folder = folder or package(root, name)
    catalog, manifest = metadata(root, name, folder)
    entries = manifest["members"]
    path = folder / "members.zip"
    ensure(path.is_file() and not path.is_symlink() and path.stat().st_size == catalog["bytes"],
           "Missing or truncated package")
    if member is None:
        ensure(_file_sha256(path) == catalog["sha256"], "Damaged package")
    if destination is not None:
        ensure(not destination.exists() and space(destination.parent, entries)["shortfall"] == 0,
               "Insufficient staging space")
        destination.mkdir(mode=0o700)
    expected = {item["path"]: item for item in entries if not item["directory"]}
    ensure(member is None or member in expected, "Unknown member")
    with zipfile.ZipFile(path) as archive:
        infos = archive.infolist()
        ensure(len(infos) == len(expected) and {x.filename for x in infos} == expected.keys(),
               "Unexpected archive contents")
        for info in infos:
            item = expected[info.filename]
            ensure(info.orig_filename == info.filename and not (info.flag_bits & 1)
                   and info.file_size == item["size"] and info.compress_type == zipfile.ZIP_DEFLATED
                   and info.external_attr >> 16 == (stat.S_IFREG | item["mode"]),
                   "Unsafe member metadata")
        for item in entries:
            rel = item["path"]
            if member is not None and member != rel:
                continue
            checkpoint()
            target = destination / rel if destination else None
            if item["directory"]:
                if target:
                    target.mkdir(mode=0o700)
                continue
            checksum, count = hashlib.sha256(), 0
            stream = target.open("xb") if target else sink
            try:
                with archive.open(rel) as src:
                    for data in iter(lambda: src.read(1 << 20), b""):
                        count += len(data)
                        ensure(count <= item["size"], "Oversize member")
                        checksum.update(data)
                        if stream is not None:
                            stream.write(data)
                ensure(count == item["size"] and checksum.hexdigest() == item["sha256"],
                       "Member checksum mismatch")
                if target:
                    os.fchmod(stream.fileno(), item["mode"])
                    stream.flush()
                    os.fsync(stream.fileno())
            finally:
                if target:
                    stream.close()
    if destination:
        for item in reversed(entries):
            if item["directory"]:
                subdir = destination / item["path"]
                subdir.chmod(item["mode"])
                sync_dir(subdir)
        sync_dir(destination)
    return manifest


def read_or_verify(root, name, member=None, output=None):
    with pin(root), pin(root / ".pyramid", wait=True):
        if member is None:
            manifest = contents(root, name)
            return dict(status="verified", archive_id=name, members=len(manifest["members"]))
        _, meta = metadata(root, name)
        item = next((r for r in meta["members"] if r["path"] == member and not r["directory"]), None)
        ensure(item, "Unknown member")
        result = dict(status="verified", archive_id=name, member=member, sha256=item["sha256"])
        if output:
            dest = Path(output).expanduser().resolve()
            ensure(not dest.exists() and not dest.is_relative_to(root) and dest.parent.is_dir()
                   and space(dest.parent, [item])["shortfall"] == 0,
                   "Use a new file outside the project")
            with tempfile.NamedTemporaryFile(dir=dest.parent) as stream:
                contents(root, name, member=member, sink=stream)
                stream.flush()
                os.fsync(stream.fileno())
                os.link(stream.name, dest)
                sync_dir(dest.parent)
            return result
        ensure(item["size"] <= MAX_INLINE, "Use --output for large members")
        data = io.BytesIO()
        contents(root, name, member=member, sink=data)
        return {**result, "base64": b64encode(data.getvalue()).decode("ascii")}
