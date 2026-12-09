#!/usr/bin/env python3
"""
wenxian-baogao Step 3: Deterministic HTML report builder + quality gate validator.
Uses Python standard library ONLY (zero external dependencies).

Supports two input modes:
  1. Modular mode (recommended for domestic LLMs): --parts-dir <workdir>/parts
     Merges 00_hero.json + 01_*.json ... in sorted filename order.
  2. Single-file mode: --data <workdir>/report_data.json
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

PLACEHOLDER_PATTERNS = [
    re.compile(r"\bTODO\b", re.I),
    re.compile(r"\bTBD\b", re.I),
    re.compile(r"待补充|此处省略|略去|同上省略|请自行补充|占位符"),
]


def format_inline(text: str) -> str:
    """Safely escape HTML and convert lightweight inline markdown (**bold**, *italic*, `code`, newlines)."""
    if text is None:
        return ""
    s = html.escape(str(text), quote=True)
    # Code spans first
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    # Bold **...**
    s = re.sub(r"\*\*([^*]+?)\*\*", r"<strong>\1</strong>", s)
    # Italic *...* (avoid matching inside math/multiplication with spaces)
    s = re.sub(r"(?<!\*)\*([^\s*][^*]*?[^\s*]|[^\s*])\*(?!\*)", r"<em>\1</em>", s)
    # Inline math superscript / subscript (e.g. δ^freq -> δ<sup>freq</sup>, x_{i,t} -> x<sub>i,t</sub>)
    s = re.sub(r"([A-Za-z\u0370-\u03ff])\^\{([^}]+)\}", r"\1<sup>\2</sup>", s)
    s = re.sub(r"([A-Za-z\u0370-\u03ff])\^([A-Za-z0-9,+-]+)", r"\1<sup>\2</sup>", s)
    s = re.sub(r"([A-Za-z\u0370-\u03ff])_\{([^}]+)\}", r"\1<sub>\2</sub>", s)
    # Preserve explicit line breaks
    s = s.replace("\n", "<br/>")
    return s


def load_figures_map(figures_manifest_path: Path | None) -> tuple[dict[str, dict[str, Any]], Path | None]:
    if not figures_manifest_path or not figures_manifest_path.exists():
        return {}, None
    raw = json.loads(figures_manifest_path.read_text(encoding="utf-8"))
    figs = raw.get("figures", raw if isinstance(raw, list) else [])
    base_dir = figures_manifest_path.parent.parent if figures_manifest_path.parent.name == "figures" else figures_manifest_path.parent
    mapping: dict[str, dict[str, Any]] = {}
    for f in figs:
        fid = str(f.get("fig_id", "")).strip()
        if fid:
            mapping[fid.lower()] = f
            # Also register alias without underscore or just number
            fnum = str(f.get("fig_num", "")).strip()
            if fnum:
                mapping[f"fig{fnum.lower()}"] = f
                mapping[fnum.lower()] = f
    return mapping, base_dir


def image_to_data_uri(img_path: Path) -> str:
    suffix = img_path.suffix.lower().lstrip(".")
    mime = "image/jpeg" if suffix in ("jpg", "jpeg") else f"image/{suffix or 'png'}"
    b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def resolve_figure_image(fig: dict[str, Any], fig_map: dict[str, dict[str, Any]], base_dir: Path | None) -> tuple[str | None, str]:
    """Return (data_uri or None, fallback_caption_en)."""
    fid = str(fig.get("fig_id", "")).strip().lower()
    meta = fig_map.get(fid, {})
    cap_en = fig.get("caption_en") or meta.get("caption_en") or ""

    candidate_paths: list[Path] = []
    if fig.get("image_path"):
        p = Path(fig["image_path"])
        candidate_paths.append(p)
        if base_dir and not p.is_absolute():
            candidate_paths.append(base_dir / p)
    if meta.get("image_file") and base_dir:
        candidate_paths.append(base_dir / meta["image_file"])
        candidate_paths.append(base_dir / "figures" / Path(meta["image_file"]).name)

    for p in candidate_paths:
        if p.exists() and p.is_file():
            return image_to_data_uri(p), cap_en
    return None, cap_en


def render_figure_html(
    fig: dict[str, Any],
    fig_map: dict[str, dict[str, Any]],
    base_dir: Path | None,
    used_figs: set[str],
) -> str:
    fid = str(fig.get("fig_id", "")).strip().lower()
    if fid:
        used_figs.add(fid)
    data_uri, cap_en = resolve_figure_image(fig, fig_map, base_dir)
    loc_tag = fig.get("loc_tag", "")
    title_zh = fig.get("title_zh", "")
    read_text = fig.get("read", "")
    takeaway = fig.get("takeaway", "")

    top_parts = []
    if loc_tag:
        top_parts.append(f'<span class="loc-tag">{html.escape(loc_tag)}</span>')
    if title_zh:
        top_parts.append(f'<span class="fig-title-zh">{format_inline(title_zh)}</span>')

    if data_uri:
        alt_text = html.escape(cap_en or title_zh or fid)
        media_html = (
            f'      <div class="fig-img-wrap">\n'
            f'        <img src="{data_uri}" alt="{alt_text}" class="zoomable-img" loading="lazy" />\n'
            f'      </div>'
        )
    else:
        media_html = (
            f'      <div class="fig-placeholder">\n'
            f'        <div class="fp-badge">原图待核对 / {html.escape(fid or "Figure")}</div>\n'
            f'        <div class="fp-title">{format_inline(title_zh or cap_en)}</div>\n'
            f'        <div class="fp-sub">未在 figures 目录找到对应截图，可使用 crop_figure.py 补裁</div>\n'
            f'      </div>'
        )

    cap_parts = []
    if cap_en:
        cap_parts.append(f'        <div class="fig-en">{html.escape(cap_en)}</div>')
    if read_text:
        cap_parts.append(f'        <div class="fig-read"><strong>图内要素导读：</strong>{format_inline(read_text)}</div>')
    if takeaway:
        cap_parts.append(f'        <div class="fig-takeaway"><strong>精读批注：</strong>{format_inline(takeaway)}</div>')

    return (
        f'    <figure class="report-fig">\n'
        f'      <div class="fig-top">{"".join(top_parts)}</div>\n'
        f'{media_html}\n'
        f'      <figcaption>\n'
        + "\n".join(cap_parts)
        + "\n      </figcaption>\n"
        f'    </figure>'
    )


def render_block(
    blk: dict[str, Any],
    fig_map: dict[str, dict[str, Any]],
    base_dir: Path | None,
    toc_entries: list[tuple[int, str, str]],
    used_figs: set[str],
) -> str:
    btype = blk.get("type", "paragraph")

    if btype == "subheading":
        sid = html.escape(blk.get("id", ""))
        title = format_inline(blk.get("title", ""))
        toc_title = blk.get("toc_title") or blk.get("title", "")
        loc = blk.get("loc_tag", "")
        if sid and toc_title:
            toc_entries.append((2, sid, toc_title))
        loc_html = f' <span class="loc-tag">{html.escape(loc)}</span>' if loc else ""
        id_attr = f' id="{sid}"' if sid else ""
        return f'      <h3{id_attr}>{title}{loc_html}</h3>'

    if btype == "paragraph":
        return f'      <p>{format_inline(blk.get("text", ""))}</p>'

    if btype == "card":
        parts = []
        if blk.get("title"):
            parts.append(f'        <p><strong>{format_inline(blk["title"])}</strong></p>')
        for p in blk.get("paragraphs", []):
            parts.append(f'        <p>{format_inline(p)}</p>')
        if blk.get("bullets"):
            items = "\n".join(f'          <li>{format_inline(it)}</li>' for it in blk["bullets"])
            parts.append(f'        <ul>\n{items}\n        </ul>')
        if blk.get("ordered"):
            items = "\n".join(f'          <li>{format_inline(it)}</li>' for it in blk["ordered"])
            parts.append(f'        <ol>\n{items}\n        </ol>')
        return f'      <div class="card">\n' + "\n".join(parts) + "\n      </div>"

    if btype == "callout":
        style = "callout-ok" if blk.get("style") == "ok" else "callout-warn"
        title = blk.get("title", "")
        text = blk.get("text", "")
        prefix = f'<strong>{format_inline(title)}</strong>' if title else ""
        return f'      <div class="{style}">{prefix}{format_inline(text)}</div>'

    if btype == "mini_cards":
        cols = 3 if int(blk.get("columns", 2)) == 3 else 2
        cls = f"grid-{cols}"
        cards_html = []
        for item in blk.get("items", []):
            inner = []
            if item.get("title"):
                inner.append(f'          <h4>{format_inline(item["title"])}</h4>')
            if item.get("text"):
                inner.append(f'          <p>{format_inline(item["text"])}</p>')
            if item.get("bullets"):
                lis = "\n".join(f'            <li>{format_inline(b)}</li>' for b in item["bullets"])
                inner.append(f'          <ul>\n{lis}\n          </ul>')
            cards_html.append('        <div class="mini-card">\n' + "\n".join(inner) + "\n        </div>")
        return f'      <div class="{cls}">\n' + "\n".join(cards_html) + "\n      </div>"

    if btype == "figure":
        return render_figure_html(blk, fig_map, base_dir, used_figs)

    if btype == "figure_grid":
        figs = blk.get("figures", [])
        inner = "\n".join(render_figure_html(f, fig_map, base_dir, used_figs) for f in figs)
        return f'      <div class="grid-2">\n{inner}\n      </div>'

    if btype == "table":
        headers = blk.get("headers", [])
        rows = blk.get("rows", [])
        th_html = "".join(f"<th>{format_inline(h)}</th>" for h in headers)
        tr_list = []
        for r in rows:
            tds = "".join(f"<td>{format_inline(c)}</td>" for c in r)
            tr_list.append(f"            <tr>{tds}</tr>")
        return (
            f'      <div class="table-wrap">\n'
            f'        <table>\n'
            f'          <thead><tr>{th_html}</tr></thead>\n'
            f'          <tbody>\n' + "\n".join(tr_list) + "\n          </tbody>\n"
            f'        </table>\n'
            f'      </div>'
        )

    return f'      <p>{format_inline(str(blk))}</p>'


def render_hero(hero: dict[str, Any]) -> str:
    kicker = html.escape(hero.get("kicker", ""))
    title_zh = format_inline(hero.get("title_zh", "文献阅读报告"))
    title_en = html.escape(hero.get("title_en", ""))
    tldr = format_inline(hero.get("tldr", ""))

    kpis_html = []
    for k in hero.get("kpis", []):
        kpis_html.append(
            f'        <div class="kpi">'
            f'<div class="kpi-num">{format_inline(k.get("num", ""))}</div>'
            f'<div class="kpi-label">{format_inline(k.get("label", ""))}</div>'
            f'</div>'
        )
    kpi_block = f'      <div class="kpi-grid">\n' + "\n".join(kpis_html) + "\n      </div>" if kpis_html else ""

    meta_html = []
    for m in hero.get("meta_lines", []):
        label = format_inline(m.get("label", ""))
        val = format_inline(m.get("value", ""))
        meta_html.append(f'        <div><strong>{label}：</strong>{val}</div>')
    meta_block = f'      <div class="meta-lines">\n' + "\n".join(meta_html) + "\n      </div>" if meta_html else ""

    return (
        f'    <header id="sec-overview" class="hero">\n'
        f'      <div class="hero-kicker">{kicker}</div>\n'
        f'      <h1>{title_zh}</h1>\n'
        f'      <div class="hero-en">{title_en}</div>\n'
        f'      <div class="tldr-box"><strong>一句话核心贡献：</strong>{tldr}</div>\n'
        f'{kpi_block}\n'
        f'{meta_block}\n'
        f'    </header>'
    )


def load_report_data(data_path: Path | None, parts_dir: Path | None) -> dict[str, Any]:
    if data_path:
        return json.loads(data_path.read_text(encoding="utf-8"))
    assert parts_dir is not None
    files = sorted(parts_dir.glob("*.json"))
    if not files:
        raise FileNotFoundError(f"No .json files found in parts dir: {parts_dir}")
    merged: dict[str, Any] = {"hero": {}, "sections": []}
    for fp in files:
        obj = json.loads(fp.read_text(encoding="utf-8"))
        if "hero" in obj and isinstance(obj["hero"], dict):
            merged["hero"].update(obj["hero"])
        if "sections" in obj and isinstance(obj["sections"], list):
            merged["sections"].extend(obj["sections"])
        # Support a part file that directly IS a single section object
        elif "id" in obj and "blocks" in obj:
            merged["sections"].append(obj)
        # Support a part file that directly IS the hero object
        elif "title_zh" in obj and "tldr" in obj and "hero" not in obj:
            merged["hero"].update(obj)
    return merged


def validate_data(data: dict[str, Any], fig_map: dict[str, dict[str, Any]], used_figs: set[str]) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    hero = data.get("hero", {})
    if not hero.get("title_zh"):
        errors.append("hero.title_zh is missing")
    if not hero.get("tldr") or len(hero.get("tldr", "")) < 25:
        errors.append("hero.tldr is missing or too short (< 25 chars)")
    if len(hero.get("kpis", [])) < 3:
        warnings.append("hero.kpis has fewer than 3 KPI items (recommended: 4)")

    sections = data.get("sections", [])
    if len(sections) < 4:
        errors.append(f"Too few sections ({len(sections)}); expected at least 4 (background, methods/results, limits, repro/locator)")

    raw_dump = json.dumps(data, ensure_ascii=False)
    for pat in PLACEHOLDER_PATTERNS:
        m = pat.search(raw_dump)
        if m:
            errors.append(f"Found placeholder/laziness marker in content: '{m.group(0)}'")

    # Check if there is a locator table section
    has_locator = any("定位" in s.get("title", "") or s.get("id", "") == "sec-locator" for s in sections)
    if not has_locator:
        warnings.append("No page/section locator table section detected (recommended: sec-locator)")

    # Check unused extracted figures
    canonical_ids = {f.get("fig_id", "").lower() for f in fig_map.values() if f.get("fig_id")}
    unused = sorted(canonical_ids - used_figs)
    if unused:
        warnings.append(f"Extracted figures not embedded in report: {', '.join(unused)}")

    return errors, warnings


def main() -> int:
    parser = argparse.ArgumentParser(description="Render wenxian-baogao standalone HTML report from JSON.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--data", help="Single JSON file (report_data.json)")
    group.add_argument("--parts-dir", help="Directory containing modular JSON parts (00_hero.json, 01_*.json, ...)")
    parser.add_argument("--figures", help="Path to figures/figures_manifest.json (optional)")
    parser.add_argument("--out", "-o", required=True, help="Output standalone HTML path")
    parser.add_argument("--template", help="Custom template HTML path (defaults to skill templates/report_template.html)")
    parser.add_argument("--allow-warnings", action="store_true", help="Proceed even if non-fatal warnings occur")
    args = parser.parse_args()

    skill_root = Path(__file__).resolve().parent.parent
    tpl_path = Path(args.template) if args.template else (skill_root / "templates" / "report_template.html")
    if not tpl_path.exists():
        print(f"[ERROR] Template not found: {tpl_path}", file=sys.stderr)
        return 1

    data = load_report_data(
        Path(args.data).resolve() if args.data else None,
        Path(args.parts_dir).resolve() if args.parts_dir else None,
    )
    fig_map, base_dir = load_figures_map(Path(args.figures).resolve() if args.figures else None)

    hero = data.get("hero", {})
    toc_entries: list[tuple[int, str, str]] = [(1, "sec-overview", hero.get("overview_toc_title", "0. 论文速览与核心贡献"))]
    used_figs: set[str] = set()

    sections_html_list: list[str] = []
    for idx, sec in enumerate(data.get("sections", []), start=1):
        sid = sec.get("id") or f"sec-{idx}"
        title = sec.get("title", f"Section {idx}")
        toc_title = sec.get("toc_title") or title
        loc = sec.get("loc_tag", "")
        toc_entries.append((1, sid, toc_title))
        loc_html = f' <span class="loc-tag">{html.escape(loc)}</span>' if loc else ""
        blocks_html = "\n".join(
            render_block(b, fig_map, base_dir, toc_entries, used_figs) for b in sec.get("blocks", [])
        )
        sections_html_list.append(
            f'    <section id="{html.escape(sid)}">\n'
            f'      <h2>{format_inline(title)}{loc_html}</h2>\n'
            f'{blocks_html}\n'
            f'    </section>'
        )

    errors, warnings = validate_data(data, fig_map, used_figs)
    for w in warnings:
        print(f"[WARN] {w}")
    if errors:
        for e in errors:
            print(f"[FAIL] {e}", file=sys.stderr)
        return 2

    toc_html = "\n".join(
        f'      <a class="toc-item toc-l{lvl}" href="#{html.escape(tid)}">{html.escape(label)}</a>'
        for lvl, tid, label in toc_entries
    )

    page_title = hero.get("page_title") or f"文献阅读报告：{hero.get('title_zh', '')}"
    topbar_badge = hero.get("topbar_badge") or "文献阅读报告 · 组会/科研精读"
    topbar_title = hero.get("topbar_title") or hero.get("title_zh", "")

    tpl = tpl_path.read_text(encoding="utf-8")
    out_html = (
        tpl.replace("{{PAGE_TITLE}}", html.escape(page_title))
        .replace("{{TOPBAR_BADGE}}", html.escape(topbar_badge))
        .replace("{{TOPBAR_TITLE}}", html.escape(topbar_title))
        .replace("{{TOC_HTML}}", toc_html)
        .replace("{{HERO_HTML}}", render_hero(hero))
        .replace("{{SECTIONS_HTML}}", "\n\n".join(sections_html_list))
    )

    out_path = Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(out_html, encoding="utf-8")

    kb = out_path.stat().st_size / 1024.0
    print(f"[OK] Built standalone HTML report: {out_path} ({kb:.1f} KB)")
    print(f"     Sections: {len(data.get('sections', []))} | TOC items: {len(toc_entries)} | Embedded figures: {len(used_figs)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
