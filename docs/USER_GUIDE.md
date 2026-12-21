# User guide

[Home](../README.md) · [Troubleshooting](TROUBLESHOOTING.md) · [Technical notes](TECHNICAL.md)

This walkthrough follows **Orbit Run**, a synthetic example made for the screenshots. Use a backglass from a table you own. No sample table, commercial art or ROM is included.

## Install on Windows

1. Install [Python 3](https://www.python.org/downloads/windows/) with Tkinter and pip. Python 3.13 is the tested interpreter.
2. On the [v1.1.0 release page](https://github.com/RedboneLabs/B2S-to-Nixie-Builder/releases/tag/v1.1.0), expand **Assets** and download `B2S-to-Nixie-Builder-v1.1.0.zip`. The source code archives are for developers.
3. Right-click the ZIP and choose **Extract All**. Keep `b2s_to_nixie.py`, `Launch-B2S-to-Nixie.bat` and `B2S-to-Nixie-README.txt` together in a folder you can write to.
4. Double-click **Launch-B2S-to-Nixie.bat**. The first launch may need internet access for Pillow. Wait for the editor to appear. [If it does not open](TROUBLESHOOTING.md#the-builder-will-not-start)

To verify the download, open PowerShell in the download folder and run the following command. Compare the resulting hash with the release notes.

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath .\B2S-to-Nixie-Builder-v1.1.0.zip
```

## Choose the artwork

Close the table before replacing any files. Click **Open B2S file…** and choose the `.directb2s` or `.B2SPro` backglass in the table folder. Both extensions carry the same XML structure. Opening the file, selecting another image and moving the rectangle leave the folder untouched.

![Orbit Run with DMDImage selected and the automatic green rectangle](images/editor.png)

1. Look at the **Embedded image** list. In the example, `DMDImage` is 1920 × 1080. This is the artwork resolution.
2. Check that the picture is the intended score panel. A tall `BackglassImage` is usually for the backglass screen. A thumbnail will look blurry. A file may contain no separate FullDMD artwork.
3. The **DMD** and **Backglass** buttons above the list jump straight to that artwork; a kind the file does not contain stays greyed out. The backglass art is shown first when the file has one, since that is the view you position most often. The dropdown below still lists every embedded image, including duplicates and extras.
4. Each image remembers its own rectangle, so switching between them never clears the position you already set. The whole picture scales to fit. Empty margins around it are normal.

## Check the opening

The detector looks for a dark horizontal panel with distinct boundaries. The green outline marks the proposed score area. The example starts at **X 162, Y 591, W 1596, H 399**. The percentage marked **dark** measures dark pixels in the candidate. The batch score uses several additional checks.

- **Next candidate** cycles through alternatives when available. **Auto-detect DMD** runs the search again.
- To replace the selection, drag from one corner of the opening to the opposite corner. Begin inside the image. The default 4:1 lock fits a 128 × 32 display. Clear the checkbox for other shapes.
- If the detector finds nothing, drawing and numeric entry still work. Type all four values and click **Apply typed rectangle**. The smallest permitted selection is 4 × 4 pixels.

### Fine-tune with the keyboard

Click the preview once. Arrow keys continue to edit a text field while it has focus. X and Y measure from the upper-left corner of the artwork. Width and height extend right and down.

| Shortcut | Change in original image pixels |
| --- | --- |
| Arrow | Move 1 |
| Shift + arrow | Move 10 |
| + or − (main row or numpad) | Grow or shrink by 1, both edges |
| Shift + + or − | Grow or shrink the width by 1 |
| Ctrl + + or − | Grow or shrink the height by 1 |
| Ctrl + Left or Right | Shrink or grow the width by 1 |
| Ctrl + Up or Down | Shrink or grow the height by 1 |
| Ctrl + Shift + arrow | Resize by 10 in the same direction |

Resizing keeps the top-left corner fixed. The drag lock does not constrain the keyboard. To keep a 4:1 rectangle in this example, press **Shift + Right** twice, **Down** five times, **Ctrl + Shift + Left** four times and **Ctrl + Shift + Up** once. This moves the left and right edges in by 20 pixels and the top and bottom edges in by 5 pixels.

A magnifier window is docked in the bottom-right corner of the app window and shows the artwork around the cursor at 4× magnification, so edges can be aligned pixel by pixel while drawing or nudging. The **Show magnifier** checkbox in the sidebar turns it off.

The **Weird colors (dark boost)** checkbox false-colours the preview and the magnifier: the tones are first smoothed with a median filter so compression noise and dither collapse, then grouped into flat bands — every pixel in a band gets exactly the same colour — and each band is painted as a saturated colour. Identical tones stay identical while neighbouring tones become completely different colours, so the DMD opening stands out against art where everything looks alike without turning noisy regions into rainbow static. It changes the view only — the saved rectangles and the exported PNG always use the original pixels.

![Keyboard-adjusted rectangle inside the border at X 182, Y 596, width 1556 and height 389](images/adjustment.png)

The result is **182, 596, 1556, 389**. These values are specific to this demonstration.

## Choose a style and generate

1. Under **Nixie DMD style**, the default is **(none)**: the style stays unset — layouts carry no active `Style:` line and saved B2S records no `Style` attribute — so the plugins apply their own automatic style. You can also select Neon Plasma, Red LED, Green LED, Yellow LED, Generic Plasma or Generic LED; then exactly one is active. The editor shows the placement. The live style appears in VPX.
2. Check **Display source** and **Dot matrix**. `(omit)` lets VPX bind the table’s default display; it is the recommended starting point. The pulldown also lists the standard controller URIs — `ctrl://default/display`, VPMU, Serum, PinMAME, FlexDMD and segment displays — and accepts any custom `ctrl://` URI you type. `128 × 32` dots describe a conventional DMD controller. The larger W and H values above describe how much artwork the dots cover.
3. Scroll down the settings panel if necessary. Check **PNG artwork** and **Nixie layout**. Keep the PNG name free of spaces. Prefer a stable layout name that matches the table folder. Read any naming warning before continuing.
4. Choose the output mode in the bottom bar. **PNG + .nix** creates the sidecar pair described below; **Save into B2S file** writes the overlay into the backglass itself (see [Save into the B2S file](#save-into-the-b2s-file)). The **Make backup** checkbox next to the generate button (on by default) decides what happens when outputs already exist: with it on they are replaced after timestamped backups; with it off they are never replaced. Saving shows no confirmation or result dialogs — the log strip above the bottom bar records every outcome. Then click the button — **Generate PNG + .nix** or **Save into B2S file**.

![Successful generation with the two output names in the editor and the log strip in the bottom bar](images/generated.png)

The resulting folder contains these three relevant files. Other table files stay in place.

```text
Orbit Run (2026).directb2s
Orbit Run (2026).nix
Orbit_Run_2026_FullDMD-Nixie.png
```

The PNG contains the background at full resolution. The green guide and live scores are absent from the image. The [matching layout](TECHNICAL.md#generated-layout) tells Nixie where to draw the scores. A chime plays when generation finishes, so you can hear it from another room.

## Save into the B2S file

Select **Save into B2S file** in the bottom bar to write the DMD overlay into the backglass itself instead of creating sidecar files. This is the only mode that changes the original, so saving no longer asks first — it just records what happened in the log strip above the bottom bar and plays the completion chime.

- Only the `<Displays>` section is rewritten. Every other byte — including the embedded base64 artwork — stays untouched, and the file’s original encoding (UTF-8 or UTF-16) is preserved.
- With **Make backup** on (the default), a SHA-256-verified backup such as `Table.directb2s.bak-20261221-153000-123456` is created before the file is replaced. To undo, set the backup aside and copy it back under its original name. With **Make backup** off the file is replaced directly — keep your own copies if you need them.
- The rectangle is stored in the selected image’s pixels and scaled to the target view’s artwork dimensions when they differ. DMD-family images target `ScoreView`; `BackglassImage` targets `Backglass`.
- DMD art and backglass art can carry overlays at the same time: the editor remembers the position of every image you placed, and saving writes one `<DMD>` record per positioned image (ScoreView on the DMD art, Backglass on the backglass art). The plugin renders each record on its own view. Switching images in the source menu restores that image’s position instead of clearing it.
- If the file already defines `<DMD>` overlays, the editor loads every rectangle, plus style, dots and source from the first record, as the starting point. Auto-detect still works.
- In batch mode, the same output choice applies. Files whose `<Displays>` section already carries entries are **Skipped** with a reason; every other write gets the same verified backup.

Note that the B2S-Pro plugin itself refuses to write into `.B2SPro` files. This builder can save into both `.directb2s` and `.B2SPro` files.

## Test in VPX

1. If you generated beside the table’s active backglass, the files are already in place. If you worked in a staging folder, move the PNG and layout together to the intended table folder after checking for conflicts. Manual copies bypass the builder’s backups.
2. Confirm that the layout matches either the table filename without `.vpx` or its containing folder. Check for a version-specific layout before relying on a folder layout.
3. Launch the table normally. Check the backglass and ScoreView separately. Look for the full artwork, a single score display inside its frame and changing scores as the game runs.
4. If only the numbers are misplaced, adjust the DMD rectangle. Changing the ScoreView window affects the entire image. If the wrong renderer appears, [check the active layout and priority](TROUBLESHOOTING.md#the-wrong-presentation-appears).

## Process several tables

Start with a small group that uses the same display source and dot dimensions. Finish any unsaved single-table edits before opening another table.

1. Click **Batch Processing**. Click **Add Folder** once per folder. For a whole Tables directory, add the parent and check **Include subfolders**. **Remove** changes only the list.
2. Click **Scan**. Overlapping roots are handled once. Scanning writes no files. Select a row for its full path and proposed filenames. Scroll right for additional columns. Click any column heading to sort the list by it — click the same heading again to reverse the order; the active heading shows the direction. Sorting only rearranges the view: selection, **Open in Editor** and generation still follow the original rows.

![Batch scan of five demonstration files, with two Ready, two Skipped and one Needs Review](images/batch.png)

| Example | What to do |
| --- | --- |
| Night Circuit and Solar Tide | Both are **Ready**. Check the coordinates and shared settings before generating. |
| Moon Relay | **Needs Review**. Two openings were found. Even a strong top score cannot select the intended panel here. |
| Ice Drift | **Skipped**. There is no embedded DMD artwork. Check for a different source file. |
| Orbit Run | **Skipped**. The PNG and layout already exist from the earlier walkthrough. |

### Correct a review item

Select the row and choose **Open in Editor**, or double-click it. Choose the intended image, cycle candidates or redraw the opening, and generate in the editor. Open **Batch Processing** again to return to the list. A manual correction applies only to that table. A fresh scan measures the original art again and checks for existing outputs.

### Generate and check results

1. Check the style, display source and dot dimensions, and the **PNG + .nix** / **Save into B2S file** output mode. The editor and batch window share these settings. The entire batch uses one set. In-file mode never writes sidecar outputs, skips files that already contain authored `<Displays>` entries and backs up each file before writing.
2. Leave **Replace existing outputs with backups** off to protect any table with either output present. If replacement is intentional, enable it and recheck which rows become Ready. This applies to all eligible rows, not just the selected row.
3. Click **Generate Ready Items**. Check the table count and any replacement count before approving. Uncertain rows remain outside automatic generation.
4. **Cancel** lets the current file finish. Completed files stay in place. A cancelled scan must be repeated. A chime plays when the run finishes. Review the counts of Generated, Skipped, Saved, Failed and Needs Review items, then select any row for details. Rescan before generating another batch.

## Restore previous files

Close the table. Set aside the generated PNG and layout. For each file that previously existed, find the matching backup, for example `Orbit Run (2026).nix.bak-YYYYMMDD-HHMMSS-ffffff`. Copy it back under its original name by removing the entire `.bak-…` suffix from the copy. Restore matching versions together. If neither file existed before, setting aside the pair reverses generation. In PNG + .nix mode the original backglass needs no restoration; an in-file save reverses from the backglass’s own `.bak-…` copy.
