"""Find broken local Markdown links and anchors without making network calls."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from html import unescape
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import sys
import string
import unicodedata
from urllib.parse import unquote, urlsplit

MARKDOWN = {".md", ".markdown", ".mdown"}
HTML = {".htm", ".html"}
EXCLUDE = {".git", ".venv", "venv", "node_modules", "__pycache__", "vendor"}
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
ATX = re.compile(r"^ {0,3}#{1,6}(?:[ \t]+(.*)|$)")
SETEXT = re.compile(r"^ {0,3}(?:=+|-+)[ \t]*$")
REF = re.compile(r"^ {0,3}\[(?:\\.|[^\]])+\]:\s*")
INLINE = re.compile(r"(?<!\\)\]\(")
MARKDOWN_ESCAPE = re.compile(r"\\([" + re.escape(string.punctuation) + "])")


@dataclass(frozen=True)
class Finding:
    file: str
    line: int
    destination: str
    reason: str


class AnchorParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.ids.update(value for key, value in attrs if value and (key == "id" or (tag == "a" and key == "name")))


def markdown_lines(source: str):
    fence: tuple[str, int] | None = None
    for number, line in enumerate(source.splitlines(), 1):
        m = FENCE.match(line)
        if fence:
            if m and m[1][0] == fence[0] and len(m[1]) >= fence[1] and not m[2].strip():
                fence = None
            yield number, "", ""
        elif m:
            fence = (m[1][0], len(m[1]))
            yield number, "", ""
        elif line.startswith(("    ", "\t")):
            yield number, "", ""
        else:
            masked = re.sub(r"(`+)(.*?)\1", lambda t: " " * len(t[0]), line)
            yield number, line, masked


def plain_heading(heading: str) -> str:
    heading = re.sub(r"!?\[([^\]]+)\]\([^)]*\)", r"\1", heading)
    heading = re.sub(r"<[^>]*>", "", heading)
    return unescape(heading)


def heading_slug(heading: str) -> str:
    chars = []
    for c in plain_heading(heading.strip()).lower():
        cat = unicodedata.category(c)
        if c in "-_" or cat[0] in "LNM":
            chars.append(c)
        elif c.isspace():
            chars.append("-")
    return "".join(chars)


def anchors_for(source: str, markdown: bool) -> set[str]:
    parser = AnchorParser()
    if not markdown:
        parser.feed(source)
        return parser.ids
    known: set[str] = set()
    prior = ""
    for _, line, masked in markdown_lines(source):
        parser.feed(masked + "\n")
        atx = ATX.fullmatch(line)
        if atx:
            label = re.sub(r"[ \t]+#+[ \t]*$", "", atx[1] or "")
        elif prior and SETEXT.fullmatch(line):
            label = prior
        else:
            prior = line.strip() if line and not line.startswith(("#", ">", "|")) else ""
            continue
        prior = ""
        slug = heading_slug(label)
        if slug:
            slug_candidate, serial = slug, 0
            while slug_candidate in known:
                serial += 1
                slug_candidate = f"{slug}-{serial}"
            known.add(slug_candidate)
    return known | parser.ids


def read_destination(text: str, start: int) -> str | None:
    text = text[start:].lstrip()
    if not text:
        return None
    if text.startswith("<"):
        end = text.find(">")
        return text[1:end] if end > 0 else None
    depth, escaped = 0, False
    for end, char in enumerate(text):
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == "(":
            depth += 1
        elif char == ")":
            if depth == 0:
                return text[:end]
            depth -= 1
        elif char.isspace() and depth == 0:
            return text[:end]
    return text if not depth else None


def destinations(source: str):
    for number, _, masked in markdown_lines(source):
        definition = REF.match(masked)
        if definition:
            destination = read_destination(masked, definition.end())
            if destination:
                yield number, destination
            continue
        for match in INLINE.finditer(masked):
            if "[" not in masked[:match.start()]:
                continue
            destination = read_destination(masked, match.end())
            if destination:
                yield number, destination


def within(root: Path, candidate: Path) -> bool:
    return candidate.is_relative_to(root)


class Checker:
    def __init__(self, root: Path, excludes: set[str]):
        self.root, self.excludes = root, excludes
        self.anchor_cache: dict[Path, set[str]] = {}

    def iter_markdown(self):
        for base, folders, files in os.walk(self.root, followlinks=False, onerror=raise_walk):
            folders[:] = sorted(f for f in folders if f not in self.excludes)
            for name in sorted(files):
                file = Path(base) / name
                if file.suffix.lower() not in MARKDOWN or file.is_symlink() or not file.is_file():
                    continue
                yield file

    def inspect(self, source: Path, raw: str) -> str | None:
        destination = MARKDOWN_ESCAPE.sub(r"\1", raw)
        if destination.startswith(("/", "\\")) or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", destination):
            return None
        try:
            url = urlsplit(destination)
        except ValueError:
            return "invalid destination"
        if url.scheme or url.netloc:
            return None
        path, fragment = unquote(url.path), unquote(url.fragment)
        if "\x00" in path or "\\" in path:
            return "unsafe path"
        if Path(path).is_absolute():
            return "encoded absolute path"
        try:
            target = (source.parent / path).resolve() if path else source.resolve()
            if not within(self.root, target):
                return "target escapes scan root"
            if not (target.is_file() or target.is_dir()):
                return "target does not exist"
            if fragment and target.is_dir():
                candidate = (target / "README.md").resolve()
                if not within(self.root, candidate):
                    return "target escapes scan root"
                if not candidate.is_file():
                    return "directory anchor needs a README.md"
                target = candidate
            extension = target.suffix.lower()
            if fragment and extension in (MARKDOWN | HTML):
                if target not in self.anchor_cache:
                    self.anchor_cache[target] = anchors_for(target.read_text(encoding="utf-8-sig"), extension in MARKDOWN)
                if fragment not in self.anchor_cache[target]:
                    return "anchor not found"
        except (OSError, UnicodeError, RuntimeError, ValueError):
            return "target cannot be read"
        return None

    def scan(self) -> tuple[int, list[Finding], bool]:
        findings: list[Finding] = []
        scanned = 0
        input_problem = False
        for source in self.iter_markdown():
            scanned += 1
            label = source.relative_to(self.root).as_posix()
            try:
                content = source.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeError):
                findings.append(Finding(label, 0, "", "Markdown source is not readable UTF-8"))
                input_problem = True
                continue
            self.anchor_cache[source] = anchors_for(content, True)
            for line, destination in destinations(content):
                reason = self.inspect(source, destination)
                if reason:
                    findings.append(Finding(label, line, destination, reason))
        return scanned, findings, input_problem


def raise_walk(exc: OSError) -> None:
    raise exc


def safe_display(value: str) -> str:
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in value)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", type=Path, default=Path.cwd(), help="repository or docs folder")
    parser.add_argument("--exclude", action="append", default=[], metavar="DIR", help="skip named directories (repeatable)")
    parser.add_argument("--json", action="store_true", help="output all findings and summary as JSON")
    args = parser.parse_args(argv)
    if any(not x or x in {".", ".."} or "/" in x or "\\" in x for x in args.exclude):
        parser.error("--exclude accepts a directory name, not a path")
    try:
        root = args.root.resolve(strict=True)
        if not root.is_dir():
            raise ValueError("scan root must be a directory")
        scanned, findings, input_problem = Checker(root, EXCLUDE | set(args.exclude)).scan()
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"link-sentry: {safe_display(str(exc))}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({"files": scanned, "findings": [asdict(f) for f in findings]}, indent=2))
    else:
        for f in findings:
            location = safe_display(f.file) + (f":{f.line}" if f.line else "")
            target = f" ({safe_display(f.destination)})" if f.destination else ""
            print(f"{location}: {f.reason}{target}")
        print(f"Checked {scanned} Markdown file(s); {len(findings)} finding(s).")
    return 2 if input_problem else int(bool(findings))


if __name__ == "__main__":
    raise SystemExit(main())
