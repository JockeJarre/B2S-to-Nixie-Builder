B2S to Nixie FullDMD Layout Builder 1.1.0
========================================

Create a static FullDMD background and a Nixie ScoreView layout with a
live display over it. The builder reads the .directb2s or .B2SPro without
changing it. An opt-in mode can write the DMD overlay into the B2S file
itself, after a verified backup.

Quick start
-----------

1. Extract all three release files into one folder. Double-click
   Launch-B2S-to-Nixie.bat. You need Python 3 with Tkinter and Pillow.
   If Pillow is missing, the launcher tries to install it with pip.
2. Open the table's .directb2s or .B2SPro. Check the Embedded image list.
   DMDImage is preferred. Some files only contain a backglass or a
   thumbnail.
3. Review the green rectangle. Auto-detect looks for dark horizontal
   openings with consistent edges on all four sides. It can find an
   opening connected to dark artwork and accepts ratios other than 4:1.
   Decorative panels can look similar. Check the result before exporting.
4. Use Next candidate to cycle through suggestions or Auto-detect DMD to
   scan again. If no opening is found, drag across the preview or type
   X, Y, W and H and click Apply typed rectangle. Uncheck Lock drag
   selection to 4:1 for freehand proportions. The lock only affects drags.
5. Choose the DMD style, the display source and both output names. The
   display source pulldown defaults to (omit), which lets VPX bind the
   table's default display. It also lists the standard controller URIs
   (default, VPMU, Serum, PinMAME, FlexDMD, segment) and accepts custom
   ctrl:// URIs. Scroll the settings panel to reach the remaining fields
   on smaller screens.
6. Choose the output mode in the bottom bar: PNG + .nix or Save into B2S
   file (see below). The Make backup checkbox next to the generate button
   (on by default) decides whether existing outputs are backed up before
   replacement. Then click Generate PNG + .nix or Save into B2S file; the
   log strip above the bottom bar records every result. In PNG + .nix mode
   both files go beside the selected backglass.
   A chime plays when generation finishes. Opening, detecting and editing
   in the GUI do not write any output. Close the active table before
   replacing its files.

Batch processing
----------------

1. Click Batch Processing in the main toolbar. Use Add Folder once for each
   folder you want. To scan a parent Tables directory, select Include
   subfolders. Remove takes selected folders out of the list only.
2. Click Scan. The scan is read-only. Overlapping selections are visited
   once. The scan skips nested links and junctions on supported Windows
   versions. Malformed or unsupported backglasses get a reason in the list.
3. Check each status. Scroll sideways for more columns. Click any column
   heading to sort the list by it; click the same heading again to
   reverse the order. Select a row for the complete source path, proposed
   output names and any explanation.

   Ready          One suitable DMD image and one strong opening.
   Needs Review   Uncertain art, unusual dimensions, weak or multiple
                  openings, or possible layout or output name conflicts.
   Skipped        No DMD artwork, unreadable input, or an existing output
                  with replacement turned off.

   Automatic generation requires one DMDImage or DMDOffImage at least
   320 x 180 pixels, with width / height between 1.25 and 2.4. Standard
   BackglassImage and thumbnails never qualify. The opening score must be
   at least 85%. This is a ranking of visual features, not a probability.
   X, Y, W and H are in original image pixels. Review even a high score
   when the art contains decorative panels.

4. Double-click a row or choose Open in Editor to inspect or correct the
   selection in the single-file editor. Choose the artwork and rectangle
   and generate there if appropriate. Reopen Batch Processing to return
   to the list. Manual changes are not applied to other tables. A file
   opened for manual correction stays out of automatic generation for
   this scan. Finish any unsaved edits before opening another table.
5. Check the shared style, display source and dot dimensions. A batch uses one
   set of options for all Ready items. Group tables needing other controller
   settings separately. Automatic detection cannot verify the ROM, controller
   or actual ScoreView ownership.
6. If either output exists, the pair is skipped by default. To replace
   eligible outputs, check Replace existing outputs with backups. Review
   the newly Ready rows and the Existing column. Click Generate Ready
   Items and confirm the number of tables and replacements. No other
   rows are generated. The builder checks the source and output state
   again. Changed items require a new scan. Each existing output gets
   a timestamped backup verified by SHA-256 before the pair is written.
7. Choose the output mode before generating: PNG + .nix, or Save into B2S
   file. In-file mode skips files that already contain authored Displays
   entries and backs every file up before writing. A chime plays when the
   run finishes.
8. Cancel stops after the current file. Completed outputs remain in place.
   A cancelled scan must be repeated before generating. The final summary
   counts generated, saved, skipped, failed and review-required rows. Select a row
   for backup names or errors. Rescan before starting another batch.

Save into the B2S file
----------------------

Select Save into B2S file in the bottom bar (editor or batch) to write the
DMD overlay into the backglass itself instead of creating sidecar files.
This is the only mode that changes the original. In the editor, saving no
longer asks first: it records what happened in the log strip above the
bottom bar and plays the completion chime. Batch still asks once before
it starts.

- Only the Displays section is rewritten. Every other byte, including the
  embedded base64 artwork, stays untouched, and the file's encoding
  (UTF-8 or UTF-16) is preserved.
- With Make backup on (the default), a SHA-256-verified backup such as
  Table.directb2s.bak-20261221-153000-123456 is created before the file
  is replaced. To undo, copy the backup back under its original name.
  With Make backup off the file is replaced directly — keep your own
  copies if you need them.
- If the file already defines a DMD overlay, the editor loads its
  rectangle, style, dots and source as the starting point. Auto-detect
  still works.
- DMD art and backglass art can carry overlays at the same time. The
  editor remembers the position of every image you placed, switching
  images restores it, and saving writes one DMD record per positioned
  image (ScoreView on DMD art, Backglass on backglass art).
- The DMD and Backglass buttons above the image list jump to that
  artwork; a kind the file lacks stays greyed out. The backglass art is
  shown first when present. The dropdown still lists every image.
- The B2S-Pro plugin itself refuses to write into .B2SPro files. This
  builder saves into both .directb2s and .B2SPro files.

Position and size
-----------------

The entire image is centered and scaled proportionally. Empty margins
are normal. The PNG keeps the source resolution. All coordinates use
original image pixels measured from the upper left.

Click the preview to return keyboard focus after editing a field. A
magnifier window is docked in the bottom-right corner of the window
and shows the pixels around the cursor at 4x, so the exact position
stays visible; the Show magnifier checkbox turns it off. The Weird
colors (dark boost) checkbox smooths the tones and false-colours them
so near-identical dark tones become completely different colours
without noisy regions turning into rainbow static; it changes the view
only, never the coordinates or the PNG.

  Arrows                Move by 1 pixel
  Shift + arrows        Move by 10 pixels
  + / -  (or numpad)    Grow / shrink by 1 pixel, both edges
  Shift + + / -         Change the width by 1 pixel
  Ctrl + + / -          Change the height by 1 pixel
  Ctrl + Left / Right   Reduce / increase width by 1 pixel
  Ctrl + Up / Down      Reduce / increase height by 1 pixel
  Ctrl + Shift + arrows Resize by 10 pixels

Resizing keeps X and Y fixed. All rectangles must fit within the image
and be at least 4 x 4 pixels. Arrow and + / - keys keep their normal
behavior in text fields. The same shortcuts work on drawn and detected
selections.

File names and backups
----------------------

For AC-DC LUCI Premium (Stern 2013).directb2s the defaults are

  ACDC_LUCI_Premium_2013_FullDMD-Nixie.png
  AC-DC LUCI Premium (Stern 2013).nix

The PNG name uses underscores for spaces and removes punctuation.
Common manufacturer tags such as (Stern 2013) contribute just the year.
You can edit the name using letters, digits, underscores and hyphens.
The Picture section uses an unquoted relative image path.

  Image: ./ACDC_LUCI_Premium_2013_FullDMD-Nixie.png

The .nix keeps the backglass base name. Prefer a stable name shared with
the table folder. The builder does not append a VPX release or revision.
In VPX 10.9 build 7328 an exact .vpx-name ScoreView layout takes priority
over the folder layout. A folder layout can affect multiple versions.
If neither name matches, check the warning and edit the layout name as
needed. Check for shared PNG names before replacing an existing image.

The GUI does not ask before replacing files. The Make backup checkbox in
the bottom bar (on by default) decides: with it on, each existing output
is backed up first with a suffix such as .bak-20261214-153000-123456;
with it off, existing outputs are never replaced and the log strip above
the bottom bar says why. The log lists created files, replacements and
backups. To undo, set aside the generated files and copy each matching
backup back to its original name, removing the .bak-... suffix. Keep the
PNG and .nix from the same generation together.

Nixie compatibility
-------------------

Defaults are style (none), display source (omit) and 128 x 32 dots.
(none) leaves the style unset: the layout carries no active Style line
and a saved B2S record no Style attribute, so the plugins apply their
own automatic style. With (omit) the layout carries no Src line and
Nixie binds the table's automatic default display. Any other selection
— a standard URI such as Src: ctrl://PinMAME/display?id=0 or a custom
ctrl:// URI — is written verbatim. Check the controller and dimensions
for unusual tables. The six supported styles are Neon Plasma, Red LED,
Green LED, Yellow LED, Generic Plasma and Generic LED; when one is
picked, exactly one is active. Legacy VPX remains a commented reference
only because VPX 10.9 build 7328 rejects it as an active style. It is
unavailable in the GUI and command line.

The PNG captures static art only. Dynamic bulbs and animations remain
in the original B2S file. Nixie needs to be enabled and own ScoreView
for the layout to appear. The builder does not change VPX settings,
renderer priority or plugins. Only the opt-in Save into B2S file mode
modifies the table file itself.

Command line
------------

  py -3 b2s_to_nixie.py --help
  py -3 b2s_to_nixie.py "C:\Tables\Example\Example.directb2s" --rect 160 628 1600 400

Supplying --rect writes the output directly using the given coordinates.
Existing outputs are refused unless you add --backup-existing. Use --image
to select an embedded image by XML element name. The optional --source,
--style and --dots arguments override the defaults. --source takes a
ctrl:// URI (for example ctrl://PinMAME/display?id=0) or (omit) for the
plugin's automatic default display.
