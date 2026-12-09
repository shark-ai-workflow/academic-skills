#!/usr/bin/env python3
"""
Recrop a single figure from a PDF using normalized page coordinates [x0, y0, x1, y1] (0.0 to 1.0).
Useful when an automatic figure crop needs manual tightening or adjustment.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def tight_trim_png(png_path: Path, pad: int = 12) -> tuple[int, int]:
    try:
        from PIL import Image, ImageChops  # type: ignore
    except ImportError:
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


def main() -> int:
    parser = argparse.ArgumentParser(description="Recrop a PDF region to PNG using normalized box x0,y0,x1,y1.")
    parser.add_argument("--pdf", required=True, help="Source PDF path")
    parser.add_argument("--page", type=int, required=True, help="1-based PDF page number")
    parser.add_argument("--box", required=True, help="Normalized crop box 'x0,y0,x1,y1' in [0,1]")
    parser.add_argument("--out", required=True, help="Output PNG path")
    parser.add_argument("--dpi", type=int, default=220, help="Render DPI (default: 220)")
    parser.add_argument("--no-trim", action="store_true", help="Disable tight whitespace trimming")
    args = parser.parse_args()

    coords = [float(v.strip()) for v in args.box.split(",")]
    if len(coords) != 4 or not (0 <= coords[0] < coords[2] <= 1 and 0 <= coords[1] < coords[3] <= 1):
        print("[ERROR] --box must be four floats x0,y0,x1,y1 within [0, 1]", file=sys.stderr)
        return 1

    pdf_path = Path(args.pdf).resolve()
    out_png = Path(args.out).resolve()
    out_png.parent.mkdir(parents=True, exist_ok=True)

    pm = None
    try:
        import pymupdf as pm  # type: ignore
    except ImportError:
        try:
            import fitz as pm  # type: ignore
        except ImportError:
            pm = None

    if pm is not None:
        doc = pm.open(str(pdf_path))
        page = doc[args.page - 1]
        pw, ph = page.rect.width, page.rect.height
        clip = pm.Rect(coords[0] * pw, coords[1] * ph, coords[2] * pw, coords[3] * ph)
        pix = page.get_pixmap(matrix=pm.Matrix(args.dpi / 72.0, args.dpi / 72.0), clip=clip, alpha=False)
        pix.save(str(out_png))
        doc.close()
    elif shutil.which("pdftoppm"):
        from PIL import Image  # type: ignore
        with tempfile.TemporaryDirectory() as tmp:
            prefix = str(Path(tmp) / "p")
            subprocess.run(
                ["pdftoppm", "-png", "-r", str(args.dpi), "-f", str(args.page), "-l", str(args.page), str(pdf_path), prefix],
                check=True, capture_output=True,
            )
            pngs = sorted(Path(tmp).glob("p*.png"))
            with Image.open(pngs[0]) as im:
                w, h = im.size
                im.crop((int(coords[0] * w), int(coords[1] * h), int(coords[2] * w), int(coords[3] * h))).save(out_png)
    else:
        print("[ERROR] Need pymupdf or pdftoppm+Pillow installed.", file=sys.stderr)
        return 2

    if not args.no_trim:
        w_px, h_px = tight_trim_png(out_png)
        print(f"[OK] Saved recropped figure: {out_png} ({w_px}x{h_px}px)")
    else:
        print(f"[OK] Saved recropped figure: {out_png}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
