#!/usr/bin/env python3
"""Trim uniform whitespace borders from PNGs (needs Pillow). Usage: crop.py a.png [b.png ...]"""
import sys
from PIL import Image, ImageChops


def crop(path):
    im = Image.open(path).convert('RGB')
    bg = Image.new('RGB', im.size, im.getpixel((0, 0)))
    diff = ImageChops.difference(im, bg)
    bbox = diff.getbbox()
    if bbox:
        pad = 12
        box = (max(0, bbox[0] - pad), max(0, bbox[1] - pad),
               min(im.width, bbox[2] + pad), min(im.height, bbox[3] + pad))
        im.crop(box).save(path)
        print(f'{path} -> {box[2]-box[0]} x {box[3]-box[1]}')


if __name__ == '__main__':
    for p in sys.argv[1:]:
        crop(p)
