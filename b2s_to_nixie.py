#!/usr/bin/env python3
"""Create a Nixie picture + DMD layout, or an in-file DMD overlay, from a B2S file.

GUI workflow: choose a .directb2s or .B2SPro backglass, select its embedded
artwork, draw a scoring rectangle, and export a PNG and .nix beside the table
or save the overlay into the B2S file itself. Requires Pillow and Tkinter.

The PNG/.nix mode never writes to the source file. The in-file mode mirrors
the B2S plugin's own save: only the <DMD> children of the file's <Displays>
element are rewritten, every other byte is preserved, and a verified backup
is made before the file is changed.
"""
from __future__ import annotations

import argparse
import base64
import codecs
from functools import partial
import hashlib
import queue
import threading
from dataclasses import dataclass, replace
from io import BytesIO
import re
import unicodedata
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
from datetime import datetime
import xml.etree.ElementTree as ET

try:
    from PIL import Image, ImageChops, ImageFilter, ImageTk
except ImportError as exc:
    raise SystemExit("Pillow is required. Install it with: py -3 -m pip install Pillow") from exc


MIN_SIDE = 4
BATCH_MIN_SCORE = 0.85

# Aspect-ratio guard for image detection. DMD/LCD windows measured on B2S
# art cluster around 3.5:1 (3:1–4:1 dot grids plus bezel), while multi-digit
# segment windows start around 4.5:1 and short 2-digit windows drop well
# below 2:1. A dark panel outside this band is not a DMD opening, so the
# detector never proposes it. B2S metadata (<Scores> reels vs <Displays>
# records) decides the display family first; this band is the sanity guard
# that image detection only ever suggests DMD-like windows.
DMD_ASPECT_CENTER = 3.5
DMD_ASPECT_TOLERANCE = 0.28
DMD_ASPECT_BAND = (DMD_ASPECT_CENTER * (1 - DMD_ASPECT_TOLERANCE),
                   DMD_ASPECT_CENTER * (1 + DMD_ASPECT_TOLERANCE))

# Minimum share of the artwork width a candidate must span to be a DMD
# opening. Measured B2S stamps cluster at 45-55% of the backglass width
# (5th percentile 0.46, narrowest real stamp 0.35); dark panels narrower
# than this are light slots, shadow gaps and grill art, not DMDs.
DMD_MIN_WIDTH_SHARE = 0.25

# The magnifier is fixed at the bottom of the right settings panel and
# shows the artwork around the cursor (or the dragged selection corner)
# at LOUPE_ZOOM source pixels per screen pixel.
LOUPE_SIZE = 200
LOUPE_ZOOM = 4

# .B2SPro files carry the same DirectB2SData XML as .directb2s files.
B2S_SUFFIXES = (".directb2s", ".b2spro")

# Build 7328 accepts exactly these DMD styles.
STYLES = (
    "Neon Plasma", "Red LED", "Green LED",
    "Yellow LED", "Generic Plasma", "Generic LED",
)

# "(none)" leaves the style unset: B2S <DMD> records then carry no Style
# attribute (the B2S plugin treats an absent style as automatic, derived from
# the display's actual hardware) and Nixie layouts no active Style line.
NO_STYLE = "(none)"
STYLE_OPTIONS = (NO_STYLE,) + STYLES

# Display source selections, mirroring the standard controller URIs offered by
# companion tools such as Quixie. "(omit)" keeps the plugin's automatic binding:
# B2S <DMD> records then carry no Source attribute and Nixie layouts no Src
# line (the Nixie plugin itself defaults DMD visuals to ctrl://default/display).
# The comboboxes stay editable so any other ctrl:// endpoint can be typed in.
OMIT_SOURCE = "(omit)"
SOURCE_OPTIONS = (
    OMIT_SOURCE,
    "ctrl://default/display",
    "ctrl://VPMU/display?id=0",
    "ctrl://VPMU/display?id=1",
    "ctrl://Serum/display?id=0",
    "ctrl://Serum/display?id=1",
    "ctrl://PinMAME/display?id=0",
    "ctrl://FlexDMD/display?id=0",
    "ctrl://default/seg?id=0",
)


def validate_source(uri: str) -> str:
    """Check a display source selection; returns the URI or the omit sentinel.

    An empty field and the sentinel both mean "let the plugin bind the default
    display"; anything else must be a plain ctrl:// controller URI.
    """
    uri = (uri or "").strip()
    if not uri or uri == OMIT_SOURCE:
        return OMIT_SOURCE
    if not uri.startswith("ctrl://"):
        raise ValueError("The display source must start with ctrl://, "
                         "for example ctrl://PinMAME/display?id=0")
    if len(uri) > 200 or re.search(r"""[\s"'<>]""", uri):
        raise ValueError("The display source must not contain whitespace, quotes "
                         "or angle brackets, and must stay below 200 characters")
    return uri


def is_b2s_file(path: Path) -> bool:
    return path.suffix.lower() in B2S_SUFFIXES


def notify(ok: bool = True) -> None:
    """Audible cue when finished work completes, loud enough to hear from
    another room. Uses the Windows speaker beep in a daemon thread so the UI
    never stalls; silently does nothing where no speaker is available."""
    try:
        import winsound
    except ImportError:
        return
    pattern = (((880, 160), (1175, 160), (1568, 280)) if ok
               else ((392, 380), (262, 560)))
    def play():
        for freq, ms in pattern:
            try:
                winsound.Beep(freq, ms)
            except RuntimeError:
                return
            time.sleep(0.05)
    threading.Thread(target=play, daemon=True).start()


@dataclass
class PictureCandidate:
    element_name: str
    width: int
    height: int
    image: Image.Image
    priority: int

    @property
    def description(self) -> str:
        return f"{self.element_name}    ({self.width} x {self.height})"


def local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def decode_picture(value: str) -> Image.Image:
    """Decode a common B2S XML base64 image attribute, converting only in memory."""
    compact = "".join(value.split())
    if ";base64," in compact[:100].lower():
        compact = compact.split(",", 1)[1]
    blob = base64.b64decode(compact, validate=True)
    with Image.open(BytesIO(blob)) as img:
        img.load()
        if img.width < 16 or img.height < 16:
            raise ValueError("Image is too small to be a FullDMD background")
        return img.convert("RGBA" if "A" in img.getbands() else "RGB")


def image_nodes(path, digest=None):
    # Stream large XML files. Batch inspection fingerprints the same bytes it parses.
    parser = ET.XMLParser()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(256 * 1024), b""):
            if digest is not None:
                digest.update(chunk)
            parser.feed(chunk)
    root = parser.close()
    if local_tag(root.tag) != "DirectB2SData":
        raise ValueError("This XML document is not a DirectB2SData backglass")

    images = next((n for n in root if local_tag(n.tag) == "Images"), None)
    if images is None:
        raise ValueError("No <Images> section exists in the B2S file")

    return images


def picture_candidates(path: Path, *, dmd_only=False, digest=None, tags=None) -> list[PictureCandidate]:
    """The editor offers all artwork. Batch never falls back to a backglass."""
    images = image_nodes(path, digest)
    found: list[PictureCandidate] = []
    errors: list[str] = []
    for node in images:
        name = local_tag(node.tag)
        # Prefer actual DMD artwork, but also permit selecting backglass images.
        if not ("image" in name.lower()):
            continue
        if dmd_only and "dmd" not in name.lower():
            continue
        if tags is not None:
            tags.append(name.lower())
        value = node.get("Value") or node.get("Image")
        if not value and node.text and len(node.text) > 100:
            value = node.text.strip()
        if not value:
            continue
        try:
            image = decode_picture(value)
        except Exception as exc:
            errors.append(f"{name}: {exc}")
            continue
        lname = name.lower()
        if lname == "dmdimage":
            priority = 0
        elif lname == "dmdoffimage":
            priority = 1
        elif "dmd" in lname:
            priority = 2
        elif lname == "backglassimage":
            priority = 3
        else:
            priority = 4
        found.append(PictureCandidate(name, image.width, image.height, image, priority))

    if not found and (errors or not dmd_only):
        detail = ("\n" + "\n".join(errors[:4])) if errors else ""
        raise ValueError("No usable embedded image found in the B2S <Images> section." + detail)
    return sorted(found, key=lambda i: (i.priority, -(i.width * i.height)))


def validate_rect(rect: tuple[int, int, int, int], width: int, height: int) -> None:
    x, y, w, h = rect
    if not all(isinstance(v, int) for v in rect) or min(w, h) < MIN_SIDE:
        raise ValueError(f"Use whole pixels and a rectangle at least {MIN_SIDE} × {MIN_SIDE} pixels.")
    if x < 0 or y < 0 or x + w > width or y + h > height:
        raise ValueError(f"DMD rectangle {rect} must fit inside the {width}x{height} artwork")


def parse_rectangle_fields(values: tuple[str, str, str, str], width: int, height: int) -> tuple[int, int, int, int]:
    """Validate four GUI input fields without leaking int('') errors to users."""
    cleaned = tuple(value.strip() for value in values)
    if any(not value for value in cleaned):
        raise ValueError(
            "No complete DMD rectangle has been selected.\n\n"
            "Click and drag over the black scoring opening in the image preview "
            "(the X, Y, W, H boxes will fill automatically).\n\n"
            "Or enter all four coordinates and click 'Apply typed rectangle'."
        )
    try:
        rect = tuple(int(value) for value in cleaned)
    except ValueError as exc:
        raise ValueError("X, Y, W, and H must be whole numbers (no blanks or letters).") from exc
    validate_rect(rect, width, height)
    return rect


def nudge_rectangle(rect: tuple[int, int, int, int], dx: int, dy: int,
                    image_width: int, image_height: int) -> tuple[int, int, int, int]:
    """Move a rectangle in ORIGINAL image pixels; never go outside the artwork."""
    validate_rect(rect, image_width, image_height)
    x, y, w, h = rect
    return (max(0, min(image_width - w, x + dx)),
            max(0, min(image_height - h, y + dy)), w, h)


def resize_rectangle(rect, dw, dh, image_width, image_height):
    """Adjust the right and bottom edges, leaving the origin fixed."""
    validate_rect(rect, image_width, image_height)
    x, y, w, h = rect
    return (x, y, max(MIN_SIDE, min(image_width - x, w + dw)),
            max(MIN_SIDE, min(image_height - y, h + dh)))


def dark_boost_image(img):
    """False-colour the image so similar tones separate completely.

    Luminance is first smoothed with a median filter so compression noise
    and dither collapse, then quantised into flat bands - every pixel in a
    band gets exactly the same colour - and each band is painted with a
    fully saturated hue. Identical tones stay identical while neighbouring
    tones become completely different colours, without the rainbow static
    that fine per-pixel banding produces on noisy artwork. Display only -
    detection and exports always use the original pixels.
    """
    # Median filter (odd size) removes impulse noise and dither so flat dark
    # areas stay a single colour instead of speckling across band edges.
    lum = img.convert("L").filter(ImageFilter.MedianFilter(9))

    def band_of(i):
        # Width 8 in the dark zone (0..63) - wide enough to absorb the
        # residual noise - 10 up to 159, 16 above for calm gradients.
        if i < 64:
            return i // 8
        if i < 160:
            return 8 + (i - 64) // 10
        return 17 + (i - 160) // 16

    band = lum.point([band_of(i) for i in range(256)])
    # 99 is coprime with 256, so every band lands on its own hue and
    # neighbouring bands are far apart on the colour wheel.
    hue = band.point([(i * 99) % 256 for i in range(256)])
    blank = Image.new("L", lum.size, 255)
    out = Image.merge("HSV", (hue, blank, blank)).convert("RGB")
    if "A" in img.getbands():
        out.putalpha(img.getchannel("A"))
    return out


@dataclass(frozen=True)
class Detection:
    rect: tuple[int, int, int, int]
    score: float
    density: float
    threshold: int
    # True when the rectangle came from an overlay the B2S file already
    # saves (<DMD .../>), not from image detection. Auto-detect proposes
    # these first so the author's own stamp wins over a lookalike panel.
    saved: bool = False


def _overlap_ratio(first: tuple[int, int, int, int],
                   second: tuple[int, int, int, int]) -> float:
    """Intersection-over-union of two candidate rectangles."""
    ax, ay, aw, ah = first
    bx, by, bw, bh = second
    intersection = max(0, min(ax + aw, bx + bw) - max(ax, bx)) * max(
        0, min(ay + ah, by + bh) - max(ay, by))
    union = aw * ah + bw * bh - intersection
    return intersection / union if union else 0.0


def _project_span(mask, start, end, center):
    """Find the dark band through center across a cross-section of this mask.

    Rows of the mask run along the axis being measured. Averaging across
    the middle of the opposite axis ignores rounded corners and side art.
    """
    margin = (end - start) // 8
    strip = mask.crop((start + margin, 0, end - margin, mask.height))
    profile = strip.resize((1, strip.height), Image.Resampling.BOX).tobytes()
    lo = hi = center
    while lo > 0 and profile[lo - 1] >= 230:
        lo -= 1
    while hi < len(profile) and profile[hi] >= 230:
        hi += 1
    return lo, hi


def _border_strength(mask, start, end, lo, hi):
    """Measure the most continuous bright edge just outside each horizontal side."""
    pad = max(2, round(mask.height * 0.018))
    def edge(a, b):
        strip = mask.crop((start, a, end, b))
        return 1 - min(strip.resize((1, b - a), Image.Resampling.BOX).tobytes()) / 255
    return edge(max(0, lo - pad), lo), edge(hi, min(mask.height, hi + pad))


def detect_dmd_openings(image: Image.Image, limit: int = 5) -> list[Detection]:
    """Find dark, framed horizontal panels even when they connect to dark art."""
    width, height = image.size
    if min(width, height) < 64 or limit < 1:
        return []
    scale = min(1, 640 / max(width, height))
    sw, sh = max(1, round(width * scale)), max(1, round(height * scale))
    if min(sw, sh) < 16:
        return []
    small = image.resize((sw, sh), Image.Resampling.BOX)
    if "A" in small.getbands():
        small = Image.alpha_composite(Image.new("RGBA", small.size, "white"), small.convert("RGBA"))
    r, g, b = small.convert("RGB").split()
    # Use the brightest channel so saturated artwork isn't mistaken for black.
    level = ImageChops.lighter(ImageChops.lighter(r, g), b).filter(ImageFilter.MedianFilter(3))
    candidates = []
    min_width = max(8, round(sw * 0.14))
    min_height = max(4, round(sh * 0.04))
    for threshold in (8, 24, 48, 76):
        mask = level.point([255 if v <= threshold else 0 for v in range(256)])
        transposed = mask.transpose(Image.Transpose.TRANSPOSE)
        seen = set()
        # Start from long horizontal runs, then intersect orthogonal projections.
        # One dark connection to the frame can no longer swallow the opening.
        for row in range(1, sh - 1, max(1, min_height // 3)):
            line = mask.crop((0, row, sw, row + 1)).tobytes()
            for run in re.finditer(rb"\xff+", line):
                left, right = run.span()
                if right - left < min_width:
                    continue
                top, bottom = _project_span(mask, left, right, row)
                if bottom - top < min_height:
                    continue
                left, right = _project_span(transposed, top, bottom, (left + right) // 2)
                if right - left < min_width:
                    continue
                top, bottom = _project_span(mask, left, right, row)
                box = left, top, right, bottom
                if box in seen or left == 0 or top == 0 or right == sw or bottom == sh:
                    continue
                seen.add(box)
                w, h = right - left, bottom - top
                if h < min_height or not DMD_ASPECT_BAND[0] <= w / h <= DMD_ASPECT_BAND[1]:
                    continue
                # A DMD spans a substantial share of the artwork width; a
                # narrower dark panel is grill art or a light slot, not a
                # DMD opening (Star Trek TNG's false 18%-wide candidate).
                if w < sw * DMD_MIN_WIDTH_SHARE:
                    continue
                area = w * h / (sw * sh)
                if not 0.008 <= area <= 0.8:
                    continue
                dark_pixels = mask.crop(box).histogram()[255]
                density = dark_pixels / (w * h)
                if density < 0.94:
                    continue
                values = level.crop(box).histogram()
                mean = sum(i * count for i, count in enumerate(values)) / (w * h)
                if mean > 60 or sum(values[:int(mean) + 17]) < 0.91 * w * h:
                    continue
                # A tiny brightness change can cross a threshold without a visible frame.
                cutoff = max(threshold, round(mean) + 15)
                if cutoff == threshold:
                    border, across = mask, transposed
                else:
                    border = level.point([255 if v <= cutoff else 0 for v in range(256)])
                    across = border.transpose(Image.Transpose.TRANSPOSE)
                edges = (*_border_strength(border, left, right, top, bottom),
                         *_border_strength(across, top, bottom, left, right))
                frame = sum(edges) / 4
                if frame < 0.62 or min(edges) < 0.18:
                    continue
                shape = min(w / (4 * h), (4 * h) / w)
                center = 1 - abs(left + right - sw) / sw
                score = (0.31 * frame + 0.14 * density + 0.18 * (1 - mean / 80)
                         + 0.16 * min(1, (area / 0.24) ** 0.5) + 0.13 * shape + 0.08 * center)
                if score < 0.72:
                    continue
                x, y = round(left * width / sw), round(top * height / sh)
                rw, rh = round(right * width / sw) - x, round(bottom * height / sh) - y
                # Inset slightly if rounded corners or trim intrude into the bounds.
                if w * h - dark_pixels > 4:
                    inset = min(round(rh * 0.03), (rh - MIN_SIDE) // 2)
                    x, y, rw, rh = x + inset, y + inset, rw - 2 * inset, rh - 2 * inset
                rect = (x, y, rw, rh)
                validate_rect(rect, width, height)
                candidates.append(Detection(rect, score, density, threshold))

    distinct = []
    for candidate in sorted(candidates, key=lambda item: item.score, reverse=True):
        if all(_overlap_ratio(candidate.rect, item.rect) < 0.65 for item in distinct):
            distinct.append(candidate)
            if len(distinct) == limit:
                break
    return distinct


def suggest_png_name(source: Path) -> str:
    """Keep the title and year, omitting common manufacturer tags."""
    name = re.sub(r"\((?:Stern(?: Pinball)?|Williams|Bally|Gottlieb|Data East|Sega|"
                  r"Midway|Zaccaria|Jersey Jack(?: Pinball)?)\s+((?:19|20)\d{2})\)",
                  r" \1 ", source.stem, flags=re.IGNORECASE)
    name = unicodedata.normalize("NFKD", name)
    name = re.sub(r"[^\w\s]", "", name)
    name = re.sub(r"[\s_]+", "_", name).strip("_") or "Table"
    return name + "_FullDMD-Nixie.png"


def validate_filename(name: str, suffix: str) -> None:
    if (Path(name).name != name or not name.lower().endswith(suffix)
            or not name[:-len(suffix)].strip(" .") or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
            or re.match(r"(?i)^(?:con|prn|aux|nul|com\d|lpt\d) *\.", name)):
        raise ValueError(f"Choose a simple {suffix} filename without a path.")
    if suffix == ".png" and not re.fullmatch(r"[\w-]+\.[Pp][Nn][Gg]", name):
        raise ValueError("Use letters, digits, underscores or hyphens for the PNG name. "
                         "Spaces and quotes are not supported.")


def render_layout(png_name: str, width: int, height: int,
                  rect: tuple[int, int, int, int], style: str,
                  source_uri: str = OMIT_SOURCE, dots: tuple[int, int] = (128, 32)) -> str:
    validate_rect(rect, width, height)
    if style not in STYLE_OPTIONS:
        raise ValueError(f"Unsupported style selection: {style}")
    source_uri = validate_source(source_uri)
    if dots[0] < 1 or dots[1] < 1:
        raise ValueError("Invalid dot dimensions")
    x, y, w, h = rect
    validate_filename(png_name, ".png")
    # Build 7328 reads the entire Image value literally, including any quotes.
    image_path = "./" + png_name
    styles_section = (
        "            # Style: Legacy VPX (unsupported in VPX 10.9 build 7328)\n"
        "            # Uncomment one supported Style at a time.\n"
        + "".join(
            f"            {'' if candidate == style else '# '}Style: {candidate}\n"
            for candidate in STYLES
        )
    )
    return (
        "- ScoreView\n"
        f"    Width: {width}\n"
        f"    Height: {height}\n"
        "    Fit: Contain\n\n"
        "    Visuals:\n"
        "        - Picture:\n"
        f"            Rect: [0,0,{width},{height}]\n"
        f"            Image: {image_path}\n\n"
        "        - DMD:\n"
        f"            Rect: [{x},{y},{w},{h}]\n"
        + ("" if source_uri == OMIT_SOURCE else f"            Src: {source_uri}\n")
        + f"{styles_section}"
        + f"            Size: [{dots[0]},{dots[1]}]\n"
    )


def suggest_nix_name(source: Path) -> str:
    # Never substitute a versioned VPX stem for the original backglass name.
    return source.stem + ".nix"


def overlay_target(element_name: str) -> str:
    """Backglass art receives a Backglass overlay; DMD-family art a ScoreView one."""
    return "Backglass" if "backglass" in element_name.lower() else "ScoreView"


def overlay_image_index(pictures: list[PictureCandidate], target: str):
    """Index of the artwork the plugin shows for the target view, or None.

    Mirrors the plugin's own views: ScoreView shows DMDImage, Backglass shows
    BackglassImage, falling back to BackglassOffImage/BackglassOnImage.
    """
    names = (("dmdimage",) if target == "ScoreView"
             else ("backglassimage", "backglassoffimage", "backglassonimage"))
    for name in names:
        for i, pic in enumerate(pictures):
            if pic.element_name.lower() == name:
                return i
    return None


# Quick-switch buttons in the editor sidebar: (key, label, element name).
# These are the two artworks that receive a <DMD> overlay; the dropdown
# still lists every other embedded image.
IMAGE_QUICK_KINDS = (("dmd", "DMD", "dmdimage"),
                     ("back", "Backglass", "backglassimage"))


def overlay_view_dims(pictures: list[PictureCandidate], target: str):
    """Dimensions of the artwork the plugin renders the target view on, or None."""
    index = overlay_image_index(pictures, target)
    return (pictures[index].width, pictures[index].height) if index is not None else None


def scale_rect(rect: tuple[int, int, int, int], src_w: int, src_h: int,
               dst_w: int, dst_h: int) -> tuple[int, int, int, int]:
    """Map a rectangle between two artwork pixel spaces; identity when equal."""
    x, y, w, h = rect
    if (src_w, src_h) == (dst_w, dst_h):
        return rect
    return (round(x * dst_w / src_w), round(y * dst_h / src_h),
            round(w * dst_w / src_w), round(h * dst_h / src_h))


def overlay_dmd_element(target: str, rect: tuple[int, int, int, int], style: str,
                        source_uri: str, dots: tuple[int, int]) -> str:
    """One <DMD> overlay record, in the attribute order the plugin itself writes.

    Like the plugin's WriteDisplays, Source is omitted for the automatic
    default display, Style is omitted for "(none)" (the plugin's automatic
    style), and any other controller URI is written verbatim.
    """
    if style not in STYLE_OPTIONS:
        raise ValueError(f"Unsupported style selection: {style}")
    source_uri = validate_source(source_uri)
    if dots[0] < 1 or dots[1] < 1:
        raise ValueError("Invalid dot dimensions")
    x, y, w, h = rect
    attrs = [f'Target="{target}"']
    if source_uri != OMIT_SOURCE:
        attrs.append(f'Source="{source_uri}"')
    attrs += [f'X="{x}"', f'Y="{y}"', f'W="{w}"', f'H="{h}"']
    if style != NO_STYLE:
        attrs.append(f'Style="{style}"')
    attrs.append(f'Dots="{dots[0]},{dots[1]}"')
    return "<DMD " + " ".join(attrs) + "/>"


_DISPLAYS_RE = re.compile(r"<Displays\b[^>]*?>.*?</Displays>", re.DOTALL)
_DISPLAYS_EMPTY_RE = re.compile(r"""<Displays\b((?:[^>"']|"[^"]*"|'[^']*')*?)\s*/>""")
_DMD_CHILD_RE = re.compile(
    r"""<DMD\b(?:[^>"']|"[^"]*"|'[^']*')*?(?:/>|>.*?</DMD>)""", re.DOTALL)
_DMD_ATTR_RE = re.compile(r"""([A-Za-z_][\w.-]*)\s*=\s*(?:"([^"]*)"|'([^']*)')""")


def _displays_body(text: str) -> str | None:
    """The inner text of <Displays>, or None when the element is missing/empty."""
    match = _DISPLAYS_RE.search(text)
    if match is None:
        return None
    section = match.group(0)
    body = section[section.index(">") + 1:section.rindex("</Displays>")]
    return body if body.strip() else None


def read_dmd_children(text: str) -> list[dict]:
    """Attribute dicts of every <DMD> child of <Displays>, in document order.

    The plugin keeps all of them: each view renders only the records whose
    Target matches, so a ScoreView and a Backglass overlay coexist. Keys are
    lower-cased.
    """
    body = _displays_body(text)
    if body is None:
        return []
    children = []
    for dmd in _DMD_CHILD_RE.finditer(body):
        attrs = {}
        for found in _DMD_ATTR_RE.finditer(dmd.group(0)):
            name, double, single = found.group(1), found.group(2), found.group(3)
            attrs[name.lower()] = double if double is not None else single
        children.append(attrs)
    return children


def read_existing_displays(text: str):
    """Inspect a B2S document's <Displays> section.

    Returns (has_authored_children, attributes_of_the_first_DMD_child).
    has_authored_children is True when <Displays> carries any child element,
    meaning somebody already configured overlays in this file. The attribute
    dict is None unless a first <DMD> child exists; its keys are lower-cased.
    """
    if _displays_body(text) is None:
        return False, None
    children = read_dmd_children(text)
    return True, (children[0] if children else None)


_SCORE_CHILD_RE = re.compile(
    r"""<Score\b(?:[^>"']|"[^"]*"|'[^']*')*?(?:/>|>.*?</Score>)""", re.DOTALL)

# The .nix Type: line accepts these hardware families; a single multi-digit
# count across the score reels identifies two of them unambiguously (Williams
# WPC 2x16 alphanumerics, Gottlieb 2x20).
SEG_FAMILIES = ("Williams", "Gottlieb", "Bally", "Atari")
FAMILY_BY_DIGITS = {16: "Williams", 20: "Gottlieb"}

# Seg render styles the Nixie parser accepts, next to the shared DMD styles.
SEG_STYLE_OPTIONS = (NO_STYLE,) + STYLES + ("Blue VFD", "Green VFD")


def read_seg_reels(text: str) -> list[dict]:
    """Attribute dicts of every positionable <Score> reel, in document order.

    Score reels are B2S's description of segment and alphanumeric displays:
    Digits is the element count, LocX/LocY/Width/Height the window on the
    parent art, Spacing the gap between digits. Keys are lower-cased.

    Each reel lives on one of two artworks: Parent="Backglass" (a reel
    without a Parent counts as one) positions on the backglass image,
    Parent="DMD" positions on the DMD image — Sword of Fury's grill windows
    and RUSH's score strip, for example, use DMD-image coordinates. The .nix
    output mirrors that split with a Backglass and/or a ScoreView section,
    each spanning its own artwork 1:1. A reel with any other Parent cannot
    be placed on either art and is dropped.
    """
    reels = []
    for score in _SCORE_CHILD_RE.finditer(text):
        attrs = {}
        for found in _DMD_ATTR_RE.finditer(score.group(0)):
            name, double, single = found.group(1), found.group(2), found.group(3)
            attrs[name.lower()] = double if double is not None else single
        if (attrs.get("parent") or "backglass").lower() not in ("backglass", "dmd"):
            continue
        reels.append(attrs)
    return reels


_DMD_DEFAULT_LOC_RE = re.compile(
    r"""<DMDDefaultLocation\b(?:[^>"']|"[^"]*"|'[^']*')*?(?:/>|>.*?</DMDDefaultLocation>)""",
    re.DOTALL)


def read_dmd_default_location(text: str) -> tuple[int, int] | None:
    """(LocX, LocY) of the <DMDDefaultLocation> header element, or None.

    The element seats the DMD section on the backglass art: a point in DMD
    art coordinates maps onto the backglass by adding LocX/LocY — Cyclone
    seats its four DMD reels in the backglass grill at 504,1320. A missing
    element or unusable numbers read as None; (0, 0) is the unset default
    (Dark Chaos, STNG) and seats nothing.
    """
    match = _DMD_DEFAULT_LOC_RE.search(text)
    if match is None:
        return None
    attrs = {}
    for found in _DMD_ATTR_RE.finditer(match.group(0)):
        name, double, single = found.group(1), found.group(2), found.group(3)
        attrs[name.lower()] = double if double is not None else single
    try:
        return (int(float(attrs["locx"])), int(float(attrs["locy"])))
    except (KeyError, ValueError, TypeError):
        return None


def seat_dmd_reels(reels: list[dict], dmd_loc: tuple | None) -> list[dict]:
    """Seated copies of the DMD-parented reels on the backglass grill.

    DMDDefaultLocation seats the DMD section inside a backglass grill, so
    a DMD reel is also a score window on the backglass art, at
    DMDDefaultLocation + LocX/LocY. Every DMD reel gets one copy with
    parent="backglass" and the shifted position, marked seated="1" so the
    callers can tell the seating copies from authored reels; a missing or
    (0, 0) seat yields none. Reels with unusable numbers are skipped, and
    the fit against the backglass art happens in parse_seg_reels like
    everywhere else.
    """
    if dmd_loc is None or not (dmd_loc[0] or dmd_loc[1]):
        return []
    dx, dy = dmd_loc
    seated = []
    for reel in reels:
        if (reel.get("parent") or "backglass").lower() != "dmd":
            continue
        try:
            x = int(float(reel["locx"])) + dx
            y = int(float(reel["locy"])) + dy
        except (KeyError, ValueError, TypeError):
            continue
        seated.append({**reel, "parent": "backglass", "seated": "1",
                       "locx": str(x), "locy": str(y)})
    return seated


def classify_display_family(reels: list[dict], override: str = "(auto)") -> str:
    """Hardware family hint for SegDisplay visuals, or "" when unknown.

    An explicit override wins; otherwise one multi-digit count across all
    reels identifies the family. Single-digit reels are bonus indicators and
    never decide the family.
    """
    if override in SEG_FAMILIES:
        return override
    counts = set()
    for reel in reels:
        try:
            digits = int(float(reel.get("digits", "")))
        except ValueError:
            continue
        if digits >= 2:
            counts.add(digits)
    if len(counts) == 1:
        return FAMILY_BY_DIGITS.get(counts.pop(), "")
    return ""


def seg_x_offsets(width: int, digits: int, spacing: float) -> list[float]:
    """Element offsets across a reel: digit width plus the inter-digit gap."""
    if digits <= 1:
        return [0.0]
    step = (width - (digits - 1) * spacing) / digits + spacing
    return [round(i * step, 2) for i in range(digits)]


def parse_seg_reels(reels: list[dict], width: int, height: int) -> list[dict]:
    """Normalised reel dicts (int locx/locy/width/height, digits, spacing).

    Reels with unusable numbers or a window falling outside the artwork are
    dropped: they could never become a valid SegDisplay visual. The editor
    and batch share this so both position exactly the same reels. A reel
    from seat_dmd_reels carries seated=True in its parsed dict, so the
    callers can count authored and grill-seated reels separately.
    """
    parsed = []
    for reel in reels:
        try:
            x = int(float(reel["locx"]))
            y = int(float(reel["locy"]))
            w = int(float(reel["width"]))
            h = int(float(reel["height"]))
            digits = int(float(reel["digits"]))
            spacing = float(reel.get("spacing") or 0)
        except (KeyError, ValueError, TypeError):
            continue
        if digits < 1 or w < MIN_SIDE or h < MIN_SIDE:
            continue
        if x < 0 or y < 0 or x + w > width or y + h > height:
            continue
        parsed.append({"locx": x, "locy": y, "width": w, "height": h,
                       "digits": digits, "spacing": spacing,
                       "seated": reel.get("seated") == "1"})
    return parsed


def seg_layout_groups(reels: list[dict], pictures: list[PictureCandidate],
                      seated=()):
    """Split score reels into per-artwork groups: the editor and batch share
    these so both mark and position exactly the same reels.

    Returns a list of (image_index, target, width, height, parsed, total),
    backglass first: target is the .nix section name ("Backglass" for
    backglass-parented reels, "ScoreView" for DMD-parented ones), parsed are
    the reels whose window fits that artwork and total the raw reel count of
    the group. image_index is None when the file carries reels for that
    parent but embeds no matching artwork — the group still appears so
    callers can report the reels that could not be placed.

    seated holds the grill-seated copies from seat_dmd_reels: DMD reels
    that also sit on the backglass art at DMDDefaultLocation. They join
    the Backglass group, so the editor marks and the .nix Backglass section
    show the grill positions too; their parsed dicts carry seated=True.
    """
    groups = []
    for target, wanted in (("Backglass", "backglass"), ("ScoreView", "dmd")):
        group = [r for r in reels
                 if (r.get("parent") or "backglass").lower() == wanted]
        if wanted == "backglass":
            group = group + list(seated)
        if not group:
            continue
        index = overlay_image_index(pictures, target)
        if index is None:
            groups.append((None, target, 0, 0, [], len(group)))
            continue
        pic = pictures[index]
        groups.append((index, target, pic.width, pic.height,
                       parse_seg_reels(group, pic.width, pic.height),
                       len(group)))
    return groups


def render_seg_layout(groups, style: str, family: str = "", dmd=None) -> str:
    """A .nix layout with one section per artwork group.

    groups is a list of (target, width, height, reels) — a Backglass section
    spanning the backglass art and/or a ScoreView section spanning the DMD
    art, so every view's reels map 1:1 onto its own artwork (the plugin fits
    the layout to the view and letterboxes only on mismatch). The seg id
    counter runs across the sections in output order. NElements and XPos
    always agree because the plugin silently skips a seg visual whose element
    count differs from the controller's seg source.

    dmd is an optional (png_name, width, height, rect, source_uri, dots)
    tuple for hybrid files that carry score reels *and* a dot-matrix DMD
    opening (Dark Chaos): the ScoreView section then leads with the DMD art
    as Picture and the DMD visual, ahead of the DMD-parented reels. A
    ScoreView section is synthesized from dmd alone when the groups carry no
    ScoreView reels. The DMD visual takes the Style line only when style is
    a DMD style; seg-only styles like Blue VFD leave it to the plugin.
    """
    if style not in SEG_STYLE_OPTIONS:
        raise ValueError(f"Unsupported style selection: {style}")
    if family not in ("",) + SEG_FAMILIES:
        raise ValueError(f"Unsupported display family: {family}")
    dmd_prefix = None
    if dmd is not None:
        png_name, width, height, rect, source_uri, dots = dmd
        validate_filename(png_name, ".png")
        validate_rect(rect, width, height)
        source_uri = validate_source(source_uri)
        if dots[0] < 1 or dots[1] < 1:
            raise ValueError("Invalid dot dimensions")
        x, y, w, h = rect
        dmd_lines = ["        - DMD:", f"            Rect: [{x},{y},{w},{h}]"]
        if source_uri != OMIT_SOURCE:
            dmd_lines.append(f"            Src: {source_uri}")
        if style in STYLES:
            dmd_lines.append(f"            Style: {style}")
        dmd_lines.append(f"            Size: [{dots[0]},{dots[1]}]")
        dmd_prefix = ["        - Picture:\n"
                      f"            Rect: [0,0,{width},{height}]\n"
                      f"            Image: ./{png_name}",
                      "\n".join(dmd_lines)]
    sections = []
    index = 0
    seen_scoreview = False
    for target, width, height, reels in groups:
        blocks = []
        for reel in reels:
            try:
                x = int(float(reel["locx"]))
                y = int(float(reel["locy"]))
                w = int(float(reel["width"]))
                h = int(float(reel["height"]))
                digits = int(float(reel["digits"]))
                spacing = float(reel.get("spacing") or 0)
            except (KeyError, ValueError, TypeError):
                continue
            if digits < 1 or w < MIN_SIDE or h < MIN_SIDE:
                continue
            validate_rect((x, y, w, h), width, height)
            offsets = seg_x_offsets(w, digits, spacing)
            lines = [
                "        - SegDisplay:",
                f"            Rect: [{x},{y},{w},{h}]",
                f"            Src: ctrl://default/seg?id={index}",
                f"            NElements: {digits}",
                "            XPos: [" + ", ".join(f"{o:g}" for o in offsets) + "]",
            ]
            if family:
                lines.append(f"            Type: {family}")
            if style != NO_STYLE:
                lines.append(f"            Style: {style}")
            blocks.append("\n".join(lines))
            index += 1
        prefix = dmd_prefix if (dmd_prefix is not None and target == "ScoreView") else []
        if not (blocks or prefix):
            continue
        if target == "ScoreView":
            seen_scoreview = True
        sections.append(
            f"- {target}\n"
            f"    Width: {width}\n"
            f"    Height: {height}\n"
            "    Fit: Contain\n\n"
            "    Visuals:\n"
            + "\n\n".join(prefix + blocks) + "\n")
    if dmd_prefix is not None and not seen_scoreview:
        # Hybrid file whose reels are all backglass-parented: the DMD visual
        # still gets its own ScoreView section over the exported DMD art.
        sections.append(
            "- ScoreView\n"
            f"    Width: {dmd[1]}\n"
            f"    Height: {dmd[2]}\n"
            "    Fit: Contain\n\n"
            "    Visuals:\n"
            + "\n\n".join(dmd_prefix) + "\n")
    if not sections:
        raise ValueError("The B2S file carries no usable score reels for a "
                         "segment display layout.")
    return "\n".join(sections)


def read_b2s_text(path: Path):
    """Decode a B2S file, remembering its encoding so the rewrite stays loss-less."""
    data = path.read_bytes()
    if data.startswith(codecs.BOM_UTF8):
        return data.decode("utf-8-sig"), "utf-8", codecs.BOM_UTF8
    for bom, codec in ((codecs.BOM_UTF16_LE, "utf-16-le"), (codecs.BOM_UTF16_BE, "utf-16-be")):
        if data.startswith(bom):
            text = data.decode(codec)
            return text[1:] if text.startswith("\ufeff") else text, codec, bom
    try:
        return data.decode("utf-8"), "utf-8", b""
    except UnicodeDecodeError as exc:
        raise ValueError("Only UTF-8 B2S files can be edited in place.") from exc


def rewrite_displays(text: str, elements: list[str]) -> str:
    """Replace only the <DMD> children of <Displays>; every other byte is preserved.

    Mirrors the plugin's WriteDisplays: previously authored <DMD> children are
    dropped, children of other display kinds are kept, the given elements are
    written in order (a ScoreView and a Backglass record coexist), and a
    missing <Displays> element is appended at the end of the root.
    """
    if not elements:
        raise ValueError("No DMD overlay to write")
    newline = "\r\n" if "\r\n" in text else "\n"
    written = newline + "        " + (newline + "        ").join(elements)
    match = _DISPLAYS_RE.search(text)
    if match:
        section = match.group(0)
        open_end = section.index(">") + 1
        close = section.rindex("</Displays>")
        body = _DMD_CHILD_RE.sub("", section[open_end:close])
        section = section[:open_end] + written + body + "</Displays>"
        return text[:match.start()] + section + text[match.end():]
    empty = _DISPLAYS_EMPTY_RE.search(text)
    if empty:
        section = (f"<Displays{empty.group(1)}>{written}"
                   f"{newline}    </Displays>")
        return text[:empty.start()] + section + text[empty.end():]
    try:
        close = text.rindex("</DirectB2SData>")
    except ValueError as exc:
        raise ValueError("The B2S file has no root element to add <Displays> to.") from exc
    head = text[:close].rstrip()
    trailing = text[:close][len(head):]
    indent = trailing[trailing.rfind("\n") + 1:] if "\n" in trailing else ""
    block = (f"{newline}{indent}<Displays>{newline}{indent}  "
             + (newline + indent + "  ").join(elements)
             + f"{newline}{indent}</Displays>")
    return head + block + newline + text[close:]


def save_into_b2s(source: Path, overlays, style: str,
                  source_uri: str, dots: tuple[int, int],
                  backup: bool = True) -> Path | None:
    """Write the DMD overlays into the B2S file itself and return its backup path.

    overlays is a list of (picture, rect, view_dims) tuples — one per DMD
    position. Each rectangle is given in the picture's pixels and mapped onto
    the target view's artwork (view_dims, or the picture itself when None);
    the Target is derived from the picture, so a DMD-family picture yields a
    ScoreView record and a backglass picture a Backglass one. The plugin
    renders each record on its own view, so both can coexist. Only the
    <Displays>/<DMD> section changes; the rest of the file (including the
    embedded base64 images) is preserved byte for byte. With backup enabled
    (the default) the original is backed up and verified before the new
    content is installed atomically.
    """
    if not is_b2s_file(source):
        raise ValueError("Only .directb2s and .B2SPro files can be edited in place.")
    if source.is_symlink():
        raise ValueError(f"Refusing linked B2S file {source.name}")
    if not overlays:
        raise ValueError("No DMD position selected")
    state = output_state(source)
    if state is None:
        raise FileNotFoundError(str(source))
    text, codec, bom = read_b2s_text(source)
    elements = []
    for picture, rect, view_dims in overlays:
        view_w, view_h = view_dims or (picture.width, picture.height)
        scaled = scale_rect(rect, picture.width, picture.height, view_w, view_h)
        validate_rect(scaled, view_w, view_h)
        elements.append(overlay_dmd_element(overlay_target(picture.element_name),
                                            scaled, style, source_uri, dots))
    updated = rewrite_displays(text, elements)
    probe = re.sub(r"\A\s*<\?xml[^>]*\?>", "", updated, count=1)
    try:
        ET.fromstring(probe)
    except ET.ParseError as exc:
        raise ValueError(f"The edited document is no longer valid XML: {exc}") from exc
    backup_path = None
    if backup:
        backup_path = verified_backup(source, datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    tmp = stage_file(source, bom + updated.encode(codec))
    try:
        install_file(tmp, source, state)
    finally:
        tmp.unlink(missing_ok=True)
    return backup_path


def layout_notice(source: Path, filename: str, tables=None) -> str:
    if tables is None:
        tables = list(source.parent.glob("*.vpx"))
    if not tables:
        return ""
    folder_layout = source.parent.name + ".nix"
    exact = [p.with_suffix(".nix") for p in tables]
    if filename.casefold() == folder_layout.casefold():
        if len(tables) > 1:
            return (f"This folder layout may affect {len(tables)} tables. "
                    "Existing exact-name ScoreView layouts take precedence.")
        if exact[0].is_file() and exact[0].name.casefold() != filename.casefold():
            return f"An existing ScoreView section in {exact[0].name} takes precedence."
    elif not any(p.name.casefold() == filename.casefold() for p in exact):
        return "This layout matches neither the table nor its folder. VPX may not find it."
    return ""


def output_report(png: Path, nix: Path, backups: list[Path]) -> str:
    lines = []
    for path in (png, nix):
        replaced = any(b.name.startswith(path.name + ".bak-") for b in backups)
        lines.append(("Replaced " if replaced else "Created ") + path.name)
    lines.extend("Backup " + b.name for b in backups)
    return "\n".join(lines)


def output_state(path):
    """Track the precise set of outputs authorized for replacement."""
    if path.is_symlink():
        raise ValueError(f"Refusing linked output {path.name}")
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    if not path.is_file() or info.st_nlink > 1:
        raise ValueError(f"Choose an ordinary, unshared file for {path.name}")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def file_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(256 * 1024), b""):
            digest.update(chunk)
    return digest.digest()


def verified_backup(path, stamp):
    backup = path.with_name(path.name + ".bak-" + stamp)
    with path.open("rb") as old, backup.open("xb") as copy:
        try:
            shutil.copyfileobj(old, copy)
            copy.flush()
            os.fsync(copy.fileno())
        except Exception:
            copy.close()
            backup.unlink(missing_ok=True)
            raise
    if file_digest(path) != file_digest(backup):
        backup.unlink()
        raise OSError(f"Backup verification failed for {path.name}. No outputs written.")
    shutil.copystat(path, backup)
    return backup


def stage_file(path, blob):
    fd, tmp = tempfile.mkstemp(prefix=".b2s_to_nixie_", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(blob)
            stream.flush()
            os.fsync(stream.fileno())
        return Path(tmp)
    except Exception:
        Path(tmp).unlink(missing_ok=True)
        raise


def install_file(tmp, path, expected):
    if output_state(path) != expected:
        raise FileExistsError(f"{path.name} changed. Review the outputs again.")
    if expected is not None:
        os.replace(tmp, path)
    elif os.name == "nt":
        os.rename(tmp, path)  # Windows fails if another process created the file.
    else:
        os.link(tmp, path)


def save_outputs(picture: PictureCandidate, source: Path,
                 rect: tuple[int, int, int, int], style: str,
                 nix_filename: str, source_uri: str, dots: tuple[int, int],
                 png_filename: str, backup_existing: bool = False, *,
                 expected_states=None) -> tuple[Path, Path, list[Path]]:
    validate_filename(nix_filename, ".nix")
    validate_filename(png_filename, ".png")
    paths = (source.parent / png_filename, source.parent / nix_filename)
    if source.resolve() in (p.resolve() for p in paths):
        raise ValueError("Cannot overwrite the original B2S file")
    layout = render_layout(png_filename, picture.width, picture.height,
                           rect, style, source_uri, dots)
    states = tuple(output_state(p) for p in paths)
    if expected_states is not None and states != expected_states:
        raise FileExistsError("Outputs changed since preview. Scan again.")
    existing = [p for p, state in zip(paths, states) if state is not None]
    if existing and not backup_existing:
        raise FileExistsError("Outputs already exist: " + ", ".join(str(p) for p in existing))

    with BytesIO() as buffer:
        picture.image.save(buffer, format="PNG")
        png_bytes = buffer.getvalue()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backups = {p: verified_backup(p, stamp) for p in existing}
    staged = []
    try:
        for path, data in zip(paths, (png_bytes, layout.encode("utf-8"))):
            staged.append(stage_file(path, data))
        if tuple(output_state(p) for p in paths) != states:
            raise FileExistsError("Outputs changed while saving. Review the files again.")
        install_file(staged[0], paths[0], states[0])
        try:
            install_file(staged[1], paths[1], states[1])
        except Exception:
            # Undo only our own PNG if the second install failed.
            if file_digest(paths[0]) == hashlib.sha256(png_bytes).digest():
                if paths[0] in backups:
                    staged.append(stage_file(paths[0], backups[paths[0]].read_bytes()))
                    os.replace(staged[-1], paths[0])
                else:
                    paths[0].unlink()
            raise
    finally:
        for tmp in staged:
            tmp.unlink(missing_ok=True)
    return paths[0], paths[1], list(backups.values())


def save_seg_layout(source: Path, groups, style: str, family: str,
                    nix_filename: str, backup_existing: bool = False, *,
                    expected_states=None, dmd=None, dmd_picture=None
                    ) -> tuple[Path, list[Path]]:
    """Write a SegDisplay .nix layout beside the B2S; return (path, backups).

    groups is the (target, width, height, reels) list from render_seg_layout:
    a Backglass section, a ScoreView section, or both. Score reels position
    themselves from the file's <Scores> metadata, so unlike the DMD path no
    PNG artwork is extracted.

    dmd is render_seg_layout's optional (png_name, width, height, rect,
    source_uri, dots) tuple for hybrid files; dmd_picture is the embedded
    DMD artwork whose PNG is then exported beside the layout, and both
    files are written with the same state, backup and atomic-install rules
    as save_outputs. expected_states is then the (PNG, .nix) state tuple;
    without dmd it stays the single .nix state as before.
    """
    validate_filename(nix_filename, ".nix")
    nix_path = source.parent / nix_filename
    if source.resolve() == nix_path.resolve():
        raise ValueError("Cannot overwrite the original B2S file")
    layout = render_seg_layout(groups, style, family, dmd=dmd)
    if dmd is None:
        paths = (nix_path,)
        data = (layout.encode("utf-8"),)
    else:
        png_name = dmd[0]
        validate_filename(png_name, ".png")
        if dmd_picture is None:
            raise ValueError("Hybrid layout needs the DMD artwork to export")
        png_path = source.parent / png_name
        if source.resolve() == png_path.resolve():
            raise ValueError("Cannot overwrite the original B2S file")
        with BytesIO() as buffer:
            dmd_picture.image.save(buffer, format="PNG")
            data = (buffer.getvalue(), layout.encode("utf-8"))
        paths = (png_path, nix_path)
    states = tuple(output_state(p) for p in paths)
    if expected_states is not None:
        wanted = ((expected_states,) if dmd is None else tuple(expected_states))
        if wanted != states:
            raise FileExistsError("Outputs changed since preview. Scan again.")
    existing = [p for p, state in zip(paths, states) if state is not None]
    if existing and not backup_existing:
        raise FileExistsError("Output already exists: "
                              + ", ".join(str(p) for p in existing))
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backups = {p: verified_backup(p, stamp) for p in existing}
    staged = []
    try:
        for path, blob in zip(paths, data):
            staged.append(stage_file(path, blob))
        if tuple(output_state(p) for p in paths) != states:
            raise FileExistsError("Outputs changed while saving. Review the files again.")
        install_file(staged[0], paths[0], states[0])
        if len(paths) > 1:
            try:
                install_file(staged[1], paths[1], states[1])
            except Exception:
                # Undo only our own PNG if the second install failed.
                if file_digest(paths[0]) == hashlib.sha256(data[0]).digest():
                    if paths[0] in backups:
                        staged.append(stage_file(paths[0], backups[paths[0]].read_bytes()))
                        os.replace(staged[-1], paths[0])
                    else:
                        paths[0].unlink()
                raise
    finally:
        for tmp in staged:
            tmp.unlink(missing_ok=True)
    return nix_path, list(backups.values())


@dataclass(frozen=True)
class BatchItem:
    source: Path
    status: str = "Skipped"
    reason: str = ""
    artwork: str = "None"
    best: Detection | None = None
    openings: int = 0
    states: tuple = ()
    fingerprint: bytes = b""
    # Seg (alphanumeric/segment) display file: scoring comes from <Scores>
    # reels, never from image detection. reels holds every parsed reel dict
    # (backglass group first, grill-seated copies marked seated=True);
    # seg_groups holds the per-artwork (image_index, target, width, height,
    # parsed, total) tuples from seg_layout_groups that generation writes
    # as .nix sections.
    seg: bool = False
    reels: tuple = ()
    seg_groups: tuple = ()
    # Hybrid seg file: rectangle of the <DMD> stamp the file itself saves,
    # validated against the DMD artwork. Generation then leads the ScoreView
    # section with the DMD art as Picture plus the DMD visual, like the
    # editor does; None when the file carries no usable stamp.
    seg_dmd: tuple | None = None

    @property
    def names(self):
        return suggest_png_name(self.source), suggest_nix_name(self.source)

    @property
    def existing(self):
        if not self.states:
            return "Unchecked"
        return " + ".join(label for label, state in zip(("PNG", ".nix"), self.states)
                          if state is not None) or "None"

    @property
    def detection(self):
        if self.seg:
            # Authored reels only: the grill-seated copies are the same
            # reels shown a second time, never extra displays.
            authored = sum(1 for reel in self.reels if not reel.get("seated"))
            return (f"SegDisplay · {authored} reel(s)"
                    + (" · DMD stamp" if self.seg_dmd else ""))
        if not self.best:
            return "No opening" if self.artwork != "None" else "—"
        return f"{self.openings} found · {self.best.score:.0%} · " + ", ".join(map(str, self.best.rect))

    def preview(self, allow_replace=False):
        if self.status == "Ready" and any(self.states) and not allow_replace:
            return replace(self, status="Skipped", reason="Output exists. Replacement is off.")
        return self


def inspect_batch(source, tables=None):
    """Return lightweight preview data and a transient image for generation."""
    item = BatchItem(source)
    try:
        png, nix = item.names
        validate_filename(png, ".png")
        validate_filename(nix, ".nix")
        states = tuple(output_state(source.parent / n) for n in item.names)
        item = replace(item, states=states)
        if source.is_symlink() or not is_b2s_file(source):
            raise ValueError("Not a regular .directb2s or .B2SPro file.")
        # Encodings this tool cannot decode still preview normally; only
        # in-file saving refuses them later.
        try:
            text, _, _ = read_b2s_text(source)
        except ValueError:
            text = None
        reels = read_seg_reels(text) if text is not None else []
        if reels:
            # Metadata wins, always: <Score> reels mean the scoring displays
            # are segment/alphanumeric, never DMD/LCD — whether they sit on
            # the backglass art or on the DMD art (Sword of Fury's grill
            # panel, RUSH's score strip). Even an authored <Displays> section
            # does not turn such a file into a DMD file; the reels' own
            # rectangles position them on their parent art and image
            # detection never runs.
            digest = hashlib.sha256()
            try:
                pics = picture_candidates(source, digest=digest)
            except ValueError:
                pics = []
            # Grill seating: a non-zero <DMDDefaultLocation> seats the DMD
            # section in a backglass grill (Cyclone), so the DMD reels are
            # also score windows on the backglass art. The seated copies
            # join the Backglass group; a (0, 0) default seats nothing.
            dmd_loc = read_dmd_default_location(text)
            groups = seg_layout_groups(reels, pics, seat_dmd_reels(reels, dmd_loc))
            placed = [g for g in groups if g[0] is not None]
            if not placed:
                return replace(item, status="Skipped",
                               reason="No embedded artwork to position the score reels on."), None
            parsed = [reel for g in placed for reel in g[4]]
            pic = pics[placed[0][0]]
            # Hybrid file (Dark Chaos): when the file also saves a <DMD>
            # stamp on its DMD artwork, the ScoreView section leads with
            # that DMD art. The stamp's rectangle must fit the DMD art;
            # generation then exports the DMD art as PNG.
            dmd_index = overlay_image_index(pics, "ScoreView")
            saved_dmd = None
            if dmd_index is not None and text is not None:
                for record in read_dmd_children(text):
                    if record.get("target", "") != "ScoreView":
                        continue
                    try:
                        rect = tuple(int(record[key]) for key in ("x", "y", "w", "h"))
                        validate_rect(rect, pics[dmd_index].width, pics[dmd_index].height)
                    except (KeyError, ValueError):
                        continue
                    saved_dmd = rect
                    break
            item = replace(item, seg=True, reels=tuple(parsed),
                           seg_groups=tuple(groups), artwork=pic.description,
                           fingerprint=digest.digest(), seg_dmd=saved_dmd)
            if saved_dmd is not None:
                pic = pics[dmd_index]  # generation exports this art as PNG
            reasons = []
            # The fit check counts authored reels: the seated copies are
            # derived data and never hold a row back on their own.
            authored = [reel for reel in parsed if not reel.get("seated")]
            if len(authored) != len(reels):
                reasons.append(f"{len(reels) - len(authored)} of {len(reels)} reels "
                               f"do not fit the artwork.")
            notice = layout_notice(source, nix, tables)
            if notice:
                reasons.append(notice)
            if reasons:
                return replace(item, status="Needs Review", reason=" ".join(reasons)), None
            return replace(item, status="Ready"), pic
        if text is not None:
            # No score reels: an authored <Displays> section means somebody
            # else configured this file; batch never rewrites it.
            authored, _ = read_existing_displays(text)
            if authored:
                return replace(item, status="Skipped",
                               reason="File already defines DMD overlays (<Displays>)."), None
        tags = []
        digest = hashlib.sha256()
        pics = picture_candidates(source, dmd_only=True, digest=digest, tags=tags)
        if not pics:
            return replace(item, reason="No embedded DMD artwork."), None
        # Preserve the best suggestion even for rows held for manual review.
        choices = [(p, detect_dmd_openings(p.image)) for p in pics]
        pic, hits = max(choices, key=lambda pair: pair[1][0].score if pair[1] else -1)
        best = hits[0] if hits else None
        item = replace(item, artwork=pic.description, best=best, openings=len(hits),
                       fingerprint=digest.digest())
        reasons = []
        if len(tags) != 1:
            reasons.append(f"{len(tags)} DMD image fields. Choose artwork manually.")
        if pic.element_name.lower() not in ("dmdimage", "dmdoffimage"):
            reasons.append("Unrecognized DMD image type.")
        if pic.width < 320 or pic.height < 180 or not 1.25 <= pic.width / pic.height <= 2.4:
            reasons.append("Unusual FullDMD dimensions.")
        if not best:
            reasons.append("No convincing opening. Draw it manually.")
        else:
            validate_rect(best.rect, pic.width, pic.height)
            if len(hits) > 1:
                reasons.append("Multiple plausible openings.")
            if best.score < BATCH_MIN_SCORE:
                reasons.append("Low detection confidence.")
        notice = layout_notice(source, nix, tables)
        if notice:
            reasons.append(notice)
        if reasons:
            return replace(item, status="Needs Review", reason=" ".join(reasons)), None
        return replace(item, status="Ready"), pic
    except Exception as exc:
        return replace(item, status="Skipped", reason=f"Cannot inspect: {exc}"), None


def discover_sources(folders, recursive, cancel, table_index):
    """Visit overlapping roots and hard-linked files once. Never follow nested links."""
    pending = list(reversed(folders))
    seen = set()
    while pending and not cancel.is_set():
        path = Path(pending.pop())
        try:
            path = path.resolve(strict=True)
            info = path.stat()
            key = (info.st_dev, info.st_ino) if info.st_ino else path
            if key in seen:
                continue
            seen.add(key)
            if path.is_dir():
                children = []
                table_index[path] = []
                with os.scandir(path) as entries:
                    for entry in entries:
                        if cancel.is_set():
                            return
                        try:
                            if entry.name.lower().endswith(".vpx"):
                                table_index[path].append(Path(entry.path))
                            if entry.is_symlink() or getattr(entry, "is_junction", lambda: False)():
                                continue
                            if entry.is_dir(follow_symlinks=False):
                                if recursive:
                                    children.append(Path(entry.path))
                            elif (entry.name.lower().endswith(B2S_SUFFIXES)
                                  and entry.is_file(follow_symlinks=False)):
                                children.append(Path(entry.path))
                        except OSError as exc:
                            yield Path(entry.path), str(exc)
                pending.extend(sorted(children, key=lambda p: str(p).casefold(), reverse=True))
            elif is_b2s_file(path):
                yield path, ""
        except (OSError, RuntimeError) as exc:
            yield path, str(exc)


def scan_batch(folders, recursive, cancel, progress):
    rows = []
    owners = {}
    # Reuse each directory listing for all layout name checks in that folder.
    table_index = {}
    for source, error in discover_sources(folders, recursive, cancel, table_index):
        if cancel.is_set():
            break
        progress(f"Inspecting {len(rows)+1}  ·  {source.name}")
        if error:
            rows.append(BatchItem(source, reason=f"Cannot access: {error}"))
            continue
        row = inspect_batch(source, table_index.get(source.parent))[0]
        for name in row.names:
            key = str(source.parent / name).casefold()
            owners.setdefault(key, []).append(len(rows))
        rows.append(row)
    for indexes in owners.values():
        if len(indexes) > 1:
            for i in indexes:
                if rows[i].status in ("Ready", "Needs Review"):
                    rows[i] = replace(rows[i], status="Needs Review",
                                      reason="Output name shared by multiple B2S files.")
    return rows


def generate_batch(rows, allow_replace, style, source_uri, dots, cancel, progress,
                   in_file=False, seg_family="(auto)"):
    # Snapshot options once. Uncertain or incomplete previews never reach save_outputs.
    results = []
    for index, original in enumerate(rows):
        # In-file mode writes overlays into the source itself; the existing
        # PNG/.nix outputs and the replace option are irrelevant there.
        row = original if in_file else original.preview(allow_replace)
        if row.status != "Ready":
            results.append(row)
            continue
        if cancel.is_set():
            results.append(replace(row, status="Skipped", reason="Cancelled before generation."))
            continue
        progress(f"Generating {index+1}/{len(rows)}  ·  {row.source.name}")
        try:
            if row.seg and in_file:
                # In-file mode only writes <DMD> overlays; score reels are
                # rendered by the plugin from the file's own <Scores> data,
                # so a seg file only ever gets a .nix layout beside it.
                results.append(replace(row, status="Skipped",
                                       reason="Score displays are written as .nix layouts; "
                                              "in-file mode only writes DMD overlays."))
                continue
            current, pic = inspect_batch(row.source)
            if current != row or pic is None or (row.best is None and not row.seg):
                results.append(replace(row, status="Needs Review",
                                       reason="Source, outputs or layout changed. Scan again."))
                continue
            if row.seg:
                family = classify_display_family(row.reels, seg_family)
                nix_name = row.names[1]
                groups = [(target, width, height, list(parsed))
                          for _, target, width, height, parsed, _ in row.seg_groups
                          if parsed]
                # Hybrid file: the saved <DMD> stamp positions the DMD art
                # that leads the ScoreView section; pic is that artwork.
                dmd = None
                if row.seg_dmd is not None:
                    dmd = (row.names[0], pic.width, pic.height,
                           row.seg_dmd, source_uri, dots)
                expected = None
                if len(row.states) == 2:
                    expected = row.states if dmd is not None else row.states[1]
                nix_path, backups = save_seg_layout(
                    row.source, groups, style, family,
                    nix_name, backup_existing=allow_replace,
                    expected_states=expected, dmd=dmd,
                    dmd_picture=pic if dmd is not None else None)
                lines = (["Created " + row.names[0]] if dmd is not None else [])
                lines.append("Created " + nix_path.name)
                lines.extend("Backup " + b.name for b in backups)
                done = (tuple(output_state(row.source.parent / n) for n in row.names)
                        if dmd is not None else (row.states[0], output_state(nix_path)))
                results.append(replace(row, status="Generated", reason=" · ".join(lines),
                                       states=done))
                continue
            if in_file:
                # Batch detects DMD-family art only, so one ScoreView record.
                backup = save_into_b2s(row.source, [(pic, row.best.rect, None)],
                                       style, source_uri, dots)
                results.append(replace(row, status="Saved",
                                       reason=f"Overlay written · Backup {backup.name}"))
                continue
            png, nix = row.names
            out = save_outputs(pic, row.source, row.best.rect, style, nix, source_uri, dots, png,
                               backup_existing=allow_replace, expected_states=row.states)
            results.append(replace(row, status="Generated", reason=output_report(*out).replace("\n", " · "),
                                   states=tuple(output_state(p) for p in out[:2])))
        except Exception as exc:
            results.append(replace(row, status="Failed", reason=str(exc)))
        finally:
            pic = None
    return results


def batch_summary(rows, generated=False):
    order = ["Generated" if generated else "Ready", "Skipped", "Failed", "Needs Review"]
    if any(r.status == "Saved" for r in rows):
        order.insert(1, "Saved")
    return "     ".join(f"{name} {sum(r.status == name for r in rows)}" for name in order)


def create_app(initial_file: Path | None = None):
    import tkinter as tk
    from tkinter import filedialog, ttk, messagebox, font

    class BatchWindow:
        def __init__(self, app):
            self.app = app
            win = self.window = tk.Toplevel(app.root)
            win.title("Batch Processing")
            win.minsize(800, 480)
            win.geometry(f"{min(1250, win.winfo_screenwidth()-50)}x"
                         f"{min(720, win.winfo_screenheight()-100)}")
            win.protocol("WM_DELETE_WINDOW", self.close)
            self.rows = []
            self.busy = self.finished = False
            self.folders = []
            self.recursive = tk.BooleanVar(value=False)
            self.replace = tk.BooleanVar(value=False)
            self.mode = tk.StringVar(value="files")
            self.summary = tk.StringVar(value="Add one or more folders, then scan. Scanning is read-only.")
            self.detail = tk.StringVar()
            self.cancel = threading.Event()
            self.messages = queue.Queue()

            bottom = ttk.Frame(win, padding=8)
            bottom.pack(side="bottom", fill="x")
            self.generate_button = ttk.Button(bottom, text="Generate Ready Items", command=self.generate)
            self.generate_button.pack(side="right", padx=4, ipady=4)
            self.cancel_button = ttk.Button(bottom, text="Cancel", command=self.stop)
            self.cancel_button.pack(side="right", padx=4)
            self.edit_button = ttk.Button(bottom, text="Open in Editor", command=self.edit)
            self.edit_button.pack(side="left")
            self.replace_check = ttk.Checkbutton(bottom, text="Replace existing outputs with backups",
                                                 variable=self.replace, command=self.refresh)
            self.replace_check.pack(side="left", padx=10)

            top = ttk.Frame(win, padding=(10, 8))
            top.pack(fill="x")
            self.add_button = ttk.Button(top, text="Add Folder...", command=self.choose)
            self.add_button.pack(side="left")
            self.remove_button = ttk.Button(top, text="Remove", command=self.remove)
            self.remove_button.pack(side="left", padx=5)
            self.sub_check = ttk.Checkbutton(top, text="Include subfolders", variable=self.recursive,
                                            command=self.invalidate)
            self.sub_check.pack(side="left", padx=6)
            self.scan_button = ttk.Button(top, text="Scan", command=self.scan)
            self.scan_button.pack(side="right")
            box = ttk.Frame(win, padding=(10, 0))
            box.pack(fill="x")
            self.folder_list = tk.Listbox(box, height=3, selectmode="extended", exportselection=False,
                                          font="TkDefaultFont")
            scroll = ttk.Scrollbar(box, command=self.folder_list.yview)
            scroll.pack(side="right", fill="y")
            self.folder_list.configure(yscrollcommand=scroll.set)
            self.folder_list.pack(fill="x", expand=True)

            settings = ttk.Frame(win, padding=(10, 7))
            settings.pack(fill="x")
            ttk.Label(settings, text="Output").pack(side="left")
            for value, text in (("files", "PNG + .nix"), ("b2s", "Save into B2S file")):
                ttk.Radiobutton(settings, text=text, value=value, variable=self.mode,
                                command=self.refresh).pack(side="left", padx=(6, 0))
            ttk.Label(settings, text="Style").pack(side="left", padx=(14, 0))
            self.style = ttk.Combobox(settings, values=STYLE_OPTIONS, state="readonly",
                                      textvariable=app.style, width=16)
            self.style.pack(side="left", padx=6)
            # Score-reel files get one SegDisplay visual per reel; the family
            # override wins over the digit-count auto-detection.
            ttk.Label(settings, text="Seg family").pack(side="left", padx=(14, 0))
            self.seg_family = ttk.Combobox(settings, values=("(auto)",) + SEG_FAMILIES,
                                           state="readonly", width=11)
            self.seg_family.set("(auto)")
            self.seg_family.pack(side="left", padx=6)
            ttk.Label(settings, text="Source").pack(side="left", padx=(14, 2))
            source = ttk.Combobox(settings, values=SOURCE_OPTIONS,
                                  textvariable=app.dmd_source, width=26)
            source.pack(side="left")
            self.entries = [source]
            for label, var in (("Dots", app.dots_x), ("×", app.dots_y)):
                ttk.Label(settings, text=label).pack(side="left", padx=(6, 2))
                entry = ttk.Entry(settings, textvariable=var, width=5)
                entry.pack(side="left")
                self.entries.append(entry)
            ttk.Label(win, textvariable=self.summary, foreground="#135f45").pack(fill="x", padx=10, pady=3)
            details = ttk.Frame(win, padding=(10, 2))
            details.pack(side="bottom", fill="x")
            self.detail_text = tk.Text(details, font="TkDefaultFont", wrap="word", height=3,
                                       relief="flat", state="disabled", padx=3, pady=2)
            scrollbar = ttk.Scrollbar(details, command=self.detail_text.yview)
            scrollbar.pack(side="right", fill="y")
            self.detail_text.configure(yscrollcommand=scrollbar.set)
            self.detail_text.pack(fill="x")
            self.detail.trace_add("write", self.update_detail)

            table = ttk.Frame(win, padding=(10, 3))
            table.pack(fill="both", expand=True)
            self.columns = (("Status", 110), ("Table / B2S", 240), ("FullDMD", 175),
                            ("Opening · score · X, Y, W, H", 240), ("Existing", 100),
                            ("Reason / result", 310), ("PNG", 270), ("Layout", 270))
            self.sort_column = None
            self.sort_desc = False
            self.tree = ttk.Treeview(table, columns=[c for c, _ in self.columns], show="headings",
                                     selectmode="browse")
            unit = max(1, font.nametofont("TkDefaultFont").measure("0") / 8)
            for col, width in self.columns:
                self.tree.heading(col, text=col, anchor="w",
                                  command=lambda c=col: self.sort_by(c))
                self.tree.column(col, width=round(width*unit), stretch=False)
            yscroll = ttk.Scrollbar(table, command=self.tree.yview)
            xscroll = ttk.Scrollbar(table, orient="horizontal", command=self.tree.xview)
            self.tree.configure(xscrollcommand=xscroll.set, yscrollcommand=yscroll.set)
            yscroll.pack(side="right", fill="y")
            xscroll.pack(side="bottom", fill="x")
            self.tree.pack(fill="both", expand=True)
            self.tree.bind("<<TreeviewSelect>>", self.select)
            self.tree.bind("<Double-1>", lambda event: self.edit() if self.tree.identify_row(event.y) else None)
            self.tree.bind("<Return>", lambda event: self.edit())
            self.controls()

        def in_file_mode(self):
            return self.mode.get() == "b2s"

        def previewed(self, row):
            # In in-file mode the existing PNG/.nix outputs are irrelevant;
            # the source file itself is always backed up before it changes.
            return row.preview(True if self.in_file_mode() else self.replace.get())

        def controls(self):
            def enable(control, condition=True):
                control.state(["!disabled"] if condition and not self.busy else ["disabled"])
            for control in (self.add_button, self.sub_check, self.style, *self.entries):
                enable(control)
            for control in (self.remove_button, self.scan_button):
                enable(control, bool(self.folders))
            enable(self.replace_check, bool(self.rows) and not self.finished
                   and not self.in_file_mode())
            enable(self.edit_button, bool(self.tree.selection()))
            enable(self.generate_button, not self.finished and any(
                self.previewed(r).status == "Ready" for r in self.rows))
            self.cancel_button.state(["!disabled"] if self.busy else ["disabled"])

        def invalidate(self):
            self.rows = []
            self.finished = False
            self.replace.set(False)
            self.refresh()
            self.summary.set("Scan to preview the selected folders. Nothing will be written.")

        def choose(self):
            folder = filedialog.askdirectory(parent=self.window, title="Add a table folder or Tables folder",
                                             mustexist=True)
            if folder:
                path = Path(folder).resolve()
                if path not in self.folders:
                    self.folders.append(path)
                    self.folder_list.insert("end", str(path))
                    self.folder_list.see("end")
                    self.invalidate()

        def remove(self):
            for index in reversed(self.folder_list.curselection()):
                self.folders.pop(index)
                self.folder_list.delete(index)
            self.invalidate()

        def row_values(self, row):
            return (row.status, row.source.name, row.artwork, row.detection,
                    row.existing, row.reason, *row.names)

        def refresh(self):
            selected = self.tree.selection()
            self.tree.delete(*self.tree.get_children())
            self.detail.set("")
            visible = [self.previewed(r) for r in self.rows]
            # Rows keep their scan-order index as tree id, so selection and
            # editing still map to self.rows even when the list is sorted.
            ordered = list(enumerate(visible))
            if self.sort_column:
                index = [c for c, _ in self.columns].index(self.sort_column)
                ordered.sort(key=lambda pair: self.row_values(pair[1])[index].lower(),
                             reverse=self.sort_desc)
            for i, row in ordered:
                self.tree.insert("", "end", iid=str(i), values=self.row_values(row))
            for col, _ in self.columns:
                arrow = (" ▼" if self.sort_desc else " ▲") if col == self.sort_column else ""
                self.tree.heading(col, text=col + arrow)
            if selected and self.tree.exists(selected[0]):
                self.tree.selection_set(selected[0])
                self.tree.see(selected[0])
            self.summary.set(batch_summary(visible, self.finished))
            self.controls()

        def sort_by(self, column):
            """Sort the list by a column; clicking it again reverses the order."""
            if self.sort_column == column:
                self.sort_desc = not self.sort_desc
            else:
                self.sort_column = column
                self.sort_desc = False
            self.refresh()

        def update_detail(self, *_):
            self.detail_text.configure(state="normal")
            self.detail_text.delete("1.0", "end")
            self.detail_text.insert("1.0", self.detail.get())
            self.detail_text.configure(state="disabled")

        def select(self, event=None):
            sel = self.tree.selection()
            if sel:
                row = self.previewed(self.rows[int(sel[0])])
                self.detail.set(f"{row.source}\n{'   ·   '.join(row.names)}\n{row.reason}")
            else:
                self.detail.set("")
            self.edit_button.state(["!disabled"] if sel and not self.busy else ["disabled"])

        def edit(self):
            if self.busy or not self.tree.selection():
                return
            index = int(self.tree.selection()[0])
            row = self.rows[index]
            if not self.app.load_file(row.source):
                return
            if row.status == "Ready":
                self.rows[index] = replace(row, status="Needs Review", reason="Opened for manual editing.")
                self.refresh()
            # The batch window stays open — the next row loads the same way
            # (button, double-click or Return). Only the modal grab lifts,
            # so the editor is usable right away; the editor's Batch button
            # makes the window modal again whenever the user wants that.
            self.window.grab_release()
            self.app.root.lift()
            self.app.canvas.focus_set()

        def scan(self):
            if self.busy or not self.folders:
                return
            self.invalidate()
            self.run(scan_batch, tuple(self.folders), self.recursive.get())

        def generate(self):
            if self.busy or self.finished:
                return
            in_file = self.in_file_mode()
            allow = self.replace.get()
            ready = [r for r in self.rows if self.previewed(r).status == "Ready"]
            if not ready:
                return
            try:
                style = self.app.style.get()
                source_uri = validate_source(self.app.dmd_source.get())
                dots = (int(self.app.dots_x.get()), int(self.app.dots_y.get()))
                if style not in STYLE_OPTIONS or min(dots) < 1:
                    raise ValueError
            except ValueError:
                messagebox.showwarning("Check settings", "Choose a supported style, a valid ctrl:// display "
                                       "source (or (omit)) and positive dot dimensions.", parent=self.window)
                return
            options = f"{style} · source {source_uri} · {dots[0]} × {dots[1]} dots\n\n"
            if in_file:
                prompt = (f"Write the overlay into {len(ready)} ready B2S file(s) itself?\n\n" + options
                          + "Each file is backed up and verified before it changes. Files that already "
                            "define <Displays> were skipped by the scan.")
            else:
                count = sum(state is not None for row in ready for state in row.states)
                prompt = (f"Generate {len(ready)} ready table(s) beside the source files?\n\n" + options)
                if count:
                    prompt += (f"Replace {count} existing file(s) listed in the preview? "
                               "Each will be backed up and verified before replacement.")
                else:
                    prompt += "No existing files will be replaced."
            if messagebox.askyesno("Confirm batch generation", prompt, parent=self.window, default="no"):
                self.run(partial(generate_batch, in_file=in_file,
                                 seg_family=self.seg_family.get()),
                         tuple(self.rows), allow, style, source_uri, dots, generating=True)

        def run(self, operation, *args, generating=False):
            self.busy = True
            self.cancel.clear()
            self.controls()
            self.summary.set("Starting…")
            # Only plain data crosses this boundary. Tk stays on the main thread.
            messages, cancel = self.messages, self.cancel
            def worker():
                try:
                    result = operation(*args, cancel, lambda msg: messages.put(("progress", msg)))
                    messages.put(("done", result))
                except Exception as exc:
                    messages.put(("error", str(exc)))
            threading.Thread(target=worker, daemon=False).start()
            self.window.after(40, self.poll, generating)

        def poll(self, generating):
            while True:
                try:
                    kind, value = self.messages.get_nowait()
                except queue.Empty:
                    self.window.after(60, self.poll, generating)
                    return
                if kind == "progress":
                    if not self.cancel.is_set():
                        self.summary.set(value)
                    continue
                self.busy = False
                cancelled = self.cancel.is_set()
                self.finished = generating or cancelled or kind == "error"
                self.replace.set(False)
                self.rows = value if kind == "done" else []
                if cancelled and not generating:
                    # A partial scan cannot rule out collisions in the remaining folders.
                    self.rows = [replace(r, status="Skipped", reason="Incomplete scan. Scan again.")
                                 if r.status == "Ready" else r for r in self.rows]
                self.refresh()
                if kind == "error":
                    self.summary.set("Batch stopped. " + value)
                elif cancelled:
                    self.summary.set("Cancelled.   " + self.summary.get())
                if generating and not cancelled:
                    # Audible cue so the result can be heard from another room:
                    # rising chime when everything worked, low buzz on failure.
                    notify(kind == "done" and not any(r.status == "Failed" for r in self.rows))
                if generating and kind == "done":
                    messagebox.showinfo("Batch results", self.summary.get(), parent=self.window)
                return

        def stop(self):
            self.cancel.set()
            self.cancel_button.state(["disabled"])
            self.summary.set("Cancelling after the current file…")

        def close(self):
            if self.busy:
                self.stop()
            else:
                self.window.grab_release()
                self.window.withdraw()

    class App:
        def __init__(self):
            self.root = tk.Tk()
            self.root.title("B2S to Nixie - FullDMD Layout Builder 1.1.0")
            self.root.minsize(800, 480)
            self.root.geometry(f"{min(1160, self.root.winfo_screenwidth() - 50)}x"
                               f"{min(790, self.root.winfo_screenheight() - 110)}")
            self.source: Path | None = None
            self.pictures: list[PictureCandidate] = []
            self.current: PictureCandidate | None = None
            self.current_index = -1
            self.rect: tuple[int, int, int, int] | None = None
            # DMD position per embedded image (index -> rect in that image's
            # pixels), so positioning DMD art and backglass art side by side
            # never removes the other one.
            self.rects_by_image: dict[int, tuple[int, int, int, int]] = {}
            # Overlays the file itself saves (<DMD .../>), per image index.
            # Unlike rects_by_image these never change while the file is
            # open, so auto-detect can always propose the author's own
            # stamp as the first candidate.
            self.saved_rects_by_image: dict[int, tuple[int, int, int, int]] = {}
            # Seg (alphanumeric/segment) display mode: the file's <Scores>
            # reels are the scoring displays. Each reel becomes one
            # SegDisplay visual. The metadata already carries the position,
            # so the editor only marks the reels for confirmation and never
            # lets them be moved or resized. seg_reels holds the authored
            # reels (normalised dicts with int locx/locy/width/height plus
            # digits/spacing); grill-seated copies of the DMD reels live in
            # seg_groups only. seg_groups holds the per-artwork
            # (image_index, target, width, height, parsed, total) tuples
            # from seg_layout_groups; backglass reels and seated copies are
            # marked on the backglass art, DMD reels on the DMD art.
            self.seg_mode = False
            self.seg_reels: list[dict] = []
            self.seg_groups: list[tuple] = []
            # Hybrid seg file (Dark Chaos): index into self.pictures of the
            # DMD artwork, or None. When set, the DMD rectangle workflow
            # (auto-detect, drag, typed coordinates, saved stamp) stays
            # alive on the DMD view while the file is open in seg mode.
            self.seg_dmd_index: int | None = None
            # (image_index, x, y, w, h, digits) per marked reel, so the
            # preview shows only the reels belonging to the shown artwork.
            self.seg_reel_marks: list[tuple] = []
            self.seg_family = tk.StringVar(value="(auto)")
            # Index into self.pictures for each quick-switch button kind;
            # filled by refresh_image_buttons() on every file load.
            self.image_button_index: dict[str, int | None] = {}
            self.detections: list[Detection] = []
            self.detection_index = 0
            self.drag_start: tuple[int, int] | None = None
            # Magnifier state: the canvas sits fixed at the bottom of the
            # right panel; loupe_focus holds the source pixel it magnifies.
            self.loupe_img = None
            self.loupe_focus: tuple[int, int] | None = None
            self.dark_boost = tk.BooleanVar(value=False)
            self.preview_bounds = (0, 0, 1, 1)
            self.pending_redraw = None
            self.preview_img = None
            self.style = tk.StringVar(value=NO_STYLE)
            self.source_choice = tk.StringVar()
            self.nix_name = tk.StringVar()
            self.png_name = tk.StringVar()
            self.dmd_source = tk.StringVar(value=OMIT_SOURCE)
            self.dots_x = tk.StringVar(value="128")
            self.dots_y = tk.StringVar(value="32")
            self.x = tk.StringVar(value="")
            self.y = tk.StringVar(value="")
            self.w = tk.StringVar(value="")
            self.h = tk.StringVar(value="")
            self.lock_ratio = tk.BooleanVar(value=True)
            self.output_mode = tk.StringVar(value="files")
            self.backup = tk.BooleanVar(value=True)
            self.status = tk.StringVar(value="Open a .directb2s or .B2SPro file to begin. "
                                             "PNG mode never changes the source.")

            toolbar = ttk.Frame(self.root, padding=8)
            toolbar.pack(side="top", fill="x")
            ttk.Button(toolbar, text="Open B2S file...", command=self.open_dialog).pack(side="left")
            self.batch = None
            self.batch_button = ttk.Button(toolbar, text="Batch Processing", command=self.open_batch)
            self.batch_button.pack(side="right", padx=(6, 0))
            self.root.protocol("WM_DELETE_WINDOW", self.close)
            self.file_label = ttk.Label(toolbar, text="No file selected", padding=(10, 0))
            self.file_label.pack(side="left", fill="x", expand=True)

            # Reserve the action bar BEFORE the expandable body is packed.
            # This prevents the Generate button from being clipped at 100%+
            # Windows display scaling or on shorter laptop displays.
            footer = ttk.Frame(self.root, padding=(10, 7, 10, 8))
            footer.pack(side="bottom", fill="x")
            self.generate_button = ttk.Button(footer, text="Generate PNG + .nix", command=self.generate)
            self.generate_button.pack(side="right", padx=(12, 0), ipadx=12, ipady=5)
            ttk.Checkbutton(footer, text="Make backup", variable=self.backup).pack(side="right", padx=(0, 8))
            mode_box = ttk.Frame(footer)
            mode_box.pack(side="right", padx=(0, 4))
            for value, text in (("files", "PNG + .nix"), ("b2s", "Save into B2S file")):
                radio = ttk.Radiobutton(mode_box, text=text, value=value,
                                        variable=self.output_mode, command=self.update_mode)
                radio.pack(side="left", padx=4)
                if value == "b2s":
                    # Seg files never write <Displays>; the radio disables
                    # itself while a score-reel file is open.
                    self.mode_b2s_radio = radio
            status_label = ttk.Label(footer, textvariable=self.status, anchor="w",
                                     justify="left", wraplength=520)
            status_label.pack(side="left", fill="x", expand=True)
            status_label.bind("<Configure>", lambda event: status_label.configure(
                wraplength=max(150, event.width - 6)))

            # A thin log strip above the action bar records what every save did,
            # so saving itself no longer needs confirmation or result requesters.
            log_frame = ttk.Frame(self.root, padding=(10, 2, 10, 0))
            log_frame.pack(side="bottom", fill="x")
            self.log_list = tk.Listbox(log_frame, height=3, borderwidth=1,
                                       relief="sunken", activestyle="none")
            self.log_list.pack(fill="x")

            body = ttk.Frame(self.root, padding=(8, 2, 8, 4))
            body.pack(side="top", fill="both", expand=True)
            # Pack the fixed-width settings sidebar FIRST. If the large image
            # canvas gets packed first, Tk can compress the sidebar and clip
            # button labels on 920-1100px-wide screens.
            side_width = max(336, font.nametofont("TkDefaultFont").measure(
                "Auto-detect DMD    Next candidate") + 102)
            side_holder = ttk.Frame(body, width=side_width, padding=(10, 2, 0, 2))
            side_holder.pack(side="right", fill="y")
            side_holder.pack_propagate(False)
            self.preview_panel = ttk.LabelFrame(body, text="FullDMD preview — drag over scoring opening", padding=5)
            self.preview_panel.pack(side="left", fill="both", expand=True)
            self.canvas = tk.Canvas(self.preview_panel, background="#222222", highlightthickness=0,
                                    cursor="crosshair", width=520, height=420)
            self.canvas.pack(fill="both", expand=True)
            self.canvas.bind("<ButtonPress-1>", self.start_drag)
            self.canvas.bind("<B1-Motion>", self.move_drag)
            self.canvas.bind("<ButtonRelease-1>", self.finish_drag)
            self.canvas.bind("<Configure>", self.schedule_redraw)
            # The magnifier content follows the mouse so the cursor position
            # can be aligned exactly while dragging or nudging. Tk stops
            # reporting <Motion> while a button is held and uses <Bn-Motion>
            # instead, so the loupe also follows every button state.
            self.canvas.bind("<Motion>", self.update_loupe)
            for sequence in ("<B1-Motion>", "<B2-Motion>", "<B3-Motion>"):
                self.canvas.bind(sequence, self.update_loupe, add="+")
            # Bind to the full app so keyboard nudge also works after using
            # Auto-detect. Never steal arrow keys from text fields or combos.
            for key in ("Left", "Right", "Up", "Down"):
                for modifier in ("", "Shift-", "Control-", "Control-Shift-"):
                    self.root.bind(f"<{modifier}{key}>", self.nudge_from_key)
            # + / - (main row and numpad) resize the selection in 1 px
            # steps: bare keys change both edges, Shift the width only
            # and Ctrl the height only. The unmodified pattern matches
            # every state; the handler inspects the modifier bits itself.
            # On a US layout the bare + key reports Tk keysym "equal"
            # and Shift + - reports "underscore".
            for key in ("plus", "minus", "equal", "underscore",
                        "KP_Add", "KP_Subtract"):
                self.root.bind(f"<Key-{key}>", self.resize_from_key)

            # Side controls scroll instead of vanishing below the window. The
            # Generate action itself stays outside this scroller in the footer.
            # The magnifier is fixed at the bottom of this panel and stays
            # visible while the mouse moves over the artwork.
            self.loupe_canvas = tk.Canvas(side_holder, width=LOUPE_SIZE,
                                          height=LOUPE_SIZE, highlightthickness=0,
                                          background="#222222")
            self.loupe_canvas.pack(side="bottom", anchor="center", pady=(4, 2))
            side_scroll = ttk.Scrollbar(side_holder, orient="vertical")
            side_scroll.pack(side="right", fill="y")
            self.side_canvas = tk.Canvas(side_holder, highlightthickness=0,
                                         bd=0, width=310, yscrollcommand=side_scroll.set)
            self.side_canvas.pack(side="left", fill="both", expand=True)
            side_scroll.configure(command=self.side_canvas.yview)
            side = ttk.Frame(self.side_canvas, padding=(2, 2, 4, 5))
            side_window = self.side_canvas.create_window((0, 0), anchor="nw", window=side)
            side.bind("<Configure>", lambda event: self.side_canvas.configure(
                scrollregion=self.side_canvas.bbox("all")))
            self.side_canvas.bind("<Configure>", lambda event: self.side_canvas.itemconfigure(
                side_window, width=event.width))

            ttk.Label(side, text="Embedded image").pack(anchor="w")
            # Quick-switch buttons for the image kinds that get positioned;
            # a kind the file does not contain stays greyed out.
            self.image_buttons_frame = ttk.Frame(side)
            self.image_buttons_frame.pack(fill="x", pady=(2, 3))
            self.image_buttons = {}
            for key, label, _ in IMAGE_QUICK_KINDS:
                btn = ttk.Button(self.image_buttons_frame, text=label,
                                 command=lambda k=key: self.quick_switch(k),
                                 state="disabled")
                btn.pack(side="left", fill="x", expand=True, padx=(0, 3))
                self.image_buttons[key] = btn
            self.source_menu = ttk.Combobox(side, textvariable=self.source_choice,
                                            state="readonly", width=36)
            self.source_menu.pack(fill="x", pady=(0, 7))
            self.source_menu.bind("<<ComboboxSelected>>", self.select_image)

            ttk.Label(side, text="Check the suggested opening or drag a new rectangle.",
                      foreground="#135f45", justify="left", wraplength=side_width-58).pack(anchor="w", pady=(0, 9))
            autodetect_buttons = ttk.Frame(side)
            autodetect_buttons.pack(fill="x", pady=(0, 7))
            self.autodetect_button = ttk.Button(autodetect_buttons, text="Auto-detect DMD",
                                                command=self.auto_detect)
            self.autodetect_button.pack(side="left", fill="x", expand=True, padx=(0, 3))
            self.next_button = ttk.Button(autodetect_buttons, text="Next candidate",
                                          command=self.next_detection, state="disabled")
            self.next_button.pack(side="left", fill="x", expand=True, padx=(3, 0))
            self.rect_label = ttk.Label(side, text="DMD rectangle (original pixels)")
            self.rect_label.pack(anchor="w")
            coords = ttk.Frame(side)
            coords.pack(fill="x", pady=3)
            self.coord_entries = []
            for idx, (name, var) in enumerate((("X",self.x),("Y",self.y),("W",self.w),("H",self.h))):
                ttk.Label(coords, text=name).grid(row=idx // 2, column=(idx % 2)*2, sticky="w", padx=2, pady=3)
                entry = ttk.Entry(coords, textvariable=var, width=10)
                entry.grid(row=idx // 2, column=(idx % 2)*2+1, sticky="ew", padx=2)
                self.coord_entries.append(entry)
            coords.columnconfigure(1, weight=1)
            coords.columnconfigure(3, weight=1)
            self.apply_button = ttk.Button(side, text="Apply typed rectangle",
                                           command=self.apply_rect)
            self.apply_button.pack(fill="x", pady=(3, 6))
            self.lock_check = ttk.Checkbutton(side, text="Lock drag selection to 4:1",
                                              variable=self.lock_ratio)
            self.lock_check.pack(anchor="w")
            ttk.Checkbutton(side, text="Weird colors (dark boost)", variable=self.dark_boost,
                            command=self.toggle_dark_boost).pack(anchor="w")
            ttk.Label(side, text="Arrows move • + / − resize\nShift + / − width only\nCtrl + / − height only\nCtrl + arrows resize one edge",
                      foreground="#135f45", justify="left", wraplength=side_width-50).pack(anchor="w", pady=(6, 0))
            ttk.Label(side, text="Nixie DMD style").pack(anchor="w", pady=(12,2))
            self.style_combo = ttk.Combobox(side, textvariable=self.style, state="readonly",
                                            values=STYLE_OPTIONS)
            self.style_combo.pack(fill="x")
            # Seg-only setting: the hardware family override for the
            # SegDisplay visuals. The frame stays hidden on the DMD path.
            self.seg_frame = ttk.Frame(side)
            ttk.Label(self.seg_frame, text="Display family").pack(anchor="w", pady=(10, 2))
            ttk.Combobox(self.seg_frame, textvariable=self.seg_family,
                         values=("(auto)",) + SEG_FAMILIES,
                         state="readonly").pack(fill="x")
            ttk.Label(self.seg_frame,
                      text="Auto detects the family from the reel digit count; "
                           "an override wins.",
                      foreground="#555555", justify="left",
                      wraplength=side_width-58).pack(anchor="w", pady=(4, 0))

            ttk.Label(side, text="Display source (controller URI)", padding=(0, 10, 0, 0)).pack(anchor="w")
            ttk.Combobox(side, textvariable=self.dmd_source, values=SOURCE_OPTIONS).pack(fill="x")
            ttk.Label(side, text="Dot matrix", padding=(0, 8, 0, 0)).pack(anchor="w")
            vals = ttk.Frame(side)
            vals.pack(fill="x", pady=2)
            for label, var in (("Width",self.dots_x),("Height",self.dots_y)):
                cell = ttk.Frame(vals)
                cell.pack(side="left", fill="x", expand=True, padx=2)
                ttk.Label(cell,text=label).pack(anchor="w")
                ttk.Entry(cell, textvariable=var, width=7).pack(fill="x")

            ttk.Separator(side).pack(fill="x", pady=14)
            ttk.Label(side, text="Generated file names (beside B2S)").pack(anchor="w")
            self.png_label = ttk.Label(side, text="PNG artwork:")
            self.png_label.pack(anchor="w", pady=(6,2))
            self.png_entry = ttk.Entry(side, textvariable=self.png_name)
            self.png_entry.pack(fill="x")
            ttk.Label(side, text="Nixie layout:").pack(anchor="w", pady=(6,2))
            ttk.Entry(side, textvariable=self.nix_name).pack(fill="x")
            ttk.Label(side, text="With Make backup on, existing outputs are backed\nup before they are replaced.",
                      justify="left", foreground="#555555").pack(anchor="w", pady=(9, 0))
            self.root.bind("<MouseWheel>", self.scroll_settings)

            if initial_file:
                self.root.after(50, lambda: self.load_file(initial_file))

        def open_batch(self):
            if self.batch is None:
                self.batch = BatchWindow(self)
            self.batch.window.deiconify()
            self.batch.window.lift()
            self.batch.window.grab_set()

        def close(self):
            if self.batch and self.batch.busy:
                self.batch.stop()
                return
            self.root.destroy()

        def scroll_settings(self, event):
            if str(event.widget).startswith(str(self.side_canvas)) and event.widget.winfo_class() != "TCombobox":
                self.side_canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

        def open_dialog(self):
            filename = filedialog.askopenfilename(title="Choose B2S backglass",
                       filetypes=[("B2S backglass", "*.directb2s *.B2SPro"),
                                  ("All files", "*.*")])
            if filename:
                self.load_file(Path(filename))

        def load_file(self, source: Path):
            try:
                if not source.is_file():
                    raise FileNotFoundError(str(source))
                pics = picture_candidates(source)
            except Exception as exc:
                messagebox.showerror("Cannot open B2S", str(exc), parent=self.batch.window
                                     if self.batch and self.batch.window.winfo_viewable() else self.root)
                return
            self.source = source
            self.pictures = pics
            self.current = None
            self.current_index = -1
            self.rect = None
            self.file_label.configure(text=str(source))
            descriptions = [pic.description for pic in pics]
            self.source_menu["values"] = [
                f"{desc}  [image {i}]" if descriptions.count(desc) > 1 else desc
                for i, desc in enumerate(descriptions, 1)
            ]
            self.refresh_image_buttons()
            # Backglass art is the most interesting view to position, so it
            # is selected first when the file contains it.
            default = self.image_button_index.get("back")
            self.source_menu.current(default if default is not None else 0)
            self.nix_name.set(suggest_nix_name(source))
            self.png_name.set(suggest_png_name(source))
            # A file that already configures overlays starts from those values
            # instead of a fresh auto-detection. Auto-detect stays one click away.
            self.rects_by_image.clear()
            self.saved_rects_by_image.clear()
            saved = []
            reels = []
            dmd_loc = None
            try:
                text, _, _ = read_b2s_text(source)
                saved = read_dmd_children(text)
                reels = read_seg_reels(text)
                dmd_loc = read_dmd_default_location(text)
            except (ValueError, OSError):
                saved = []
            if reels:
                # Metadata wins: <Score> reels mean the scoring displays are
                # segment/alphanumeric (SegDisplay), never dot-matrix DMDs —
                # whether the reels sit on the backglass art or on the DMD
                # art. Image detection must not run for these files. A saved
                # <DMD> stamp still positions the DMD art of a hybrid file.
                self.enter_seg_mode(reels, saved, dmd_loc)
            else:
                self.exit_seg_mode()
                if saved:
                    self.apply_saved_overlays(saved)
                else:
                    self.select_image()
            return True

        def enter_seg_mode(self, reels: list[dict], saved_records: list[dict],
                           dmd_loc: tuple | None = None):
            """Switch the editor to the SegDisplay path for this file.

            The <Scores> metadata already carries every reel's position on
            its parent art — backglass reels on the backglass artwork, DMD
            reels on the DMD artwork — so the editor only marks the reels
            for confirmation; they are never moved or resized. A non-zero
            <DMDDefaultLocation> seats the DMD section in a backglass grill
            (Cyclone): seated copies of the DMD reels join the backglass
            marks, so the grill windows read as Score, never as a DMD
            opening. DMD detection, the PNG export and the in-file mode all
            stand down while a score-reel file is open — except on hybrid
            files (Dark Chaos): a saved <DMD> stamp on the DMD artwork keeps
            the DMD rectangle workflow alive on that view, so the generated
            .nix can lead the ScoreView section with the DMD art.
            """
            self.seg_mode = True
            self.detections = []
            self.detection_index = 0
            self.next_button.configure(state="disabled")
            self.autodetect_button.configure(state="disabled")
            # Reels are grouped per artwork; the marks follow whichever view
            # is shown, so the image switch stays available.
            self.seg_groups = seg_layout_groups(
                reels, self.pictures, seat_dmd_reels(reels, dmd_loc))
            placed = [g for g in self.seg_groups if g[0] is not None]
            idx = placed[0][0] if placed else 0
            self.current = self.pictures[idx]
            self.current_index = idx
            self.source_menu.current(idx)
            # Hybrid file (Dark Chaos): a saved <DMD> stamp on the DMD
            # artwork keeps the DMD rectangle workflow alive on that view,
            # and the stamp is prefilled. Files with DMD art but no usable
            # stamp (Sword of Fury's grill, RUSH) stay metadata-only, just
            # like the batch path that only picks up saved stamps.
            self.seg_dmd_index = None
            dmd_index = overlay_image_index(self.pictures, "ScoreView")
            if dmd_index is not None:
                dmd_pic = self.pictures[dmd_index]
                for record in saved_records:
                    if record.get("target", "") != "ScoreView":
                        continue
                    try:
                        rect = tuple(int(record[key]) for key in ("x", "y", "w", "h"))
                        validate_rect(rect, dmd_pic.width, dmd_pic.height)
                    except (KeyError, ValueError):
                        continue
                    self.seg_dmd_index = dmd_index
                    self.rects_by_image[dmd_index] = rect
                    self.saved_rects_by_image[dmd_index] = rect
                    # The shared settings come from the same record.
                    style = record.get("style", "")
                    if style in STYLES:
                        self.style.set(style)
                    dots = record.get("dots", "")
                    if re.fullmatch(r"\s*\d+\s*,\s*\d+\s*", dots):
                        wide, high = (int(part) for part in dots.split(","))
                        if wide >= 1 and high >= 1:
                            self.dots_x.set(str(wide))
                            self.dots_y.set(str(high))
                    self.dmd_source.set(record.get("source") or OMIT_SOURCE)
                    break
            # The rectangle fields and drag selection stand down: the
            # metadata positions are authoritative, nothing is editable.
            self.rect_label.configure(text="Score windows (from B2S metadata)")
            for entry in self.coord_entries:
                entry.configure(state="disabled")
            self.apply_button.configure(state="disabled")
            self.lock_check.configure(state="disabled")
            self.style_combo.configure(values=SEG_STYLE_OPTIONS)
            if self.style.get() not in SEG_STYLE_OPTIONS:
                self.style.set(NO_STYLE)
            self.png_entry.configure(state="disabled")
            self.mode_b2s_radio.configure(state="disabled")
            self.output_mode.set("files")
            self.update_mode()
            self.seg_frame.pack(fill="x", pady=(6, 0), after=self.style_combo)
            if self.seg_dmd_index is not None:
                # Hybrid file: the DMD rectangle workflow stays alive on the
                # DMD view, and the PNG export name is editable because the
                # DMD art is exported as PNG.
                self.png_entry.configure(state="normal")
                self.seg_rect_controls(self.current_index == self.seg_dmd_index)
            parsed = [reel for g in placed for reel in g[4]]
            # seg_reels counts authored reels only: the seated copies are
            # the same reels shown a second time, never extra displays.
            self.seg_reels = [reel for reel in parsed if not reel["seated"]]
            # Marks per image index: the backglass reels and the seated
            # grill copies on the backglass art, the DMD reels on the DMD
            # art (Sword of Fury's grill windows). Switching views re-marks
            # by image index.
            self.seg_reel_marks = [
                (idx, x, y, w, h, digits)
                for idx, _target, _width, _height, group, _total
                in self.seg_groups
                for x, y, w, h, digits in (
                    (r["locx"], r["locy"], r["width"], r["height"], r["digits"])
                    for r in group)]
            self.drag_start = None
            self.rect = None
            for var in (self.x, self.y, self.w, self.h):
                var.set("")
            self.redraw()
            if parsed:
                authored = [reel for reel in parsed if not reel["seated"]]
                seated_count = len(parsed) - len(authored)
                dropped = len(reels) - len(authored)
                message = (f"Score display detected: {len(authored)} reel(s) in the "
                           f"<Scores> metadata"
                           + (f", {dropped} unusable" if dropped else "")
                           + ". Positions come from the B2S file and are marked "
                             "on the artwork for confirmation; switch between "
                             "the embedded images to see every reel.")
                if seated_count:
                    message += (f" The DMD reels also seat in the backglass "
                                f"grill: {seated_count} seated copy/copies are "
                                "marked on the backglass art as well.")
            else:
                message = ("The file defines score reels, but none fits the "
                           "embedded artwork. Nothing to position.")
            # Hybrid file whose DMD art is the shown view: restore the saved
            # stamp's rectangle so it is visible right away.
            if (self.seg_dmd_index is not None
                    and self.current_index == self.seg_dmd_index):
                restored = self.rects_by_image.get(self.seg_dmd_index)
                if restored is not None:
                    message += (f" The saved DMD rectangle {restored[0]},{restored[1]} "
                                f"{restored[2]}x{restored[3]} was restored; auto-detect, "
                                "drag and coordinates still work on the DMD view.")
                    self.set_rect(restored, message)
                    return
            self.status.set(message)

        def seg_rect_controls(self, active: bool):
            """Enable the DMD rectangle workflow while a hybrid DMD view is shown."""
            state = "normal" if active else "disabled"
            for control in (self.autodetect_button, self.apply_button,
                            self.lock_check, *self.coord_entries):
                control.configure(state=state)

        def exit_seg_mode(self):
            """Restore the DMD editor UI after a seg file was open."""
            if not self.seg_mode:
                return
            self.seg_mode = False
            self.seg_reels = []
            self.seg_groups = []
            self.seg_dmd_index = None
            self.seg_reel_marks = []
            self.seg_family.set("(auto)")
            self.seg_frame.pack_forget()
            self.rect_label.configure(text="DMD rectangle (original pixels)")
            for entry in self.coord_entries:
                entry.configure(state="normal")
            self.apply_button.configure(state="normal")
            self.lock_check.configure(state="normal")
            self.style_combo.configure(values=STYLE_OPTIONS)
            if self.style.get() not in STYLE_OPTIONS:
                self.style.set(NO_STYLE)
            self.autodetect_button.configure(state="normal")
            self.source_menu.configure(state="readonly")
            self.mode_b2s_radio.configure(state="normal")
            self.png_entry.configure(state="normal")
            self.refresh_image_buttons()
            self.output_mode.set("files")
            self.update_mode()

        def apply_saved_overlays(self, records: list[dict]):
            """Prefill from every <DMD> the file already defines.

            Each record's rectangle lands on the image its Target renders on
            (ScoreView on DMD art, Backglass on backglass art), so both can be
            restored at once. Style, dots and source are shared settings and
            come from the first record.
            """
            for record in records:
                target = record.get("target", "")
                if target not in ("ScoreView", "Backglass"):
                    continue
                index = overlay_image_index(self.pictures, target)
                if index is None:
                    continue
                try:
                    rect = tuple(int(record[key]) for key in ("x", "y", "w", "h"))
                    validate_rect(rect, self.pictures[index].width, self.pictures[index].height)
                except (KeyError, ValueError):
                    continue
                self.rects_by_image[index] = rect
                self.saved_rects_by_image[index] = rect
            attrs = records[0]
            target = attrs.get("target", "")
            index = overlay_image_index(self.pictures, target) if target in ("ScoreView", "Backglass") else None
            if index is not None:
                self.source_menu.current(index)
            self.select_image(autodetect=False)
            if not self.rects_by_image:
                # No saved rectangle is usable: propose a fresh detection and
                # tell the user why their saved values did not appear.
                self.auto_detect()
                if self.detections:
                    self.status.set(self.status.get() + " The saved rectangle was unusable.")
                else:
                    self.status.set("This file defines an overlay, but its rectangle could not "
                                    "be read. Draw the opening or enter X/Y/W/H manually.")
                return
            if self.rect is None:
                self.status.set("Loaded the saved overlay(s), but this image has no stored "
                                "position. Auto-detect or draw one, then save again.")
                return
            self.status.set("Loaded the overlay(s) this file already defines. "
                            "Auto-detect and drawing still work.")
            # No Style attribute (or an unknown one) means the plugin's
            # automatic style: show "(none)" like the default.
            style = attrs.get("style", "")
            self.style.set(style if style in STYLES else NO_STYLE)
            dots = attrs.get("dots", "")
            if re.fullmatch(r"\s*\d+\s*,\s*\d+\s*", dots):
                wide, high = (int(part) for part in dots.split(","))
                if wide >= 1 and high >= 1:
                    self.dots_x.set(str(wide))
                    self.dots_y.set(str(high))
            self.dmd_source.set(attrs.get("source") or OMIT_SOURCE)

        def refresh_image_buttons(self):
            """Enable each quick-switch button whose image kind the file has."""
            for key, _, element in IMAGE_QUICK_KINDS:
                idx = next((i for i, pic in enumerate(self.pictures)
                            if pic.element_name.lower() == element), None)
                self.image_button_index[key] = idx
                self.image_buttons[key].configure(
                    state="normal" if idx is not None else "disabled")

        def quick_switch(self, key):
            """Jump the embedded-image selection to a quick-switch button kind."""
            idx = self.image_button_index.get(key)
            if idx is None:
                return
            self.source_menu.current(idx)
            self.select_image()

        def select_image(self, _event=None, autodetect=True):
            idx = self.source_menu.current()
            if idx < 0:
                return
            if self.current is not None and self.rect is not None:
                # Remember this image's position before switching, so that
                # positioning DMD art and backglass art side by side never
                # removes the other one.
                self.rects_by_image[self.current_index] = self.rect
            self.current = self.pictures[idx]
            self.current_index = idx
            self.drag_start = None
            self.rect = None
            self.detections = []
            self.detection_index = 0
            self.next_button.configure(state="disabled")
            for var in (self.x, self.y, self.w, self.h):
                var.set("")
            self.redraw()
            if self.seg_mode:
                # The reel marks follow the shown artwork. On a hybrid
                # file's DMD view the rectangle workflow stays alive: the
                # saved or drawn DMD rectangle is restored, and auto-detect
                # proposes one when the file saves no usable stamp.
                if (self.seg_dmd_index is not None
                        and self.current_index == self.seg_dmd_index):
                    self.seg_rect_controls(True)
                    saved = self.rects_by_image.get(idx)
                    if saved is not None:
                        self.set_rect(saved, f"Restored the position saved for {self.current.description}.")
                        return
                    if autodetect:
                        self.auto_detect()
                else:
                    self.seg_rect_controls(False)
                return
            saved = self.rects_by_image.get(idx)
            if saved is not None:
                self.set_rect(saved, f"Restored the position saved for {self.current.description}.")
                return
            # Automatically propose a location on every image selection, but
            # never generate or save until the user explicitly chooses to.
            # A saved overlay in the file suppresses this once at load time.
            # Pure seg files never reach this: the reels' metadata positions
            # are the only marks (the hybrid DMD view returned above).
            if autodetect and not self.seg_mode:
                self.auto_detect()

        def set_rect(self, rect: tuple[int, int, int, int], message: str) -> None:
            assert self.current is not None
            validate_rect(rect, self.current.width, self.current.height)
            self.rect = rect
            for var, value in zip((self.x, self.y, self.w, self.h), rect):
                var.set(str(value))
            self.draw_box(rect)
            self.status.set(message)
            self.canvas.focus_set()

        def auto_detect(self):
            if self.current is None:
                return
            self.status.set("Scanning the embedded image for a dark DMD opening...")
            self.root.update_idletasks()
            try:
                self.detections = detect_dmd_openings(self.current.image)
            except (ValueError, OSError, MemoryError) as exc:
                self.detections = []
                self.next_button.configure(state="disabled")
                self.status.set(f"Detection failed ({exc}). Draw the opening or enter coordinates.")
                return
            # The overlay this file already saves is the author's own answer:
            # propose it first, ahead of any detected lookalike panel.
            saved = self.saved_rects_by_image.get(self.current_index)
            if saved is not None:
                self.detections = [Detection(rect=saved, score=1.0, density=1.0,
                                             threshold=0, saved=True)] + list(self.detections)
            self.detection_index = 0
            self.next_button.configure(
                state="normal" if len(self.detections) > 1 else "disabled")
            if not self.detections:
                self.status.set("No convincing dark opening found. Draw it manually or enter X/Y/W/H. Nothing was saved.")
                return
            self.show_detection()

        def show_detection(self):
            if not self.detections:
                return
            found = self.detections[self.detection_index]
            if found.saved:
                self.set_rect(found.rect, f"Candidate {self.detection_index + 1}/{len(self.detections)} "
                              "is the DMD rectangle this file already saves.")
                return
            hint = "Check the selected backglass image." if "dmd" not in self.current.element_name.lower() else "Check the edges or redraw."
            self.set_rect(found.rect, f"Candidate {self.detection_index + 1}/{len(self.detections)} "
                          f"({found.density:.0%} dark). {hint}")

        def next_detection(self):
            if self.detections:
                self.detection_index = (self.detection_index + 1) % len(self.detections)
                self.show_detection()

        def nudge_from_key(self, event):
            if self.current is None or self.rect is None:
                return
            # Let entries, dropdowns and scales retain their regular keyboard
            # navigation so arrows do not unexpectedly move the DMD selection.
            if event.widget.winfo_class() in (
                "Entry", "TEntry", "Text", "TCombobox", "Spinbox", "TSpinbox",
                "Scale", "TScale", "Listbox", "Scrollbar", "TScrollbar",
            ):
                return
            direction = {"Left":(-1,0), "Right":(1,0),
                         "Up":(0,-1), "Down":(0,1)}.get(event.keysym)
            if direction is None:
                return
            step = 10 if (event.state & 0x0001) else 1
            dx, dy = direction
            resize = bool(event.state & 0x0004)
            change = resize_rectangle if resize else nudge_rectangle
            adjusted = change(self.rect, dx * step, dy * step, self.current.width, self.current.height)
            self.set_rect(adjusted, "Resizing from the top left." if resize else "Moving in original image pixels.")
            return "break"

        def resize_from_key(self, event):
            """Resize the selection with + / - keys, always in 1 px steps.

            Bare keys change both edges from the top left; Shift restricts
            the change to the width and Ctrl to the height. Tk reports the
            bare + key as "equal" and Shift + - as "underscore" on a US
            layout, so those keysyms are accepted too.
            """
            if self.current is None or self.rect is None:
                return
            # Same exclusion list as the arrow keys: never steal + and -
            # from text fields or combos.
            if event.widget.winfo_class() in (
                "Entry", "TEntry", "Text", "TCombobox", "Spinbox", "TSpinbox",
                "Scale", "TScale", "Listbox", "Scrollbar", "TScrollbar",
            ):
                return
            if event.keysym in ("plus", "equal", "KP_Add"):
                delta = 1
            elif event.keysym in ("minus", "underscore", "KP_Subtract"):
                delta = -1
            else:
                return
            shift = bool(event.state & 0x0001)
            ctrl = bool(event.state & 0x0004)
            dx = dy = delta
            if shift != ctrl:
                dx, dy = (delta, 0) if shift else (0, delta)
            adjusted = resize_rectangle(self.rect, dx, dy,
                                        self.current.width, self.current.height)
            if dx and dy:
                what = "both edges"
            elif dx:
                what = "the width"
            else:
                what = "the height"
            self.set_rect(adjusted, f"{'Growing' if delta > 0 else 'Shrinking'} "
                          f"{what} by 1 px from the top left.")
            return "break"

        def toggle_dark_boost(self):
            """Re-render preview and loupe with the new dark-boost setting."""
            self.redraw()
            self.render_loupe()

        def update_loupe(self, event):
            """Magnify the artwork around the cursor, or the dragged corner."""
            if self.current is None:
                return
            if self.drag_start is not None:
                # While the selection is being dragged the loupe follows the
                # moving (second) corner of the rectangle, not the raw
                # cursor: with the 4:1 lock the corner snaps away from the
                # pointer, and that corner is what gets aligned.
                rect = self.rect_from_pointer(event)
                if rect:
                    x, y, w, h = rect
                    x0, y0 = self.drag_start
                    self.loupe_focus = (x + w if x0 <= x else x,
                                        y + h if y0 <= y else y)
                    self.render_loupe()
                    return
            ox, oy, sw, sh = self.preview_bounds
            if not (ox <= event.x <= ox + sw and oy <= event.y <= oy + sh):
                return
            self.loupe_focus = self.clamp_pointer(event)
            self.render_loupe()

        def render_loupe(self):
            if self.loupe_focus is None or self.current is None:
                return
            px, py = self.loupe_focus
            side = max(4, LOUPE_SIZE // LOUPE_ZOOM)
            left, top = px - side // 2, py - side // 2
            # PIL fills areas outside the image with black, which usefully
            # shows the edge of the artwork.
            crop = self.current.image.crop((left, top, left + side, top + side))
            if self.dark_boost.get():
                crop = dark_boost_image(crop)
            crop = crop.resize((LOUPE_SIZE, LOUPE_SIZE), Image.Resampling.NEAREST)
            self.loupe_img = ImageTk.PhotoImage(crop, master=self.root)
            self.loupe_canvas.delete("all")
            self.loupe_canvas.create_image(0, 0, anchor="nw", image=self.loupe_img)
            center = LOUPE_SIZE // 2
            self.loupe_canvas.create_line(center - 8, center, center + 8, center,
                                          fill="#00ff88", width=1)
            self.loupe_canvas.create_line(center, center - 8, center, center + 8,
                                          fill="#00ff88", width=1)
            self.loupe_canvas.create_rectangle(1, 1, LOUPE_SIZE - 2, LOUPE_SIZE - 2,
                                               outline="#666666")

        def schedule_redraw(self, _event):
            if self.pending_redraw is not None:
                self.root.after_cancel(self.pending_redraw)
            self.pending_redraw = self.root.after_idle(self.redraw)

        def redraw(self):
            self.pending_redraw = None
            if self.current is None:
                return
            img = self.current.image
            cw, ch = self.canvas.winfo_width(), self.canvas.winfo_height()
            scale = min(max(1, cw - 12) / img.width, max(1, ch - 12) / img.height)
            sw, sh = max(1, round(img.width * scale)), max(1, round(img.height * scale))
            ox, oy = (cw - sw) // 2, (ch - sh) // 2
            self.preview_bounds = (ox, oy, sw, sh)
            thumb = img.resize((sw, sh), Image.Resampling.LANCZOS)
            if self.dark_boost.get():
                thumb = dark_boost_image(thumb)
            self.preview_img = ImageTk.PhotoImage(thumb, master=self.root)
            self.canvas.delete("all")
            self.canvas.create_image(ox, oy, anchor="nw", image=self.preview_img, tags="art")
            if self.seg_mode:
                # Mark the score reels that live on the currently shown
                # artwork; none is selected.
                for index, (_idx, x, y, w, h, _digits) in enumerate(self.seg_reel_marks):
                    if _idx != self.current_index:
                        continue
                    self.draw_reel_outline(index, (x, y, w, h))
            if self.rect:
                self.draw_box(self.rect)

        def draw_reel_outline(self, index: int, rect):
            """Blue mark for one score reel from the <Scores> metadata."""
            x, y, w, h = rect
            ox, oy, sw, sh = self.preview_bounds
            sx, sy = sw / self.current.width, sh / self.current.height
            x0, y0 = ox + x * sx, oy + y * sy
            x1, y1 = ox + (x + w) * sx, oy + (y + h) * sy
            tags = ("reel", f"reel{index}")
            self.canvas.create_rectangle(x0, y0, x1, y1, outline="#5599ff", width=1,
                                         tags=tags)
            if x1 - x0 >= 46 and y1 - y0 >= 14:
                self.canvas.create_text(x0 + 3, y0 + 3, anchor="nw",
                                        text=f"Score {index + 1}", fill="#aaccff",
                                        font=("Segoe UI", 8), tags=tags)

        def draw_box(self, rect):
            self.canvas.delete("selection")
            x, y, w, h = rect
            ox, oy, sw, sh = self.preview_bounds
            sx, sy = sw / self.current.width, sh / self.current.height
            x0, y0 = ox + x * sx, oy + y * sy
            x1, y1 = ox + (x + w) * sx, oy + (y + h) * sy
            self.canvas.create_rectangle(x0, y0, x1, y1, outline="#00ff88", width=2, tags="selection")
            label = f"DMD  {x},{y}  {w}x{h}"
            if x1 - x0 >= 190 and y1 - y0 >= 28:
                self.canvas.create_text(x0+5, y0+5, anchor="nw", text=label,
                                        fill="white", font=("Segoe UI", 10, "bold"), tags="selection")

        def clamp_pointer(self, event):
            # Map the actual rounded bitmap edges back to source pixel boundaries.
            ox, oy, sw, sh = self.preview_bounds
            return (round(max(0, min(sw, event.x - ox)) * self.current.width / sw),
                    round(max(0, min(sh, event.y - oy)) * self.current.height / sh))

        def start_drag(self, event):
            self.drag_start = None
            if self.seg_mode and not (
                    self.seg_dmd_index is not None
                    and self.current_index == self.seg_dmd_index):
                # Score windows come from the metadata; nothing is drawn or
                # moved with the mouse while a seg file is open. On a
                # hybrid file's DMD view the rectangle is still draggable.
                return
            if self.current:
                self.canvas.focus_set()
                ox, oy, sw, sh = self.preview_bounds
                if ox <= event.x <= ox + sw and oy <= event.y <= oy + sh:
                    self.drag_start = self.clamp_pointer(event)

        def rect_from_pointer(self, event):
            if self.current is None or self.drag_start is None:
                return None
            x, y = self.drag_start
            x2, y2 = self.clamp_pointer(event)
            w, h = abs(x2 - x), abs(y2 - y)
            if self.lock_ratio.get():
                h = min(h, w // 4)
                w = 4 * h
            if min(w, h) < MIN_SIDE:
                return None
            return (x if x2 >= x else x - w, y if y2 >= y else y - h, w, h)

        def move_drag(self, event):
            if self.drag_start is not None:
                rect = self.rect_from_pointer(event) or self.rect
                if rect:
                    self.draw_box(rect)
                else:
                    self.canvas.delete("selection")

        def finish_drag(self, event):
            if self.drag_start is None:
                return
            rect = self.rect_from_pointer(event)
            self.drag_start = None
            if rect:
                self.set_rect(rect, "Manual selection ready. Use arrows to move or + / − to resize.")
            elif self.rect:
                self.draw_box(self.rect)
            else:
                self.canvas.delete("selection")

        def apply_rect(self):
            if self.current is None:
                return
            try:
                rect = parse_rectangle_fields((self.x.get(), self.y.get(), self.w.get(), self.h.get()),
                                               self.current.width, self.current.height)
            except Exception as exc:
                messagebox.showerror("Invalid rectangle", str(exc))
                return
            self.set_rect(rect, "Typed rectangle applied. Arrows move 1 px; + / − resize; Shift makes steps 10 px.")

        def update_mode(self):
            if self.seg_mode:
                # Seg files only ever produce a .nix layout beside the B2S —
                # unless the file is hybrid: its DMD art is then exported
                # as PNG alongside the layout.
                self.generate_button.configure(
                    text="Generate PNG + .nix" if self.seg_dmd_index is not None
                    else "Generate .nix")
                return
            self.generate_button.configure(
                text="Save into B2S file" if self.output_mode.get() == "b2s"
                else "Generate PNG + .nix")

        def log_message(self, message):
            self.log_list.insert("end", datetime.now().strftime("%H:%M:%S") + "  " + message)
            if self.log_list.size() > 200:
                self.log_list.delete(0, self.log_list.size() - 200)
            self.log_list.see("end")

        def generate(self):
            if self.source is None or self.current is None:
                messagebox.showwarning("Nothing loaded", "Open a .directb2s or .B2SPro file first.")
                return
            in_file = self.output_mode.get() == "b2s" and not self.seg_mode
            backup = None
            rect = None
            try:
                dots = (int(self.dots_x.get()),int(self.dots_y.get()))
                source_uri = validate_source(self.dmd_source.get())
                if in_file:
                    # One <DMD> record per positioned image: DMD-family art
                    # becomes a ScoreView record, backglass art a Backglass
                    # one, and the plugin renders each on its own view. The
                    # currently shown image's fields win; every other image's
                    # remembered position is kept.
                    positions = dict(self.rects_by_image)
                    if all(var.get().strip() for var in (self.x, self.y, self.w, self.h)):
                        positions[self.current_index] = parse_rectangle_fields(
                            (self.x.get(), self.y.get(), self.w.get(), self.h.get()),
                            self.current.width, self.current.height)
                    overlays = []
                    for index, pic_rect in sorted(positions.items()):
                        pic = self.pictures[index]
                        target = overlay_target(pic.element_name)
                        overlays.append((pic, pic_rect, overlay_view_dims(self.pictures, target)))
                    self.rects_by_image = positions
                    rect = positions.get(self.current_index)
                    backup = save_into_b2s(self.source, overlays, self.style.get(),
                                           source_uri, dots, backup=self.backup.get())
                elif self.seg_mode:
                    # SegDisplay layout: one visual per score reel, exactly
                    # as positioned on its parent art (backglass or DMD).
                    # The plugin renders the reels over the table's own art;
                    # only a hybrid file with a positioned DMD rectangle
                    # additionally exports the DMD art as PNG and leads the
                    # ScoreView section with the DMD visual.
                    nix_name = self.nix_name.get().strip()
                    validate_filename(nix_name, ".nix")
                    notice = layout_notice(self.source, nix_name)
                    if notice and not messagebox.askyesno(
                            "Check VPX compatibility", notice + "\n\nGenerate anyway?"):
                        return
                    family = classify_display_family(self.seg_reels, self.seg_family.get())
                    groups = [(target, width, height, list(parsed))
                              for _idx, target, width, height, parsed, _total
                              in self.seg_groups
                              if parsed]
                    dmd = dmd_picture = dmd_rect = None
                    if self.seg_dmd_index is not None:
                        positions = dict(self.rects_by_image)
                        if (self.current_index == self.seg_dmd_index
                                and all(var.get().strip() for var in (self.x, self.y, self.w, self.h))):
                            positions[self.current_index] = parse_rectangle_fields(
                                (self.x.get(), self.y.get(), self.w.get(), self.h.get()),
                                self.current.width, self.current.height)
                        dmd_rect = positions.get(self.seg_dmd_index)
                        if dmd_rect is not None:
                            dmd_picture = self.pictures[self.seg_dmd_index]
                            png_name = self.png_name.get().strip()
                            validate_filename(png_name, ".png")
                            dmd = (png_name, dmd_picture.width, dmd_picture.height,
                                   dmd_rect, source_uri, dots)
                            self.rects_by_image[self.seg_dmd_index] = dmd_rect
                    if dmd is not None:
                        expected = (output_state(self.source.parent / dmd[0]),
                                    output_state(self.source.parent / nix_name))
                    else:
                        expected = output_state(self.source.parent / nix_name)
                    nix, backups = save_seg_layout(
                        self.source, groups, self.style.get(), family, nix_name,
                        backup_existing=self.backup.get(),
                        expected_states=expected, dmd=dmd, dmd_picture=dmd_picture)
                    if self.current_index == self.seg_dmd_index:
                        # Show the rectangle that went into the layout.
                        rect = dmd_rect
                else:
                    rect = parse_rectangle_fields((self.x.get(), self.y.get(), self.w.get(), self.h.get()),
                                                   self.current.width, self.current.height)
                    nix_name = self.nix_name.get().strip()
                    png_name = self.png_name.get().strip()
                    validate_filename(png_name, ".png")
                    validate_filename(nix_name, ".nix")
                    notice = layout_notice(self.source, nix_name)
                    if notice and not messagebox.askyesno(
                            "Check VPX compatibility", notice + "\n\nGenerate anyway?"):
                        return
                    states = tuple(output_state(self.source.parent / name)
                                   for name in (png_name, nix_name))
                    png,nix,backups = save_outputs(self.current,self.source,rect,self.style.get(),
                                 nix_name,source_uri,dots,png_name, backup_existing=self.backup.get(),
                                 expected_states=states)
            except ValueError as exc:
                messagebox.showwarning("Check selection", str(exc))
                return
            except FileExistsError as exc:
                self.log_message("Error: " + str(exc))
                if not self.backup.get():
                    self.log_message("Make backup is off, so existing outputs are never replaced. "
                                     "Turn it on, or remove or rename the existing files.")
                self.status.set("Save stopped. See the log above.")
                return
            except Exception as exc:
                self.log_message("Error: " + str(exc))
                self.status.set("Save failed. See the log above.")
                return
            self.rect = rect
            if rect is not None:
                self.draw_box(rect)
            notify(True)
            if in_file:
                self.log_message(f"Saved the DMD overlay into {self.source.name}.")
                if backup is not None:
                    self.log_message(f"Backup: {backup.name}")
                    self.status.set(f"Saved the overlay into {self.source.name}. Backup created.")
                else:
                    self.log_message("No backup: Make backup is off.")
                    self.status.set(f"Saved the overlay into {self.source.name}. No backup.")
            elif self.seg_mode:
                if dmd is not None:
                    self.log_message("Created " + dmd[0])
                self.log_message("Created " + nix.name)
                for backup_path in backups:
                    self.log_message("Backup " + backup_path.name)
                self.log_message("Original B2S unchanged.")
                if dmd is not None:
                    self.status.set(f"Generated {dmd[0]} and {nix.name} from "
                                    f"{len(self.seg_reels)} score reel(s) plus the "
                                    "DMD art. Original B2S unchanged.")
                else:
                    self.status.set(f"Generated {nix.name} from {len(self.seg_reels)} "
                                    f"score reel(s). Original B2S unchanged.")
            else:
                for line in output_report(png, nix, backups).splitlines():
                    self.log_message(line)
                self.log_message("Original B2S unchanged.")
                self.status.set(f"Generated {png.name} and {nix.name}. Original B2S unchanged.")

    return App()


def launch_gui(initial_file: Path | None) -> None:
    create_app(initial_file).root.mainloop()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Extract embedded B2S FullDMD art and build a Nixie ScoreView layout")
    parser.add_argument("directb2s", nargs="?", type=Path, metavar="B2S-FILE",
                        help="Optional .directb2s or .B2SPro source file; otherwise opens file picker")
    parser.add_argument("--rect", nargs=4, metavar=("X","Y","W","H"), type=int,
                        help="Headless mode: generate with exact rectangle without opening GUI")
    parser.add_argument("--style", choices=STYLE_OPTIONS, default=NO_STYLE,
                        help='DMD style, or "(none)" (default) to leave it unset so the '
                             'plugins bind their automatic style')
    parser.add_argument("--image", help="Headless mode: choose embedded XML image element (default DMDImage if present)")
    parser.add_argument("--source", default=OMIT_SOURCE,
                        help="Display source: a ctrl:// URI (e.g. ctrl://PinMAME/display?id=0) or (omit) "
                             "for the plugin's automatic default display")
    parser.add_argument("--dots", nargs=2, type=int, metavar=("W","H"), default=(128,32))
    parser.add_argument("--backup-existing", action="store_true", help="Back up existing output files and replace them")
    args = parser.parse_args(argv)
    if args.rect:
        if not args.directb2s:
            parser.error("A .directb2s or .B2SPro filename is required with --rect")
        source = args.directb2s.resolve()
        if not is_b2s_file(source):
            parser.error("The source must be a .directb2s or .B2SPro file.")
        pictures = picture_candidates(source)
        selected = next((p for p in pictures if p.element_name.lower()==(args.image or "dmdimage").lower()), None)
        if selected is None:
            if args.image:
                parser.error("Image not found. Available: " + ", ".join(p.element_name for p in pictures))
            selected = pictures[0]
        png_name = suggest_png_name(source)
        nix_name = suggest_nix_name(source)
        notice = layout_notice(source, nix_name)
        if notice:
            print(notice, file=sys.stderr)
        try:
            source_uri = validate_source(args.source)
        except ValueError as exc:
            parser.error(str(exc))
        png,nix,backups = save_outputs(selected,source,tuple(args.rect),args.style,nix_name,
                            source_uri,tuple(args.dots),png_name,args.backup_existing)
        print("Source untouched:", source)
        print("Extracted image:",selected.description)
        print(output_report(png, nix, backups))
    else:
        launch_gui(args.directb2s)


if __name__ == "__main__":
    main()
