"""Render the GitHub Pages entry point from the static template and plugin manifests."""
import argparse
import hashlib
import html
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PLUGIN = ROOT / "plugins/pyramid-task"
OUTPUT = ROOT / "docs/index.html"


def mesh(top, bottom, narrow, wide):
    """Project grid lines on the two visible faces of a square pyramid frustum."""
    def point(t, u):
        radius = narrow + t * (wide - narrow)
        x = 278 + u * radius
        y = top + t * (bottom - top) + .4 * radius * (1 - abs(u))
        return f"{x:.1f} {y:.1f}"

    paths = [f"M{point(0, i/12)}L{point(1, i/12)}" for i in range(-11, 12)]
    paths.extend(f"M{point(j/8, -1)}L{point(j/8, 0)}L{point(j/8, 1)}" for j in range(1, 8))
    return "".join(paths)


def localize(template):
    """Render Japanese without JS. The same plain text is used when switching languages."""
    copy = {lang: json.loads((HERE / f"{lang}.json").read_text(encoding="utf-8"))
            for lang in ("ja", "zh", "en")}
    ja = copy["ja"]
    for lang, entries in copy.items():
        if entries.keys() != ja.keys():
            raise ValueError(f"{lang} translation keys differ: {sorted(entries.keys() ^ ja.keys())}")
        if not all(isinstance(value, str) and value.strip() for value in entries.values()):
            raise ValueError(f"Empty or invalid translation in {lang}")

    def attribute(match):
        name = "aria-label" if match[1] == "label" else "alt"
        return f'{match[0]} {name}="{html.escape(ja[match[2]])}"'

    template = re.sub(r' data-(label|alt)="([\w.-]+)"', attribute, template)
    template = re.sub(r' data-t="([\w.-]+)"[^>]*>',
                      lambda m: m[0] + html.escape(ja[m[1]], quote=False), template)
    template = template.replace("{{description}}", html.escape(ja["task.intro"]))
    bundle = json.dumps(copy, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    return template.replace("{{translations}}", bundle)


def render():
    versions = {json.loads((PLUGIN / f".{host}-plugin/plugin.json").read_text(encoding="utf-8"))["version"]
                for host in ("claude", "codex")}
    if len(versions) != 1 or not re.fullmatch(r"\d+\.\d+\.\d+", version := versions.pop()):
        raise ValueError("Both manifests must name the same stable version")
    fixture = json.loads((HERE / "recovery.json").read_text(encoding="utf-8"))
    replay = json.dumps(fixture, ensure_ascii=False, indent=2).replace("<", r"\u003c")
    template = (HERE / "index.html").read_text(encoding="utf-8")
    for name, shape in (("cap", (34, 123, 0, 76)), ("middle", (184, 267, 76, 147)),
                        ("base", (328, 412, 147, 219))):
        template = template.replace("{{" + name + "_mesh}}", mesh(*shape))
    assets = hashlib.sha256()
    for name in ("page.css", "products.css", "pyramid.js", "page.js"):
        assets.update((OUTPUT.parent / "landing" / name).read_bytes())
    template = template.replace("{{assets}}", assets.hexdigest()[:12]).replace("{{version}}", version)
    return localize(template).replace("{{replay}}", replay)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Check that the published entry point matches the source")
    args = parser.parse_args()
    page = render()
    if args.check:
        if OUTPUT.read_text(encoding="utf-8") != page:
            raise SystemExit("Rebuild with python3 tools/landing/build.py")
    else:
        OUTPUT.write_text(page, encoding="utf-8")
