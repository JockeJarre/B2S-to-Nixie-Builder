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

Close the table before replacing any files. Click **Open .directb2s…** and choose the backglass in the table folder. Opening the file, selecting another image and moving the rectangle leave the folder untouched.

![Orbit Run with DMDImage selected and the automatic green rectangle](images/editor.png)

1. Look at the **Embedded image** list. In the example, `DMDImage` is 1920 × 1080. This is the artwork resolution.
2. Check that the picture is the intended score panel. A tall `BackglassImage` is usually for the backglass screen. A thumbnail will look blurry. A file may contain no separate FullDMD artwork.
3. Changing images clears the previous rectangle and starts detection again. The whole picture scales to fit. Empty margins around it are normal.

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
| Ctrl + Left or Right | Shrink or grow the width by 1 |
| Ctrl + Up or Down | Shrink or grow the height by 1 |
| Ctrl + Shift + arrow | Resize by 10 in the same direction |

Resizing keeps the top-left corner fixed. The drag lock does not constrain the keyboard. To keep a 4:1 rectangle in this example, press **Shift + Right** twice, **Down** five times, **Ctrl + Shift + Left** four times and **Ctrl + Shift + Up** once. This moves the left and right edges in by 20 pixels and the top and bottom edges in by 5 pixels.

![Keyboard-adjusted rectangle inside the border at X 182, Y 596, width 1556 and height 389](images/adjustment.png)

The result is **182, 596, 1556, 389**. These values are specific to this demonstration.

## Choose a style and generate

1. Under **Nixie DMD style**, select Neon Plasma (default), Red LED, Green LED, Yellow LED, Generic Plasma or Generic LED. The editor shows the placement. The live style appears in VPX.
2. Check **PinMAME display ID / dot matrix**. ID `0` and `128 × 32` are starting values. They describe the controller’s dots. The larger W and H values above describe how much artwork the dots cover.
3. Scroll down the settings panel if necessary. Check **PNG artwork** and **Nixie layout**. Keep the PNG name free of spaces. Prefer a stable layout name that matches the table folder. Read any naming warning before continuing.
4. Click **Generate PNG + .nix**. If asked about replacement, choose **No** to keep existing files. Choose **Yes** only when you intend to replace them after backup.

![Successful generation with the two output names in the editor and the confirmation in the bottom bar](images/generated.png)

The resulting folder contains these three relevant files. Other table files stay in place.

```text
Orbit Run (2026).directb2s
Orbit Run (2026).nix
Orbit_Run_2026_FullDMD-Nixie.png
```

The PNG contains the background at full resolution. The green guide and live scores are absent from the image. The [matching layout](TECHNICAL.md#generated-layout) tells Nixie where to draw the scores.

## Test in VPX

1. If you generated beside the table’s active backglass, the files are already in place. If you worked in a staging folder, move the PNG and layout together to the intended table folder after checking for conflicts. Manual copies bypass the builder’s backups.
2. Confirm that the layout matches either the table filename without `.vpx` or its containing folder. Check for a version-specific layout before relying on a folder layout.
3. Launch the table normally. Check the backglass and ScoreView separately. Look for the full artwork, a single score display inside its frame and changing scores as the game runs.
4. If only the numbers are misplaced, adjust the DMD rectangle. Changing the ScoreView window affects the entire image. If the wrong renderer appears, [check the active layout and priority](TROUBLESHOOTING.md#the-wrong-presentation-appears).

## Process several tables

Start with a small group that uses the same PinMAME display and dot dimensions. Finish any unsaved single-table edits before opening another table.

1. Click **Batch Processing**. Click **Add Folder** once per folder. For a whole Tables directory, add the parent and check **Include subfolders**. **Remove** changes only the list.
2. Click **Scan**. Overlapping roots are handled once. Scanning writes no files. Select a row for its full path and proposed filenames. Scroll right for additional columns.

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

1. Check the style, display ID and dot dimensions. The editor and batch window share these settings. The entire batch uses one set.
2. Leave **Replace existing outputs with backups** off to protect any table with either output present. If replacement is intentional, enable it and recheck which rows become Ready. This applies to all eligible rows, not just the selected row.
3. Click **Generate Ready Items**. Check the table count and any replacement count before approving. Uncertain rows remain outside automatic generation.
4. **Cancel** lets the current file finish. Completed files stay in place. A cancelled scan must be repeated. Review the counts of Generated, Skipped, Failed and Needs Review items, then select any row for details. Rescan before generating another batch.

## Restore previous files

Close the table. Set aside the generated PNG and layout. For each file that previously existed, find the matching backup, for example `Orbit Run (2026).nix.bak-YYYYMMDD-HHMMSS-ffffff`. Copy it back under its original name by removing the entire `.bak-…` suffix from the copy. Restore matching versions together. If neither file existed before, setting aside the pair reverses generation. The original backglass needs no restoration.
