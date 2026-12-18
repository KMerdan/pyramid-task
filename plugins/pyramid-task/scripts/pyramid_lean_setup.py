"""Local Lean discovery and explicit, per-user elan setup. Never execute a project toolchain file."""
import hashlib
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile

from pyramid_errors import PyramidError

TOOLCHAIN = "leanprover/lean4:v4.8.0"
ELAN = "v4.5.0"
# Official leanprover/elan release assets. Verify the archive before reading its single installer.
ASSETS = {
    "aarch64-apple-darwin": "168e74a381e01c4d6d322f04dc72ab08fec416cbfb3aaa7805f209231f61acf6",
    "x86_64-apple-darwin": "bc2d0b6e303237480fe03080469f758748775a3f84d84c979e6ecce0517f425e",
    "aarch64-unknown-linux-gnu": "bcbd317af7c5b6a14c55cbaa601045f4bd2513ec36ae38cc0764bd894e270695",
    "x86_64-unknown-linux-gnu": "797beeb1244d07a6887942f85b32b5c03339c5a69adbb24ffa6ca747eb6bd5e4",
    "x86_64-pc-windows-msvc": "299606d5465efeb44be5601366c4867e668ca0bad96cf3d4e25654f8e271853c",
}
SUFFIX = ".exe" if os.name == "nt" else ""
GUIDE = ("Select Install with permission (--lean on --install-lean), set up Lean 4 manually "
         "and retry, or skip this intent's checks with --lean off.")


def homes():
    home = Path.home()
    custom = Path(os.environ.get("ELAN_HOME") or home / ".elan").expanduser()
    if not custom.is_absolute():
        raise PyramidError("Use an absolute ELAN_HOME for Lean checks.")
    return custom, home / ".pyramid-task" / "elan"


def _which(name):
    # Exclude implicit cwd lookup on Windows and relative project-local PATH entries.
    for entry in os.get_exec_path():
        if Path(entry).is_absolute():
            path = Path(entry) / (name + SUFFIX)
            if path.is_file() and os.access(path, os.X_OK):
                return path
    return None


def _manager():
    standard, private = homes()
    for binary, home in [(_which("elan"), standard), *((h / "bin" / ("elan" + SUFFIX), h)
                                                       for h in (standard, private))]:
        if binary and binary.is_file():
            return binary, home
    return None


def _candidates():
    path = _which("lean")
    if path:
        # elan proxies can download a toolchain just by running --version.
        managers = [_which("elan"), path.with_name("elan" + SUFFIX)]
        if not any(m and m.is_file() and path.samefile(m) for m in managers):
            yield path
    for home in homes():
        bins = (home / "toolchains").glob("leanprover--lean4---*/bin/lean" + SUFFIX)
        yield from sorted(bins, reverse=True)


def _run(args, folder, timeout, env=None):
    try:
        result = subprocess.run(args, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, errors="replace", timeout=timeout, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PyramidError(f"Cannot run {Path(args[0]).name}: {exc}") from exc
    if result.returncode:
        raise PyramidError(f"{Path(args[0]).name} failed ({result.returncode}): {result.stdout[-400:]}")
    return result.stdout.strip()


def executable():
    failures = []
    with tempfile.TemporaryDirectory() as folder:
        probe = Path(folder, "Probe.lean")
        probe.write_text("example : ∀ a b : Bool, (a && b) = true → a = true := by decide\n#check Nat\n",
                         encoding="utf-8")
        for binary in _candidates():
            try:
                version = _run([str(binary), "--version"], folder, 10)
                if not re.search(r"Lean \(version 4\.", version):
                    raise PyramidError(f"Expected Lean 4, got {version[:120]}")
                if _run([str(binary), probe.name], folder, 30) != "Nat : Type":
                    raise PyramidError("The Lean 4 proof probe returned unexpected output.")
                return str(binary)
            except PyramidError as exc:
                failures.append(str(exc))
    reason = failures[0] if failures else ("elan has no usable Lean 4 toolchain" if _manager() else "Lean 4 not found")
    raise PyramidError(f"Lean unknown: {reason}. {GUIDE}")


def _asset():
    arch = platform.machine().lower()
    if arch in ("amd64", "x64"):
        arch = "x86_64"
    if arch == "arm64":
        arch = "aarch64"
    systems = {"Darwin": "apple-darwin", "Linux": "unknown-linux-gnu", "Windows": "pc-windows-msvc"}
    key = arch + "-" + systems.get(platform.system(), "")
    if key not in ASSETS:
        raise PyramidError("No pinned installer for this platform. Install Lean 4 manually or use --lean off.")
    return key


def _bootstrap(folder, env):
    key = _asset()
    ext = ".zip" if SUFFIX else ".tar.gz"
    url = f"https://github.com/leanprover/elan/releases/download/{ELAN}/elan-{key}{ext}"
    archive = Path(folder, "elan" + ext)
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read(32 * 1024 * 1024)
    if hashlib.sha256(data).hexdigest() != ASSETS[key]:
        raise PyramidError("elan installer checksum mismatch. Installation stopped.")
    archive.write_bytes(data)
    installer = Path(folder, "elan-init" + SUFFIX)
    if SUFFIX:
        with zipfile.ZipFile(archive) as package:
            installer.write_bytes(package.read(installer.name))
    else:
        with tarfile.open(archive) as package:
            with package.extractfile(installer.name) as binary:
                installer.write_bytes(binary.read())
        installer.chmod(0o700)
    _run([str(installer), "-y", "--no-modify-path", "--default-toolchain", "none"], folder, 90, env)


def install():
    manager = _manager()
    home = manager[1] if manager else homes()[1]
    env = dict(os.environ, ELAN_HOME=str(home))
    with tempfile.TemporaryDirectory() as folder:
        if not manager:
            try:
                _bootstrap(folder, env)
            except (OSError, ValueError, tarfile.TarError, zipfile.BadZipFile, KeyError) as exc:
                raise PyramidError(f"Cannot install elan: {exc}") from exc
        elan = manager[0] if manager else home / "bin" / ("elan" + SUFFIX)
        _run([str(elan), "toolchain", "install", TOOLCHAIN], folder, 900, env)


def choose(approved=False):
    """Only an explicit flag or a fresh interactive choice authorizes a download."""
    while True:
        try:
            executable()
            return True
        except PyramidError as exc:
            reason = str(exc)
        if not approved and not sys.stdin.isatty():
            raise PyramidError(reason)
        if not approved:
            print(reason, file=sys.stderr)
            print(f"Download {TOOLCHAIN} with elan (install elan privately if missing)? "
                  "[i] Install  [r] Retry after manual setup  [s] Skip Lean  [q] Cancel: ",
                  end="", file=sys.stderr, flush=True)
            action = sys.stdin.readline().strip().lower()
            if action == "s":
                return False
            if action == "r":
                continue
            if action != "i":
                raise PyramidError("Lean setup cancelled. No policy was written.")
        approved = False
        try:
            install()
        except (PyramidError, OSError) as exc:
            if not sys.stdin.isatty():
                raise PyramidError(f"Lean setup failed: {exc}. {GUIDE}") from exc
            print(f"Lean setup failed: {exc}", file=sys.stderr)
