# Troubleshooting

[Home](../README.md) · [Illustrated guide](USER_GUIDE.md) · [How VPX chooses a renderer](TECHNICAL.md#why-the-layout-contains-both-visuals)

Start with one table. Check the exported PNG and layout in its folder before changing VPX. If scoring already failed before conversion, first establish that the table runs and PinMAME supplies a display.

## The builder will not start

**The launcher cannot find Python.** Extract the whole ZIP first. Open a terminal in that folder and run these checks.

```powershell
py -3 --version
py -3 -m tkinter
py -3 -c "import PIL; print(PIL.__version__)"
```

The second command should open a small Tk demonstration window. Close it before continuing. If `py` is unavailable and `python` works, substitute `python` for `py -3`. The launcher uses the first available command. If `py` exists but points to an unusable Python 3 installation, repair that installation or run `python b2s_to_nixie.py` with a working interpreter.

**Tkinter is missing.** Modify the Python installation to include Tcl/Tk and IDLE. Tkinter comes with the Windows Python distribution when that component is selected.

**Pillow is missing or too old.** The launcher attempts installation when the import fails. Use the same interpreter to install or update Pillow if needed.

```powershell
py -3 -m pip install --upgrade Pillow
```

If pip cannot reach its package index, check network access and your environment’s installation policy. A missing script usually means the launcher and Python file were separated.

## The artwork is missing or the wrong size

| Check | What to look for |
| --- | --- |
| Source | Open **Embedded image**. Confirm that you selected the FullDMD panel. A thumbnail or standard backglass can be a different shape or resolution. |
| Export | Open the PNG directly. It should show the entire static panel at the dimensions listed in the editor. Empty preview margins keep the image proportional. |
| Reference | The Picture entry should look like `Image: ./Orbit_Run_2026_FullDMD-Nixie.png`. Check spelling, case, hidden extensions and the leading `./`. Keep the PNG beside the layout. Omit quotation marks. |
| Actual display | If the PNG is correct but the entire panel looks wrong, check the active layout and the aspect ratio of the ScoreView output. `Fit: Contain` may leave margins. |
| Moving lights | An animated B2S presentation becomes a single still image in this layout. Consider the [native B2S alternative](TECHNICAL.md#choosing-between-nixie-and-native-b2s) when lighting matters. |

If opening a backglass fails, check that it is a readable `.directb2s` or `.B2SPro` XML file with usable embedded images. Both extensions carry the same `DirectB2SData` structure. A file in another format cannot be converted by changing its extension.

## The opening is wrong or detection fails

Frames, lettering, reflections, multiple dark panels and openings touching the image edge can defeat detection. Try **Next candidate**, then draw the rectangle yourself. For an unusual opening, turn off the drag lock.

If the numbers sit too far left or right, move the box with the arrows. If a score overlaps the frame, resize it with **Ctrl + arrows**. Add **Shift** for ten-pixel steps. Click the preview first if a text field has focus. Verify the **DMD** rectangle in the layout, leaving the **Picture** rectangle at full size.

An empty or invalid selection prevents generation. Enter four whole numbers. Width and height must each be at least four pixels, and all edges must fit inside the image.

## Artwork appears but scores are missing

1. **Check the table.** Does the ROM normally run and provide a dot matrix display? A segmented display or a different controller may need a different layout.
2. **Check the source.** The default `(omit)` writes no `Src` line and Nixie binds the table’s automatic default display. A multi-display table or a non-DMD screen may need an explicit source such as `ctrl://PinMAME/display?id=1`, `ctrl://VPMU/display?id=0` or a segment URI. Use the display documented for that table.
3. **Check dot dimensions.** A conventional display may use `Size: [128,32]`. These are controller dots. Keep the artwork-sized rectangle in `Rect`.
4. **Check the style.** The default `(none)` writes no active `Style:` line and the plugins apply their automatic style. Build 7328 rejects an active `Style: Legacy VPX` — leave it commented. When you set a style, use exactly one supported style, such as `Style: Neon Plasma`. Regenerate older layouts after backing up any edits.
5. **Check playback.** Reopen the table and observe an actual score change. The builder preview never connects to a running ROM.

## The wrong presentation appears

**Only a generic DMD appears.** Nixie may have fallen back to a default. In build 7328, it checks the exact table layout, the containing folder layout, a custom layout directory and bundled layouts in that order for each output. Check that the intended file contains a valid `- ScoreView` section. A version-specific layout can override the stable folder layout. [Full lookup example](TECHNICAL.md#naming-and-lookup-order)

**B2S artwork covers the score or Nixie takes over the panel.** A successful ScoreView renderer ends that output’s renderer search. A separate floating score window can also overlap the panel. Identify the active window and renderer before adjusting placement. Removing a table layout alone can leave Nixie active through a fallback.

**Check priority only if needed.** In VPX’s display controls, inspect the renderer order for **ScoreView** separately from **Backglass**. Build 7328 tries higher priorities first. For the generated presentation, Nixie needs a chance to draw ScoreView before another successful renderer. Record existing values and prefer a reversible, table-specific change where available. A working backglass does not need to be disabled to test the layout.

**Both B2S and B2S Pro are installed.** Check which plugins are enabled. Both can handle legacy backglasses. The [B2S Pro plugin instructions](https://github.com/KWildman69/B2S-Pro-Plugin) describe using it in place of the built-in B2S plugin. If both are active, confirm the intended provider for your installation before changing anything. The builder requires neither plugin to extract the artwork. Avoid deleting plugin files or resetting global settings.

## A batch row is skipped or held for review

- **Existing output** means at least one of the PNG and layout already exists. The pair is protected. Inspect both names and any custom layout sections before opting into replacement. Approval replaces the complete selected outputs.
- **No embedded DMD artwork** means the batch scanner could not find usable dedicated DMD artwork. The editor can show other embedded pictures for inspection.
- **Needs Review** can mean multiple images or openings, low confidence, unusual dimensions, conflicting names or a changed file. Open the row in the editor, inspect and generate individually. Rescan after changes.
- **Failed** means writing or verification encountered an error. Check directory permissions, available space, file locks and the row details. The writer refuses linked or shared output files. If a backup fails verification, address that error before retrying.
- **Generate Ready Items is unavailable** when no rows qualify, while work is in progress or after a finished or cancelled batch. Run a fresh scan.

If a replacement was unintended, [restore the matching backups](USER_GUIDE.md#restore-previous-files). For a reproducible issue, [send a short report](CONTRIBUTING.md#report-a-problem) without private paths or commercial files.
