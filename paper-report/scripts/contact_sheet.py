#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build a contact sheet of every cropped figure so wrong crops are obvious.

Automatic figure cropping is the single most error-prone step of the pipeline:
a crop box can swallow a neighbouring table or body text, or cut the figure
short.  One glance at the contact sheet catches all of it.

Usage
-----
python contact_sheet.py --dir "<WORKDIR>/figures" --out "<WORKDIR>/figures_contact.png"
"""
import argparse
import glob
import os
import sys

from PIL import Image, ImageDraw


def main():
    ap = argparse.ArgumentParser(description='Contact sheet of cropped figures')
    ap.add_argument('--dir', required=True, help='directory containing fig_*.png')
    ap.add_argument('--out', required=True)
    ap.add_argument('--cols', type=int, default=5)
    ap.add_argument('--thumb', type=int, default=300)
    args = ap.parse_args()

    files = sorted(glob.glob(os.path.join(args.dir, 'fig_*.png')))
    if not files:
        print('[WARN] no fig_*.png found in %s' % args.dir)
        return 1

    cw = args.thumb + 10
    ch = args.thumb + 30
    rows = (len(files) + args.cols - 1) // args.cols
    sheet = Image.new('RGB', (args.cols * cw, rows * ch), 'white')
    draw = ImageDraw.Draw(sheet)

    for i, f in enumerate(files):
        im = Image.open(f).convert('RGB')
        im.thumbnail((args.thumb, args.thumb))
        x = (i % args.cols) * cw
        y = (i // args.cols) * ch
        sheet.paste(im, (x + 5, y + 22))
        draw.text((x + 5, y + 6), os.path.basename(f), fill='black')

    sheet.save(args.out)
    print('[OK] contact sheet with %d figures -> %s' % (len(files), args.out))
    print('     open it and check every thumbnail: no stray tables/body text, no cut-off edges')
    return 0


if __name__ == '__main__':
    sys.exit(main())
