#!/usr/bin/env python3
"""
paper-translation Step 1: Deterministic PDF extractor for zero-omission bilingual translation.
Splits an English academic paper PDF into:
  - paper_meta.json              (title/journal/authors/abstract/keywords + empty *_zh slots)
  - outline.json                 (section & subsection tree + empty title_zh slots)
  - chunks/chunk_001.json ...    (small ~1800-char translation batches with empty zh slots)
  - figures/fig_*.png + figures/figures_manifest.json (auto-cropped figures + placement IDs)
  - tables/tables_data.json      (detected tables + pre-extracted rows if available)
  - bios.json                    (author biographies if present + empty zh slots)
  - references.json              (auto-parsed [1]...[N] references; zero LLM tokens needed!)
  - manifest.json                (summary & checklist)
"""

from __future__ import annotations

import argparse
import json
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
    r"^\s*(?:Fig\.?|Figure|FIG\.?|FIGURE)\s*(\d+[a-zA-Z]?)\s*(?:[.:—\-–]\s*|\s+)(.*)$",
    re.DOTALL,
)
TABLE_CAPTION_RE = re.compile(
    r"^\s*(?:TABLE|Table)\s*([IVXLCDM]+|\d+[a-zA-Z]?)\s*(?:[.:—\-–]\s*|\s+)(.*)$",
    re.DOTALL,
)
L1_ROMAN_RE = re.compile(r"^([IVXLCDM]+)\.\s+([A-Z][A-Za-z0-9\s,&/\-–—:()]{2,95})$")
L1_NUM_RE = re.compile(r"^(\d+)\.?\s+([A-Z][A-Za-z0-9\s,&/\-–—:()]{2,95})$")
L2_LETTER_RE = re.compile(r"^([A-Z])\.\s+([A-Z][A-Za-z0-9\s,&/\-–—:()]{2,95})$")
L2_NUM_RE = re.compile(r"^(\d+\.\d+(?:\.\d+)?)\.?\s+([A-Z][A-Za-z0-9\s,&/\-–—:()]{2,95})$")
BULLET_RE = re.compile(r"^\s*(?:[•▪◦●■◆\-–—]|\(\d+\)|\(\w\))\s+(.*)$")
REF_HEADING_RE = re.compile(r"^(?:REFERENCES|References|BIBLIOGRAPHY|Bibliography)$")
BIOS_HEADING_RE = re.compile(r"^(?:BIOGRAPHIES|Biographies|AUTHOR BIOGRAPHIES|About the Authors)$", re.I)
ACK_HEADING_RE = re.compile(r"^(?:ACKNOWLEDGMENTS?|Acknowledgments?)$")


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
    text = re.sub(r"([A-Za-z])-\n([a-z])", r"\1\2", text)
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
        diff = ImageChops.difference(rgb, bg).convert("L").point(lambda p: 255 if p > 12 else 0)
        bbox = diff.getbbox()
        if bbox:
            w, h = rgb.size
            x0, y0, x1, y1 = max(0, bbox[0] - pad), max(0, bbox[1] - pad), min(w, bbox[2] + pad), min(h, bbox[3] + pad)
            cropped = rgb.crop((x0, y0, x1, y1))
            cropped.save(png_path, format="PNG", optimize=True)
            return cropped.size
        return rgb.size


def sort_blocks_reading_order(blocks: list[dict[str, Any]], page_w: float, page_h: float) -> list[dict[str, Any]]:
    if not blocks:
        return []
    mid = page_w * 0.5
    margin = page_w * 0.04

    filtered = []
    for b in blocks:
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

    if not (len(left_col) >= 2 and len(right_col) >= 2):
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


def extract_figures_pymupdf(doc: Any, figures_dir: Path, dpi: int = 200) -> list[dict[str, Any]]:
    import pymupdf as _pm  # type: ignore

    figures_dir.mkdir(parents=True, exist_ok=True)
    figures: list[dict[str, Any]] = []
    seen: set[str] = set()
    zoom = dpi / 72.0

    for page_idx in range(len(doc)):
        page = doc[page_idx]
        pw, ph = page.rect.width, page.rect.height
        raw_blocks = page.get_text("blocks")
        text_blocks = [
            {"x0": float(rb[0]), "y0": float(rb[1]), "x1": float(rb[2]), "y1": float(rb[3]), "text": clean_text(rb[4])}
            for rb in raw_blocks if rb[6] == 0 and clean_text(rb[4])
        ]

        cap_blocks = []
        for tb in text_blocks:
            m = FIG_CAPTION_RE.match(tb["text"])
            if m and len(tb["text"]) < 650:
                if re.match(r"^(?:shows|illustrates|depicts|presents|compares|plots|gives|is|are|was|were)\b", m.group(2).strip(), re.I):
                    continue
                cap_blocks.append((m.group(1), f"fig_{m.group(1).lower()}", tb))
        if not cap_blocks:
            continue

        img_rects = []
        try:
            for info in page.get_image_info(xrefs=True):
                bb = info.get("bbox")
                if bb and (bb[2] - bb[0]) > 20 and (bb[3] - bb[1]) > 20:
                    img_rects.append((float(bb[0]), float(bb[1]), float(bb[2]), float(bb[3])))
        except Exception:
            pass

        draw_rects = []
        try:
            for d in page.get_drawings():
                rect = d.get("rect")
                if not rect:
                    continue
                x0, y0, x1, y1 = float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)
                if (x1 - x0) > pw * 0.94 and (y1 - y0) > ph * 0.9:
                    continue
                if (x1 - x0) < 3 and (y1 - y0) < 3:
                    continue
                if y0 < ph * 0.04 or y1 > ph * 0.96:
                    continue
                draw_rects.append((x0, y0, x1, y1))
        except Exception:
            pass

        mid = pw * 0.5
        for fig_num, fig_id, cap in sorted(cap_blocks, key=lambda x: (x[2]["y0"], x[2]["x0"])):
            uid = fig_id
            k = 2
            while uid in seen:
                uid = f"{fig_id}_{k}"
                k += 1
            seen.add(uid)

            is_full = (cap["x0"] < mid - pw * 0.05 and cap["x1"] > mid + pw * 0.05) or ((cap["x1"] - cap["x0"]) > pw * 0.52)
            if is_full:
                zx0, zx1 = pw * 0.03, pw * 0.97
            elif (cap["x0"] + cap["x1"]) * 0.5 < mid:
                zx0, zx1 = pw * 0.03, mid + pw * 0.01
            else:
                zx0, zx1 = mid - pw * 0.01, pw * 0.97

            ceiling = ph * 0.055
            for tb in text_blocks:
                if tb is cap or tb["y1"] >= cap["y0"] - 4:
                    continue
                if min(tb["x1"], zx1) - max(tb["x0"], zx0) < 25:
                    continue
                is_other_cap = bool(FIG_CAPTION_RE.match(tb["text"]) or TABLE_CAPTION_RE.match(tb["text"]))
                is_prose = len(tb["text"]) >= 85 or ((tb["x1"] - tb["x0"]) > pw * 0.30 and len(tb["text"]) >= 45 and "." in tb["text"])
                if is_other_cap or is_prose:
                    ceiling = max(ceiling, tb["y1"] + 3.0)
            floor = cap["y0"] - 3.0

            if floor - ceiling < 40:
                ceiling = cap["y1"] + 3.0
                floor = ph * 0.93
                for tb in text_blocks:
                    if tb is cap or tb["y0"] <= cap["y1"] + 4:
                        continue
                    if min(tb["x1"], zx1) - max(tb["x0"], zx0) < 25:
                        continue
                    if len(tb["text"]) >= 85 or FIG_CAPTION_RE.match(tb["text"]):
                        floor = min(floor, tb["y0"] - 3.0)

            matched = []
            for r in img_rects + draw_rects:
                if r[3] <= ceiling - 2 or r[1] >= floor + 2 or r[2] <= zx0 - 8 or r[0] >= zx1 + 8:
                    continue
                matched.append((max(zx0, r[0]), max(ceiling, r[1]), min(zx1, r[2]), min(floor, r[3])))

            if matched:
                bx0, by0 = min(r[0] for r in matched), min(r[1] for r in matched)
                bx1, by1 = max(r[2] for r in matched), max(r[3] for r in matched)
                for tb in text_blocks:
                    if tb is cap:
                        continue
                    if tb["y0"] >= ceiling - 2 and tb["y1"] <= floor + 2 and tb["x0"] >= zx0 - 6 and tb["x1"] <= zx1 + 6 and len(tb["text"]) < 85:
                        bx0, by0 = min(bx0, tb["x0"]), min(by0, tb["y0"])
                        bx1, by1 = max(bx1, tb["x1"]), max(by1, tb["y1"])
                cx0, cy0, cx1, cy1 = max(pw * 0.02, bx0 - 8), max(ceiling, by0 - 8), min(pw * 0.98, bx1 + 8), min(floor, by1 + 6)
            else:
                cx0, cy0, cx1, cy1 = zx0, ceiling, zx1, floor

            if (cx1 - cx0) < 35 or (cy1 - cy0) < 30:
                cx0, cy0, cx1, cy1 = zx0, ceiling, zx1, floor
            if (cy1 - cy0) < 25:
                continue

            pix = page.get_pixmap(matrix=_pm.Matrix(zoom, zoom), clip=_pm.Rect(cx0, cy0, cx1, cy1), alpha=False)
            out_png = figures_dir / f"{uid}.png"
            pix.save(str(out_png))
            w_px, h_px = tight_trim_png(out_png, pad=12)
            if w_px == 0:
                w_px, h_px = pix.width, pix.height

            figures.append({
                "fig_id": uid,
                "fig_num": fig_num,
                "pdf_page": page_idx + 1,
                "section_id": "",
                "after_item_id": "",
                "image_file": f"figures/{out_png.name}",
                "width_px": w_px,
                "height_px": h_px,
                "norm_box": [round(cx0 / pw, 4), round(cy0 / ph, 4), round(cx1 / pw, 4), round(cy1 / ph, 4)],
                "caption_en": cap["text"],
                "caption_zh": "",
                "note_zh": "",
            })
    return figures


def extract_raw_pages(pdf_path: Path, out_dir: Path, dpi: int = 200) -> dict[str, Any]:
    pm = try_import_pymupdf()
    if pm is not None:
        doc = pm.open(str(pdf_path))
        pages = []
        detected_tables = []
        for i in range(len(doc)):
            page = doc[i]
            pw, ph = page.rect.width, page.rect.height
            blocks = [
                {"x0": float(rb[0]), "y0": float(rb[1]), "x1": float(rb[2]), "y1": float(rb[3]), "text": clean_text(rb[4])}
                for rb in page.get_text("blocks") if rb[6] == 0 and clean_text(rb[4])
            ]
            ordered = sort_blocks_reading_order(blocks, pw, ph)
            pages.append({"pdf_page": i + 1, "width": pw, "height": ph, "blocks": ordered})

            # Try structured table extraction on pages that have TABLE captions
            page_table_caps = [b for b in ordered if TABLE_CAPTION_RE.match(b["text"]) and len(b["text"]) < 320]
            extracted_grids: list[tuple[list[list[str]], list[float]]] = []
            if page_table_caps and hasattr(page, "find_tables"):
                try:
                    tf = page.find_tables()
                    for t in getattr(tf, "tables", []):
                        rows = [[clean_text(c or "") for c in row] for row in (t.extract() or [])]
                        if rows and len(rows) >= 2:
                            tb = getattr(t, "bbox", None)
                            nbox = [round(tb[0] / pw, 4), round(tb[1] / ph, 4), round(tb[2] / pw, 4), round(tb[3] / ph, 4)] if tb else []
                            extracted_grids.append((rows, nbox))
                except Exception:
                    pass
            for idx_t, cap in enumerate(page_table_caps):
                m = TABLE_CAPTION_RE.match(cap["text"])
                tnum = m.group(1) if m else str(len(detected_tables) + 1)
                grid, nbox = extracted_grids[idx_t] if idx_t < len(extracted_grids) else ([], [])
                headers = grid[0] if grid else []
                body_rows = grid[1:] if len(grid) > 1 else []
                detected_tables.append({
                    "table_id": f"table_{tnum.lower()}",
                    "table_num": tnum,
                    "pdf_page": i + 1,
                    "section_id": "",
                    "after_item_id": "",
                    "norm_box": nbox,
                    "caption_en": cap["text"],
                    "caption_zh": "",
                    "headers": headers,
                    "rows": body_rows,
                })

        figures = extract_figures_pymupdf(doc, out_dir / "figures", dpi=dpi)
        page_count = len(doc)
        doc.close()
        return {"backend": "pymupdf", "page_count": page_count, "pages": pages, "figures": figures, "tables": detected_tables}

    # Poppler fallback
    pdftotext = shutil.which("pdftotext")
    pdftoppm = shutil.which("pdftoppm")
    Image, _ = try_import_pil()
    if pdftotext:
        res = subprocess.run([pdftotext, "-bbox-layout", str(pdf_path), "-"], capture_output=True, text=True, encoding="utf-8", errors="replace", check=True)
        xml_text = re.sub(r'\sxmlns="[^"]+"', "", res.stdout, count=1)
        root = ET.fromstring(xml_text)
        pages = []
        detected_tables = []
        page_fig_caps: dict[int, list[Any]] = {}
        for p_idx, pel in enumerate(root.findall(".//page"), start=1):
            pw, ph = float(pel.attrib.get("width", "612")), float(pel.attrib.get("height", "792"))
            blocks = []
            for blk in pel.findall(".//block"):
                txt = clean_text(" ".join(w.text or "" for w in blk.findall(".//word")))
                if txt:
                    blocks.append({"x0": float(blk.attrib["xMin"]), "y0": float(blk.attrib["yMin"]), "x1": float(blk.attrib["xMax"]), "y1": float(blk.attrib["yMax"]), "text": txt})
            ordered = sort_blocks_reading_order(blocks, pw, ph)
            pages.append({"pdf_page": p_idx, "width": pw, "height": ph, "blocks": ordered})
            for b in ordered:
                tm = TABLE_CAPTION_RE.match(b["text"])
                if tm and len(b["text"]) < 320:
                    detected_tables.append({"table_id": f"table_{tm.group(1).lower()}", "table_num": tm.group(1), "pdf_page": p_idx, "section_id": "", "after_item_id": "", "caption_en": b["text"], "caption_zh": "", "headers": [], "rows": []})
                fm = FIG_CAPTION_RE.match(b["text"])
                if fm and len(b["text"]) < 650 and not re.match(r"^(?:shows|illustrates|depicts|presents|compares|plots|gives)\b", fm.group(2).strip(), re.I):
                    page_fig_caps.setdefault(p_idx, []).append((fm.group(1), f"fig_{fm.group(1).lower()}", b, pw, ph, blocks))

        figures = []
        if pdftoppm and Image is not None and page_fig_caps:
            figures_dir = out_dir / "figures"
            figures_dir.mkdir(parents=True, exist_ok=True)
            seen: set[str] = set()
            with tempfile.TemporaryDirectory() as tmp:
                for p_idx, caps in sorted(page_fig_caps.items()):
                    prefix = str(Path(tmp) / f"page_{p_idx}")
                    subprocess.run([pdftoppm, "-png", "-r", str(min(dpi, 180)), "-f", str(p_idx), "-l", str(p_idx), str(pdf_path), prefix], check=True, capture_output=True)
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
                            out_png = figures_dir / f"{uid}.png"
                            page_im.crop((int(zx0 / pw * im_w), int(ceiling / ph * im_h), int(zx1 / pw * im_w), int(floor / ph * im_h))).save(out_png)
                            w_px, h_px = tight_trim_png(out_png, pad=12)
                            figures.append({
                                "fig_id": uid, "fig_num": fig_num, "pdf_page": p_idx,
                                "section_id": "", "after_item_id": "",
                                "image_file": f"figures/{out_png.name}", "width_px": w_px, "height_px": h_px,
                                "norm_box": [round(zx0 / pw, 4), round(ceiling / ph, 4), round(zx1 / pw, 4), round(floor / ph, 4)],
                                "caption_en": cap["text"], "caption_zh": "", "note_zh": "",
                            })
        return {"backend": "poppler", "page_count": len(pages), "pages": pages, "figures": figures, "tables": detected_tables}

    # pypdf fallback
    from pypdf import PdfReader  # type: ignore
    reader = PdfReader(str(pdf_path))
    pages = []
    for i, p in enumerate(reader.pages, start=1):
        raw = p.extract_text() or ""
        blks = [{"x0": 0, "y0": idx, "x1": 100, "y1": idx + 1, "text": clean_text(x)} for idx, x in enumerate(re.split(r"\n{2,}", raw)) if clean_text(x)]
        pages.append({"pdf_page": i, "blocks": blks})
    return {"backend": "pypdf (text-only)", "page_count": len(reader.pages), "pages": pages, "figures": [], "tables": []}


def parse_references(ref_texts: list[str]) -> list[dict[str, Any]]:
    combined = "\n".join(ref_texts)
    # Match [1] ... [2] ...
    bracket_matches = list(re.finditer(r"(?:^|\s)\[(\d{1,4})\]\s+", combined))
    refs: list[dict[str, Any]] = []
    if len(bracket_matches) >= 3:
        for i, m in enumerate(bracket_matches):
            num = int(m.group(1))
            start = m.end()
            end = bracket_matches[i + 1].start() if i + 1 < len(bracket_matches) else len(combined)
            entry = clean_text(combined[start:end])
            if entry:
                refs.append({"num": num, "text": entry})
        return refs

    # Fallback: numbered lines "1. Author..."
    num_matches = list(re.finditer(r"(?:^|\n)\s*(\d{1,4})\.\s+", combined))
    if len(num_matches) >= 3:
        for i, m in enumerate(num_matches):
            num = int(m.group(1))
            start = m.end()
            end = num_matches[i + 1].start() if i + 1 < len(num_matches) else len(combined)
            entry = clean_text(combined[start:end])
            if entry:
                refs.append({"num": num, "text": entry})
    return refs


def detect_heading(text: str) -> tuple[int, str, str] | None:
    """Return (level, slug_suffix, title_en) if text is a section/subsection heading."""
    if len(text) > 120 or len(text) < 4:
        return None
    if FIG_CAPTION_RE.match(text) or TABLE_CAPTION_RE.match(text):
        return None
    m = L1_ROMAN_RE.match(text)
    if m and not text.endswith("."):
        return (1, m.group(1).lower(), text)
    m = L2_LETTER_RE.match(text)
    if m and not text.endswith("."):
        return (2, m.group(1).lower(), text)
    m = L2_NUM_RE.match(text)
    if m and not text.endswith("."):
        return (2, m.group(1).replace(".", "-"), text)
    m = L1_NUM_RE.match(text)
    if m and not text.endswith("."):
        return (1, m.group(1), text)
    if ACK_HEADING_RE.match(text):
        return (1, "ack", text)
    return None


def structure_document(
    pages: list[dict[str, Any]],
    figures: list[dict[str, Any]],
    tables: list[dict[str, Any]],
) -> dict[str, Any]:
    # Collect normalized bounding boxes of figures and extracted tables to avoid duplicating chart/table cell text as body prose
    skip_boxes: dict[int, list[list[float]]] = {}
    for f in figures:
        nb = f.get("norm_box")
        if nb and len(nb) == 4:
            skip_boxes.setdefault(f["pdf_page"], []).append(nb)
    for t in tables:
        nb = t.get("norm_box")
        if nb and len(nb) == 4 and (t.get("headers") or t.get("rows")):
            skip_boxes.setdefault(t["pdf_page"], []).append(nb)

    def inside_media_box(pno: int, blk: dict[str, Any], pw: float, ph: float) -> bool:
        boxes = skip_boxes.get(pno)
        if not boxes or pw <= 0 or ph <= 0:
            return False
        if len(blk["text"]) > 180:
            return False
        cx = ((blk["x0"] + blk["x1"]) * 0.5) / pw
        cy = ((blk["y0"] + blk["y1"]) * 0.5) / ph
        for x0, y0, x1, y1 in boxes:
            if (x0 - 0.008) <= cx <= (x1 + 0.008) and (y0 - 0.008) <= cy <= (y1 + 0.008):
                return True
        return False

    # Flatten blocks with page number
    flat: list[tuple[int, str]] = []
    for p in pages:
        pno = p["pdf_page"]
        pw = float(p.get("width") or 0)
        ph = float(p.get("height") or 0)
        for b in p["blocks"]:
            if inside_media_box(pno, b, pw, ph):
                continue
            flat.append((pno, b["text"]))

    # Extract front-matter (before first section heading)
    title_en = ""
    abstract_en = ""
    keywords_en = ""
    front_lines: list[str] = []

    state = "front"  # front -> body -> refs -> bios
    outline: list[dict[str, Any]] = []
    body_items: list[dict[str, Any]] = []
    ref_blocks: list[str] = []
    bio_items: list[dict[str, Any]] = []

    cur_l1_slug = "1"
    cur_sec_id = "sec-1"
    used_sec_ids: set[str] = set()
    p_counter = 0

    fig_cap_set = {f["caption_en"] for f in figures}
    tab_cap_set = {t["caption_en"] for t in tables}

    for pno, txt in flat:
        if state == "front":
            # Check Abstract
            abs_m = re.match(r"^(?:Abstract|ABSTRACT)\s*[—\-–:.]?\s*(.*)$", txt, re.DOTALL)
            if abs_m:
                if abs_m.group(1).strip():
                    abstract_en = abs_m.group(1).strip()
                else:
                    abstract_en = "__NEXT__"
                continue
            if abstract_en == "__NEXT__":
                abstract_en = txt
                continue
            kw_m = re.match(r"^(?:Index Terms|Keywords|Key words)\s*[—\-–:.]?\s*(.*)$", txt, re.DOTALL | re.I)
            if kw_m:
                keywords_en = kw_m.group(1).strip()
                continue

            hd = detect_heading(txt)
            if hd and hd[0] == 1:
                state = "body"
                # Fall through to handle this heading below
            else:
                front_lines.append(txt)
                if not title_en and len(txt) > 15 and not re.match(r"^(?:IEEE|Vol\.|DOI|Copyright|arXiv)", txt, re.I):
                    title_en = txt
                continue

        if state == "body":
            if REF_HEADING_RE.match(txt):
                state = "refs"
                continue
            if BIOS_HEADING_RE.match(txt):
                state = "bios"
                continue
            if txt in fig_cap_set or txt in tab_cap_set:
                continue

            hd = detect_heading(txt)
            if hd:
                lvl, slug, title = hd
                if lvl == 1:
                    cur_l1_slug = slug
                    sid = f"sec-{slug}"
                else:
                    sid = f"sec-{cur_l1_slug}-{slug}" if "-" not in slug else f"sec-{slug}"
                base_sid = sid
                k = 2
                while sid in used_sec_ids:
                    sid = f"{base_sid}-{k}"
                    k += 1
                used_sec_ids.add(sid)
                cur_sec_id = sid
                outline.append({
                    "id": sid,
                    "level": lvl,
                    "pdf_page": pno,
                    "title_en": title,
                    "title_zh": "",
                })
                continue

            # Ensure at least one section exists if body starts without heading
            if not outline:
                outline.append({"id": "sec-1", "level": 1, "pdf_page": pno, "title_en": "Main Text", "title_zh": ""})
                used_sec_ids.add("sec-1")
                cur_sec_id = "sec-1"

            # Check bullet list item
            bm = BULLET_RE.match(txt)
            if bm:
                p_counter += 1
                body_items.append({
                    "id": f"p_{p_counter:04d}",
                    "section_id": cur_sec_id,
                    "type": "list_item",
                    "pdf_page": pno,
                    "en": bm.group(1).strip(),
                    "zh": "",
                })
                continue

            # Stitch split paragraphs across columns/pages
            if (
                body_items
                and body_items[-1]["type"] == "paragraph"
                and body_items[-1]["section_id"] == cur_sec_id
                and not re.search(r'[.?!:;"\')\]]$', body_items[-1]["en"])
                and re.match(r"^[a-z(\[]", txt)
            ):
                body_items[-1]["en"] = body_items[-1]["en"].rstrip("-") + " " + txt
                continue

            # Skip tiny stray page numbers / noise
            if len(txt) < 12 and re.match(r"^[\d\s\-–—]+$", txt):
                continue

            p_counter += 1
            body_items.append({
                "id": f"p_{p_counter:04d}",
                "section_id": cur_sec_id,
                "type": "paragraph",
                "pdf_page": pno,
                "en": txt,
                "zh": "",
            })

        elif state == "refs":
            if BIOS_HEADING_RE.match(txt) or (
                re.search(r"\breceived the (?:B\.S\.|B\.Eng\.|M\.S\.|Ph\.D\.)", txt) and not re.match(r"^\[\d+\]", txt)
            ):
                state = "bios"
                if not BIOS_HEADING_RE.match(txt):
                    bio_items.append({"id": f"bio_{len(bio_items)+1:02d}", "pdf_page": pno, "en": txt, "zh": ""})
                continue
            ref_blocks.append(txt)

        elif state == "bios":
            if len(txt) > 35:
                bio_items.append({"id": f"bio_{len(bio_items)+1:02d}", "pdf_page": pno, "en": txt, "zh": ""})

    # Attach figures & tables to the best matching paragraph (first mention or page match)
    for fig in figures:
        fnum = fig["fig_num"]
        pat = re.compile(rf"\b(?:Fig\.?|Figure)\s*{re.escape(fnum)}\b", re.I)
        placed = False
        for it in body_items:
            if pat.search(it["en"]):
                fig["section_id"] = it["section_id"]
                fig["after_item_id"] = it["id"]
                placed = True
                break
        if not placed:
            same_page = [it for it in body_items if it["pdf_page"] == fig["pdf_page"]]
            if same_page:
                fig["section_id"] = same_page[-1]["section_id"]
                fig["after_item_id"] = same_page[-1]["id"]
            elif body_items:
                fig["section_id"] = body_items[-1]["section_id"]
                fig["after_item_id"] = body_items[-1]["id"]

    for tab in tables:
        tnum = tab["table_num"]
        pat = re.compile(rf"\bTable\s*{re.escape(tnum)}\b", re.I)
        placed = False
        for it in body_items:
            if pat.search(it["en"]):
                tab["section_id"] = it["section_id"]
                tab["after_item_id"] = it["id"]
                placed = True
                break
        if not placed:
            same_page = [it for it in body_items if it["pdf_page"] == tab["pdf_page"]]
            if same_page:
                tab["section_id"] = same_page[-1]["section_id"]
                tab["after_item_id"] = same_page[-1]["id"]
            elif body_items:
                tab["section_id"] = body_items[-1]["section_id"]
                tab["after_item_id"] = body_items[-1]["id"]

    references = parse_references(ref_blocks)

    paper_meta = {
        "page_title": "",
        "topbar_badge": "学术论文 · 英中双语精读",
        "topbar_title": "",
        "journal_line": front_lines[0] if front_lines else "",
        "title_en": title_en,
        "title_zh": "",
        "authors_en": "",
        "authors_zh": "",
        "affiliations_zh": "",
        "timeline_zh": "",
        "abstract_en": abstract_en if abstract_en != "__NEXT__" else "",
        "abstract_zh": "",
        "keywords_en": keywords_en,
        "keywords_zh": "",
        "front_matter_raw_preview": "\n".join(front_lines[:10])[:2200],
    }

    return {
        "paper_meta": paper_meta,
        "outline": outline,
        "body_items": body_items,
        "figures": figures,
        "tables": tables,
        "bios": bio_items,
        "references": references,
    }


def split_translation_chunks(items: list[dict[str, Any]], max_chars: int = 1800, max_items: int = 8) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
    cur: list[dict[str, Any]] = []
    cur_chars = 0

    def flush():
        nonlocal cur, cur_chars
        if not cur:
            return
        idx = len(chunks) + 1
        chunks.append({
            "chunk_id": f"chunk_{idx:03d}",
            "file": f"chunks/chunk_{idx:03d}.json",
            "item_count": len(cur),
            "en_char_count": cur_chars,
            "items": cur,
        })
        cur = []
        cur_chars = 0

    for it in items:
        elen = len(it["en"])
        if cur and (cur_chars + elen > max_chars or len(cur) >= max_items):
            flush()
        cur.append(it)
        cur_chars += elen
    flush()
    return chunks


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract PDF into structured bilingual translation tasks for paper-translation.")
    parser.add_argument("pdf_path", help="Path to English paper PDF")
    parser.add_argument("--out", "-o", required=True, help="Working directory for translation files")
    parser.add_argument("--chunk-chars", type=int, default=1800, help="Target max English chars per translation chunk (default: 1800)")
    parser.add_argument("--max-items", type=int, default=8, help="Max paragraphs per chunk (default: 8)")
    parser.add_argument("--dpi", type=int, default=200, help="DPI for figure extraction (default: 200)")
    args = parser.parse_args()

    pdf_path = Path(args.pdf_path).resolve()
    if not pdf_path.exists():
        print(f"[ERROR] PDF not found: {pdf_path}", file=sys.stderr)
        return 1

    out_dir = Path(args.out).resolve()
    (out_dir / "chunks").mkdir(parents=True, exist_ok=True)
    (out_dir / "figures").mkdir(parents=True, exist_ok=True)
    (out_dir / "tables").mkdir(parents=True, exist_ok=True)

    raw = extract_raw_pages(pdf_path, out_dir, dpi=args.dpi)
    doc = structure_document(raw["pages"], raw["figures"], raw["tables"])
    chunks = split_translation_chunks(doc["body_items"], max_chars=args.chunk_chars, max_items=args.max_items)

    (out_dir / "paper_meta.json").write_text(json.dumps(doc["paper_meta"], ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "outline.json").write_text(json.dumps({"sections": doc["outline"]}, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "figures" / "figures_manifest.json").write_text(
        json.dumps({"source_file": str(pdf_path), "figures": doc["figures"]}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_dir / "tables" / "tables_data.json").write_text(
        json.dumps({"tables": doc["tables"]}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_dir / "bios.json").write_text(json.dumps({"bios": doc["bios"]}, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "references.json").write_text(json.dumps({"references": doc["references"]}, ensure_ascii=False, indent=2), encoding="utf-8")

    chunk_index = []
    for ch in chunks:
        (out_dir / ch["file"]).write_text(
            json.dumps({"chunk_id": ch["chunk_id"], "items": ch["items"]}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        chunk_index.append({
            "chunk_id": ch["chunk_id"],
            "file": ch["file"],
            "item_count": ch["item_count"],
            "en_char_count": ch["en_char_count"],
            "sections": sorted(set(it["section_id"] for it in ch["items"])),
        })

    manifest = {
        "source_file": str(pdf_path),
        "backend": raw["backend"],
        "page_count": raw["page_count"],
        "section_count": len(doc["outline"]),
        "total_body_items": len(doc["body_items"]),
        "chunk_count": len(chunk_index),
        "figure_count": len(doc["figures"]),
        "table_count": len(doc["tables"]),
        "bio_count": len(doc["bios"]),
        "reference_count": len(doc["references"]),
        "chunks": chunk_index,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[OK] Extracted '{pdf_path.name}' using backend: {raw['backend']}")
    print(f"     Pages: {raw['page_count']} | Sections: {len(doc['outline'])} | Body items: {len(doc['body_items'])} (in {len(chunk_index)} small chunks)")
    print(f"     Figures: {len(doc['figures'])} | Tables: {len(doc['tables'])} | Bios: {len(doc['bios'])} | References auto-parsed: {len(doc['references'])}")
    print(f"     Workdir ready: {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
