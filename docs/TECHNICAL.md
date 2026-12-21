# Technical notes

[Home](../README.md) · [User guide](USER_GUIDE.md) · [Builder source](../b2s_to_nixie.py)

## Why the layout contains both visuals

Our first experiments used an existing B2S FullDMD panel and a live PinMAME DMD. Resizing the VPX score output moved or scaled the entire presentation. A separate window introduced stacking and opaque background problems. The working solution placed both visuals in the same Nixie layout, so changing the DMD rectangle left the background alone.

In the VPX 10.9 build 7328 source, VPX collects renderers **per output**. It sorts by descending priority, keeping registration order on ties, then stops at the first renderer reporting success for that frame. A transparent area in one renderer does not cause VPX to fill it with the next renderer’s picture. Backglass and ScoreView are separate outputs. B2S can supply the backglass while Nixie supplies ScoreView.

- [Renderer collection and ordering](https://github.com/vpinball/vpinball/blob/01908a0fbcfed59c40bb37f69bade2c36c857fe0/src/core/player.cpp#L2285-L2305)
- [First successful renderer](https://github.com/vpinball/vpinball/blob/01908a0fbcfed59c40bb37f69bade2c36c857fe0/src/renderer/Renderer.cpp#L2331-L2336)

### Choosing between Nixie and native B2S

| Approach | Where the presentation lives | When it helps |
| --- | --- | --- |
| Builder with Nixie | A separate PNG and `.nix` combining the picture and live scores | Keep a backglass unchanged, compare layouts or reuse the workflow across a collection |
| Native B2S overlay | A controller display saved in the backglass definition | Keep the panel and its supported dynamic B2S elements in one renderer |

The project team successfully tested the native overlay in the VPX 10.9 B2S editor. It can avoid a separate artwork copy and retain B2S-driven visual changes. Saving the overlay writes the `.directb2s` or `.B2SPro` definition. The [B2S save code](https://github.com/vpinball/vpinball/blob/01908a0fbcfed59c40bb37f69bade2c36c857fe0/plugins/b2s/B2SServer.cpp#L147-L181) records the target and placement. The builder’s opt-in **Save into B2S file** mode performs the same write surgically — only the `<Displays>` section changes, after a verified backup — while its default mode never touches the source.

The builder automates extraction, measurement and layout writing. It leaves renderer selection, monitor placement and controller setup to VPX. Exporting one picture cannot reproduce lamp states, illumination changes or animations.

## From XML to artwork

`image_nodes` opens the source in binary read mode and feeds 256 KiB chunks to an XML parser. It checks the `DirectB2SData` root and direct `Images` section, ignoring XML namespace prefixes. It builds an in-memory tree. `.B2SPro` files carry the same structure and are accepted everywhere a `.directb2s` is. Batch inspection hashes the same input bytes with SHA-256.

`picture_candidates` reads image fields from `Value`, `Image` or sufficiently long element text. It strips whitespace and an optional data URI prefix, then strictly decodes Base64. Pillow loads the image and converts it to RGB or RGBA depending on its bands. Images below 16 pixels on either axis are rejected.

The editor prefers `DMDImage`, then `DMDOffImage`, other DMD image fields, `BackglassImage` and remaining image fields. Larger pixel area breaks ties within each group. The selected picture is saved as a new PNG at native dimensions. Encoding and metadata can differ from the embedded file. No preview pixels or outlines are exported.

## Opening detection

A dark opening can connect to dark artwork elsewhere. Treating that entire connected region as a single box can hide a well-defined scoring panel. The detector instead measures horizontal and vertical bands.

1. Downsample proportionally to at most 640 pixels on the long side. Composite alpha over white for detection. Use the brightest RGB channel and a 3 × 3 median filter so saturated colors and isolated noise interfere less.
2. Build dark masks at levels 8, 24, 48 and 76. Sample long horizontal runs, then measure row and column coverage through the interior. This tolerates some corner decoration and connections to the surrounding art.
3. Reject edge-touching, tiny, oversized, noisy or poorly framed candidates. Accepted aspect ratios range from 1.35 to 12. A candidate needs at least 94% dark pixels at its threshold.
4. Score surviving panels. A 4:1 shape is preferred, but other ratios can qualify.

| Component | Weight |
| --- | ---: |
| Continuity of the surrounding frame | 31% |
| Darkness of the interior | 18% |
| Area relative to the artwork | 16% |
| Fraction of dark pixels | 14% |
| Closeness to 4:1 | 13% |
| Horizontal centering | 8% |

The editor retains candidates scoring at least 0.72. Bounds are mapped back to native pixels, with a small inset when trim intrudes. Candidates are ranked and near-duplicates suppressed at 0.65 intersection over union. Up to five distinct suggestions remain.

**Batch mode requires an unrounded score of at least 0.85 (85%).** This is heuristic visual confidence, not a statistical probability of exact placement. A decorative black panel can score very highly. The editor’s percentage labeled *dark* reports density alone.

## Preview coordinates

The canvas reserves 12 pixels of total padding per axis. For artwork `W × H` and usable space `cw × ch`, the scale is `min(cw / W, ch / H)`. The displayed width `sw` and height `sh` are rounded to whole pixels. The image is centered at offset `(ox, oy)`.

```text
x = round(clamp(pointer_x - ox, 0, sw) * W / sw)
y = round(clamp(pointer_y - oy, 0, sh) * H / sh)
```

The inverse mapping uses the actual rounded bitmap size on each axis. Drags beginning in the margins are ignored. A rectangle must have integer coordinates, dimensions of at least 4 × 4, and edges inside the source. Keyboard movement clamps the origin. Keyboard resizing keeps that origin fixed.

## Generated layout

This is the output produced by the editor for the [adjusted Orbit Run example](USER_GUIDE.md#fine-tune-with-the-keyboard).

```text
- ScoreView
    Width: 1920
    Height: 1080
    Fit: Contain

    Visuals:
        - Picture:
            Rect: [0,0,1920,1080]
            Image: ./Orbit_Run_2026_FullDMD-Nixie.png

        - DMD:
            Rect: [182,596,1556,389]
            # Style: Legacy VPX (unsupported in VPX 10.9 build 7328)
            # Uncomment one supported Style at a time.
            # Style: Neon Plasma
            # Style: Red LED
            # Style: Green LED
            # Style: Yellow LED
            # Style: Generic Plasma
            # Style: Generic LED
            Size: [128,32]
```

`Fit: Contain` preserves the artwork proportions. The first visual fills the layout. The second visual draws its 128 × 32 dots inside a 1556 × 389 rectangle. The **Display source** pulldown chooses the controller feed. The default `(omit)` writes no `Src` line, and Nixie then binds its automatic default display; any other selection — a standard URI such as `ctrl://PinMAME/display?id=0` or a custom `ctrl://` URI — is written verbatim. Dot dimensions are user settings. The builder does not inspect a ROM to discover them.

The picture uses a literal unquoted `Image` path relative to the layout. The controller uses `Src` when a source is selected. By default no style is set — every `Style:` line above stays commented — so the plugins apply their own automatic style (build 7328 renders a DMD visual without `Style:` as Neon Plasma; newer builds treat it as Auto). When a style is chosen, exactly one supported style is active. The [build 7328 style parser](https://github.com/vpinball/vpinball/blob/01908a0fbcfed59c40bb37f69bade2c36c857fe0/plugins/nixie/NixieLayoutFile.cpp#L342-L363) accepts the six selectable names above and rejects an active `Legacy VPX`. Saved B2S records follow the plugin's `WriteDisplays`: no `Style` attribute for the unset default, one attribute when a style is chosen.

### Naming and lookup order

The permanent default is the original backglass stem plus `.nix`. The builder never appends a release number from a `.vpx` filename. A version already in the backglass name stays there. Prefer a stable backglass name that matches the table folder. Check warnings if the folder contains multiple table versions.

[Build 7328 Nixie lookup](https://github.com/vpinball/vpinball/blob/01908a0fbcfed59c40bb37f69bade2c36c857fe0/plugins/nixie/NixiePlugin.cpp#L59-L114) stops at the first source supplying a layout for the requested window, in this order.

1. The played `.vpx` filename with its extension replaced by `.nix`.
2. The containing folder’s name plus `.nix`, in that folder.
3. The configured custom layout directory, if any.
4. Nixie’s bundled layouts.

For example, `Orbit Run (2026) v2.vpx` in a folder named `Orbit Run (2026)` can use `Orbit Run (2026).nix`. A ScoreView section in `Orbit Run (2026) v2.nix` takes precedence. The builder checks filenames and warns about likely conflicts. It does not parse every competing layout or merge sections on replacement.

For PNGs, `suggest_png_name` preserves the year in recognized parenthesized manufacturer/year tags, normalizes Unicode with NFKD, removes punctuation and collapses spaces and underscores. It uses `Table` for an empty result and appends `_FullDMD-Nixie.png`. The editor accepts letters, digits, underscores and hyphens before the PNG extension. Distinct titles can sanitize to the same filename.

## Batch decisions

Scanning and generation run on a worker thread. A queue passes progress and results to Tk. Overlapping folders and files are deduplicated by filesystem identity where available. Preview rows keep metadata and a fingerprint so images need not remain in memory across the collection.

- Only DMD-tagged image fields are inspected for automatic selection. A standard backglass alone is skipped.
- Ready requires a single recognized `DMDImage` or `DMDOffImage`, at least 320 × 180, with a width-to-height ratio from 1.25 to 2.4. Multiple DMD fields, uncertain image types, missing or competing openings, low scores and layout warnings require review.
- A shared proposed output path in the scan holds otherwise eligible rows for review. Existing output pairs, including partial pairs, are skipped by default.
- Before writing, generation repeats inspection and compares the result, including the source fingerprint and output metadata, with the preview. Changed inputs require a new scan. An interrupted scan cannot authorize generation. Cancellation during generation is checked between items.

## File integrity

The writer restricts output names to sibling PNG and Nixie files. It rejects unsafe paths, symbolic links and shared hard-linked outputs. Scanning and editing never invoke the writer. The command-line `--rect` option explicitly requests generation.

For approved replacements, the writer exclusively creates timestamped backups, flushes them and compares SHA-256 digests against the originals. It stages both new files in the destination folder and rechecks output state before installation. If the second installation fails, it attempts to undo its own PNG change. The two-file operation is not an atomic filesystem transaction. Keep backups until you verify playback.

The opt-in **Save into B2S file** mode modifies the source on purpose. It decodes the document while remembering its encoding (UTF-8 with or without BOM, UTF-16), then replaces only the `<DMD>` children of `<Displays>` with a targeted text rewrite — no XML re-serialization — so the embedded base64 artwork and every other byte stay byte-identical. The result is validated with an XML parse before a SHA-256-verified timestamped backup is installed via a temp file and rename. Non-UTF-8 documents are refused for in-file writes; batch preview still works. Batch skips files whose `<Displays>` section already carries entries. The B2S-Pro plugin itself refuses to write into `.B2SPro` files; this builder saves into both extensions.

Outside that opt-in mode there are no changes to VPX configuration, plugin binaries, ROMs, scripts or the source backglass.
