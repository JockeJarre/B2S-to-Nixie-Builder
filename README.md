# RedboneLabs B2S to Nixie Builder

Place a live PinMAME score display inside your table’s FullDMD artwork. This Windows utility creates a PNG and a Nixie layout **without modifying the original `.directb2s` backglass**.

**[Download v1.1.0 for Windows](https://github.com/RedboneLabs/B2S-to-Nixie-Builder/releases/download/v1.1.0/B2S-to-Nixie-Builder-v1.1.0.zip)** · [Release notes](https://github.com/RedboneLabs/B2S-to-Nixie-Builder/releases/tag/v1.1.0) · [Illustrated guide](docs/USER_GUIDE.md) · [Troubleshooting](docs/TROUBLESHOOTING.md)

## Why we built this

We wanted the score to fit the black opening in a backglass we already liked. In Visual Pinball X (VPX) 10.9, resizing ScoreView moved or scaled the whole display. A separate score window could hide behind another window or cover the art. Turning on both Nixie and B2S didn’t combine their pictures.

The native B2S overlay worked in our tests. Saving it changed the backglass file, though, and we wanted to keep the original intact. Our first Nixie layout took an image extraction, a set of measurements and a hand-written file. This builder turns those steps into a visual check you can repeat across a collection.

![The actual editor selecting the black score opening below the mountains in Orbit Run](docs/images/editor.png)

*Orbit Run is original demonstration artwork. The green box marks where VPX will draw the live scores.*

## How it works

- **B2S** supplies a virtual pinball backglass. Its `.directb2s` file can also hold artwork for the score screen.
- **FullDMD** is a full-size score panel. It often surrounds a narrow dot matrix display (DMD) with artwork.
- **Nixie** is a VPX plugin that draws a layout. Here it draws the exported picture and a live PinMAME display together in **ScoreView**, the VPX score output.

| What used to take manual work | What the builder does |
| --- | --- |
| Extracting the right background | Lists embedded images and exports the selection at its original resolution |
| Locating the scoring opening | Suggests a framed dark rectangle for visual review |
| Measuring and positioning scores | Maps mouse drags and key presses to original image pixels |
| Writing layouts and fixing image paths | Creates a matching `.nix` and a space-free PNG name |
| Changing the display style | Activates one supported style and comments the alternatives |
| Repeating the process across tables | Scans folders, separates uncertain cases and generates Ready items |
| Protecting existing work | Reads the backglass without writing to it, checks outputs and verifies backups |

## Install and launch

1. Install [Python 3 for Windows](https://www.python.org/downloads/windows/) with Tkinter and pip. The release was checked with Python 3.13, Tk 8.6 and Pillow 13.
2. Download **B2S-to-Nixie-Builder-v1.1.0.zip** from [GitHub Releases](https://github.com/RedboneLabs/B2S-to-Nixie-Builder/releases). Choose the named asset under **Assets**.
3. Extract all three files together. Double-click **Launch-B2S-to-Nixie.bat**. The launcher tries `py -3` first, then `python` if `py` is unavailable. It tries to install Pillow with pip if needed.

You can prepare files without VPX running. To display live scores, use a working PinMAME table with Nixie able to render ScoreView. The reference configuration is **VPX 10.9 build 7328**.

## Convert one table

1. Close the table. Choose **Open .directb2s…** and select its backglass. Under **Embedded image**, check `DMDImage` first.
2. Check the green rectangle. Try **Next candidate**, drag a replacement, or enter **X**, **Y**, **W** and **H** and click **Apply typed rectangle**. Clear **Lock drag selection to 4:1** for a different shape.
3. Click the preview to use the keyboard. Changes use source pixels even in a small window.

| Keys | Effect |
| --- | --- |
| Arrows | Move 1 pixel |
| Shift + arrows | Move 10 pixels |
| Ctrl + Left / Right | Decrease / increase width |
| Ctrl + Up / Down | Decrease / increase height |
| Ctrl + Shift + arrows | Resize by 10 pixels |

4. Start with **Neon Plasma**, PinMAME display **0** and **128 × 32** dots if they suit your table. Other styles are Red LED, Green LED, Yellow LED, Generic Plasma and Generic LED. Build 7328 rejects Legacy VPX, so it appears only in a comment.
5. Click **Generate PNG + .nix**. Both outputs go beside the backglass. Reopen the table from your usual frontend and check the score during play.

| Orbit Run example | Filename |
| --- | --- |
| Original backglass | `Orbit Run (2026).directb2s` |
| Static artwork | `Orbit_Run_2026_FullDMD-Nixie.png` |
| Nixie layout | `Orbit Run (2026).nix` |

The layout keeps the backglass base name. For a stable layout across table updates, match the table folder name. A matching version-specific table layout can take precedence. See the [actual generated layout and lookup order](docs/TECHNICAL.md#generated-layout).

## Process a collection

Open **Batch Processing**, use **Add Folder** for each location, and choose **Include subfolders** to scan a parent Tables folder. **Scan** makes no changes.

![Five synthetic backglasses in the batch preview, with Moon Relay held for review](docs/images/batch.png)

- **Ready** means one suitable image and a single strong opening passed the checks. The 85% cutoff is a visual heuristic. Even a high score can pick the wrong panel.
- **Needs Review** means you should double-click the row to inspect it in the editor. Generate individual corrections there.
- **Skipped** includes missing artwork, unreadable files and existing outputs. Select a row to read the reason.

Check the shared display settings, then choose **Generate Ready Items** and confirm. **Cancel** stops after the current file. [Walk through the batch example](docs/USER_GUIDE.md#process-several-tables).

## Protect your files

If either output already exists, batch mode skips the pair by default. The editor asks before replacing files. An approved replacement creates timestamped backups and verifies them with SHA-256. To undo it, set aside the generated pair and restore each backup under its original name. [Recovery steps](docs/USER_GUIDE.md#restore-previous-files)

## If something looks wrong

| Symptom | First check |
| --- | --- |
| Artwork missing | Keep the PNG beside the layout and check the unquoted `Image: ./filename.png` path. |
| Scores misplaced | Check the selected image and the DMD rectangle in the editor. |
| Artwork appears without scores | Verify the table’s PinMAME display ID and dot dimensions. |
| A different presentation appears | Check which layout and renderer supply ScoreView before changing global settings. |

The exported image is static. B2S lighting and animations stay in the source file. The builder cannot determine every ROM’s display, combine independent live renderers, or configure VPX. The [troubleshooting guide](docs/TROUBLESHOOTING.md) separates file issues from playback settings.

## Project and license

[Technical notes](docs/TECHNICAL.md) · [Change history](docs/CHANGELOG.md) · [Contributing](docs/CONTRIBUTING.md)

Released under the [MIT License](LICENSE). Thanks to the [Visual Pinball X](https://github.com/vpinball/vpinball), Nixie, B2S and [PinMAME](https://github.com/vpinball/pinmame) communities, and to the maintainers of Python, Tk and Pillow. Table artwork and ROMs belong to their respective owners. Only share material you have permission to distribute.
