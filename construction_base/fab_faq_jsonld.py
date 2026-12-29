#!/usr/bin/env python3
"""Injecte le balisage JSON-LD FAQPage (Schema.org) dans faq.html depuis parkeco_faq.json."""
from __future__ import annotations

import html as html_lib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from chemins_projet import DATA_DIR

FAQ_JSON = DATA_DIR / "parkeco_faq.json"
FAQ_HTML = ROOT / "faq.html"
MARKER_START = "<!-- faq-jsonld:start -->"
MARKER_END = "<!-- faq-jsonld:end -->"
FAQ_LIST_RE = re.compile(
    r'(<div id="faq-list" class="faq-list" role="list">)(.*?)(</div>\s*</section>)',
    re.DOTALL,
)
MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((/[^)\s]+|https://[^)\s]+)\)")


def answer_for_schema(text: str) -> str:
    plain = MD_LINK_RE.sub(r"\1 (\2)", str(text or ""))
    return " ".join(plain.split())


def format_faq_inline_html(text: str) -> str:
    parts: list[str] = []
    last = 0
    for match in MD_LINK_RE.finditer(text):
        parts.append(html_lib.escape(text[last:match.start()]))
        href = html_lib.escape(match.group(2), quote=True)
        label = html_lib.escape(match.group(1))
        parts.append(f'<a href="{href}">{label}</a>')
        last = match.end()
    parts.append(html_lib.escape(text[last:]))
    escaped = "".join(parts)
    escaped = escaped.replace(
        "contact@parkeco.fr",
        '<a href="mailto:contact@parkeco.fr?subject=Question%20ou%20suggestion%20concernant%20ParkEco">'
        "contact@parkeco.fr</a>",
    )
    return escaped.replace("\n", "<br>")


def format_faq_answer_html(answer: str) -> str:
    text = str(answer or "").strip()
    if not text:
        return "<p></p>"
    blocks = [block.strip() for block in re.split(r"\n\s*\n", text) if block.strip()]
    return "".join(f"<p>{format_faq_inline_html(block)}</p>" for block in blocks)


def build_faq_list_html(items: list[dict]) -> str:
    parts: list[str] = []
    for index, item in enumerate(items):
        question = html_lib.escape(str(item.get("question") or "").strip())
        if not question:
            continue
        answer_id = f"faq-answer-{index}"
        question_id = f"faq-question-{index}"
        parts.append(
            '<div class="faq-item" role="listitem">'
            '<h2 class="faq-question-heading">'
            f'<button type="button" class="faq-question" id="{question_id}" '
            f'aria-expanded="false" aria-controls="{answer_id}">'
            f'<span class="faq-question-text">{question}</span>'
            '<span class="faq-icon" aria-hidden="true"></span>'
            "</button></h2>"
            f'<div id="{answer_id}" class="faq-answer" role="region" '
            f'aria-labelledby="{question_id}" aria-hidden="true">'
            f'<div class="faq-answer-inner">{format_faq_answer_html(item.get("answer", ""))}</div>'
            "</div></div>"
        )
    return "\n        ".join(parts)


def update_faq_list_html(html: str, items: list[dict]) -> str:
    inner = build_faq_list_html(items)
    if not inner or not FAQ_LIST_RE.search(html):
        return html
    return FAQ_LIST_RE.sub(
        lambda m: f"{m.group(1)}\n        {inner}\n      {m.group(3)}",
        html,
        count=1,
    )


def build_faq_schema(items: list[dict]) -> dict:
    return {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [
            {
                "@type": "Question",
                "name": str(item.get("question", "")).strip(),
                "acceptedAnswer": {
                    "@type": "Answer",
                    "text": answer_for_schema(item.get("answer", "")),
                },
            }
            for item in items
            if str(item.get("question", "")).strip()
        ],
    }


def render_jsonld_block(schema: dict) -> str:
    payload = json.dumps(schema, ensure_ascii=False, indent=2)
    return (
        f"{MARKER_START}\n"
        f'  <script type="application/ld+json" id="faq-jsonld">\n'
        f"{payload}\n"
        f"  </script>\n"
        f"  {MARKER_END}"
    )


def update_faq_html(html: str, block: str) -> str:
    pattern = re.compile(
        re.escape(MARKER_START) + r".*?" + re.escape(MARKER_END),
        re.DOTALL,
    )
    if pattern.search(html):
        return pattern.sub(block, html, count=1)
    insert_at = html.find("</head>")
    if insert_at == -1:
        raise RuntimeError("Balise </head> introuvable dans faq.html")
    return html[:insert_at] + block + "\n" + html[insert_at:]


def main() -> int:
    if not FAQ_JSON.is_file():
        print(f"Fichier introuvable : {FAQ_JSON}", file=sys.stderr)
        return 1
    if not FAQ_HTML.is_file():
        print(f"Fichier introuvable : {FAQ_HTML}", file=sys.stderr)
        return 1

    items = json.loads(FAQ_JSON.read_text(encoding="utf-8"))
    if not isinstance(items, list):
        print("parkeco_faq.json doit être un tableau JSON.", file=sys.stderr)
        return 1

    schema = build_faq_schema(items)
    block = render_jsonld_block(schema)
    html = FAQ_HTML.read_text(encoding="utf-8")
    html = update_faq_html(html, block)
    html = update_faq_list_html(html, items)
    FAQ_HTML.write_text(html, encoding="utf-8")
    print(f"FAQPage JSON-LD mis à jour ({len(schema['mainEntity'])} questions) → {FAQ_HTML.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
