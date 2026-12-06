"""Prepare a photographic cutout and matching clean plate for a parallax shot."""
import argparse
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np
from PIL import Image, ImageOps


def split_photo(photo, mask, clean_plate=None):
    """Return aligned RGB background and straight-alpha foreground in source pixels."""
    rgb = np.asarray(photo.convert("RGB"))
    alpha = np.asarray(mask.convert("L"))
    if alpha.shape != rgb.shape[:2]:
        raise ValueError("Mask dimensions must match the oriented photograph.")
    if alpha.max() == 0 or alpha.min() == 255:
        raise ValueError("Supply a subject mask with foreground and background pixels.")
    if clean_plate is not None:
        if clean_plate.size != photo.size:
            raise ValueError("Clean plate dimensions must match the photograph.")
        background = clean_plate.convert("RGB")
    else:
        # Rebuild at reduced resolution only under the matte. Keep the visible scene at native resolution.
        support = cv2.dilate(np.uint8(alpha > 3) * 255, np.ones((5, 5), np.uint8))
        height, width = support.shape
        scale = min(1.0, 900 / max(height, width))
        size = (max(1, round(width * scale)), max(1, round(height * scale)))
        reduced = cv2.resize(rgb, size, interpolation=cv2.INTER_AREA)
        holes = cv2.resize(support, size, interpolation=cv2.INTER_AREA)
        repaired = cv2.inpaint(reduced, np.uint8(holes > 0) * 255, 4, cv2.INPAINT_TELEA)
        fill = cv2.resize(repaired, (width, height), interpolation=cv2.INTER_CUBIC)
        background = Image.fromarray(np.where(support[:, :, None] > 0, fill, rgb))
    foreground = Image.fromarray(np.dstack((rgb, alpha)))
    return background, foreground


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("photo", type=Path)
    parser.add_argument("mask", type=Path, help="Grayscale matte; white belongs to the near subject")
    parser.add_argument("output", type=Path, help="A new directory for back.png and front.png")
    parser.add_argument("--clean-plate", type=Path, help="Aligned background with the subject removed")
    args = parser.parse_args()
    with Image.open(args.photo) as source, Image.open(args.mask) as mask:
        photo = ImageOps.exif_transpose(source).convert("RGB")
        matte = ImageOps.exif_transpose(mask).convert("L")
    plate = None
    if args.clean_plate:
        with Image.open(args.clean_plate) as source:
            plate = ImageOps.exif_transpose(source).convert("RGB")
    back, front = split_photo(photo, matte, plate)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.output.exists():
        parser.error("Choose a new output directory to preserve existing layers.")
    with TemporaryDirectory(dir=args.output.parent) as staging:
        pair = Path(staging) / "layers"
        pair.mkdir()
        back.save(pair / "back.png")
        front.save(pair / "front.png")
        if args.output.exists():
            parser.error("The output directory was created while preparing layers.")
        os.rename(pair, args.output)


if __name__ == "__main__":
    main()
