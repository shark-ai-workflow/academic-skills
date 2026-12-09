#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Render PDF pages to PNG for visual verification.

Needed whenever automatic extraction fails or must be double-checked:
  * borderless vector tables (pymupdf find_tables returns nothing)
  * formulas shredded into single-symbol text fragments
  * figure crop boxes that need tuning

Usage
-----
python render_page.py --pdf "<paper.pdf>" --pages 3,8,12 --dpi 200 --out "<WORKDIR>/tmp_pages"
python render_page.py --pdf "<paper.pdf>" --pages 7 --dpi 300 --clip 0.5,0.35,1.0,0.75 --out "<WORKDIR>/tmp_pages"
"""
import argparse
import os
import sys

try:
    import pymupdf
except ImportError:
    import fitz as pymupdf  # type: ignore
def main():
    ap = argparse.ArgumentParser(description='Render PDF pages to PNG')
    ap.add_argument('--pdf', required=True)
    ap.add_argument('--pages', required=True,
                    help='comma separated 1-based page numbers, e.g. 3,8,12')
    ap.add_argument('--dpi', type=int, default=200)
    ap.add_argument('--out', default='tmp_pages')
    ap.add_argument('--clip', help='x0,y0,x1,y1 as fractions of the page (0-1)')
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    doc = pymupdf.open(args.pdf)
    clip = None
    if args.clip:
        v = [float(x) for x in args.clip.split(',')]
        p0 = doc[0].rect
        clip = (v[0] * p0.width, v[1] * p0.height, v[2] * p0.width, v[3] * p0.height)

    written = []
    for token in args.pages.split(','):
        token = token.strip()
        if not token:
            continue
        pno = int(token) - 1
        if pno < 0 or pno >= doc.page_count:
            print('[WARN] page %s out of range (1-%d)' % (token, doc.page_count))
            continue
        page = doc[pno]
        rect = pymupdf.Rect(*clip) if clip else None
        pix = page.get_pixmap(dpi=args.dpi, clip=rect)
        path = os.path.join(args.out, 'p%s.png' % token)
        pix.save(path)
        written.append('%s (%dx%d)' % (path, pix.width, pix.height))
    for w in written:
        print('[OK] ' + w)
    return 0


if __name__ == '__main__':
    sys.exit(main())
