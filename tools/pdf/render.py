"""Render the association's Markdown documents to archival PDF.

Metadata handling: every document may carry a YAML front matter block. Any
field it omits falls back to config.yaml, so plain Markdown files without front
matter still produce properly described PDFs. The resulting values are written
into the PDF document information dictionary by WeasyPrint.

Polish legal typesetting: Markdown sources follow the repository's plain-ASCII
convention (straight quotes, ASCII hyphens, regular spaces) for clean diffs.
Before handing HTML to WeasyPrint, this renderer applies Polish typographic
conventions (Polish quotes, en-dashes, non-breaking spaces preventing orphaned
one-letter conjunctions and split legal references) and recognizes standard
Polish statutory structure (chapters, subchapters, numbered sections, ZTP
enumerations, and closing signature blocks).
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import re
import sys
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

import yaml
from markdown_it import MarkdownIt

STYLE_DIR = Path(__file__).parent / "style"
DEFAULT_CONFIG = Path(__file__).parent / "config.yaml"

FRONT_MATTER = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n", re.DOTALL)
PAGEBREAK = re.compile(r"<!--\s*pagebreak\s*-->")

# Structural patterns for Polish statutory / normative documents.
CHAPTER_RE = re.compile(
    r"^(Rozdział\s+(?:[IVXLCDM]+|\d+))(?:\s*[.\-–—:]\s*(.+))?$",
    re.IGNORECASE,
)
RESOLUTION_RE = re.compile(r"^Uchwała\b", re.IGNORECASE)
SECTION_NUM_RE = re.compile(r"^§\s*\d+[a-z]?\.?$")
SECTION_TITLED_RE = re.compile(r"^§\s*\d+[a-z]?\.\s+.+$")
AGENDA_HEADING_RE = re.compile(r"^\d+\.\s+")
SIGNATURE_LINE_RE = re.compile(r"^[….\s]{6,}$")

# Polish microtypography patterns (applied only to text nodes outside code/pre).
SPACED_HYPHEN_RE = re.compile(r" - (?=\S)")
LEGAL_RANGE_RE = re.compile(
    r"((?:§|ust\.|pkt|art\.|poz\.|str\.)\s*\d+[a-z]?)-(\d+[a-z]?)\b",
    re.IGNORECASE,
)
NBSP_AFTER_ABBR_RE = re.compile(
    r"(?i)(?:(?<=^)|(?<=[\s(\[„]))"
    r"(§|art\.|ust\.|pkt|lit\.|nr|dn\.|ul\.|al\.|pl\.|os\.|"
    r"godz\.|poz\.|rozdz\.|tzw\.|np\.|tj\.|m\.in\.|ok\.|ds\.|ws\.|"
    r"Rozdział|Uchwała|Załącznik) (?=\S)"
)
THOUSANDS_RE = re.compile(r"(?<=\d) (?=\d{3}\b)")
UNIT_AFTER_NUM_RE = re.compile(r"(?<=\d) (r\.|zł|gr|%|tys\.|mln|mld)(?=[\s.,;:)\”]|$)")
YEAR_DOT_RE = re.compile(r"(?<=[\dX…]) (r\.)(?=[\s.,;:)\”]|$)")
DAY_MONTH_RE = re.compile(
    r"\b(\d{1,2}) ("
    r"stycznia|lutego|marca|kwietnia|maja|czerwca|"
    r"lipca|sierpnia|września|października|listopada|grudnia"
    r")\b"
)
ORPHAN_CONJ_RE = re.compile(r"(?:(?<=^)|(?<=[\s(\[„]))([aAiIoOuUwWzZ]) (?=\S)")
TRAILING_ORPHAN_CONJ_RE = re.compile(r"(?:(?<=^)|(?<=[\s(\[„]))([aAiIoOuUwWzZ]) $")
ELLIPSIS_RE = re.compile(r"(?<!\.)\.{3}(?!\.)")

VOID_ELEMENTS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)
HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
BLOCK_TAGS = frozenset(
    {"p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "td", "th", "blockquote", "div"}
)
SKIP_TYPOGRAPHY_TAGS = frozenset({"code", "pre", "script", "style"})


@dataclass
class _Element:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: list[_Element | str] = field(default_factory=list)

    def add_class(self, name: str) -> None:
        existing = self.attrs.get("class", "").split()
        if name not in existing:
            existing.append(name)
            self.attrs["class"] = " ".join(existing)

    def has_class(self, name: str) -> bool:
        return name in self.attrs.get("class", "").split()

    def plain_text(self) -> str:
        parts: list[str] = []
        for child in self.children:
            if isinstance(child, str):
                parts.append(child)
            else:
                parts.append(child.plain_text())
        return "".join(parts)

    def to_html(self) -> str:
        if self.tag == "fragment":
            return "".join(
                html.escape(c, quote=False) if isinstance(c, str) else c.to_html()
                for c in self.children
            )
        attrs_str = "".join(
            f' {k}="{html.escape(v, quote=True)}"' for k, v in self.attrs.items()
        )
        if self.tag in VOID_ELEMENTS:
            return f"<{self.tag}{attrs_str}>"
        inner = "".join(
            html.escape(c, quote=False) if isinstance(c, str) else c.to_html()
            for c in self.children
        )
        return f"<{self.tag}{attrs_str}>{inner}</{self.tag}>"


class _DOMBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Element("fragment")
        self._stack: list[_Element] = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        el = _Element(tag, {k: (v or "") for k, v in attrs})
        self._stack[-1].children.append(el)
        if tag not in VOID_ELEMENTS:
            self._stack.append(el)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        el = _Element(tag, {k: (v or "") for k, v in attrs})
        self._stack[-1].children.append(el)

    def handle_endtag(self, tag: str) -> None:
        for idx in range(len(self._stack) - 1, 0, -1):
            if self._stack[idx].tag == tag:
                del self._stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        self._stack[-1].children.append(data)


def parse_html_fragment(raw_html: str) -> _Element:
    builder = _DOMBuilder()
    builder.feed(raw_html)
    builder.close()
    return builder.root


def _element_children(node: _Element) -> list[_Element]:
    return [c for c in node.children if isinstance(c, _Element)]


def _only_strong_child(p: _Element) -> bool:
    meaningful = [
        c
        for c in p.children
        if (isinstance(c, _Element) or (isinstance(c, str) and c.strip()))
    ]
    return (
        len(meaningful) == 1
        and isinstance(meaningful[0], _Element)
        and meaningful[0].tag == "strong"
    )


def _mark_nested_list_items(lst: _Element) -> None:
    for child in _element_children(lst):
        if child.tag != "li":
            continue
        nested = [c for c in _element_children(child) if c.tag in ("ol", "ul")]
        if nested:
            child.add_class("has-nested")
            for sub in nested:
                _mark_nested_list_items(sub)


def _classify_legal_list(lst: _Element, level: str) -> None:
    class_map = {
        "clauses": "legal-clauses",
        "points": "legal-points",
        "letters": "legal-letters",
        "tiret": "legal-tiret",
    }
    lst.add_class(class_map[level])

    next_ol_level = {
        "clauses": "points",
        "points": "letters",
        "letters": "tiret",
        "tiret": "tiret",
    }[level]

    for child in _element_children(lst):
        if child.tag != "li":
            continue
        nested = [c for c in _element_children(child) if c.tag in ("ol", "ul")]
        if nested:
            child.add_class("has-nested")
            for sub in nested:
                if sub.tag == "ol":
                    _classify_legal_list(sub, next_ol_level)
                else:
                    _classify_legal_list(sub, "tiret")


def _wrap_closing_block(root: _Element) -> None:
    """Wrap trailing `<hr>` + adoption clause + signature lines in a single
    unbreakable block so signatures never detach from their clause."""
    elements = [(i, c) for i, c in enumerate(root.children) if isinstance(c, _Element)]
    last_hr_pos = None
    for idx, el in elements:
        if el.tag == "hr":
            last_hr_pos = idx
    if last_hr_pos is None:
        return

    trailing_els = [
        c for c in root.children[last_hr_pos + 1 :] if isinstance(c, _Element)
    ]
    if not trailing_els:
        return
    if any(el.tag in HEADING_TAGS for el in trailing_els):
        return
    if not any(el.has_class("signature-line") for el in trailing_els):
        return

    closing = _Element("div", {"class": "closing-block"})
    closing.children = list(root.children[last_hr_pos + 1 :])
    root.children = [*root.children[:last_hr_pos], closing]


def enhance_legal_structure(root: _Element) -> None:
    """Tag chapters, subchapters, numbered sections, Polish ZTP lists, and
    signature blocks so CSS can typeset them in the Polish legal convention."""
    top_els = _element_children(root)
    is_statutory = any(
        (el.tag == "h2" and CHAPTER_RE.match(el.plain_text().strip()))
        or (
            el.tag in HEADING_TAGS
            and (
                SECTION_NUM_RE.match(el.plain_text().strip())
                or SECTION_TITLED_RE.match(el.plain_text().strip())
            )
        )
        for el in top_els
    )

    in_legal_section = False
    expect_clauses = False

    for idx, el in enumerate(top_els):
        prev_el = top_els[idx - 1] if idx > 0 else None
        next_el = top_els[idx + 1] if idx + 1 < len(top_els) else None
        text = el.plain_text().strip()

        if (
            el.tag == "p"
            and prev_el is not None
            and prev_el.tag == "h1"
            and _only_strong_child(el)
        ):
            if text.endswith(":") and next_el is not None and next_el.tag == "ul":
                el.add_class("doc-meta")
                next_el.add_class("doc-meta-list")
            else:
                el.add_class("doc-subtitle")

        if el.tag == "h2":
            chapter_match = CHAPTER_RE.match(text)
            if chapter_match:
                num = chapter_match.group(1)
                title = (chapter_match.group(2) or "").strip()
                bookmark = f"{num}. {title}" if title else num
                el.add_class("chapter")
                el.attrs["data-bookmark"] = polish_typography_text(bookmark)
                el.children = [_Element("span", {"class": "chapter-number"}, [num])]
                if title:
                    el.children.append(" ")
                    el.children.append(
                        _Element("span", {"class": "chapter-title"}, [title])
                    )
                in_legal_section = False
                expect_clauses = False
                continue
            if RESOLUTION_RE.match(text):
                el.add_class("resolution")
                in_legal_section = False
                expect_clauses = False
                continue

        if el.tag in HEADING_TAGS:
            if SECTION_NUM_RE.match(text):
                el.add_class("section-num")
                in_legal_section = True
                expect_clauses = True
                continue
            if SECTION_TITLED_RE.match(text):
                el.add_class("section-titled")
                in_legal_section = True
                expect_clauses = True
                continue
            if el.tag == "h3" and is_statutory and not AGENDA_HEADING_RE.match(text):
                el.add_class("subchapter")
                in_legal_section = False
                expect_clauses = False
                continue
            if el.tag in ("h1", "h2"):
                in_legal_section = False
                expect_clauses = False
                continue

        if el.tag == "hr":
            in_legal_section = False
            expect_clauses = False
            continue

        if el.tag == "p":
            if SIGNATURE_LINE_RE.match(text):
                el.add_class("signature-line")
            elif (
                text.endswith(":")
                and next_el is not None
                and next_el.tag in ("ol", "ul")
                and not el.has_class("doc-meta")
            ):
                el.add_class("list-intro")
            expect_clauses = False
            continue

        if el.tag in ("ol", "ul"):
            if in_legal_section:
                if el.tag == "ol":
                    level = "clauses" if expect_clauses else "points"
                    _classify_legal_list(el, level)
                else:
                    _classify_legal_list(el, "tiret")
            else:
                _mark_nested_list_items(el)
            expect_clauses = False
            continue

    _wrap_closing_block(root)


def _convert_polish_quotes(text: str, state: list[bool]) -> str:
    """Replace straight double quotes with Polish typographic quotes („…”),
    tracking open/close state across inline siblings within a single block."""
    if '"' not in text:
        return text
    out: list[str] = []
    for ch in text:
        if ch == '"':
            if not state[0]:
                out.append("\u201e")
                state[0] = True
            else:
                out.append("\u201d")
                state[0] = False
        else:
            out.append(ch)
    return "".join(out)


NBSP = "\u00a0"
NDASH = "\u2013"
ELLIPSIS = "\u2026"


def polish_typography_text(text: str, *, trailing_inline: bool = False) -> str:
    """Apply Polish microtypography to a single plain-text fragment."""
    text = SPACED_HYPHEN_RE.sub(f"{NBSP}{NDASH} ", text)
    text = LEGAL_RANGE_RE.sub(rf"\1{NDASH}\2", text)
    text = ELLIPSIS_RE.sub(ELLIPSIS, text)
    text = THOUSANDS_RE.sub(NBSP, text)
    text = DAY_MONTH_RE.sub(rf"\1{NBSP}\2", text)
    text = UNIT_AFTER_NUM_RE.sub(rf"{NBSP}\1", text)
    text = YEAR_DOT_RE.sub(rf"{NBSP}\1", text)
    text = NBSP_AFTER_ABBR_RE.sub(rf"\1{NBSP}", text)
    text = ORPHAN_CONJ_RE.sub(rf"\1{NBSP}", text)
    if trailing_inline:
        text = TRAILING_ORPHAN_CONJ_RE.sub(rf"\1{NBSP}", text)
    return text


def apply_polish_typography(
    node: _Element, quote_state: list[bool] | None = None
) -> None:
    """Walk the HTML tree and apply Polish typography to prose text nodes."""
    if node.tag in SKIP_TYPOGRAPHY_TAGS or node.has_class("signature-line"):
        return
    if quote_state is None or node.tag in BLOCK_TAGS:
        quote_state = [False]

    children = node.children
    for idx, child in enumerate(children):
        if isinstance(child, str):
            next_child = children[idx + 1] if idx + 1 < len(children) else None
            trailing_inline = (
                isinstance(next_child, _Element)
                and next_child.tag not in BLOCK_TAGS
                and next_child.tag not in VOID_ELEMENTS
            )
            updated = _convert_polish_quotes(child, quote_state)
            updated = polish_typography_text(updated, trailing_inline=trailing_inline)
            children[idx] = updated
        else:
            apply_polish_typography(child, quote_state)


def load_config(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def split_front_matter(text: str) -> tuple[dict, str]:
    match = FRONT_MATTER.match(text)
    if not match:
        return {}, text
    data = yaml.safe_load(match.group(1)) or {}
    if not isinstance(data, dict):
        raise ValueError("front matter must be a YAML mapping")
    # Keep line numbers aligned with the source file for readable error output.
    body = text[match.end() :]
    return data, body


def first_heading(markdown_text: str) -> str | None:
    for line in markdown_text.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return None


def last_modified(path: Path) -> str:
    """When the text last changed, not when the container happened to run.

    Prefers the git commit date; inside the container git is usually absent (and
    the mounted .git belongs to another uid), so the file mtime is the fallback.
    """
    import subprocess

    try:
        out = subprocess.run(
            ["git", "log", "-1", "--format=%cI", "--", path.name],
            capture_output=True,
            text=True,
            cwd=path.parent,
            timeout=10,
        )
        stamp = out.stdout.strip()
        if out.returncode == 0 and stamp:
            return stamp
    except (OSError, subprocess.SubprocessError):
        pass

    mtime = dt.datetime.fromtimestamp(path.stat().st_mtime).astimezone()
    return mtime.isoformat(timespec="seconds")


def to_iso(value) -> str:
    """PDF dates must be ISO 8601. YAML turns an unquoted date into a
    datetime/date object whose str() uses a space instead of 'T', which
    WeasyPrint silently rejects - so normalise before handing it over."""
    if value in (None, ""):
        return ""
    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat()
    return str(value)


def build_metadata(config: dict, front: dict, source: Path, markdown_text: str) -> dict:
    defaults = config.get("metadata", {})
    title = front.get("title") or first_heading(markdown_text) or source.stem
    keywords = front.get("keywords", defaults.get("keywords", []))
    if isinstance(keywords, str):
        keywords = [k.strip() for k in keywords.split(",") if k.strip()]

    modified = front.get("modified") or last_modified(source)
    created = front.get("created") or defaults.get("created") or modified

    return {
        "title": str(title),
        "author": str(front.get("author", defaults.get("author", ""))),
        "description": str(front.get("subject", defaults.get("subject", ""))),
        "keywords": ", ".join(str(k) for k in keywords),
        "generator": str(defaults.get("generator", "haszcze-docs")),
        "lang": str(front.get("lang", defaults.get("lang", "pl"))),
        "created": to_iso(created),
        "modified": to_iso(modified),
    }


def markdown_to_html(markdown_text: str) -> str:
    # linkify is off on purpose: bare URLs in a legal text stay literal, and
    # the repo convention writes links in explicit Markdown syntax anyway.
    md = MarkdownIt(
        "gfm-like",
        {
            "html": True,
            "typographer": False,
            "linkify": False,
        },
    )
    body = md.render(markdown_text)
    body = PAGEBREAK.sub('<div class="pagebreak"></div>', body)

    tree = parse_html_fragment(body)
    enhance_legal_structure(tree)
    apply_polish_typography(tree)
    return tree.to_html()


def meta_tag(name: str, value: str) -> str:
    if not value:
        return ""
    return f'  <meta name="{name}" content="{html.escape(value, quote=True)}">\n'


def build_document(body_html: str, meta: dict, css_text: str, style_vars: dict) -> str:
    overrides = "".join(
        f"  --{key.replace('_', '-')}: {value};\n" for key, value in style_vars.items()
    )
    root_override = f":root {{\n{overrides}}}\n" if overrides else ""

    head = [
        f"  <title>{html.escape(meta['title'])}</title>\n",
        meta_tag("author", meta["author"]),
        meta_tag("description", meta["description"]),
        meta_tag("keywords", meta["keywords"]),
        meta_tag("generator", meta["generator"]),
        meta_tag("dcterms.created", meta["created"]),
        meta_tag("dcterms.modified", meta["modified"]),
    ]
    return (
        f'<!DOCTYPE html>\n<html lang="{html.escape(meta["lang"])}">\n<head>\n'
        '  <meta charset="utf-8">\n'
        + "".join(head)
        + f"  <style>\n{css_text}\n{root_override}  </style>\n"
        "</head>\n<body>\n"
        f"{body_html}"
        "</body>\n</html>\n"
    )


def render_one(source: Path, out_dir: Path, config: dict, args) -> Path:
    text = source.read_text(encoding="utf-8")
    front, markdown_text = split_front_matter(text)
    meta = build_metadata(config, front, source, markdown_text)

    style_vars = dict(config.get("style", {}))
    style_vars.update(front.get("style", {}))
    css_text = (STYLE_DIR / "document.css").read_text(encoding="utf-8")

    document_html = build_document(
        markdown_to_html(markdown_text), meta, css_text, style_vars
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    stem = source.stem
    if args.html:
        html_path = out_dir / f"{stem}.html"
        html_path.write_text(document_html, encoding="utf-8")

    pdf_path = out_dir / f"{stem}.pdf"
    variant = None if args.no_pdfa else config.get("pdf", {}).get("variant", "pdf/a-3b")

    # base_url lets relative image paths in the Markdown resolve.
    from weasyprint import HTML

    HTML(string=document_html, base_url=str(source.parent)).write_pdf(
        pdf_path,
        pdf_variant=variant,
        uncompressed_pdf=False,
    )
    return pdf_path


def count_bookmarks(outline) -> int:
    """Outlines nest, so the top-level length alone understates the count."""
    total = 0
    for item in outline or []:
        if isinstance(item, list):
            total += count_bookmarks(item)
        else:
            total += 1
    return total


def pdfa_claim(reader) -> str:
    """What conformance level the file declares, read back from its own XMP."""
    try:
        xmp = reader.xmp_metadata
    except Exception:  # noqa: BLE001 - a missing/broken XMP is not fatal here
        return "brak"
    if xmp is None:
        return "brak"
    part = getattr(xmp, "pdfaid_part", None)
    conformance = getattr(xmp, "pdfaid_conformance", None)
    if part:
        return f"PDF/A-{part}{(conformance or '').lower()}"
    return "brak"


def describe(pdf_path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(pdf_path))
    info = reader.metadata or {}
    size_kb = pdf_path.stat().st_size // 1024
    lines = [
        f"  {pdf_path.name}  ({len(reader.pages)} str., {size_kb} KB, "
        f"{count_bookmarks(reader.outline)} zakladek, {pdfa_claim(reader)})"
    ]
    for label, key in [
        ("Tytul", "/Title"),
        ("Autor", "/Author"),
        ("Temat", "/Subject"),
        ("Slowa kluczowe", "/Keywords"),
        ("Utworzono", "/CreationDate"),
        ("Zmodyfikowano", "/ModDate"),
    ]:
        value = info.get(key)
        if value:
            lines.append(f"      {label}: {value}")
    return "\n".join(lines)


def preview_png(pdf_path: Path, pages: int = 1) -> None:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(pdf_path))
    for index in range(min(pages, len(pdf))):
        image = pdf[index].render(scale=1.6).to_pil()
        image.save(pdf_path.with_suffix(f".p{index + 1}.png"))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Render Markdown documents to archival PDF."
    )
    parser.add_argument(
        "sources",
        nargs="*",
        default=[],
        help="Markdown files (default: every tracked document)",
    )
    parser.add_argument("--out-dir", default="out", type=Path)
    parser.add_argument("--config", default=DEFAULT_CONFIG, type=Path)
    parser.add_argument(
        "--html", action="store_true", help="also write the intermediate HTML preview"
    )
    parser.add_argument(
        "--png", action="store_true", help="also write a PNG of the first page"
    )
    parser.add_argument(
        "--no-pdfa",
        action="store_true",
        help="skip PDF/A conformance (smaller, non-archival)",
    )
    args = parser.parse_args(argv)

    config = load_config(args.config)
    sources = [Path(s) for s in args.sources]
    if not sources:
        exclude = set(config.get("exclude", []))
        sources = sorted(
            p
            for p in Path(".").rglob("*.md")
            if not any(part.startswith(".") for part in p.parts)
            and str(p) not in exclude
            and p.name != "README.md"
        )

    if not sources:
        print("Nie znaleziono zadnych dokumentow do wygenerowania.", file=sys.stderr)
        return 1

    failures = 0
    for source in sources:
        if not source.is_file():
            print(f"! pomijam {source}: brak pliku", file=sys.stderr)
            failures += 1
            continue
        try:
            pdf_path = render_one(source, args.out_dir, config, args)
        except Exception as exc:  # noqa: BLE001 - report and continue
            print(f"! {source}: {exc}", file=sys.stderr)
            failures += 1
            continue
        if args.png:
            preview_png(pdf_path)
        print(describe(pdf_path))

    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    print(f"\nGotowe ({stamp}), katalog: {args.out_dir}/")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
