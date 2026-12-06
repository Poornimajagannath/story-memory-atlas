#!/usr/bin/env python3
"""Checks story-memory atlases enforce in code what used to live only in the skill.

Run from the repo root: python3 tests/check_atlas.py
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
import tempfile
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README_SHA256 = "15d9632a068ee43f01a703611c840aee093ebc5bb0c6826431ef399cddb81e2b"
EXAMPLE_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*-memory-atlas\.html$")
THEMATIC_IDS = {"parallels", "science", "themes", "domain", "motifs"}
THEMATIC_CLASSES = {"compare", "matrix", "science", "themes", "domain", "motifs"}
FONT_HOSTS = ("https://fonts.googleapis.com/", "https://fonts.gstatic.com/")

PRIVACY = (
    ("email", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("phone", re.compile(r"(?<!\d)(?:\+\d{1,3}[\s.-])?(?:\(\d{3}\)|\d{3})[\s.-]\d{3}[\s.-]\d{4}\b")),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("api-key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("slack-token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}")),
    ("date-of-birth", re.compile(r"\b(?:DOB|D\.O\.B\.|date of birth|born on)\b", re.I)),
    (
        "street-address",
        re.compile(
            r"\b\d{1,5}\s+(?:[A-Z][a-z]+\s+){1,3}"
            r"(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr|Court|Ct)\b"
        ),
    ),
    (
        "library-loan-link",
        re.compile(r"https?://[^\s\"']*(?:libbyapp\.com|overdrive\.com)[^\s\"']*", re.I),
    ),
)


class AtlasHTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.ids: set[str] = set()
        self.classes: set[str] = set()
        self.data_tabs: list[str] = []
        self.data_filters: list[str] = []
        self.data_types: list[str] = []
        self.data_correct: list[str] = []
        self.hrefs: list[str] = []
        self.script_srcs: list[str] = []
        self.scripts: list[str] = []
        self.styles: list[str] = []
        self.stylesheets: list[str] = []
        self.images: list[str] = []
        self.iframes: list[str] = []
        self.embeds: list[str] = []
        self.title = ""
        self._in_title = False
        self._in_script = False
        self._in_style = False
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {key: value or "" for key, value in attrs}
        if attr.get("id"):
            self.ids.add(attr["id"])
        if attr.get("class"):
            self.classes.update(attr["class"].split())
        if "data-tab" in attr:
            self.data_tabs.append(attr["data-tab"])
        if "data-filter" in attr:
            self.data_filters.append(attr["data-filter"])
        if "data-type" in attr:
            self.data_types.append(attr["data-type"])
        if "data-correct" in attr:
            self.data_correct.append(attr["data-correct"])
        if tag == "a" and attr.get("href"):
            self.hrefs.append(attr["href"])
        if tag == "script" and attr.get("src"):
            self.script_srcs.append(attr["src"])
        elif tag == "script":
            self._in_script = True
            self._buf = []
        if tag == "style":
            self._in_style = True
            self._buf = []
        if tag == "link" and "stylesheet" in attr.get("rel", "").lower():
            self.stylesheets.append(attr.get("href", ""))
        if tag == "img":
            self.images.append(attr.get("src", ""))
        if tag == "iframe":
            self.iframes.append(attr.get("src", ""))
        if tag in {"embed", "object"}:
            self.embeds.append(attr.get("src") or attr.get("data") or "")
        if tag == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._in_script:
            self.scripts.append("".join(self._buf))
            self._in_script = False
        if tag == "style" and self._in_style:
            self.styles.append("".join(self._buf))
            self._in_style = False
        if tag == "title" and self._in_title:
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        if self._in_script or self._in_style:
            self._buf.append(data)


def check_privacy(text: str) -> list[str]:
    found = []
    for name, pattern in PRIVACY:
        if pattern.search(text):
            found.append(name)
    return found


def check_example_name(name: str) -> list[str]:
    if EXAMPLE_NAME.fullmatch(name):
        return []
    return [f"example filename must match examples/<work>-memory-atlas.html, got {name}"]


def _css_urls(css: str) -> list[str]:
    return re.findall(r"url\(\s*['\"]?(https?:[^)'\"\s]+)", css, flags=re.I)


def _js_ok(script: str) -> str | None:
    with tempfile.NamedTemporaryFile(suffix=".js", mode="w", encoding="utf-8", delete=False) as handle:
        handle.write(script)
        path = handle.name
    result = subprocess.run(["node", "--check", path], capture_output=True, text=True)
    Path(path).unlink(missing_ok=True)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().splitlines()
        syntax = next((line for line in detail if line.startswith("SyntaxError")), "")
        return syntax or "inline script failed node --check"
    return None


def check_html(text: str, label: str = "atlas.html") -> list[str]:
    errors: list[str] = []
    if not text.lstrip().lower().startswith("<!doctype html>"):
        errors.append(f"{label}: missing html doctype")
    parser = AtlasHTML()
    parser.feed(text)
    if not parser.title.strip():
        errors.append(f"{label}: missing title")
    if parser.script_srcs:
        errors.append(f"{label}: remote or external script")
    if parser.stylesheets:
        errors.append(f"{label}: external stylesheet")
    if any(not src.startswith("data:") for src in parser.images):
        errors.append(f"{label}: remote or file image")
    if parser.iframes or parser.embeds:
        errors.append(f"{label}: embedded remote frame")
    css = "\n".join(parser.styles)
    for url in _css_urls(css):
        if not url.startswith(FONT_HOSTS):
            errors.append(f"{label}: network asset is not an optional font")
            break
    if re.search(r"https?://fonts\.(googleapis|gstatic)\.com", css, re.I):
        if "sans-serif" not in css and "system-ui" not in css and "serif" not in css:
            errors.append(f"{label}: font request has no local fallback")
    css_without_sans = css.replace("sans-serif", "")
    if not re.search(r"\bserif\b", css_without_sans):
        errors.append(f"{label}: missing a serif display face")
    if "sans-serif" not in css and "system-ui" not in css:
        errors.append(f"{label}: missing a sans-serif body face")
    if "@media" not in css or "max-width" not in css:
        errors.append(f"{label}: missing a simple mobile layout")
    if not (4 <= len(parser.data_tabs) <= 6):
        errors.append(f"{label}: expected 4–6 story tabs, found {len(parser.data_tabs)}")
    missing = [tab for tab in parser.data_tabs if tab not in parser.ids]
    if missing:
        errors.append(f"{label}: story tab has no matching panel")
    if "search" not in parser.ids:
        errors.append(f"{label}: missing character search")
    filters = set(parser.data_filters)
    types = set(parser.data_types)
    if "all" not in filters or len(filters - {"all"}) < 1:
        errors.append(f"{label}: missing character categories")
    elif filters - {"all"} != types:
        errors.append(f"{label}: character categories do not match the cast")
    if "true" not in parser.data_correct or "false" not in parser.data_correct or "result" not in parser.ids:
        errors.append(f"{label}: recall quiz is missing a right answer, a wrong answer, or feedback")
    if "timeline" not in parser.ids and "timeline" not in parser.classes:
        errors.append(f"{label}: missing timeline")
    if not any(href.startswith("http://") or href.startswith("https://") for href in parser.hrefs):
        errors.append(f"{label}: missing source link")
    if "theme" not in parser.ids:
        errors.append(f"{label}: missing theme control")
    if not (parser.ids & THEMATIC_IDS or parser.classes & THEMATIC_CLASSES):
        errors.append(f"{label}: missing a themes, parallels, or domain section")
    script = "\n".join(parser.scripts).strip()
    if not script:
        errors.append(f"{label}: missing inline script")
    else:
        problem = _js_ok(script)
        if problem:
            errors.append(f"{label}: invalid script ({problem})")
    privacy = check_privacy(text)
    if privacy:
        errors.append(f"{label}: private or secret data ({', '.join(privacy)})")
    return errors


def check_readme(root: Path = ROOT) -> list[str]:
    path = root / "README.md"
    if not path.is_file():
        return ["README.md is missing"]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != README_SHA256:
        return ["README.md changed; it is the human guide and is not agent text to shrink"]
    return []


def scan_tree(root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    errors.extend(check_readme(root))
    template = root / "templates" / "atlas-template.html"
    if not template.is_file():
        errors.append("templates/atlas-template.html is missing")
    else:
        errors.extend(check_html(template.read_text(encoding="utf-8"), "templates/atlas-template.html"))
    examples = root / "examples"
    if not examples.is_dir():
        errors.append("examples/ is missing")
    else:
        html_files = sorted(path for path in examples.iterdir() if path.suffix == ".html")
        if not html_files:
            errors.append("examples/ has no atlas html")
        for path in html_files:
            errors.extend(check_example_name(path.name))
            errors.extend(check_html(path.read_text(encoding="utf-8"), f"examples/{path.name}"))
    skip = {".git"}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or skip.intersection(path.relative_to(root).parts):
            continue
        if path.suffix.lower() not in {".html", ".md", ".yml", ".yaml", ".txt", ".json", ".css", ".js"}:
            continue
        # This file builds sample secrets by concatenation. Do not scan it.
        if path.resolve() == Path(__file__).resolve():
            continue
        hits = check_privacy(path.read_text(encoding="utf-8", errors="replace"))
        if hits:
            errors.append(f"{path.relative_to(root)}: private or secret data ({', '.join(hits)})")
    return errors


def _valid_atlas() -> str:
    return """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Sample atlas</title>
<style>
body{font-family:Georgia,serif}p{font-family:Inter,sans-serif}
@media(max-width:520px){body{margin:0}}
</style></head><body>
<section id="timeline" class="timeline"></section>
<section id="themes"></section>
<input id="search">
<button data-filter="all">All</button>
<button data-filter="human">Humans</button>
<article data-type="human"></article>
<button data-tab="a"></button><button data-tab="b"></button>
<button data-tab="c"></button><button data-tab="d"></button>
<div id="a"></div><div id="b"></div><div id="c"></div><div id="d"></div>
<button id="theme"></button>
<button data-correct="true"></button><button data-correct="false"></button>
<div id="result"></div>
<a href="https://example.edu/source">source</a>
<script>document.getElementById("theme");</script>
</body></html>
"""


def _planted(base: str) -> dict[str, str]:
    return {
        "remote-script": base.replace("<script>", '<script src="https://cdn.example/app.js">'),
        "external-stylesheet": base.replace("<style>", '<link rel="stylesheet" href="https://cdn.example/a.css"><style>'),
        "remote-image": base.replace("<body>", '<body><img src="https://cdn.example/a.png" alt="">'),
        "non-font-network-asset": base.replace(
            "<style>", "<style>@import url('https://cdn.example/a.css');"
        ),
        "too-few-tabs": base.replace('<button data-tab="d"></button>', ""),
        "tab-without-panel": base.replace('<div id="d"></div>', ""),
        "no-search": base.replace('id="search"', 'id="query"'),
        "category-mismatch": base.replace('data-type="human"', 'data-type="god"'),
        "quiz-without-feedback": base.replace('id="result"', 'id="note"'),
        "no-timeline": base.replace('id="timeline" class="timeline"', 'id="clock"'),
        "no-source": base.replace('href="https://example.edu/source"', 'href="#top"'),
        "no-theme": base.replace('id="theme"', 'id="mode"'),
        "no-thematic-section": base.replace('id="themes"', 'id="extra"'),
        "broken-script": base.replace('document.getElementById("theme");', "function ("),
        "no-mobile-layout": base.replace("@media(max-width:520px){body{margin:0}}", ""),
        "no-serif": base.replace("Georgia,serif", "Inter,sans-serif"),
        "no-sans": base.replace("Inter,sans-serif", "Georgia,serif"),
        "email": base.replace("Sample atlas", "Sample atlas " + "patron" + "@" + "library.example"),
        "phone": base.replace("Sample atlas", "Sample atlas " + "(415)" + " 555-0198"),
        "street-address": base.replace("Sample atlas", "Sample atlas " + "15" + " Harbor Lane"),
        "date-of-birth": base.replace("Sample atlas", "Sample atlas " + "DOB" + ": 1984-06-02"),
        "aws-access-key": base.replace("Sample atlas", "Sample atlas " + "AKIA" + "IOSFODNN7EXAMPLE"),
        "github-token": base.replace("Sample atlas", "Sample atlas " + "ghp_" + ("a" * 36)),
        "private-key": base.replace(
            "Sample atlas", "Sample atlas " + "-----BEGIN " + "RSA PRIVATE KEY-----"
        ),
        "library-loan-link": base.replace(
            "https://example.edu/source", "https://share." + "libbyapp.com/title/123"
        ),
    }


def prove_planted_violations() -> list[str]:
    """Print the error each planted violation produces. Return names that slipped through."""
    missed: list[str] = []
    base = _valid_atlas()
    valid_errors = check_html(base, "valid")
    if valid_errors:
        print("valid atlas was rejected:")
        for error in valid_errors:
            print(f"  {error}")
        missed.append("valid-atlas-was-rejected")
    for name, sample in _planted(base).items():
        errors = check_html(sample, name)
        if errors:
            print(f"FAIL {name}: {errors[0]}")
        else:
            print(f"MISS {name}")
            missed.append(name)
    filename_errors = check_example_name("My Atlas.html")
    if filename_errors:
        print(f"FAIL bad-example-filename: {filename_errors[0]}")
    else:
        print("MISS bad-example-filename")
        missed.append("bad-example-filename")
    if check_example_name("odyssey-memory-atlas.html"):
        print("MISS good-example-filename-rejected")
        missed.append("good-example-filename-rejected")
    readme_errors = check_readme(Path(tempfile.mkdtemp()))
    if readme_errors:
        print(f"FAIL missing-readme: {readme_errors[0]}")
    else:
        print("MISS missing-readme")
        missed.append("missing-readme")
    return missed


def main() -> int:
    missed = prove_planted_violations()
    if missed:
        print("checker did not catch planted violations:")
        for name in missed:
            print(f"  {name}")
        return 1
    errors = scan_tree(ROOT)
    if errors:
        print("repo check failed:")
        for error in errors:
            print(f"  {error}")
        return 1
    print("repo check passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
