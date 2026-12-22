"""Mirror of the VPX Nixie plugin's ``.nix`` layout parser.

Faithful Python port of ``PinballPlugin::NixieFile::Parse`` from
``NixieLayoutFile.cpp`` (vpinball-main/plugins/nixie). The plugin rejects the
whole file on the first bad line and falls back to the next layout source, so
this module raises :class:`NixieFileError` on the first violation instead of
collecting warnings. Use :func:`parse_layouts` to validate generated or
hand-edited layout text exactly the way the plugin would.

Rules mirrored from the C++ parser:

- Trailing ``space/tab/CR`` is trimmed; empty lines are skipped.
- The indent unit is taken from the first non-empty line that has leading
  whitespace; every other line's leading whitespace must be a whole multiple
  of it. Indent levels may not skip a level (``expectedIndent``).
- ``#`` anywhere after the indent starts a comment line.
- A ``- Backglass`` / ``- ScoreView`` / ``- Topper`` line at indent 0 starts a
  new layout section and closes the previous one (which must have visuals).
- Fields are ``key: value``; the key is everything between the indent and the
  first colon. Unknown keys are silently ignored, as in the plugin.
- ``Width``/``Height`` (indent 1) are floats >= 1; ``Fit`` accepts only
  ``Contain``; ``Visuals`` (indent 1) opens the visual list at indent 2.
- ``- DMD`` / ``- Screen`` / ``- SegDisplay`` / ``- Picture`` live at indent 2,
  their fields at indent 3, glass children at indent 4.
- ``Rect``/``Pad`` take 4 floats, ``Size``/``Tint``/``Ambient``/``Area`` have
  fixed arities; array values use ``[a, b, ...]`` with C ``std::stof``/
  ``std::stoi`` prefix-parsing semantics (trailing junk is ignored).
- DMD/Screen require a non-negative ``Size``; SegDisplay requires at least one
  of ``XPos``/``NElements`` (``NElements`` > 0 and <= 32 =
  ``CTLPI_SEG_MAX_DISP_ELEMENTS``; both given, their lengths must agree; with
  ``NElements`` alone the offsets are auto-spaced ``w * i / n``); Picture
  requires ``Image``. ``Type:`` accepts Atari/Bally/Gottlieb/Williams (the
  plugin parses it but the current renderer never reads it back).
- Style names differ per visual type: DMD (Auto, Neon Plasma, Red/Green/Yellow
  LED, Generic Plasma/LED, Colorized), Screen (LCD, CRT), SegDisplay (Auto,
  Neon Plasma, Blue/Green VFD, Red/Green/Yellow LED, Generic Plasma/LED).
  A ``Style:`` line on a Picture is silently ignored, as in the plugin.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

__all__ = ["NixieFileError", "Layout", "Visual", "parse_layouts", "parse_layout_file"]

_TRIM = " \t\r"
_TARGETS = ("Backglass", "ScoreView", "Topper")
_MAX_SEG_ELEMENTS = 32  # CTLPI_SEG_MAX_DISP_ELEMENTS in ControllerPlugin.h

_DMD_STYLES = {"Auto": -1, "Neon Plasma": 1, "Red LED": 2, "Green LED": 3,
               "Yellow LED": 4, "Generic Plasma": 5, "Generic LED": 6,
               "Colorized": 7}
_SCREEN_STYLES = {"LCD": 1, "CRT": 2}
_SEG_STYLES = {"Auto": -1, "Neon Plasma": 0, "Blue VFD": 1, "Green VFD": 2,
               "Red LED": 3, "Green LED": 4, "Yellow LED": 5,
               "Generic Plasma": 6, "Generic LED": 7}
_SEG_FAMILIES = ("Atari", "Bally", "Gottlieb", "Williams")

# std::stof/stoi accept leading whitespace and a numeric prefix, ignoring
# trailing junk; they throw only when no conversion at all is possible.
_FLOAT_RE = re.compile(r"\s*[+-]?(?:inf|nan|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)",
                       re.IGNORECASE)
_INT_RE = re.compile(r"\s*[+-]?\d+")


class NixieFileError(Exception):
    """A layout file (or text) that the plugin's parser would reject."""

    def __init__(self, message: str, line: int | None = None):
        super().__init__(message)
        self.line = line


@dataclass
class Visual:
    """One ``- DMD``/``- Screen``/``- SegDisplay``/``- Picture`` entry."""
    type: str
    x: float = 0.0
    y: float = 0.0
    w: float = 0.0
    h: float = 0.0
    src: str | None = None            # Src (displays) or Image path (Picture)
    size: tuple[int, int] | None = None  # Size: [w, h], DMD/Screen only
    n_elements: int | None = None     # NElements: (None until finalized)
    x_offsets: list[float] = field(default_factory=list)  # XPos:
    live_style: int | None = None     # resolved Style name -> plugin style id
    seg_family: str = "Generic"       # Type: hint (parsed, renderer-unused)
    glass_style: str = ""             # raw value of the Glass: line
    glass_roughness: float | None = None
    glass_image: str | None = None
    glass_area: list[float] | None = None
    glass_ambient: list[float] | None = None
    glass_tint: list[float] | None = None
    glass_pad: list[float] | None = None
    tint: list[float] | None = None


@dataclass
class Layout:
    """One ``- Target`` section: an ancillary-window display layout."""
    window: str
    width: float | None = None
    height: float | None = None
    fit: str = "Contain"
    visuals: list[Visual] = field(default_factory=list)


def _fail(message: str, line: int | None = None) -> None:
    raise NixieFileError(message, line)


def _stof(value: str) -> float | None:
    match = _FLOAT_RE.match(value)
    return float(match.group()) if match else None


def _stoi(value: str) -> int | None:
    match = _INT_RE.match(value)
    return int(match.group()) if match else None


def _parse_array(value: str) -> list[float] | None:
    """Mirror of the parser's parseArray lambda; None on any failure.

    Returns None when there is no ``[``, when a token is not convertible, or
    when the array is not closed with ``]`` before a newline/end-of-value.
    """
    pos = value.find("[")
    if pos < 0:
        return None
    result = []
    while True:
        stop = -1
        for i in range(pos + 1, len(value)):
            if value[i] in "],":
                stop = i
                break
        if stop < 0:
            return None
        token = value[pos + 1:stop]
        number = _stof(token)
        if number is None:
            return None
        result.append(number)
        if value[stop] == "]":
            return result
        pos = stop


def _end_layout(source: str, visuals: list[Visual]) -> None:
    """Mirror of the endLayout lambda: finalize and validate one section."""
    if not visuals:
        _fail(f"Layout section without visuals in Nixie file {source}")
    for visual in visuals:
        pad = visual.glass_pad
        if pad and any(pad):
            display_w = visual.w - pad[0] - pad[2]
            display_h = visual.h - pad[1] - pad[3]
            if display_w <= 0.0 or display_h <= 0.0:
                _fail(f"Pad leaves no display area in Nixie file {source}")
            visual.glass_pad = [pad[0] / display_w, pad[1] / display_h,
                                pad[2] / display_w, pad[3] / display_h]
        if visual.type in ("DMD", "Screen"):
            if visual.size is None or visual.size[0] < 0 or visual.size[1] < 0:
                _fail(f"{visual.type} display needs Size to be defined "
                      f"in Nixie file {source}")
        elif visual.type == "SegDisplay":
            if visual.n_elements is None:
                visual.n_elements = len(visual.x_offsets)
            if visual.n_elements == 0:
                _fail("Segment display needs at least one of XPos/NElements "
                      f"to be defined in Nixie file {source}")
            if not visual.x_offsets:
                visual.x_offsets = [visual.w * i / visual.n_elements
                                    for i in range(visual.n_elements)]
        elif visual.type == "Picture":
            if not visual.src:
                _fail(f"Picture visual needs Image to be defined in Nixie file {source}")


def parse_layouts(text: str, source: str = "<text>") -> list[Layout]:
    """Parse ``.nix`` layout text; raise :class:`NixieFileError` on any violation."""
    layouts: list[Layout] = []
    layout: Layout | None = None
    visuals: list[Visual] = []
    visual: Visual | None = None
    has_section = False
    indent_size = 0
    expected_indent = 0

    lines = text.split("\n")
    for line_index, raw in enumerate(lines, 1):
        line = raw.rstrip(_TRIM)
        if not line:
            continue
        after_indent = len(line) - len(line.lstrip(_TRIM))
        if indent_size == 0 and after_indent != 0:
            indent_size = after_indent
        if indent_size != 0 and (after_indent % indent_size) != 0:
            _fail(f"Invalid indentation at line {line_index} in Nixie file {source}",
                  line_index)
        indent = 0 if indent_size == 0 else after_indent // indent_size
        if indent > expected_indent:
            _fail(f"Invalid indentation ({indent} while expecting {expected_indent} "
                  f"at line {line_index}) in Nixie file {source}", line_index)
        if indent < expected_indent:
            if indent <= 2:
                visual = None
            expected_indent = indent
        if line[after_indent] == "#":
            continue

        # A '- <target>' line at indent 0 starts a new layout section.
        if indent == 0 and line[after_indent] == "-":
            if has_section:
                _end_layout(source, visuals)
                layouts.append(layout)
            layout = Layout(window="")
            visuals = layout.visuals  # append straight into the layout
            visual = None
            target = line[after_indent + 1:].lstrip(_TRIM)
            if target not in _TARGETS:
                _fail(f"Unknown target display '{target}' at line {line_index} "
                      f"in Nixie file {source}", line_index)
            layout.window = target
            has_section = True
            expected_indent = 1
            continue

        colon = line.find(":")
        if colon < 0:
            _fail(f"Field is missing ':' separator at line {line_index} "
                  f"in Nixie file {source}", line_index)
        if colon == after_indent:
            _fail(f"Field is missing a key before ':' separator at line {line_index} "
                  f"in Nixie file {source}", line_index)
        key = line[after_indent:colon]
        value = line[colon + 1:].lstrip(_TRIM)
        number: float | None

        if key == "Width":
            if not (indent == 1 and (number := _stof(value)) is not None and number >= 1.0):
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            layout.width = number
        elif key == "Height":
            if not (indent == 1 and (number := _stof(value)) is not None and number >= 1.0):
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            layout.height = number
        elif key == "Fit":
            if indent != 1 or value != "Contain":
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            layout.fit = "Contain"
        elif key == "Visuals":
            if indent != 1:
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            expected_indent = 2
        elif key in ("- DMD", "- Screen", "- SegDisplay", "- Picture"):
            if indent != 2:
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            expected_indent = 3
            visual = Visual(type=key[2:])
            if key == "- DMD":
                visual.src = "ctrl://default/display"
                visual.live_style = -1  # Auto
            elif key == "- Screen":
                visual.src = "ctrl://default/display"
                visual.live_style = 1   # LCD
            elif key == "- SegDisplay":
                visual.live_style = -1
            visuals.append(visual)
        elif key == "Rect":
            if indent != 3 or visual is None:
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            rect = _parse_array(value)
            if rect is None or len(rect) != 4:
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            visual.x, visual.y, visual.w, visual.h = rect
        elif key == "Pad":
            if indent != 3 or visual is None:
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            pad = _parse_array(value)
            if pad is None or len(pad) != 4 or pad[0] < 0 or pad[1] < 0 \
                    or pad[2] < 0 or pad[3] < 0:
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            visual.glass_pad = list(pad)
        elif key == "Style":
            if indent != 3 or visual is None:
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            if visual.type == "DMD":
                if value not in _DMD_STYLES:
                    _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
                visual.live_style = _DMD_STYLES[value]
            elif visual.type == "Screen":
                if value not in _SCREEN_STYLES:
                    _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
                visual.live_style = _SCREEN_STYLES[value]
            elif visual.type == "SegDisplay":
                if value not in _SEG_STYLES:
                    _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
                visual.live_style = _SEG_STYLES[value]
            # A Style on a Picture is silently ignored, as in the plugin.
        elif key == "Src":
            if indent != 3 or visual is None or visual.type == "Picture":
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            visual.src = value
        elif key == "Size":
            if indent != 3 or visual is None or visual.type not in ("DMD", "Screen"):
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            size = _parse_array(value)
            if size is None or len(size) != 2:
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            visual.size = (int(size[0]), int(size[1]))  # C++ casts float -> int
        elif key == "Type":
            if indent != 3 or visual is None or visual.type != "SegDisplay":
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            if value not in _SEG_FAMILIES:
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            visual.seg_family = value
        elif key == "XPos":
            if indent != 3 or visual is None or visual.type != "SegDisplay":
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            offsets = _parse_array(value)
            if offsets is None or not offsets or len(offsets) > _MAX_SEG_ELEMENTS \
                    or (visual.n_elements is not None and len(offsets) != visual.n_elements):
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            visual.x_offsets = offsets
        elif key == "NElements":
            count = _stoi(value) if indent == 3 and visual is not None \
                and visual.type == "SegDisplay" else None
            if count is None:
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            if not (0 < count <= _MAX_SEG_ELEMENTS):
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            if visual.x_offsets and len(visual.x_offsets) != count:
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            visual.n_elements = count
        elif key == "Glass":
            if indent != 3 or visual is None:
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            expected_indent = 4
            visual.glass_style = value
        elif key == "Tint":
            if indent not in (3, 4) or visual is None:
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            tint = _parse_array(value)
            if tint is None or len(tint) != 3:
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            if indent == 3:
                visual.tint = list(tint)  # emitter/image tint
            else:
                visual.glass_tint = list(tint)
        elif key == "Roughness":
            if indent != 4 or visual is None:
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            roughness = _stof(value)
            if roughness is None:
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            visual.glass_roughness = roughness
        elif key == "Image":
            if indent not in (3, 4) or visual is None:
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            if indent == 3:
                if visual.type != "Picture":
                    _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
                visual.src = value
            else:
                visual.glass_image = value
        elif key == "Area":
            if indent != 4 or visual is None:
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            area = _parse_array(value)
            if area is None or len(area) != 4:
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            visual.glass_area = list(area)
        elif key == "Ambient":
            if indent != 4 or visual is None:
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            ambient = _parse_array(value)
            if ambient is None or len(ambient) != 3:
                _fail(f"Invalid field '{key}: {value}' at line {line_index}", line_index)
            visual.glass_ambient = list(ambient)
        # Unknown keys are ignored, exactly like the plugin's if/else chain.

    if has_section:
        _end_layout(source, visuals)
        layouts.append(layout)
    if not layouts:
        _fail(f"No layout section in Nixie file {source}")
    return layouts


def parse_layout_file(path) -> list[Layout]:
    """Read a ``.nix`` file and parse it; errors name the file path."""
    from pathlib import Path
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise NixieFileError(f"Failed to open Nixie file {path}: {exc}") from exc
    return parse_layouts(text, source=str(path))