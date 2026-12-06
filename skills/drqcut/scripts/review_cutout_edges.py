"""Build a visual inspection sheet with registered source, destination, light, dark and alpha views."""
import argparse
import math
import os
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps


def box_for(image, rectangle, name):
    x, y, width, height = rectangle
    if min(x, y) < 0 or min(width, height) < 1 or x + width > image.width or y + height > image.height:
        raise ValueError(f"{name} must fit within the oriented {image.width} x {image.height} image")
    return x, y, x + width, y + height


def oriented(path, mode):
    with Image.open(path) as source:
        return ImageOps.exif_transpose(source).convert(mode)


def scaled_alpha(image, size):
    return image.convert("RGBa").resize(size, Image.Resampling.LANCZOS).convert("RGBA")


def audit(args):
    master = oriented(args.cutout, "RGBA")
    alpha = master.getchannel("A")
    if alpha.getextrema()[0] == 255 or alpha.getextrema()[1] == 0:
        raise ValueError("Use an actual cutout containing the subject and transparent pixels")
    original = oriented(args.source, "RGB")
    if args.source_box:
        original = original.crop(box_for(original, args.source_box, "source-box"))
    elif original.size != master.size:
        raise ValueError("Specify --source-box to register the source to the cutout canvas")
    aspect_error = abs(original.width / original.height / (master.width / master.height) - 1)
    if aspect_error > 0.01:
        raise ValueError("The source box and cutout must have the same aspect ratio")
    if args.display_width < 1:
        raise ValueError("display-width must be positive")
    zoom = args.display_width / master.width
    size = (args.display_width, max(1, round(master.height * zoom)))
    # Work in the target pixel grid; detail rows display at one output pixel per sheet pixel.
    rectangles = []
    for rect in args.roi:
        x1, y1, x2, y2 = box_for(master, rect, "roi")
        rectangles.append((min(size[0]-1, math.floor(x1*zoom)), min(size[1]-1, math.floor(y1*zoom)),
                           min(size[0], math.ceil(x2*zoom)), min(size[1], math.ceil(y2*zoom))))
    actual = ImageOps.fit(oriented(args.background, "RGB"), size, method=Image.Resampling.LANCZOS) if args.background else Image.new("RGB", size, "#646970")
    product = scaled_alpha(master, size)
    views = [original.resize(size, Image.Resampling.LANCZOS)]
    for base in (actual, Image.new("RGB", size, "#E7E7E7"), Image.new("RGB", size, "#101215")):
        base.paste(product, (0, 0), product.getchannel("A"))
        views.append(base)
    views.append(product.getchannel("A").convert("RGB"))
    labels = ("Source", "Target plate", "Light", "Dark", "Alpha")
    col = max([190] + [r[2]-r[0]+12 for r in rectangles])
    thumb_h = 230
    rows = [r[3]-r[1]+34 for r in rectangles]
    sheet = Image.new("RGB", (col*len(labels), 60+thumb_h+sum(rows)), "#20242B")
    draw = ImageDraw.Draw(sheet)
    draw.text((6, 5), f"Source crop {original.width} x {original.height} | Matte {master.width} x {master.height} | Display {size[0]} x {size[1]} px", fill="white")
    for j, (label, view) in enumerate(zip(labels, views)):
        x = j*col+6
        draw.text((x, 26), label, fill="white")
        thumb = view.copy()
        thumb.thumbnail((col-12, thumb_h), Image.Resampling.LANCZOS)
        sheet.paste(thumb, (x, 45))
        y = 56+thumb_h
        for i, rect in enumerate(rectangles):
            draw.text((x, y), f"ROI {i+1}  {args.roi[i][0]}, {args.roi[i][1]}", fill="#C5CFD7")
            sheet.paste(view.crop(rect), (x, y+18))
            y += rows[i]
    if args.out.suffix.lower() != ".png" or args.out.exists():
        raise ValueError("Choose a new PNG output path")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.out.parent) as work:
        file = Path(work) / "sheet.png"
        sheet.save(file)
        if os.name == "nt":
            os.rename(file, args.out)
        else:
            os.link(file, args.out)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("cutout", type=Path)
    cli.add_argument("--source-box", type=int, nargs=4, metavar=("X", "Y", "W", "H"))
    cli.add_argument("--roi", type=int, nargs=4, action="append", required=True, metavar=("X", "Y", "W", "H"))
    cli.add_argument("--display-width", type=int, required=True)
    cli.add_argument("--background", type=Path, help="Destination plate or a crop at the intended placement")
    cli.add_argument("--out", type=Path, required=True)
    options = cli.parse_args()
    try:
        audit(options)
    except (OSError, ValueError) as error:
        cli.exit(1, f"{cli.prog}: {error}\n")
