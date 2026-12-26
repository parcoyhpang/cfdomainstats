"""Compose README/GitHub marketing images from raw window captures.

Usage: python scripts/compose_marketing.py RAW_DIR OUT_DIR
RAW_DIR comes from `CFSTATS_SCREENSHOTS=RAW_DIR python -m cfstats app` on demo data.
"""

from __future__ import annotations

import sys
from pathlib import Path

from AppKit import (
    NSBezierPath,
    NSBitmapImageRep,
    NSColor,
    NSCompositingOperationSourceOver,
    NSDeviceRGBColorSpace,
    NSFont,
    NSFontAttributeName,
    NSForegroundColorAttributeName,
    NSGradient,
    NSGraphicsContext,
    NSImage,
    NSMakePoint,
    NSMakeRect,
    NSPNGFileType,
    NSShadow,
    NSString,
)

CURATED = ["overview", "traffic", "map", "performance", "security", "insights"]
TOP = NSColor.colorWithSRGBRed_green_blue_alpha_(0.98, 0.56, 0.20, 1)  # Cloudflare-ish orange
BOTTOM = NSColor.colorWithSRGBRed_green_blue_alpha_(0.36, 0.12, 0.42, 1)


def canvas(width: int, height: int):
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, width, height, 8, 4, True, False, NSDeviceRGBColorSpace, 0, 0
    )
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep))
    return rep


def save(rep, path: Path) -> None:
    NSGraphicsContext.restoreGraphicsState()
    path.write_bytes(bytes(rep.representationUsingType_properties_(NSPNGFileType, None)))
    print("wrote", path)


def background(width: int, height: int) -> None:
    NSGradient.alloc().initWithStartingColor_endingColor_(TOP, BOTTOM).drawInRect_angle_(NSMakeRect(0, 0, width, height), -60)


def window(image: NSImage, x: float, y: float, w: float) -> None:
    size = image.size()
    h = w * size.height / size.width
    NSGraphicsContext.saveGraphicsState()
    shadow = NSShadow.alloc().init()
    shadow.setShadowBlurRadius_(40)
    shadow.setShadowOffset_((0, -18))
    shadow.setShadowColor_(NSColor.colorWithWhite_alpha_(0, 0.55))
    shadow.set()
    clip = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(x, y, w, h), 14 * w / size.width, 14 * w / size.width)
    NSColor.blackColor().set()
    clip.fill()
    NSGraphicsContext.restoreGraphicsState()
    NSGraphicsContext.saveGraphicsState()
    clip.addClip()
    image.drawInRect_fromRect_operation_fraction_(NSMakeRect(x, y, w, h), NSMakeRect(0, 0, 0, 0), NSCompositingOperationSourceOver, 1.0)
    NSGraphicsContext.restoreGraphicsState()


def text(value: str, x: float, y: float, size: float, bold: bool = False, alpha: float = 1.0) -> None:
    font = NSFont.systemFontOfSize_weight_(size, 0.56 if bold else 0.0)
    attrs = {NSFontAttributeName: font, NSForegroundColorAttributeName: NSColor.colorWithWhite_alpha_(1, alpha)}
    NSString.stringWithString_(value).drawAtPoint_withAttributes_(NSMakePoint(x, y), attrs)


def main(raw: Path, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    shots = {p.stem.split("-", 1)[1]: p for p in sorted(raw.glob("*.png"))}
    load = lambda name: NSImage.alloc().initWithContentsOfFile_(str(shots[name]))  # noqa: E731

    # Hero: overview in front, map behind.
    rep = canvas(1700, 1060)
    background(1700, 1060)
    window(load("map"), 560, 240, 1060)
    window(load("overview"), 80, 70, 1180)
    save(rep, out / "hero.png")

    # GitHub social preview (1280x640).
    rep = canvas(1280, 640)
    background(1280, 640)
    text("CF Domain Stats", 64, 480, 60, bold=True)
    text("Your Cloudflare analytics,", 66, 420, 30, alpha=0.92)
    text("kept on your Mac.", 66, 382, 30, alpha=0.92)
    text("Native macOS  ·  Local SQLite", 66, 316, 20, alpha=0.78)
    text("Private by default  ·  MIT licensed", 66, 286, 20, alpha=0.78)
    window(load("overview"), 640, -150, 760)
    save(rep, out / "social-preview.png")

    # Curated gallery shots with a framed background.
    for name in CURATED:
        rep = canvas(1340, 966)
        background(1340, 966)
        window(load(name), 80, 70, 1180)
        save(rep, out / f"{name}.png")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
