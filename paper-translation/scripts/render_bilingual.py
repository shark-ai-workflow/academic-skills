#!/usr/bin/env python3
"""
paper-translation Step 3: Deterministic standalone HTML builder for bilingual paper reading.
Uses Python standard library ONLY (zero external dependencies).

Reads from --workdir:
  - paper_meta.json
  - outline.json
  - chunks/chunk_*.json
  - figures/figures_manifest.json + figures/*.png
  - tables/tables_data.json
  - bios.json (optional)
  - references.json (optional)

Assembles a 100% offline, self-contained HTML matching the exact gold-standard Bilingual-v2 layout.
"""

from __future__ import annotations

import argparse
import base64
import html
import json
import re
import sys
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

URL_RE = re.compile(r"(https?://[^\s<>\"'\)\]]+)")
CITE_SINGLE_RE = re.compile(r"\[(\d{1,4})\]")
CITE_GROUP_RE = re.compile(r"\[(\d{1,4}(?:\s*[,，]\s*\d{1,4})+)\]")


def linkify_citations(escaped_text: str, valid_refs: set[int]) -> str:
    if not valid_refs:
        return escaped_text

    # First handle grouped citations like [12, 13, 15]
    def repl_group(m: re.Match[str]) -> str:
        nums = [int(x.strip()) for x in re.split(r"[,，]", m.group(1)) if x.strip().isdigit()]
        if not nums or not any(n in valid_refs for n in nums):
            return m.group(0)
        parts = []
        for n in nums:
            if n in valid_refs:
                parts.append(f'<a class="ref-link" href="#ref-{n}">[{n}]</a>')
            else:
                parts.append(f"[{n}]")
        return ", ".join(parts)

    s = CITE_GROUP_RE.sub(repl_group, escaped_text)

    # Then handle individual citations like [1] or ranges [26]–[37]
    def repl_single(m: re.Match[str]) -> str:
        n = int(m.group(1))
        if n in valid_refs:
            return f'<a class="ref-link" href="#ref-{n}">[{n}]</a>'
        return m.group(0)

    return CITE_SINGLE_RE.sub(repl_single, s)


def format_bilingual_text(text: str, valid_refs: set[int]) -> str:
    if text is None:
        return ""
    s = html.escape(str(text), quote=True)
    s = re.sub(r"\*\*([^*]+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<!\*)\*([^\s*][^*]*?[^\s*]|[^\s*])\*(?!\*)", r"<em>\1</em>", s)
    s = linkify_citations(s, valid_refs)
    s = s.replace("\n", "<br/>")
    return s


def linkify_reference_entry(text: str) -> str:
    escaped = html.escape(str(text), quote=True)

    def repl_url(m: re.Match[str]) -> str:
        raw_url = m.group(1)
        trailing = ""
        while raw_url and raw_url[-1] in ".,;":
            trailing = raw_url[-1] + trailing
            raw_url = raw_url[:-1]
        return f'<a href="{raw_url}" target="_blank" rel="noopener noreferrer" class="ref-url">{raw_url}</a>{trailing}'

    return URL_RE.sub(repl_url, escaped)


def image_to_data_uri(img_path: Path) -> str:
    suffix = img_path.suffix.lower().lstrip(".")
    mime = "image/jpeg" if suffix in ("jpg", "jpeg") else f"image/{suffix or 'png'}"
    b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def render_figure_html(fig: dict[str, Any], workdir: Path, valid_refs: set[int]) -> str:
    img_rel = fig.get("image_file", "")
    img_path = (workdir / img_rel) if img_rel else None
    if img_path and not img_path.exists():
        alt_p = workdir / "figures" / Path(img_rel).name
        if alt_p.exists():
            img_path = alt_p

    cap_en = fig.get("caption_en", "")
    cap_zh = fig.get("caption_zh", "") or cap_en
    note_zh = fig.get("note_zh", "")

    if img_path and img_path.exists():
        uri = image_to_data_uri(img_path)
        media = (
            f'              <div class="fig-img-wrap">\n'
            f'                <img src="{uri}" alt="{html.escape(cap_en or cap_zh)}" class="zoomable-img" loading="lazy" />\n'
            f'              </div>'
        )
    else:
        media = (
            f'              <div class="fig-placeholder">原图未找到（{html.escape(fig.get("fig_id", ""))}），'
            f'可用 crop_figure.py 补裁</div>'
        )

    note_html = (
        f'\n                <div class="fig-note"><strong>图内信息导读：</strong>{format_bilingual_text(note_zh, valid_refs)}</div>'
        if note_zh else ""
    )

    return (
        f'            <figure class="paper-figure" id="{html.escape(fig.get("fig_id", ""))}">\n'
        f'{media}\n'
        f'              <figcaption>\n'
        f'                <div class="cap-zh">{format_bilingual_text(cap_zh, valid_refs)}</div>\n'
        f'                <div class="cap-en">{format_bilingual_text(cap_en, valid_refs)}</div>'
        f'{note_html}\n'
        f'              </figcaption>\n'
        f'            </figure>'
    )


def render_table_html(tab: dict[str, Any], valid_refs: set[int]) -> str:
    cap_zh = tab.get("caption_zh", "")
    cap_en = tab.get("caption_en", "")
    headers = tab.get("headers", [])
    rows = tab.get("rows", [])

    th_html = "".join(f"<th>{format_bilingual_text(h, valid_refs)}</th>" for h in headers)
    tr_list = []
    for row in rows:
        tds = "".join(f"<td>{format_bilingual_text(c, valid_refs)}</td>" for c in row)
        tr_list.append(f"<tr>{tds}</tr>")

    return (
        f'            <div class="paper-table-wrap" id="{html.escape(tab.get("table_id", ""))}">\n'
        f'              <div class="table-caption">\n'
        f'                <div class="cap-zh">{format_bilingual_text(cap_zh, valid_refs)}</div>\n'
        f'                <div class="cap-en">{format_bilingual_text(cap_en, valid_refs)}</div>\n'
        f'              </div>\n'
        f'              <div class="table-scroll">\n'
        f'                <table class="paper-table">\n'
        f'                  <thead><tr>{th_html}</tr></thead>\n'
        f'                  <tbody>{"".join(tr_list)}</tbody>\n'
        f'                </table>\n'
        f'              </div>\n'
        f'            </div>'
    )


def render_item_html(item: dict[str, Any], valid_refs: set[int]) -> str:
    itype = item.get("type", "paragraph")
    en = format_bilingual_text(item.get("en", ""), valid_refs)
    zh = format_bilingual_text(item.get("zh", ""), valid_refs)

    if itype == "list_item":
        return (
            f'                <div class="bilingual-pair list-item-pair">\n'
            f'                  <div class="col-en"><p><span class="bullet-dot">&bull;</span> {en}</p></div>\n'
            f'                  <div class="col-zh"><p><span class="bullet-dot">&bull;</span> {zh}</p></div>\n'
            f'                </div>'
        )
    if itype == "equation":
        note = f'\n              <div class="equation-note">{zh}</div>' if zh else ""
        return (
            f'            <div class="equation-pair">\n'
            f'              <div class="equation-formula">{en}</div>'
            f'{note}\n'
            f'            </div>'
        )
    return (
        f'            <div class="bilingual-pair">\n'
        f'              <div class="col-en"><p>{en}</p></div>\n'
        f'              <div class="col-zh"><p>{zh}</p></div>\n'
        f'            </div>'
    )


def render_hero(meta: dict[str, Any]) -> str:
    journal = html.escape(meta.get("journal_line", ""))
    title_zh = html.escape(meta.get("title_zh", "") or meta.get("title_en", ""))
    title_en = html.escape(meta.get("title_en", ""))

    meta_rows = []
    if meta.get("authors_en") or meta.get("authors_zh"):
        val = meta.get("authors_en") or meta.get("authors_zh")
        if meta.get("authors_zh") and meta.get("authors_en") and meta["authors_zh"] != meta["authors_en"]:
            val = f"{meta['authors_en']}（{meta['authors_zh']}）"
        meta_rows.append(f'        <div><strong>作者：</strong>{html.escape(val)}</div>')
    if meta.get("affiliations_zh"):
        meta_rows.append(f'        <div><strong>单位：</strong>{html.escape(meta["affiliations_zh"])}</div>')
    if meta.get("timeline_zh"):
        meta_rows.append(f'        <div><strong>出版时间线：</strong>{html.escape(meta["timeline_zh"])}</div>')

    meta_grid = (
        '      <div class="meta-grid">\n' + "\n".join(meta_rows) + "\n      </div>"
        if meta_rows else ""
    )
    return (
        f'    <header class="paper-hero">\n'
        f'      <div class="journal-line">{journal}</div>\n'
        f'      <h1 class="paper-title-zh">{title_zh}</h1>\n'
        f'      <div class="paper-title-en">{title_en}</div>\n'
        f'{meta_grid}\n'
        f'    </header>'
    )


def render_abstract(meta: dict[str, Any], valid_refs: set[int]) -> str:
    abs_en = (meta.get("abstract_en") or "").strip()
    abs_zh = (meta.get("abstract_zh") or "").strip()
    kw_en = (meta.get("keywords_en") or "").strip()
    kw_zh = (meta.get("keywords_zh") or "").strip()
    if not abs_en and not abs_zh:
        return ""

    kw_html = ""
    if kw_en or kw_zh:
        rows = []
        if kw_en:
            rows.append(f'    <div class="kw-row"><span class="kw-label">Index Terms:</span> <span class="kw-en">{html.escape(kw_en)}</span></div>')
        if kw_zh:
            rows.append(f'    <div class="kw-row"><span class="kw-label">关键词：</span> <span class="kw-zh">{html.escape(kw_zh)}</span></div>')
        kw_html = '\n  <div class="keywords-box">\n' + "\n".join(rows) + "\n  </div>"

    return (
        f'<section id="sec-abstract" class="paper-section">\n'
        f'  <div class="sec-header">\n'
        f'    <h2><span class="zh-inline">摘要</span><span class="en-inline">Abstract</span></h2>\n'
        f'  </div>\n'
        f'  <div class="bilingual-pair abstract-box">\n'
        f'    <div class="col-en"><p>{format_bilingual_text(abs_en, valid_refs)}</p></div>\n'
        f'    <div class="col-zh"><p>{format_bilingual_text(abs_zh, valid_refs)}</p></div>\n'
        f'  </div>'
        f'{kw_html}\n'
        f'</section>'
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Render standalone bilingual HTML from translated workdir.")
    parser.add_argument("--workdir", "-w", required=True, help="Working directory with translated JSON files")
    parser.add_argument("--out", "-o", required=True, help="Output standalone HTML path")
    parser.add_argument("--template", help="Optional custom template path")
    parser.add_argument("--allow-incomplete", action="store_true", help="Render even if some zh fields are empty")
    args = parser.parse_args()

    wd = Path(args.workdir).resolve()
    skill_root = Path(__file__).resolve().parent.parent
    tpl_path = Path(args.template) if args.template else (skill_root / "templates" / "bilingual_template.html")
    if not tpl_path.exists():
        print(f"[ERROR] Template not found: {tpl_path}", file=sys.stderr)
        return 1

    meta = json.loads((wd / "paper_meta.json").read_text(encoding="utf-8"))
    outline = json.loads((wd / "outline.json").read_text(encoding="utf-8")).get("sections", [])

    # Load all translated chunks in order
    all_items: list[dict[str, Any]] = []
    empty_count = 0
    for cf in sorted((wd / "chunks").glob("chunk_*.json")):
        data = json.loads(cf.read_text(encoding="utf-8"))
        for it in data.get("items", []):
            if not (it.get("zh") or "").strip():
                empty_count += 1
            all_items.append(it)

    if empty_count > 0 and not args.allow_incomplete:
        print(
            f"[FAIL] {empty_count} body item(s) still have empty 'zh' translations! "
            f"Run check_progress.py to inspect and finish them first (or pass --allow-incomplete).",
            file=sys.stderr,
        )
        return 2

    figures = []
    fig_manifest = wd / "figures" / "figures_manifest.json"
    if fig_manifest.exists():
        figures = json.loads(fig_manifest.read_text(encoding="utf-8")).get("figures", [])

    tables = []
    tab_file = wd / "tables" / "tables_data.json"
    if tab_file.exists():
        tables = json.loads(tab_file.read_text(encoding="utf-8")).get("tables", [])

    bios = []
    bios_file = wd / "bios.json"
    if bios_file.exists():
        bios = json.loads(bios_file.read_text(encoding="utf-8")).get("bios", [])

    references = []
    refs_file = wd / "references.json"
    if refs_file.exists():
        references = json.loads(refs_file.read_text(encoding="utf-8")).get("references", [])
    valid_refs = {int(r["num"]) for r in references if "num" in r}

    # Index figures & tables by after_item_id and fallback section_id
    figs_after: dict[str, list[dict[str, Any]]] = {}
    figs_by_sec_end: dict[str, list[dict[str, Any]]] = {}
    placed_fig_ids: set[str] = set()
    item_id_set = {it["id"] for it in all_items}

    for f in figures:
        aid = f.get("after_item_id", "")
        if aid and aid in item_id_set:
            figs_after.setdefault(aid, []).append(f)
            placed_fig_ids.add(f.get("fig_id", ""))
        else:
            figs_by_sec_end.setdefault(f.get("section_id", ""), []).append(f)

    tabs_after: dict[str, list[dict[str, Any]]] = {}
    tabs_by_sec_end: dict[str, list[dict[str, Any]]] = {}
    for t in tables:
        if not t.get("headers") and not t.get("rows"):
            continue
        aid = t.get("after_item_id", "")
        if aid and aid in item_id_set:
            tabs_after.setdefault(aid, []).append(t)
        else:
            tabs_by_sec_end.setdefault(t.get("section_id", ""), []).append(t)

    # Group body items by section_id
    items_by_sec: dict[str, list[dict[str, Any]]] = {}
    for it in all_items:
        items_by_sec.setdefault(it.get("section_id", "sec-1"), []).append(it)

    # Ensure every item section_id exists in outline
    known_sec_ids = {s["id"] for s in outline}
    for sid in items_by_sec:
        if sid not in known_sec_ids:
            outline.append({"id": sid, "level": 1, "title_en": sid, "title_zh": sid})
            known_sec_ids.add(sid)

    toc_lines: list[str] = []
    abs_html = render_abstract(meta, valid_refs)
    if abs_html:
        toc_lines.append('<a class="toc-item toc-l1" href="#sec-abstract">摘要 / Abstract</a>')

    sections_html: list[str] = []
    for sec in outline:
        sid = sec["id"]
        lvl = 2 if int(sec.get("level", 1)) >= 2 else 1
        t_zh = sec.get("title_zh") or sec.get("title_en") or sid
        t_en = sec.get("title_en") or ""
        toc_lines.append(f'<a class="toc-item toc-l{lvl}" href="#{html.escape(sid)}">{html.escape(t_zh)}</a>')

        sec_cls = "paper-subsection" if lvl == 2 else "paper-section"
        htag = "h3" if lvl == 2 else "h2"
        header_html = (
            f'<div class="sec-header"><{htag}>'
            f'<span class="zh-inline">{html.escape(t_zh)}</span>'
            f'<span class="en-inline">{html.escape(t_en)}</span>'
            f'</{htag}></div>'
        )

        body_parts: list[str] = []
        in_list = False
        for it in items_by_sec.get(sid, []):
            is_list = it.get("type") == "list_item"
            if is_list and not in_list:
                body_parts.append('<div class="bilingual-list">')
                in_list = True
            elif not is_list and in_list:
                body_parts.append('</div>')
                in_list = False

            body_parts.append(render_item_html(it, valid_refs))

            # Insert figures & tables anchored after this paragraph (closing list wrapper if needed)
            post_figs = figs_after.get(it["id"], [])
            post_tabs = tabs_after.get(it["id"], [])
            if (post_figs or post_tabs) and in_list:
                body_parts.append('</div>')
                in_list = False
            for f in post_figs:
                body_parts.append(render_figure_html(f, wd, valid_refs))
            for t in post_tabs:
                body_parts.append(render_table_html(t, valid_refs))

        if in_list:
            body_parts.append('</div>')

        for f in figs_by_sec_end.get(sid, []):
            body_parts.append(render_figure_html(f, wd, valid_refs))
        for t in tabs_by_sec_end.get(sid, []):
            body_parts.append(render_table_html(t, valid_refs))

        sections_html.append(
            f'<section id="{html.escape(sid)}" class="{sec_cls}">\n'
            f'{header_html}\n'
            + "\n".join(body_parts)
            + "\n</section>"
        )

    # Append any figures/tables whose section_id was empty
    orphan_figs = figs_by_sec_end.get("", [])
    orphan_tabs = tabs_by_sec_end.get("", [])
    if orphan_figs or orphan_tabs:
        extra = [render_figure_html(f, wd, valid_refs) for f in orphan_figs] + [render_table_html(t, valid_refs) for t in orphan_tabs]
        sections_html.append('<section id="sec-appendix-media" class="paper-section">\n<div class="sec-header"><h2><span class="zh-inline">附图与附表</span><span class="en-inline">Figures &amp; Tables</span></h2></div>\n' + "\n".join(extra) + "\n</section>")

    # Biographies section
    bios_html = ""
    if bios:
        toc_lines.append('<a class="toc-item toc-l1" href="#sec-bios">作者简介 / Biographies</a>')
        bio_pairs = "\n".join(render_item_html({"type": "paragraph", "en": b.get("en", ""), "zh": b.get("zh", "")}, valid_refs) for b in bios)
        bios_html = (
            '<section id="sec-bios" class="paper-section">'
            '<div class="sec-header"><h2><span class="zh-inline">作者简介</span><span class="en-inline">Biographies</span></h2></div>\n'
            f'{bio_pairs}\n'
            '</section>'
        )

    # References section
    refs_html = ""
    if references:
        rcount = len(references)
        toc_lines.append(f'<a class="toc-item toc-l1" href="#sec-refs">参考文献 ({rcount} 篇)</a>')
        ref_lis = "\n".join(
            f'      <li id="ref-{int(r["num"])}"><span class="ref-num">[{int(r["num"])}]</span> {linkify_reference_entry(r.get("text", ""))}</li>'
            for r in references
        )
        refs_html = (
            f'<section id="sec-refs" class="paper-section">\n'
            f'  <div class="sec-header">\n'
            f'    <h2><span class="zh-inline">参考文献（共 {rcount} 篇）</span><span class="en-inline">References</span></h2>\n'
            f'  </div>\n'
            f'  <details class="refs-details" id="refs-details" open>\n'
            f'    <summary>点击折叠 / 展开全部 {rcount} 条参考文献（点击正文中的 [编号] 可直接跳转，点击跳转后右下角可返回原文）</summary>\n'
            f'    <ol class="refs-list">\n'
            f'{ref_lis}\n'
            f'    </ol>\n'
            f'  </details>\n'
            f'</section>'
        )

    page_title = meta.get("page_title") or f"{meta.get('title_zh') or meta.get('title_en')} — 英中双语对照版"
    topbar_badge = meta.get("topbar_badge") or "学术论文 · 双语精读"
    topbar_title = meta.get("topbar_title") or meta.get("title_zh") or meta.get("title_en") or ""

    tpl = tpl_path.read_text(encoding="utf-8")
    out_html = (
        tpl.replace("{{PAGE_TITLE}}", html.escape(page_title))
        .replace("{{TOPBAR_BADGE}}", html.escape(topbar_badge))
        .replace("{{TOPBAR_TITLE}}", html.escape(topbar_title))
        .replace("{{TOC_HTML}}", "\n".join(toc_lines))
        .replace("{{HERO_HTML}}", render_hero(meta))
        .replace("{{ABSTRACT_HTML}}", abs_html)
        .replace("{{SECTIONS_HTML}}", "\n".join(sections_html))
        .replace("{{BIOS_HTML}}", bios_html)
        .replace("{{REFS_HTML}}", refs_html)
    )

    out_path = Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(out_html, encoding="utf-8")

    kb = out_path.stat().st_size / 1024.0
    print(f"[OK] Built standalone bilingual HTML: {out_path} ({kb:.1f} KB)")
    print(
        f"     Sections: {len(outline)} | Bilingual items: {len(all_items)} | "
        f"Figures: {len(figures)} | Tables: {len([t for t in tables if t.get('headers') or t.get('rows')])} | "
        f"Bios: {len(bios)} | References linked: {len(references)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
