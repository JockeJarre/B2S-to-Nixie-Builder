# Change history

[Home](../README.md) · [Releases](https://github.com/RedboneLabs/B2S-to-Nixie-Builder/releases)

## Unreleased

- Accept `.B2SPro` files in addition to `.directb2s`; both carry the same `DirectB2SData` XML.
- Added an optional **Save into B2S file** mode to the editor and batch. It rewrites only the `<Displays>` section, preserves every other byte and the file’s encoding, and installs a SHA-256-verified timestamped backup before replacing the file. Batch skips files whose `<Displays>` section already carries entries.
- Replaced the numeric PinMAME display ID with a **Display source** pulldown. It offers the standard controller URIs (default, VPMU, Serum, PinMAME, FlexDMD, segment), accepts custom `ctrl://` URIs, and defaults to `(omit)` so the plugins bind the automatic display.
- Changed the default DMD style to **(none)**: saved B2S records carry no `Style` attribute and Nixie layouts no active `Style:` line, so the plugins apply their own automatic style. All six supported styles remain selectable.
- The editor loads an existing `<DMD>` overlay — rectangle, style, dots and source — as its starting point; auto-detect still works.
- The editor can now position DMD art and backglass art at the same time: every image remembers its own rectangle, switching images restores it instead of clearing it, and saving into the file writes one `<DMD>` record per positioned image (ScoreView on DMD art, Backglass on backglass art). Files that already carry several records are restored on load.
- Switching embedded images is easier: **DMD** and **Backglass** buttons above the image list jump to that artwork (a kind the file lacks stays greyed out), and the backglass art is now shown first when the file contains one.
- The batch list can be sorted by any column: clicking a heading sorts it, clicking the same heading again reverses the order, and the active heading shows the direction. Rows keep their scan-order identity, so selection, editing and generation are unaffected.
- A magnifier window (4×) is now docked in the bottom-right corner of the editor window and magnifies the artwork around the cursor so the position can be aligned pixel by pixel; the **Show magnifier** checkbox turns it off.
- The **Weird colors (dark boost)** checkbox false-colours the preview and the magnifier — the tones are first smoothed with a median filter so compression noise and dither collapse, then grouped into flat bands (identical colours stay identical) and each band is painted as a saturated colour — so neighbouring tones become completely different colours and the DMD opening stands out against art where everything looks alike, without noisy regions turning into rainbow static; it never changes the saved rectangles or the exported PNG.
- The selection can now be resized with **+** / **−** (main row or numpad) in 1-pixel steps: bare keys grow or shrink both edges from the top left, **Shift** + / − changes only the width and **Ctrl** + / − only the height. Ctrl + arrows still resize a single edge.
- Added an audible completion chime for batch runs and editor exports/saves.
- The editor no longer shows confirmation or result dialogs when saving. A log strip above the bottom bar records every outcome, and a new **Make backup** checkbox (on by default) decides whether existing outputs are backed up before replacement. With it off, existing outputs are never replaced.

## v1.1.0

First public GitHub release.

- Added optional batch processing with multiple folders, recursive discovery and duplicate avoidance.
- Added a read-only preview showing detected artwork, opening coordinates, confidence, output names and existing files.
- Classified results as Ready, Needs Review or Skipped. Ambiguous cases can be opened in the single-file editor.
- Added generation for Ready items, cancellation between files and a summary of outcomes.
- Protected existing pairs by default in batch mode. Approved replacements use verified timestamped backups. Changed previews require another review.
- Removed Legacy VPX from selectable styles because VPX 10.9 build 7328 rejects it. Retained it as a commented reference. Neon Plasma remains the default among six supported styles.

## v1.0.4

Earlier local release.

- Added space-free PNG names and unquoted relative picture references. Layout names default to the backglass base name.
- Preserved image proportions in the resizable preview and mapped mouse selections to original pixels.
- Added keyboard resizing with Ctrl and ten-pixel adjustments with Shift.
- Improved detection for openings connected to surrounding dark artwork.
- Added compatibility warnings, including a warning for Legacy VPX, and clearer backup reporting.

## v1.0.3

Earlier local release. Its packaged documentation records automatic detection on image selection, alternative candidates, manual rescanning and one- or ten-pixel keyboard movement.

The earlier entries describe the available local packages. No release dates or additional historical tags are inferred.
