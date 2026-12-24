"""Render the association's Markdown (or WordCraft DOCX) documents via wordcraft-cli.

Reuses the Polish legal structure and microtypography pipeline from
``tools/pdf/render.py`` and compiles each Markdown document into a headless
``wordcraft-cli run`` command script that produces a native, editable WordCraft
``.docx`` file (with semantic styles, OOXML multilevel ZTP lists, A4 page setup,
running header, ``Strona X z Y`` footer, Polish proofing language, and document
properties) and/or a strict-checked ``.pdf`` export.

When invoked with an existing ``.docx`` file, validates it and renders it to PDF
with ``wordcraft-cli convert --update-fields --strict``.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
PDF_TOOLS_DIR = REPO_ROOT / "tools" / "pdf"
if str(PDF_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(PDF_TOOLS_DIR))

from markdown_it import MarkdownIt  # noqa: E402
from render import (  # noqa: E402
    DEFAULT_CONFIG,
    PAGEBREAK,
    _Element,
    apply_polish_typography,
    build_metadata,
    enhance_legal_structure,
    load_config,
    parse_html_fragment,
    polish_typography_text,
    split_front_matter,
)

# A4 geometry in points (1 cm = 28.3465 pt).
MARGIN_TOP_PT = 70.87  # 2.5 cm
MARGIN_LEFT_PT = 70.87  # 2.5 cm (KRS / archival binding margin)
MARGIN_RIGHT_PT = 62.36  # 2.2 cm
MARGIN_BOTTOM_PT = 62.36  # 2.2 cm
HF_DISTANCE_PT = 34.0  # ~1.2 cm from page edge

BLACK = {"Rgb": [0, 0, 0]}
SOFT_INK = {"Rgb": [68, 68, 68]}
DEFAULT_FONT = "Caladea"
MONO_FONT = "DejaVu Sans Mono"


def _cmd(command: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    if params is None:
        return {"command": command}
    return {"command": command, "params": params}


def _primary_font(style_vars: dict[str, Any]) -> str:
    raw = str(style_vars.get("font-body") or style_vars.get("font_body") or "")
    for candidate in raw.split(","):
        cleaned = candidate.strip().strip('"').strip("'")
        if cleaned and cleaned.lower() not in {"serif", "sans-serif", "monospace"}:
            return cleaned
    return DEFAULT_FONT


def _body_size_pt(style_vars: dict[str, Any]) -> float:
    raw = str(style_vars.get("font-size") or style_vars.get("font_size") or "11pt")
    raw = raw.strip().lower().removesuffix("pt").strip()
    try:
        return float(raw)
    except ValueError:
        return 11.0


def _polish_quotes_plain(text: str) -> str:
    out: list[str] = []
    opened = False
    for ch in text:
        if ch == '"':
            out.append("\u201e" if not opened else "\u201d")
            opened = not opened
        else:
            out.append(ch)
    return "".join(out)


def _markdown_to_tree(markdown_text: str) -> _Element:
    md = MarkdownIt(
        "gfm-like",
        {
            "html": True,
            "typographer": False,
            "linkify": False,
        },
    )
    raw = md.render(markdown_text)
    raw = PAGEBREAK.sub('<div class="pagebreak"></div>', raw)
    tree = parse_html_fragment(raw)
    enhance_legal_structure(tree)
    apply_polish_typography(tree)
    return tree


class _WordCraftBuilder:
    """Compile a polished legal HTML fragment tree into WordCraft commands."""

    def __init__(
        self,
        *,
        font: str,
        size_pt: float,
        meta: dict[str, str],
        running_title: str,
    ) -> None:
        self.font = font
        self.size_pt = size_pt
        self.meta = meta
        self.running_title = running_title
        self.commands: list[dict[str, Any]] = []
        self._has_content = False
        self._list_counter = 0

    def build(self, root: _Element) -> list[dict[str, Any]]:
        self._setup_page_and_styles()
        self._setup_headers_and_footers()
        self.commands.append(_cmd("caret.docEnd"))

        self._emit_blocks(root.children)

        self.commands.append(
            _cmd("review.language", {"lang": "pl-PL", "scope": "document"})
        )
        props: dict[str, str] = {}
        if self.meta.get("title"):
            props["title"] = self.meta["title"]
        if self.meta.get("author"):
            props["author"] = self.meta["author"]
        if self.meta.get("description"):
            props["subject"] = self.meta["description"]
        if self.meta.get("keywords"):
            props["keywords"] = self.meta["keywords"]
        if props:
            self.commands.append(_cmd("file.properties", props))
        return self.commands

    def _setup_page_and_styles(self) -> None:
        base_leading = {"rule": "multiple", "value": 1.45}
        self.commands.extend(
            [
                _cmd("tools.autocorrect", {"enabled": False}),
                _cmd("layout.size", {"name": "A4"}),
                _cmd(
                    "layout.margins",
                    {
                        "top": MARGIN_TOP_PT,
                        "bottom": MARGIN_BOTTOM_PT,
                        "left": MARGIN_LEFT_PT,
                        "right": MARGIN_RIGHT_PT,
                    },
                ),
                _cmd(
                    "hf.position",
                    {"header": HF_DISTANCE_PT, "footer": HF_DISTANCE_PT},
                ),
                _cmd("layout.hyphenation", {"value": True, "limit": 2}),
                _cmd(
                    "styles.modify",
                    {
                        "style": "Normal",
                        "chr": {
                            "font": self.font,
                            "size": self.size_pt,
                            "color": BLACK,
                        },
                        "para": {
                            "align": "justify",
                            "lineSpacing": base_leading,
                            "spaceBefore": 0.0,
                            "spaceAfter": 5.5,
                            "widowControl": True,
                        },
                    },
                ),
                _cmd(
                    "styles.modify",
                    {
                        "style": "ListParagraph",
                        "chr": {
                            "font": self.font,
                            "size": self.size_pt,
                            "color": BLACK,
                        },
                        "para": {
                            "align": "justify",
                            "lineSpacing": base_leading,
                            "spaceBefore": 0.0,
                            "spaceAfter": 3.0,
                            "widowControl": True,
                        },
                    },
                ),
                _cmd(
                    "styles.modify",
                    {
                        "style": "Heading1",
                        "chr": {
                            "font": self.font,
                            "size": round(self.size_pt * 1.36, 1),
                            "bold": True,
                            "caps": True,
                            "spacing": 0.5,
                            "color": BLACK,
                        },
                        "para": {
                            "align": "center",
                            "lineSpacing": {"rule": "multiple", "value": 1.3},
                            "spaceBefore": 0.0,
                            "spaceAfter": 14.0,
                            "keepNext": True,
                            "keepLines": True,
                            "suppressHyphens": True,
                        },
                    },
                ),
                _cmd(
                    "styles.modify",
                    {
                        "style": "Subtitle",
                        "chr": {
                            "font": self.font,
                            "size": round(self.size_pt * 0.96, 1),
                            "bold": False,
                            "italic": True,
                            "color": SOFT_INK,
                        },
                        "para": {
                            "align": "center",
                            "lineSpacing": {"rule": "multiple", "value": 1.3},
                            "spaceBefore": 0.0,
                            "spaceAfter": 14.0,
                            "keepNext": True,
                            "suppressHyphens": True,
                        },
                    },
                ),
                _cmd(
                    "styles.modify",
                    {
                        "style": "Heading2",
                        "chr": {
                            "font": self.font,
                            "size": round(self.size_pt * 1.12, 1),
                            "bold": True,
                            "color": BLACK,
                        },
                        "para": {
                            "align": "left",
                            "lineSpacing": {"rule": "multiple", "value": 1.3},
                            "spaceBefore": 16.0,
                            "spaceAfter": 6.0,
                            "keepNext": True,
                            "keepLines": True,
                            "suppressHyphens": True,
                        },
                    },
                ),
                _cmd("styles.create", {"name": "Rozdzial", "basedOn": "Heading2"}),
                _cmd(
                    "styles.modify",
                    {
                        "style": "Rozdzial",
                        "chr": {
                            "font": self.font,
                            "size": round(self.size_pt * 1.12, 1),
                            "bold": True,
                            "color": BLACK,
                        },
                        "para": {
                            "align": "center",
                            "lineSpacing": {"rule": "multiple", "value": 1.35},
                            "spaceBefore": 18.0,
                            "spaceAfter": 8.5,
                            "keepNext": True,
                            "keepLines": True,
                            "suppressHyphens": True,
                        },
                    },
                ),
                _cmd("styles.create", {"name": "Uchwala", "basedOn": "Heading2"}),
                _cmd(
                    "styles.modify",
                    {
                        "style": "Uchwala",
                        "chr": {
                            "font": self.font,
                            "size": round(self.size_pt * 1.12, 1),
                            "bold": True,
                            "color": BLACK,
                        },
                        "para": {
                            "align": "center",
                            "spaceBefore": 16.0,
                            "spaceAfter": 5.0,
                            "keepNext": True,
                            "keepLines": True,
                            "suppressHyphens": True,
                        },
                    },
                ),
                _cmd(
                    "styles.modify",
                    {
                        "style": "Heading3",
                        "chr": {
                            "font": self.font,
                            "size": round(self.size_pt * 1.04, 1),
                            "bold": True,
                            "color": BLACK,
                        },
                        "para": {
                            "align": "left",
                            "spaceBefore": 13.0,
                            "spaceAfter": 5.0,
                            "keepNext": True,
                            "keepLines": True,
                            "suppressHyphens": True,
                        },
                    },
                ),
                _cmd("styles.create", {"name": "Podrozdzial", "basedOn": "Heading3"}),
                _cmd(
                    "styles.modify",
                    {
                        "style": "Podrozdzial",
                        "chr": {
                            "font": self.font,
                            "size": round(self.size_pt * 1.04, 1),
                            "bold": True,
                            "color": BLACK,
                        },
                        "para": {
                            "align": "center",
                            "spaceBefore": 14.0,
                            "spaceAfter": 5.5,
                            "keepNext": True,
                            "keepLines": True,
                            "suppressHyphens": True,
                        },
                    },
                ),
                _cmd("styles.create", {"name": "Paragraf", "basedOn": "Heading3"}),
                _cmd(
                    "styles.modify",
                    {
                        "style": "Paragraf",
                        "chr": {
                            "font": self.font,
                            "size": round(self.size_pt * 1.02, 1),
                            "bold": True,
                            "italic": False,
                            "color": BLACK,
                        },
                        "para": {
                            "align": "center",
                            "spaceBefore": 11.5,
                            "spaceAfter": 4.0,
                            "keepNext": True,
                            "keepLines": True,
                            "suppressHyphens": True,
                        },
                    },
                ),
                _cmd(
                    "styles.modify",
                    {
                        "style": "Heading4",
                        "chr": {
                            "font": self.font,
                            "size": round(self.size_pt * 1.02, 1),
                            "bold": True,
                            "italic": False,
                            "color": BLACK,
                        },
                        "para": {
                            "align": "left",
                            "spaceBefore": 11.0,
                            "spaceAfter": 4.0,
                            "keepNext": True,
                            "keepLines": True,
                            "suppressHyphens": True,
                        },
                    },
                ),
                _cmd(
                    "styles.create",
                    {"name": "ParagrafPodrozdzialu", "basedOn": "Heading4"},
                ),
                _cmd(
                    "styles.modify",
                    {
                        "style": "ParagrafPodrozdzialu",
                        "chr": {
                            "font": self.font,
                            "size": round(self.size_pt * 1.02, 1),
                            "bold": True,
                            "italic": False,
                            "color": BLACK,
                        },
                        "para": {
                            "align": "center",
                            "spaceBefore": 11.5,
                            "spaceAfter": 4.0,
                            "keepNext": True,
                            "keepLines": True,
                            "suppressHyphens": True,
                        },
                    },
                ),
                _cmd("styles.create", {"name": "Wprowadzenie", "basedOn": "Normal"}),
                _cmd(
                    "styles.modify",
                    {
                        "style": "Wprowadzenie",
                        "para": {
                            "align": "justify",
                            "spaceBefore": 0.0,
                            "spaceAfter": 3.0,
                            "keepNext": True,
                            "widowControl": True,
                        },
                    },
                ),
                _cmd("styles.create", {"name": "Podpis", "basedOn": "Normal"}),
                _cmd(
                    "styles.modify",
                    {
                        "style": "Podpis",
                        "chr": {
                            "font": self.font,
                            "size": self.size_pt,
                            "color": SOFT_INK,
                        },
                        "para": {
                            "align": "left",
                            "spaceBefore": 18.0,
                            "spaceAfter": 4.0,
                            "keepLines": True,
                            "suppressHyphens": True,
                        },
                    },
                ),
            ]
        )

    def _emit_footer_fields(self) -> None:
        self.commands.extend(
            [
                _cmd("para.alignCenter"),
                _cmd("para.spacing", {"before": 0.0, "after": 0.0}),
                _cmd("format.font", {"name": self.font}),
                _cmd("format.size", {"size": 9.0}),
                _cmd("format.color", {"color": "444444"}),
                _cmd("text.insert", {"text": "Strona "}),
                _cmd("insert.field", {"instr": "PAGE"}),
                _cmd("text.insert", {"text": " z "}),
                _cmd("insert.field", {"instr": "NUMPAGES"}),
            ]
        )

    def _setup_headers_and_footers(self) -> None:
        # Default header/footer are created before enabling differentFirstPage
        # so they populate pages 2+ cleanly even on single-page documents.
        self.commands.extend(
            [
                _cmd("insert.createHeader"),
                _cmd("para.alignCenter"),
                _cmd("para.spacing", {"before": 0.0, "after": 4.0}),
                _cmd(
                    "para.borders",
                    {
                        "kind": "bottom",
                        "width": 0.5,
                        "color": "CCCCCC",
                        "style": "single",
                    },
                ),
                _cmd("format.font", {"name": self.font}),
                _cmd("format.size", {"size": 8.5}),
                _cmd("format.color", {"color": "444444"}),
                _cmd("text.insert", {"text": self.running_title}),
                _cmd("insert.closeHeader"),
                _cmd("insert.createFooter"),
            ]
        )
        self._emit_footer_fields()
        self.commands.extend(
            [
                _cmd("insert.closeHeader"),
                _cmd("layout.differentFirstPage"),
                _cmd("insert.createFooter", {"page": 0}),
            ]
        )
        self._emit_footer_fields()
        self.commands.append(_cmd("insert.closeHeader"))

    def _start_paragraph(self, style: str, *, clear_list: bool = True) -> None:
        if self._has_content:
            self.commands.append(_cmd("text.newParagraph"))
            if clear_list:
                self.commands.append(_cmd("para.numbering", {"off": True}))
        self._has_content = True
        self.commands.append(_cmd("styles.apply", {"style": style}))
        self.commands.append(_cmd("para.reset"))
        self.commands.append(_cmd("format.resetChar"))

    def _emit_inline(
        self,
        children: list[_Element | str],
        *,
        bold: bool = False,
        italic: bool = False,
        code: bool = False,
        unwrap_strong: bool = False,
    ) -> None:
        for child in children:
            if isinstance(child, str):
                text = child.replace("\n", " ")
                if not text:
                    continue
                self.commands.append(_cmd("format.bold", {"value": bold}))
                self.commands.append(_cmd("format.italic", {"value": italic}))
                if code:
                    self.commands.append(_cmd("format.font", {"name": MONO_FONT}))
                    self.commands.append(
                        _cmd("format.size", {"size": round(self.size_pt * 0.9, 1)})
                    )
                else:
                    self.commands.append(_cmd("format.font", {"name": self.font}))
                    self.commands.append(_cmd("format.size", {"size": self.size_pt}))
                self.commands.append(_cmd("text.insert", {"text": text}))
                continue

            tag = child.tag
            if tag == "br":
                self.commands.append(_cmd("text.lineBreak"))
            elif tag in ("strong", "b"):
                self._emit_inline(
                    child.children,
                    bold=bold if unwrap_strong else True,
                    italic=italic,
                    code=code,
                    unwrap_strong=unwrap_strong,
                )
            elif tag in ("em", "i"):
                self._emit_inline(
                    child.children,
                    bold=bold,
                    italic=True,
                    code=code,
                    unwrap_strong=unwrap_strong,
                )
            elif tag == "code":
                self._emit_inline(
                    child.children,
                    bold=bold,
                    italic=italic,
                    code=True,
                    unwrap_strong=unwrap_strong,
                )
            else:
                self._emit_inline(
                    child.children,
                    bold=bold,
                    italic=italic,
                    code=code,
                    unwrap_strong=unwrap_strong,
                )

    def _emit_chapter(self, el: _Element) -> None:
        self._start_paragraph("Rozdzial")
        num_el = next(
            (
                c
                for c in el.children
                if isinstance(c, _Element) and c.has_class("chapter-number")
            ),
            None,
        )
        title_el = next(
            (
                c
                for c in el.children
                if isinstance(c, _Element) and c.has_class("chapter-title")
            ),
            None,
        )
        if num_el is not None:
            self.commands.extend(
                [
                    _cmd("format.bold", {"value": True}),
                    _cmd("format.size", {"size": round(self.size_pt * 0.96, 1)}),
                    _cmd("format.spacing", {"points": 0.4}),
                    _cmd("text.insert", {"text": num_el.plain_text().strip()}),
                ]
            )
        if title_el is not None:
            self.commands.extend(
                [
                    _cmd("text.lineBreak"),
                    _cmd("format.bold", {"value": True}),
                    _cmd("format.size", {"size": round(self.size_pt * 1.12, 1)}),
                    _cmd("format.spacing", {"points": 0.0}),
                    _cmd("text.insert", {"text": title_el.plain_text().strip()}),
                ]
            )

    def _emit_heading(self, el: _Element, prev_el: _Element | None) -> None:
        if el.has_class("chapter"):
            self._emit_chapter(el)
            return

        tight_top = prev_el is not None and (
            prev_el.has_class("chapter") or prev_el.has_class("subchapter")
        )
        if el.tag == "h1":
            style = "Heading1"
            bold_default = True
        elif el.has_class("resolution"):
            style = "Uchwala"
            bold_default = True
        elif el.has_class("section-num") or el.has_class("section-titled"):
            style = "ParagrafPodrozdzialu" if el.tag == "h4" else "Paragraf"
            bold_default = True
        elif el.has_class("subchapter"):
            style = "Podrozdzial"
            bold_default = True
        elif el.tag == "h2":
            style = "Heading2"
            bold_default = True
        elif el.tag == "h3":
            style = "Heading3"
            bold_default = True
        else:
            style = "Heading4"
            bold_default = True

        self._start_paragraph(style)
        if tight_top and (
            el.has_class("section-num") or el.has_class("section-titled")
        ):
            self.commands.append(_cmd("para.spacing", {"before": 6.5, "after": 4.0}))
        self.commands.append(_cmd("format.bold", {"value": bold_default}))
        self.commands.append(_cmd("text.insert", {"text": el.plain_text().strip()}))

    def _emit_paragraph(
        self,
        el: _Element,
        prev_el: _Element | None,
        *,
        in_closing: bool = False,
        is_first_closing: bool = False,
        is_last_closing: bool = False,
    ) -> None:
        if el.has_class("doc-subtitle"):
            self._start_paragraph("Subtitle")
            self._emit_inline(el.children, italic=True, unwrap_strong=True)
            return

        if el.has_class("signature-line"):
            self._start_paragraph("Podpis")
            if in_closing:
                self.commands.append(
                    _cmd("para.spacing", {"before": 20.0, "after": 4.0})
                )
                self.commands.append(
                    _cmd("para.keepNext", {"value": not is_last_closing})
                )
            self.commands.append(_cmd("text.insert", {"text": el.plain_text().strip()}))
            return

        if el.has_class("list-intro"):
            self._start_paragraph("Wprowadzenie")
            self._emit_inline(el.children)
            return

        self._start_paragraph("Normal")
        if in_closing:
            self.commands.append(_cmd("para.alignLeft"))
            self.commands.append(_cmd("para.keepNext", {"value": not is_last_closing}))
            self._emit_inline(el.children)
            return

        # Resolution preamble right under "Uchwała nr N".
        if (
            prev_el is not None
            and prev_el.has_class("resolution")
            and len([c for c in el.children if isinstance(c, _Element)]) == 1
            and isinstance(el.children[0], _Element)
            and el.children[0].tag == "strong"
        ):
            self.commands.append(_cmd("para.alignCenter"))
            self.commands.append(_cmd("para.keepLines", {"value": True}))
            self.commands.append(_cmd("para.keepNext", {"value": True}))

        if el.has_class("doc-meta"):
            self.commands.append(_cmd("para.alignLeft"))
            self.commands.append(_cmd("para.keepNext", {"value": True}))

        self._emit_inline(el.children)

    def _collect_level_specs(self, root_list: _Element) -> list[dict[str, Any]]:
        """Inspect a list subtree and derive the exact OOXML multilevel format
        per nesting depth so Polish ZTP markers (1. / 1) / a) / –) are native."""
        depth_kinds: dict[int, str] = {}

        def walk(lst: _Element, depth: int) -> None:
            if depth not in depth_kinds:
                if lst.has_class("legal-clauses"):
                    depth_kinds[depth] = "clauses"
                elif lst.has_class("legal-points"):
                    depth_kinds[depth] = "points"
                elif lst.has_class("legal-letters"):
                    depth_kinds[depth] = "letters"
                elif lst.has_class("legal-tiret") or lst.tag == "ul":
                    depth_kinds[depth] = "tiret"
                else:
                    depth_kinds[depth] = "decimal" if depth == 0 else "letters"
            for li in lst.children:
                if not isinstance(li, _Element) or li.tag != "li":
                    continue
                for sub in li.children:
                    if isinstance(sub, _Element) and sub.tag in ("ol", "ul"):
                        walk(sub, depth + 1)

        walk(root_list, 0)
        max_depth = max(depth_kinds) if depth_kinds else 0

        levels: list[dict[str, Any]] = []
        # Indentation ladder in pt (base shifts right slightly when points start at 0).
        base_offset = 10.0 if depth_kinds.get(0) in ("points", "tiret") else 0.0
        for depth in range(max_depth + 1):
            kind = depth_kinds.get(depth, "tiret")
            aligned = base_offset + depth * 18.0
            step = 20.0 if kind in ("points", "clauses", "decimal") else 15.0
            indent = aligned + step
            n = depth + 1
            if kind in ("clauses", "decimal"):
                spec = {"format": "decimal", "text": f"%{n}."}
            elif kind == "points":
                spec = {"format": "decimal", "text": f"%{n})"}
            elif kind == "letters":
                spec = {"format": "lowerLetter", "text": f"%{n})"}
            else:
                spec = {"format": "bullet", "text": "\u2013"}
            spec.update(
                {
                    "alignedAt": aligned,
                    "indentAt": indent,
                    "follow": "tab",
                    "tabAt": indent,
                    "font": self.font,
                }
            )
            levels.append(spec)
        return levels

    def _emit_list(self, root_list: _Element) -> None:
        levels = self._collect_level_specs(root_list)
        self._list_counter += 1
        list_name = f"ZtpList{self._list_counter}"
        started = False

        def emit_items(lst: _Element, depth: int) -> None:
            nonlocal started
            for child in lst.children:
                if not isinstance(child, _Element) or child.tag != "li":
                    continue
                inline_parts: list[_Element | str] = []
                nested_lists: list[_Element] = []
                extra_paras: list[_Element] = []
                for sub in child.children:
                    if isinstance(sub, _Element) and sub.tag in ("ol", "ul"):
                        nested_lists.append(sub)
                    elif isinstance(sub, _Element) and sub.tag == "p":
                        if not inline_parts and not extra_paras:
                            inline_parts.extend(sub.children)
                        else:
                            extra_paras.append(sub)
                    else:
                        inline_parts.append(sub)

                if not started:
                    self._start_paragraph("ListParagraph", clear_list=True)
                    self.commands.append(
                        _cmd(
                            "list.define",
                            {
                                "name": list_name,
                                "apply": True,
                                "levels": levels,
                            },
                        )
                    )
                    started = True
                else:
                    self.commands.append(_cmd("text.newParagraph"))
                    self.commands.append(_cmd("para.listLevel", {"level": depth}))
                    self.commands.append(_cmd("format.resetChar"))

                space_after = (
                    4.5 if depth == 0 and lst.has_class("legal-clauses") else 3.0
                )
                self.commands.append(
                    _cmd("para.spacing", {"before": 0.0, "after": space_after})
                )
                if nested_lists:
                    self.commands.append(_cmd("para.keepNext", {"value": True}))
                    self.commands.append(_cmd("para.keepLines", {"value": False}))
                else:
                    self.commands.append(_cmd("para.keepNext", {"value": False}))
                    self.commands.append(_cmd("para.keepLines", {"value": True}))

                # Strip leading/trailing whitespace introduced by Markdown indentation.
                while (
                    inline_parts
                    and isinstance(inline_parts[0], str)
                    and not inline_parts[0].strip()
                ):
                    inline_parts.pop(0)
                while (
                    inline_parts
                    and isinstance(inline_parts[-1], str)
                    and not inline_parts[-1].strip()
                ):
                    inline_parts.pop()
                if inline_parts and isinstance(inline_parts[0], str):
                    inline_parts[0] = inline_parts[0].lstrip()
                if inline_parts and isinstance(inline_parts[-1], str):
                    inline_parts[-1] = inline_parts[-1].rstrip()

                self._emit_inline(inline_parts)

                for extra in extra_paras:
                    self._start_paragraph("Normal", clear_list=True)
                    self._emit_inline(extra.children)

                for sub_list in nested_lists:
                    emit_items(sub_list, depth + 1)

        emit_items(root_list, 0)

    def _emit_blockquote(self, el: _Element) -> None:
        for child in el.children:
            if not isinstance(child, _Element):
                continue
            if child.tag == "p":
                self._start_paragraph("Normal")
                self.commands.append(_cmd("para.indents", {"left": 18.0}))
                self.commands.append(
                    _cmd(
                        "para.borders",
                        {
                            "kind": "left",
                            "width": 1.5,
                            "color": "999999",
                            "style": "single",
                        },
                    )
                )
                self.commands.append(_cmd("format.color", {"color": "444444"}))
                self._emit_inline(child.children)

    def _emit_closing_block(self, el: _Element) -> None:
        children = [c for c in el.children if isinstance(c, _Element)]
        if not children:
            return
        # Slim hairline separator kept glued to the adoption clause below it.
        self._start_paragraph("Normal")
        self.commands.extend(
            [
                _cmd("format.size", {"size": 2.0}),
                _cmd("para.lineSpacing", {"value": 1.0}),
                _cmd("para.spacing", {"before": 14.0, "after": 10.0}),
                _cmd("para.keepNext", {"value": True}),
                _cmd(
                    "para.borders",
                    {
                        "kind": "bottom",
                        "width": 0.5,
                        "color": "999999",
                        "style": "single",
                    },
                ),
            ]
        )
        for idx, child in enumerate(children):
            if child.tag == "p":
                self._emit_paragraph(
                    child,
                    children[idx - 1] if idx > 0 else None,
                    in_closing=True,
                    is_first_closing=(idx == 0),
                    is_last_closing=(idx == len(children) - 1),
                )

    def _emit_blocks(self, children: list[_Element | str]) -> None:
        els = [c for c in children if isinstance(c, _Element)]
        for idx, el in enumerate(els):
            prev_el = els[idx - 1] if idx > 0 else None
            tag = el.tag
            if tag == "div" and el.has_class("pagebreak"):
                self.commands.append(_cmd("text.pageBreak"))
            elif tag == "div" and el.has_class("closing-block"):
                self._emit_closing_block(el)
            elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
                self._emit_heading(el, prev_el)
            elif tag == "p":
                self._emit_paragraph(el, prev_el)
            elif tag in ("ol", "ul"):
                self._emit_list(el)
            elif tag == "blockquote":
                self._emit_blockquote(el)
            elif tag == "hr":
                self._start_paragraph("Normal")
                self.commands.append(
                    _cmd("para.spacing", {"before": 8.0, "after": 8.0})
                )
                self.commands.append(
                    _cmd(
                        "para.borders",
                        {
                            "kind": "bottom",
                            "width": 0.5,
                            "color": "999999",
                            "style": "single",
                        },
                    )
                )


def _require_wordcraft_cli() -> str:
    binary = shutil.which("wordcraft-cli")
    if not binary:
        raise RuntimeError(
            "Nie znaleziono polecenia 'wordcraft-cli' w PATH. "
            "Zainstaluj WordCraft CLI przed uruchomieniem tego renderera."
        )
    return binary


def _validate_docx(cli: str, docx_path: Path) -> None:
    proc = subprocess.run(
        [cli, "validate", str(docx_path)],
        text=True,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stdout + proc.stderr).strip()
        raise RuntimeError(f"Walidacja {docx_path} nie powiodła się: {detail}")


def _render_png(cli: str, source: Path, out_png: Path, page: int = 1) -> None:
    proc = subprocess.run(
        [
            cli,
            "render",
            str(source),
            str(out_png),
            "--page",
            str(page),
            "--scale",
            "2",
            "--strict",
        ],
        text=True,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Render PNG nie powiódł się: {proc.stderr.strip()}")


def _describe_docx(cli: str, docx_path: Path) -> str:
    proc = subprocess.run(
        [cli, "info", str(docx_path)],
        text=True,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        return f"  {docx_path}"
    info = json.loads(proc.stdout)
    size_kb = docx_path.stat().st_size // 1024
    props = info.get("properties", {})
    lines = [
        f"  {docx_path}  ({info.get('pages', '?')} str., "
        f"{info.get('words', '?')} słów, {size_kb} KB, validate: PASS)"
    ]
    for label, key in [
        ("Tytuł", "title"),
        ("Autor", "creator"),
        ("Temat", "subject"),
        ("Słowa kluczowe", "keywords"),
    ]:
        val = props.get(key)
        if val:
            lines.append(f"      {label}: {val}")
    return "\n".join(lines)


def render_markdown(
    cli: str,
    source: Path,
    out_dir: Path,
    config: dict[str, Any],
    args: argparse.Namespace,
) -> tuple[Path | None, Path | None]:
    text = source.read_text(encoding="utf-8")
    front, markdown_text = split_front_matter(text)
    meta = build_metadata(config, front, source, markdown_text)
    style_vars = dict(config.get("style", {}))
    style_vars.update(front.get("style", {}))

    tree = _markdown_to_tree(markdown_text)
    running_title = polish_typography_text(_polish_quotes_plain(meta["title"]))

    builder = _WordCraftBuilder(
        font=_primary_font(style_vars),
        size_pt=_body_size_pt(style_vars),
        meta=meta,
        running_title=running_title,
    )
    commands = builder.build(tree)

    out_dir.mkdir(parents=True, exist_ok=True)
    stem = source.stem

    docx_path: Path | None = None
    pdf_path: Path | None = None
    if not args.pdf_only:
        docx_path = args.docx_out if args.docx_out else (out_dir / f"{stem}.docx")
        docx_path.parent.mkdir(parents=True, exist_ok=True)
    if not args.docx_only:
        pdf_path = out_dir / f"{stem}.pdf"
        pdf_path.parent.mkdir(parents=True, exist_ok=True)

    if docx_path is not None:
        commands.append(_cmd("file.save", {"path": str(docx_path.resolve())}))
    if pdf_path is not None:
        commands.append(
            _cmd("file.exportPdf", {"path": str(pdf_path.resolve()), "strict": True})
        )

    payload = {"commands": commands}
    if args.dump_script:
        script_path = out_dir / f"{stem}.wordcraft.json"
        script_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    proc = subprocess.run(
        [cli, "run", "--script", "-"],
        input=json.dumps(payload, ensure_ascii=False),
        text=True,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip())

    if docx_path is not None:
        _validate_docx(cli, docx_path)
    if args.png:
        png_src = docx_path or pdf_path
        if png_src is not None:
            _render_png(cli, png_src, out_dir / f"{stem}.p1.png")

    return docx_path, pdf_path


def render_docx(
    cli: str,
    source: Path,
    out_dir: Path,
    args: argparse.Namespace,
) -> Path:
    _validate_docx(cli, source)
    out_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = out_dir / f"{source.stem}.pdf"
    proc = subprocess.run(
        [
            cli,
            "convert",
            str(source),
            str(pdf_path),
            "--update-fields",
            "--strict",
        ],
        text=True,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip())
    if args.png:
        _render_png(cli, source, out_dir / f"{source.stem}.p1.png")
    return pdf_path


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Render Markdown or WordCraft DOCX documents via wordcraft-cli."
    )
    parser.add_argument(
        "sources",
        nargs="*",
        default=[],
        help="Markdown (.md) or WordCraft (.docx) files (default: tracked .md files)",
    )
    parser.add_argument("--out-dir", default=Path("out/wordcraft"), type=Path)
    parser.add_argument("--config", default=DEFAULT_CONFIG, type=Path)
    parser.add_argument(
        "--docx-out",
        type=Path,
        default=None,
        help="explicit output path for the generated .docx (single source only)",
    )
    parser.add_argument(
        "--docx-only", action="store_true", help="only write .docx output"
    )
    parser.add_argument(
        "--pdf-only", action="store_true", help="only write .pdf output"
    )
    parser.add_argument(
        "--png", action="store_true", help="also write a PNG preview of page 1"
    )
    parser.add_argument(
        "--dump-script",
        action="store_true",
        help="also save the generated wordcraft-cli JSON script",
    )
    args = parser.parse_args(argv)

    if args.docx_only and args.pdf_only:
        print("! nie można łączyć --docx-only i --pdf-only", file=sys.stderr)
        return 1

    cli = _require_wordcraft_cli()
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

    if args.docx_out and len(sources) != 1:
        print("! --docx-out wymaga dokładnie jednego pliku źródłowego", file=sys.stderr)
        return 1

    failures = 0
    for source in sources:
        if not source.is_file():
            print(f"! pomijam {source}: brak pliku", file=sys.stderr)
            failures += 1
            continue
        try:
            if source.suffix.lower() == ".docx":
                pdf_path = render_docx(cli, source, args.out_dir, args)
                print(_describe_docx(cli, source))
                size_kb = pdf_path.stat().st_size // 1024
                print(f"  -> PDF: {pdf_path} ({size_kb} KB)")
            else:
                docx_path, pdf_path = render_markdown(
                    cli, source, args.out_dir, config, args
                )
                if docx_path is not None:
                    print(_describe_docx(cli, docx_path))
                if pdf_path is not None:
                    size_kb = pdf_path.stat().st_size // 1024
                    print(f"  -> PDF: {pdf_path} ({size_kb} KB)")
        except Exception as exc:  # noqa: BLE001
            print(f"! {source}: {exc}", file=sys.stderr)
            failures += 1

    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    print(f"\nGotowe ({stamp}), katalog: {args.out_dir}/")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
