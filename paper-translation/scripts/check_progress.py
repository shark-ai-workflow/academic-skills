#!/usr/bin/env python3
"""
paper-translation Step 2.5: Anti-laziness & 100% translation completeness checker.
Uses Python standard library ONLY.

Verifies:
  1. paper_meta.json (title_zh, abstract_zh filled)
  2. outline.json (every section has title_zh)
  3. chunks/chunk_*.json (every single item has non-empty Chinese translation, no omission markers, no suspiciously truncated summary)
  4. figures/figures_manifest.json (every figure has caption_zh and note_zh)
  5. tables/tables_data.json (every table has caption_zh)
  6. bios.json (every author bio has zh)

Exit code 0 = 100% ready to render!
Exit code 1 = unfinished or lazy translations detected (prints exact file & item IDs to fix).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
LAZY_RE = re.compile(r"(?:此处省略|略去|同上省略|待翻译|待补充|以下略|详见原文|\bTODO\b|\bTBD\b)", re.I)


def check_zh_quality(en: str, zh: str, item_type: str = "paragraph") -> str | None:
    zh_s = (zh or "").strip()
    en_s = (en or "").strip()
    if not zh_s:
        return "empty zh translation"
    m = LAZY_RE.search(zh_s)
    if m:
        return f"laziness/placeholder marker detected: '{m.group(0)}'"
    if item_type == "equation":
        return None
    # Long English prose must have meaningful Chinese characters & reasonable length
    if len(en_s) >= 80:
        cjk_cnt = len(CJK_RE.findall(zh_s))
        if cjk_cnt < 8:
            return f"too few Chinese characters ({cjk_cnt}) for {len(en_s)}-char English text (possibly untranslated)"
    if len(en_s) >= 240 and len(zh_s) < max(28, int(len(en_s) * 0.11)):
        return f"suspiciously short translation ({len(zh_s)} zh chars for {len(en_s)} en chars; avoid summarizing!)"
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Check 100% translation completeness for paper-translation.")
    parser.add_argument("workdir", help="Working directory produced by extract_pdf.py")
    args = parser.parse_args()

    wd = Path(args.workdir).resolve()
    issues: list[str] = []

    # 1. paper_meta.json
    meta_path = wd / "paper_meta.json"
    if not meta_path.exists():
        issues.append("paper_meta.json: file missing")
    else:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if not (meta.get("title_zh") or "").strip():
            issues.append("paper_meta.json: title_zh is empty")
        if (meta.get("abstract_en") or "").strip():
            err = check_zh_quality(meta.get("abstract_en", ""), meta.get("abstract_zh", ""))
            if err:
                issues.append(f"paper_meta.json (abstract_zh): {err}")

    # 2. outline.json
    outline_path = wd / "outline.json"
    if outline_path.exists():
        outline = json.loads(outline_path.read_text(encoding="utf-8")).get("sections", [])
        for s in outline:
            if not (s.get("title_zh") or "").strip():
                issues.append(f"outline.json ({s.get('id')}): title_zh is empty for '{s.get('title_en')}'")

    # 3. chunks
    chunk_files = sorted((wd / "chunks").glob("chunk_*.json"))
    total_items = 0
    done_items = 0
    for cf in chunk_files:
        data = json.loads(cf.read_text(encoding="utf-8"))
        for it in data.get("items", []):
            total_items += 1
            err = check_zh_quality(it.get("en", ""), it.get("zh", ""), it.get("type", "paragraph"))
            if err:
                issues.append(f"chunks/{cf.name} [{it.get('id')}]: {err}")
            else:
                done_items += 1

    # 4. figures
    fig_path = wd / "figures" / "figures_manifest.json"
    if fig_path.exists():
        figs = json.loads(fig_path.read_text(encoding="utf-8")).get("figures", [])
        for f in figs:
            if not (f.get("caption_zh") or "").strip():
                issues.append(f"figures/figures_manifest.json [{f.get('fig_id')}]: caption_zh is empty")
            if not (f.get("note_zh") or "").strip():
                issues.append(f"figures/figures_manifest.json [{f.get('fig_id')}]: note_zh (中文图内信息导读) is empty")

    # 5. tables
    tab_path = wd / "tables" / "tables_data.json"
    if tab_path.exists():
        tabs = json.loads(tab_path.read_text(encoding="utf-8")).get("tables", [])
        for t in tabs:
            if not (t.get("caption_zh") or "").strip():
                issues.append(f"tables/tables_data.json [{t.get('table_id')}]: caption_zh is empty")

    # 6. bios
    bios_path = wd / "bios.json"
    if bios_path.exists():
        bios = json.loads(bios_path.read_text(encoding="utf-8")).get("bios", [])
        for b in bios:
            err = check_zh_quality(b.get("en", ""), b.get("zh", ""))
            if err:
                issues.append(f"bios.json [{b.get('id')}]: {err}")

    pct = (done_items / total_items * 100.0) if total_items else 100.0
    print(f"=== paper-translation Translation Progress: {done_items}/{total_items} body items ({pct:.1f}%) ===")
    if not issues:
        print("[PASS] 100% translated and quality-checked! Ready to run render_bilingual.py.")
        return 0

    print(f"[INCOMPLETE] Found {len(issues)} item(s) to complete or fix:")
    for line in issues[:60]:
        print(f"  - {line}")
    if len(issues) > 60:
        print(f"  ... and {len(issues) - 60} more.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
