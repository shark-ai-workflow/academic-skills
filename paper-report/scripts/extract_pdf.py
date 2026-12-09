#!/usr/bin/env python3
"""
wenxian-baogao Step 1: Deterministic PDF / text extractor.
Splits an academic paper into:
  - chunks/chunk_001.txt ... (small reading-order text slices with [PDF p.X] tags)
  - figures/fig_*.png + figures/figures_manifest.json (auto-cropped high-DPI figures)
  - tables_detected.json (detected tables and captions)
  - manifest.json (page count, section index, chunk index, figure index)

Backends (auto-detected in priority order):
  1. PyMuPDF (pymupdf / fitz) + optional Pillow for tight whitespace trimming
  2. Poppler (pdftotext -bbox + pdftoppm) + Pillow
  3. pypdf / pdfplumber (text-only fallback)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

FIG_CAPTION_RE = re.compile(
    r"^\s*(?:Fig\.?|Figure|FIG\.?|FIGURE|图)\s*(\d+[a-zA-Z]?)\s*(?:[.:—\-–]\s*|\s+)(.*)$",
    re.DOTALL,
)
TABLE_CAPTION_RE = re.compile(
    r"^\s*(?:TABLE|Table|表)\s*([IVXLCDM]+|\d+[a-zA-Z]?)\s*(?:[.:—\-–]\s*|\s+)(.*)$",
    re.DOTALL,
)
SECTION_HEADING_RE = re.compile(
    r"^(?:"
    r"(?:[IVXLCDM]+\.\s+[A-Z][A-Za-z0-9\s,&/\-–—:]+)"
    r"|(?:[A-Z]\.\s+[A-Z][A-Za-z0-9\s,&/\-–—:]+)"
    r"|(?:\d+(?:\.\d+)*\.?\s+[A-Z\u4e00-\u9fff][^\n]{2,90})"
    r"|(?:ABSTRACT|Abstract|INTRODUCTION|Introduction|CONCLUSION|Conclusions?|REFERENCES|References|ACKNOWLEDGMENT[S]?|Biographies)"
    r")$"
)


def try_import_pymupdf():
    try:
        import pymupdf  # type: ignore
        return pymupdf
    except ImportError:
        try:
            import fitz  # type: ignore
            return fitz
        except ImportError:
            return None


def try_import_pil():
    try:
        from PIL import Image, ImageChops  # type: ignore
        return Image, ImageChops
    except ImportError:
        return None, None


def clean_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # De-hyphenate line breaks like "analyt-\nics" -> "analytics"
    text = re.sub(r"([A-Za-z])-\n([a-z])", r"\1\2", text)
    # Collapse single line breaks inside paragraphs into spaces
    text = re.sub(r"[ \t]*\n[ \t]*", " ", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()


def tight_trim_png(png_path: Path, pad: int = 12) -> tuple[int, int]:
    Image, ImageChops = try_import_pil()
    if Image is None:
        return (0, 0)
    with Image.open(png_path) as im:
        rgb = im.convert("RGB")
        bg = Image.new("RGB", rgb.size, (255, 255, 255))
        diff = ImageChops.difference(rgb, bg)
        # Convert small off-white noise (<12) to 0
        gray = diff.convert("L").point(lambda p: 255 if p > 12 else 0)
        bbox = gray.getbbox()
        if bbox:
            x0, y0, x1, y1 = bbox
            w, h = rgb.size
            x0 = max(0, x0 - pad)
            y0 = max(0, y0 - pad)
            x1 = min(w, x1 + pad)
            y1 = min(h, y1 + pad)
            cropped = rgb.crop((x0, y0, x1, y1))
            cropped.save(png_path, format="PNG", optimize=True)
            return cropped.size
        return rgb.size


def sort_blocks_reading_order(blocks: list[dict[str, Any]], page_w: float, page_h: float) -> list[dict[str, Any]]:
    """Order text blocks in reading order, handling 1-column and 2-column academic layouts."""
    if not blocks:
        return []
    mid = page_w * 0.5
    margin = page_w * 0.04

    filtered = []
    for b in blocks:
        # Filter tiny running headers/footers at extreme top/bottom edges
        if (b["y1"] < page_h * 0.055 or b["y0"] > page_h * 0.945) and len(b["text"]) < 140:
            continue
        filtered.append(b)
    if not filtered:
        filtered = blocks

    full_w, left_col, right_col = [], [], []
    for b in filtered:
        bw = b["x1"] - b["x0"]
        spans_center = b["x0"] < (mid - margin) and b["x1"] > (mid + margin)
        if spans_center or bw > page_w * 0.56:
            full_w.append(b)
        elif (b["x0"] + b["x1"]) * 0.5 < mid:
            left_col.append(b)
        else:
            right_col.append(b)

    is_two_col = len(left_col) >= 2 and len(right_col) >= 2
    if not is_two_col:
        return sorted(filtered, key=lambda b: (round(b["y0"], 1), round(b["x0"], 1)))

    # Banded 2-column ordering: full-width blocks divide the page into vertical bands
    full_sorted = sorted(full_w, key=lambda b: b["y0"])
    ordered: list[dict[str, Any]] = []
    used_l: set[int] = set()
    used_r: set[int] = set()

    for fw in full_sorted:
        band_l = [
            (idx, b) for idx, b in enumerate(left_col)
            if idx not in used_l and ((b["y0"] + b["y1"]) * 0.5) < fw["y0"]
        ]
        band_r = [
            (idx, b) for idx, b in enumerate(right_col)
            if idx not in used_r and ((b["y0"] + b["y1"]) * 0.5) < fw["y0"]
        ]
        for idx, b in sorted(band_l, key=lambda x: x[1]["y0"]):
            used_l.add(idx)
            ordered.append(b)
        for idx, b in sorted(band_r, key=lambda x: x[1]["y0"]):
            used_r.add(idx)
            ordered.append(b)
        ordered.append(fw)

    rem_l = [b for idx, b in enumerate(left_col) if idx not in used_l]
    rem_r = [b for idx, b in enumerate(right_col) if idx not in used_r]
    ordered.extend(sorted(rem_l, key=lambda b: b["y0"]))
    ordered.extend(sorted(rem_r, key=lambda b: b["y0"]))
    return ordered


def extract_figures_pymupdf(
    doc: Any,
    figures_dir: Path,
    dpi: int = 200,
) -> list[dict[str, Any]]:
    """Detect Fig./Figure captions and crop the visual region directly above each caption."""
    figures_dir.mkdir(parents=True, exist_ok=True)
    figures: list[dict[str, Any]] = []
    seen_fig_ids: set[str] = set()
    zoom = dpi / 72.0

    for page_idx in range(len(doc)):
        page = doc[page_idx]
        pw, ph = page.rect.width, page.rect.height
        raw_blocks = page.get_text("blocks")
        text_blocks = []
        for rb in raw_blocks:
            if rb[6] != 0:  # text block only
                continue
            txt = clean_text(rb[4])
            if not txt:
                continue
            text_blocks.append({
                "x0": float(rb[0]), "y0": float(rb[1]),
                "x1": float(rb[2]), "y1": float(rb[3]),
                "text": txt,
            })

        # Find caption blocks
        caption_blocks = []
        for tb in text_blocks:
            m = FIG_CAPTION_RE.match(tb["text"])
            if m:
                fig_num = m.group(1)
                fig_id = f"fig_{fig_num.lower()}"
                # Skip inline mentions like "Fig. 1 shows..." when block is very long body text
                # Real captions usually start with "Fig. N." or "Fig. N:" and are < 550 chars
                if len(tb["text"]) > 650:
                    continue
                if re.match(r"^(?:shows|illustrates|depicts|presents|compares|plots|gives|is|are|was|were)\b", m.group(2).strip(), re.I):
                    continue
                caption_blocks.append((fig_num, fig_id, tb))

        if not caption_blocks:
            continue

        # Gather visual elements (images + drawings) on this page
        img_rects = []
        try:
            for info in page.get_image_info(xrefs=True):
                bbox = info.get("bbox")
                if bbox:
                    r = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
                    if (r[2] - r[0]) > 20 and (r[3] - r[1]) > 20:
                        img_rects.append(r)
        except Exception:
            pass

        draw_rects = []
        try:
            for d in page.get_drawings():
                rect = d.get("rect")
                if not rect:
                    continue
                x0, y0, x1, y1 = float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)
                rw, rh = x1 - x0, y1 - y0
                # Ignore full-page frames and hairlines
                if rw > pw * 0.94 and rh > ph * 0.9:
                    continue
                if rw < 3 and rh < 3:
                    continue
                if y0 < ph * 0.04 or y1 > ph * 0.96:
                    continue
                draw_rects.append((x0, y0, x1, y1))
        except Exception:
            pass

        mid = pw * 0.5
        for fig_num, fig_id, cap in sorted(caption_blocks, key=lambda x: (x[2]["y0"], x[2]["x0"])):
            unique_id = fig_id
            suffix = 2
            while unique_id in seen_fig_ids:
                unique_id = f"{fig_id}_{suffix}"
                suffix += 1
            seen_fig_ids.add(unique_id)

            cap_w = cap["x1"] - cap["x0"]
            spans_center = cap["x0"] < mid - pw * 0.05 and cap["x1"] > mid + pw * 0.05
            is_full = spans_center or cap_w > pw * 0.52

            if is_full:
                zone_x0, zone_x1 = pw * 0.03, pw * 0.97
            elif (cap["x0"] + cap["x1"]) * 0.5 < mid:
                zone_x0, zone_x1 = pw * 0.03, mid + pw * 0.01
            else:
                zone_x0, zone_x1 = mid - pw * 0.01, pw * 0.97

            # Find ceiling above caption: nearest body paragraph / other caption / top margin
            ceiling = ph * 0.055
            for tb in text_blocks:
                if tb is cap:
                    continue
                if tb["y1"] >= cap["y0"] - 4:
                    continue
                # Check horizontal overlap with figure zone
                horiz_overlap = min(tb["x1"], zone_x1) - max(tb["x0"], zone_x0)
                if horiz_overlap < 25:
                    continue
                # Distinguish body paragraphs from short chart axis/legend labels:
                # Body paragraphs usually have >= 90 chars OR width > 32% page width with prose punctuation
                tb_w = tb["x1"] - tb["x0"]
                is_other_cap = bool(FIG_CAPTION_RE.match(tb["text"]) or TABLE_CAPTION_RE.match(tb["text"]))
                is_prose = len(tb["text"]) >= 85 or (tb_w > pw * 0.30 and len(tb["text"]) >= 45 and "." in tb["text"])
                if is_other_cap or is_prose:
                    if tb["y1"] > ceiling:
                        ceiling = tb["y1"] + 3.0

            floor = cap["y0"] - 3.0

            # If caption is near top of page with no room above, figure may sit BELOW caption
            if floor - ceiling < 40:
                ceiling = cap["y1"] + 3.0
                floor = ph * 0.93
                for tb in text_blocks:
                    if tb is cap or tb["y0"] <= cap["y1"] + 4:
                        continue
                    horiz_overlap = min(tb["x1"], zone_x1) - max(tb["x0"], zone_x0)
                    if horiz_overlap < 25:
                        continue
                    if len(tb["text"]) >= 85 or FIG_CAPTION_RE.match(tb["text"]):
                        if tb["y0"] < floor:
                            floor = tb["y0"] - 3.0

            # Refine x/y bounds using actual image & drawing rects inside [zone_x0..zone_x1, ceiling..floor]
            matched_rects = []
            for r in img_rects + draw_rects:
                rx0, ry0, rx1, ry1 = r
                if ry1 <= ceiling - 2 or ry0 >= floor + 2:
                    continue
                if rx1 <= zone_x0 - 8 or rx0 >= zone_x1 + 8:
                    continue
                matched_rects.append((
                    max(zone_x0, rx0), max(ceiling, ry0),
                    min(zone_x1, rx1), min(floor, ry1),
                ))

            # Also include short chart label text blocks inside the vertical span of matched_rects
            if matched_rects:
                bx0 = min(r[0] for r in matched_rects)
                by0 = min(r[1] for r in matched_rects)
                bx1 = max(r[2] for r in matched_rects)
                by1 = max(r[3] for r in matched_rects)
                for tb in text_blocks:
                    if tb is cap:
                        continue
                    if tb["y0"] >= ceiling - 2 and tb["y1"] <= floor + 2 and tb["x0"] >= zone_x0 - 6 and tb["x1"] <= zone_x1 + 6:
                        if len(tb["text"]) < 85:
                            bx0 = min(bx0, tb["x0"])
                            by0 = min(by0, tb["y0"])
                            bx1 = max(bx1, tb["x1"])
                            by1 = max(by1, tb["y1"])
                crop_x0 = max(pw * 0.02, bx0 - 8)
                crop_y0 = max(ceiling, by0 - 8)
                crop_x1 = min(pw * 0.98, bx1 + 8)
                crop_y1 = min(floor, by1 + 6)
            else:
                crop_x0, crop_y0, crop_x1, crop_y1 = zone_x0, ceiling, zone_x1, floor

            if (crop_x1 - crop_x0) < 35 or (crop_y1 - crop_y0) < 30:
                crop_x0, crop_y0, crop_x1, crop_y1 = zone_x0, ceiling, zone_x1, floor

            if (crop_y1 - crop_y0) < 25:
                continue

            import pymupdf as _pm  # noqa
            clip = _pm.Rect(crop_x0, crop_y0, crop_x1, crop_y1)
            mat = _pm.Matrix(zoom, zoom)
            pix = page.get_pixmap(matrix=mat, clip=clip, alpha=False)
            out_png = figures_dir / f"{unique_id}.png"
            pix.save(str(out_png))
            w_px, h_px = tight_trim_png(out_png, pad=12)
            if w_px == 0:
                w_px, h_px = pix.width, pix.height

            figures.append({
                "fig_id": unique_id,
                "fig_num": fig_num,
                "pdf_page": page_idx + 1,
                "caption_en": cap["text"],
                "image_file": f"figures/{out_png.name}",
                "width_px": w_px,
                "height_px": h_px,
                "norm_box": [
                    round(crop_x0 / pw, 4),
                    round(crop_y0 / ph, 4),
                    round(crop_x1 / pw, 4),
                    round(crop_y1 / ph, 4),
                ],
            })

    return figures


def extract_with_pymupdf(pdf_path: Path, out_dir: Path, dpi: int = 200) -> dict[str, Any]:
    pm = try_import_pymupdf()
    assert pm is not None
    doc = pm.open(str(pdf_path))
    pages_data: list[dict[str, Any]] = []
    tables_detected: list[dict[str, Any]] = []

    for i in range(len(doc)):
        page = doc[i]
        pw, ph = page.rect.width, page.rect.height
        raw_blocks = page.get_text("blocks")
        blocks = []
        for rb in raw_blocks:
            if rb[6] != 0:
                continue
            txt = clean_text(rb[4])
            if not txt:
                continue
            blocks.append({
                "x0": float(rb[0]), "y0": float(rb[1]),
                "x1": float(rb[2]), "y1": float(rb[3]),
                "text": txt,
            })
        ordered = sort_blocks_reading_order(blocks, pw, ph)
        page_paras = [b["text"] for b in ordered]
        pages_data.append({"pdf_page": i + 1, "paragraphs": page_paras})

        for b in ordered:
            m = TABLE_CAPTION_RE.match(b["text"])
            if m and len(b["text"]) < 320:
                tables_detected.append({
                    "table_num": m.group(1),
                    "pdf_page": i + 1,
                    "caption_en": b["text"],
                })

    figures = extract_figures_pymupdf(doc, out_dir / "figures", dpi=dpi)
    page_count = len(doc)
    doc.close()
    return {
        "backend": "pymupdf",
        "page_count": page_count,
        "pages": pages_data,
        "figures": figures,
        "tables": tables_detected,
    }


def extract_with_poppler(pdf_path: Path, out_dir: Path, dpi: int = 180) -> dict[str, Any]:
    pdftotext = shutil.which("pdftotext")
    pdftoppm = shutil.which("pdftoppm")
    Image, _ = try_import_pil()
    if not pdftotext:
        raise RuntimeError("pdftotext not found")

    # 1. Extract bbox XML
    res = subprocess.run(
        [pdftotext, "-bbox-layout", str(pdf_path), "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
    )
    xml_text = res.stdout
    # Strip namespaces for clean parsing
    xml_text = re.sub(r'\sxmlns="[^"]+"', "", xml_text, count=1)
    root = ET.fromstring(xml_text)

    pages_data: list[dict[str, Any]] = []
    tables_detected: list[dict[str, Any]] = []
    page_fig_caps: dict[int, list[tuple[str, str, dict[str, Any], float, float, list[dict[str, Any]]]]] = {}

    for p_idx, page_el in enumerate(root.findall(".//page"), start=1):
        pw = float(page_el.attrib.get("width", "612"))
        ph = float(page_el.attrib.get("height", "792"))
        blocks = []
        for blk in page_el.findall(".//block"):
            words = [w.text or "" for w in blk.findall(".//word")]
            txt = clean_text(" ".join(words))
            if not txt:
                continue
            blocks.append({
                "x0": float(blk.attrib["xMin"]), "y0": float(blk.attrib["yMin"]),
                "x1": float(blk.attrib["xMax"]), "y1": float(blk.attrib["yMax"]),
                "text": txt,
            })
        ordered = sort_blocks_reading_order(blocks, pw, ph)
        pages_data.append({"pdf_page": p_idx, "paragraphs": [b["text"] for b in ordered]})
        for b in ordered:
            tm = TABLE_CAPTION_RE.match(b["text"])
            if tm and len(b["text"]) < 320:
                tables_detected.append({"table_num": tm.group(1), "pdf_page": p_idx, "caption_en": b["text"]})
            fm = FIG_CAPTION_RE.match(b["text"])
            if fm and len(b["text"]) < 650 and not re.match(r"^(?:shows|illustrates|depicts|presents|compares|plots|gives)\b", fm.group(2).strip(), re.I):
                page_fig_caps.setdefault(p_idx, []).append((fm.group(1), f"fig_{fm.group(1).lower()}", b, pw, ph, blocks))

    figures: list[dict[str, Any]] = []
    if pdftoppm and Image is not None and page_fig_caps:
        figures_dir = out_dir / "figures"
        figures_dir.mkdir(parents=True, exist_ok=True)
        seen: set[str] = set()
        with tempfile.TemporaryDirectory() as tmp:
            for p_idx, caps in sorted(page_fig_caps.items()):
                prefix = str(Path(tmp) / f"page_{p_idx}")
                subprocess.run(
                    [pdftoppm, "-png", "-r", str(dpi), "-f", str(p_idx), "-l", str(p_idx), str(pdf_path), prefix],
                    check=True, capture_output=True,
                )
                pngs = sorted(Path(tmp).glob(f"page_{p_idx}*.png"))
                if not pngs:
                    continue
                with Image.open(pngs[0]) as page_im:
                    im_w, im_h = page_im.size
                    for fig_num, fig_id, cap, pw, ph, all_blocks in caps:
                        uid = fig_id
                        k = 2
                        while uid in seen:
                            uid = f"{fig_id}_{k}"
                            k += 1
                        seen.add(uid)
                        mid = pw * 0.5
                        is_full = (cap["x0"] < mid - pw * 0.05 and cap["x1"] > mid + pw * 0.05) or (cap["x1"] - cap["x0"] > pw * 0.52)
                        zx0 = pw * 0.03 if is_full or (cap["x0"] + cap["x1"]) * 0.5 < mid else mid - pw * 0.01
                        zx1 = pw * 0.97 if is_full or (cap["x0"] + cap["x1"]) * 0.5 >= mid else mid + pw * 0.01
                        ceiling = ph * 0.055
                        for tb in all_blocks:
                            if tb is cap or tb["y1"] >= cap["y0"] - 4:
                                continue
                            if min(tb["x1"], zx1) - max(tb["x0"], zx0) < 25:
                                continue
                            if len(tb["text"]) >= 85 or FIG_CAPTION_RE.match(tb["text"]) or TABLE_CAPTION_RE.match(tb["text"]):
                                ceiling = max(ceiling, tb["y1"] + 3.0)
                        floor = cap["y0"] - 3.0
                        if floor - ceiling < 35:
                            continue
                        px_box = (
                            int(zx0 / pw * im_w), int(ceiling / ph * im_h),
                            int(zx1 / pw * im_w), int(floor / ph * im_h),
                        )
                        out_png = figures_dir / f"{uid}.png"
                        page_im.crop(px_box).save(out_png, format="PNG")
                        w_px, h_px = tight_trim_png(out_png, pad=12)
                        figures.append({
                            "fig_id": uid,
                            "fig_num": fig_num,
                            "pdf_page": p_idx,
                            "caption_en": cap["text"],
                            "image_file": f"figures/{out_png.name}",
                            "width_px": w_px,
                            "height_px": h_px,
                            "norm_box": [round(zx0 / pw, 4), round(ceiling / ph, 4), round(zx1 / pw, 4), round(floor / ph, 4)],
                        })

    return {
        "backend": "poppler",
        "page_count": len(pages_data),
        "pages": pages_data,
        "figures": figures,
        "tables": tables_detected,
    }


def extract_with_pypdf(pdf_path: Path) -> dict[str, Any]:
    from pypdf import PdfReader  # type: ignore
    reader = PdfReader(str(pdf_path))
    pages_data = []
    for i, p in enumerate(reader.pages, start=1):
        raw = p.extract_text() or ""
        paras = [clean_text(x) for x in re.split(r"\n{2,}", raw) if clean_text(x)]
        pages_data.append({"pdf_page": i, "paragraphs": paras})
    return {
        "backend": "pypdf (text-only; install pymupdf or poppler for figure cropping)",
        "page_count": len(reader.pages),
        "pages": pages_data,
        "figures": [],
        "tables": [],
    }


def extract_plain_text(txt_path: Path) -> dict[str, Any]:
    raw = txt_path.read_text(encoding="utf-8", errors="replace")
    paras = [p.strip() for p in re.split(r"\n\s*\n", raw) if p.strip()]
    return {
        "backend": "plain_text",
        "page_count": 1,
        "pages": [{"pdf_page": 1, "paragraphs": paras}],
        "figures": [],
        "tables": [],
    }


def build_chunks_and_sections(pages: list[dict[str, Any]], chunk_chars: int = 3400) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    sections: list[dict[str, Any]] = []
    chunks: list[dict[str, Any]] = []
    cur_lines: list[str] = []
    cur_len = 0
    cur_pages: list[int] = []

    def flush():
        nonlocal cur_lines, cur_len, cur_pages
        if not cur_lines:
            return
        idx = len(chunks) + 1
        chunks.append({
            "chunk_id": f"chunk_{idx:03d}",
            "file": f"chunks/chunk_{idx:03d}.txt",
            "pdf_pages": sorted(set(cur_pages)),
            "char_count": cur_len,
            "content": "\n\n".join(cur_lines),
        })
        cur_lines = []
        cur_len = 0
        cur_pages = []

    for page in pages:
        pno = page["pdf_page"]
        for para in page["paragraphs"]:
            if len(para) < 120 and SECTION_HEADING_RE.match(para):
                sections.append({"heading": para, "pdf_page": pno})
            entry = f"[PDF p.{pno}] {para}"
            if cur_len + len(entry) > chunk_chars and cur_lines:
                flush()
            cur_lines.append(entry)
            cur_len += len(entry) + 2
            cur_pages.append(pno)
    flush()
    return chunks, sections


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract PDF/text into chunks and figures for wenxian-baogao.")
    parser.add_argument("input_path", help="Path to paper PDF, TXT, or MD file")
    parser.add_argument("--out", "-o", required=True, help="Working directory for extracted outputs")
    parser.add_argument("--chunk-chars", type=int, default=3400, help="Target max characters per text chunk (default: 3400)")
    parser.add_argument("--dpi", type=int, default=200, help="DPI for figure cropping (default: 200)")
    args = parser.parse_args()

    in_path = Path(args.input_path).resolve()
    if not in_path.exists():
        print(f"[ERROR] Input file not found: {in_path}", file=sys.stderr)
        return 1

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "chunks").mkdir(parents=True, exist_ok=True)
    (out_dir / "figures").mkdir(parents=True, exist_ok=True)
    (out_dir / "parts").mkdir(parents=True, exist_ok=True)

    ext = in_path.suffix.lower()
    if ext in {".txt", ".md", ".markdown"}:
        result = extract_plain_text(in_path)
    else:
        if try_import_pymupdf() is not None:
            result = extract_with_pymupdf(in_path, out_dir, dpi=args.dpi)
        elif shutil.which("pdftotext"):
            result = extract_with_poppler(in_path, out_dir, dpi=min(args.dpi, 180))
        else:
            try:
                result = extract_with_pypdf(in_path)
            except ImportError:
                print(
                    "[ERROR] No PDF library available. Please run: pip install pymupdf pillow",
                    file=sys.stderr,
                )
                return 2

    chunks, sections = build_chunks_and_sections(result["pages"], chunk_chars=args.chunk_chars)

    chunk_index = []
    for ch in chunks:
        (out_dir / ch["file"]).write_text(ch["content"], encoding="utf-8")
        chunk_index.append({
            "chunk_id": ch["chunk_id"],
            "file": ch["file"],
            "pdf_pages": ch["pdf_pages"],
            "char_count": ch["char_count"],
        })

    figures_manifest = {
        "source_file": str(in_path),
        "figures": result["figures"],
    }
    (out_dir / "figures" / "figures_manifest.json").write_text(
        json.dumps(figures_manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_dir / "tables_detected.json").write_text(
        json.dumps(result["tables"], ensure_ascii=False, indent=2), encoding="utf-8"
    )

    first_page_preview = "\n".join(result["pages"][0]["paragraphs"][:8])[:1500] if result["pages"] else ""
    manifest = {
        "source_file": str(in_path),
        "backend": result["backend"],
        "page_count": result["page_count"],
        "chunk_count": len(chunk_index),
        "figure_count": len(result["figures"]),
        "table_count": len(result["tables"]),
        "first_page_preview": first_page_preview,
        "detected_sections": sections,
        "chunks": chunk_index,
        "figures": result["figures"],
        "tables": result["tables"],
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(f"[OK] Extracted '{in_path.name}' using backend: {result['backend']}")
    print(f"     Pages: {result['page_count']} | Text chunks: {len(chunk_index)} | Figures: {len(result['figures'])} | Tables: {len(result['tables'])}")
    print(f"     Manifest: {out_dir / 'manifest.json'}")
    print(f"     Figures : {out_dir / 'figures' / 'figures_manifest.json'}")
    if result["figures"]:
        print("     Extracted figures:")
        for f in result["figures"]:
            print(f"       - {f['fig_id']} (PDF p.{f['pdf_page']}, {f['width_px']}x{f['height_px']}px): {f['caption_en'][:75]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
