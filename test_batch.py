"""Offline batch tests. All writes are confined to a new temporary tree."""
import base64
import codecs
import gc
import hashlib
import io
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from PIL import Image, ImageDraw
import b2s_to_nixie as b


def png(width=800, height=450, openings=1):
    image = Image.new("RGB", (width, height), "#678bdc")
    draw = ImageDraw.Draw(image)
    if openings:
        draw.rectangle((width//8, height//2, 7*width//8-1, 5*height//6-1), fill="black")
    if openings == 2:
        draw.rectangle((width//8, height//12, 7*width//8-1, 5*height//12-1), fill="black")
    output = io.BytesIO()
    image.save(output, "PNG")
    return base64.b64encode(output.getvalue()).decode()


def fixture(folder, name, tags=("DMDImage",), value=None, suffix=".directb2s"):
    folder.mkdir(parents=True, exist_ok=True)
    source = folder / (name + suffix)
    root = ET.Element("DirectB2SData")
    images = ET.SubElement(root, "Images")
    for tag in tags:
        ET.SubElement(images, tag, Value=value or png())
    ET.ElementTree(root).write(source)
    return source


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class BatchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.source = fixture(self.base, "Single")
        self.stop = threading.Event()
        self.log = []

    def scan(self, folders=None, recursive=True):
        return b.scan_batch(folders or [self.base], recursive, self.stop, self.log.append)

    def generate(self, rows, replace=False, style=b.NO_STYLE, progress=None, in_file=False):
        return b.generate_batch(rows, replace, style, b.OMIT_SOURCE, (128, 32), self.stop,
                                progress or self.log.append, in_file)

    def wait(self, batch, timeout=10):
        deadline = time.monotonic() + timeout
        while batch.busy and time.monotonic() < deadline:
            batch.window.update()
            time.sleep(.01)
        batch.window.update()
        self.assertFalse(batch.busy)

    def test_recursive_overlapping_roots_and_hardlinks(self):
        child = self.base / "Nested"
        nested = fixture(child, "Second")
        fixture(child / "More", "Third").rename(child / "More" / "Third.DIRECTB2S")
        os.link(nested, child / "Second copy.directb2s")
        self.assertEqual(len(self.scan(recursive=False)), 1)
        self.assertEqual(len(self.scan([child, self.base, child], False)), 2)
        before = {p: fingerprint(p) for p in self.base.rglob("*") if p.is_file()}
        rows = self.scan([child, self.base, child / ".", self.base])
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(row.status == "Ready" for row in rows))
        self.assertEqual(before, {p: fingerprint(p) for p in self.base.rglob("*") if p.is_file()})

    def test_missing_ambiguous_and_malformed(self):
        fixture(self.base, "Backglass", ("BackglassImage", "ThumbnailImage"))
        fixture(self.base, "TwoImages", ("DMDImage", "DMDOffImage"))
        fixture(self.base, "TwoOpenings", value=png(openings=2))
        fixture(self.base, "Empty", value=png(openings=0))
        fixture(self.base, "OtherType", ("DMDUnknownImage",))
        fixture(self.base, "Strip", value=png(800, 200))
        fixture(self.base, "Invalid", value="not valid base64")
        (self.base / "Malformed.directb2s").write_text("<DirectB2SData>")
        (self.base / "Unrelated.directb2s").write_text("<Other/>")
        rows = {r.source.stem: r for r in self.scan()}
        for key in ("Backglass", "Invalid", "Malformed", "Unrelated"):
            self.assertEqual(rows[key].status, "Skipped")
            self.assertTrue(rows[key].reason)
        self.assertIsNone(rows["Backglass"].best)
        for key in ("TwoImages", "TwoOpenings", "Empty", "OtherType", "Strip"):
            self.assertEqual(rows[key].status, "Needs Review")
            self.assertTrue(rows[key].reason)
        self.assertEqual(rows["TwoOpenings"].openings, 2)
        self.assertTrue(rows["TwoImages"].best)
        results = self.generate(list(rows.values()), True)
        self.assertEqual([r.source for r in results if r.status == "Generated"], [self.source])
        self.assertEqual(len(list(self.base.glob("*.png"))), 1)
        self.assertEqual(len(list(self.base.glob("*.nix"))), 1)

    def test_low_confidence_and_layout_conflicts(self):
        with patch.object(b, "detect_dmd_openings", return_value=[b.Detection((1,2,300,80), .79,.99,8)]):
            self.assertEqual(self.scan()[0].status, "Needs Review")
        fixture(self.base, "A-B")
        fixture(self.base, "AB")
        rows = self.scan()
        self.assertEqual(sum("shared" in r.reason for r in rows), 2)
        table = self.base / "Different v1.2.vpx"
        table.write_bytes(b"unchanged")
        self.assertTrue(all(r.status == "Needs Review" for r in self.scan()))
        self.assertEqual(self.generate(self.scan(), True)[-1].status, "Needs Review")
        self.assertEqual(table.read_bytes(), b"unchanged")
        self.assertFalse(list(self.base.glob("*.nix")))

    def test_defaults_and_six_styles(self):
        self.assertEqual(b.STYLES, ("Neon Plasma", "Red LED", "Green LED", "Yellow LED",
                                    "Generic Plasma", "Generic LED"))
        self.assertEqual(b.NO_STYLE, "(none)")
        self.assertEqual(b.STYLE_OPTIONS, (b.NO_STYLE,) + b.STYLES)
        with self.assertRaises(ValueError):
            b.render_layout("test.png", 800, 450, (10,10,320,80), "Legacy VPX")
        before = fingerprint(self.source)
        for style in b.STYLES:
            rows = self.scan()
            row = rows[0]
            self.assertEqual(row.status, "Ready")
            self.assertEqual(row.names, ("Single_FullDMD-Nixie.png", "Single.nix"))
            self.assertGreaterEqual(row.best.score, .85)
            self.assertEqual(self.generate(rows, True, style)[0].status, "Generated")
            png_path, layout = (self.base / name for name in row.names)
            with Image.open(png_path) as saved:
                self.assertEqual(saved.size, (800,450))
                self.assertEqual(saved.tobytes(), b.picture_candidates(self.source)[0].image.tobytes())
            text = layout.read_text()
            self.assertEqual(text, b.render_layout(png_path.name, 800, 450, row.best.rect, style))
            self.assertEqual([s.strip() for s in text.splitlines() if s.strip().startswith("Style:")],
                             ["Style: " + style])
            self.assertIn("# Style: Legacy VPX (unsupported in VPX 10.9 build 7328)", text)
        # "(none)" writes no active Style line at all.
        rows = self.scan()
        row = rows[0]
        self.assertEqual(self.generate(rows, True, b.NO_STYLE)[0].status, "Generated")
        png_path, layout = (self.base / name for name in row.names)
        text = layout.read_text()
        self.assertEqual(text, b.render_layout(png_path.name, 800, 450, row.best.rect, b.NO_STYLE))
        self.assertEqual([s.strip() for s in text.splitlines() if s.strip().startswith("Style:")], [])
        self.assertIn("# Style: Neon Plasma", text)
        self.assertEqual(fingerprint(self.source), before)

    def test_partial_and_full_existing_outputs(self):
        layout = self.source.with_suffix(".nix")
        layout.write_bytes(b"personal settings")
        rows = self.scan()
        self.assertEqual(rows[0].existing, ".nix")
        self.assertEqual(rows[0].preview().status, "Skipped")
        self.assertEqual(self.generate(rows)[0].status, "Skipped")
        self.assertFalse(list(self.base.glob("*.png")))
        self.assertEqual(self.generate(rows, True)[0].status, "Generated")
        self.assertEqual(next(self.base.glob("*.nix.bak-*")).read_bytes(), b"personal settings")
        before = {p:fingerprint(p) for p in self.base.iterdir()}
        self.assertEqual(self.generate(self.scan())[0].status, "Skipped")
        self.assertEqual(before, {p:fingerprint(p) for p in self.base.iterdir()})
        original = next(self.base.glob("*.png"))
        original.write_bytes(b"custom")
        self.assertEqual(self.generate(self.scan(), True)[0].status, "Generated")
        self.assertEqual(next(self.base.glob("*.png.bak-*")).read_bytes(), b"custom")

    def test_detect_stale_preview(self):
        rows = self.scan()
        fixture(self.base, "Single", value=png(1024,576))
        self.assertEqual(self.generate(rows, True)[0].status, "Needs Review")
        rows = self.scan()
        nix = self.source.with_suffix(".nix")
        nix.write_bytes(b"new")
        self.assertEqual(self.generate(rows, True)[0].status, "Needs Review")
        rows = self.scan()
        nix.write_bytes(b"edited")
        self.assertEqual(self.generate(rows, True)[0].status, "Needs Review")
        self.assertEqual(nix.read_bytes(), b"edited")
        self.assertFalse(list(self.base.glob("*.bak-*")))

    def test_failed_verification_and_continue(self):
        nix = self.source.with_suffix(".nix")
        nix.write_bytes(b"preserve")
        fixture(self.base, "Zed")
        with patch.object(b.shutil, "copyfileobj", side_effect=lambda src,dst: dst.write(b"bad")):
            results = self.generate(self.scan(), True)
        self.assertEqual([r.status for r in results], ["Failed", "Generated"])
        self.assertIn("verification failed", results[0].reason)
        self.assertEqual(nix.read_bytes(), b"preserve")
        self.assertFalse((self.base / b.suggest_png_name(self.source)).exists())
        self.assertIn("Failed 1", b.batch_summary(results, True))

    def test_pair_rollback(self):
        png = self.base / b.suggest_png_name(self.source)
        png.write_bytes(b"personal artwork")
        original_install = b.install_file
        def interrupt(tmp, path, state):
            if path.suffix == ".nix":
                raise PermissionError("Layout locked")
            original_install(tmp, path, state)
        with patch.object(b, "install_file", side_effect=interrupt):
            self.assertEqual(self.generate(self.scan(), True)[0].status, "Failed")
        self.assertEqual(png.read_bytes(), b"personal artwork")
        self.assertFalse(list(self.base.glob(".b2s_to_nixie_*")))

    def test_cancel_between_files(self):
        fixture(self.base, "Zed")
        rows = self.scan()
        result = self.generate(rows, progress=lambda msg: self.stop.set())
        self.assertEqual([r.status for r in result], ["Generated", "Skipped"])
        self.assertFalse((self.base / "Zed.nix").exists())
        self.stop.clear()
        partial = b.scan_batch([self.base], True, self.stop, lambda msg: self.stop.set())
        self.assertEqual(len(partial), 1)

    def test_in_file_batch(self):
        before = fingerprint(self.source)
        rows = self.scan()
        self.assertEqual([r.status for r in rows], ["Ready"])
        results = self.generate(rows, in_file=True)
        self.assertEqual(results[0].status, "Saved")
        self.assertIn("Backup", results[0].reason)
        backups = list(self.base.glob("*.bak-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(fingerprint(backups[0]), before)
        text = self.source.read_text()
        self.assertIn('<DMD Target="ScoreView"', text)
        # The default style "(none)" leaves no Style attribute behind.
        self.assertNotIn("Style=", text)
        self.assertIn('Dots="128,32"', text)
        self.assertNotIn("Source=", text)
        # In-file mode never writes sidecar outputs.
        self.assertEqual(list(self.base.glob("*.png")), [])
        self.assertEqual(list(self.base.glob("*.nix")), [])
        self.assertIn("Saved 1", b.batch_summary(results, True))

    def test_save_into_b2s_details(self):
        pic = b.picture_candidates(self.source)[0]
        rect, view = (10, 10, 320, 80), (800, 450)
        original = fingerprint(self.source)
        backup = b.save_into_b2s(self.source, [(pic, rect, view)], "Red LED", b.OMIT_SOURCE, (64, 16))
        self.assertEqual(fingerprint(backup), original)
        first = self.source.read_bytes()
        text = first.decode()
        self.assertIn('<DMD Target="ScoreView" X="10" Y="10" W="320" H="80" '
                      'Style="Red LED" Dots="64,16"/>', text)
        self.assertEqual(text.count("<Displays"), 1)
        # A second save replaces the first <DMD> child and keeps one <Displays>.
        backup2 = b.save_into_b2s(self.source, [(pic, (20, 20, 100, 40), view)],
                                  "Green LED", "ctrl://PinMAME/display?id=5", (128, 32))
        self.assertEqual(fingerprint(backup2), hashlib.sha256(first).hexdigest())
        text = self.source.read_text()
        self.assertEqual(text.count("<DMD "), 1)
        self.assertEqual(text.count("<Displays"), 1)
        self.assertIn('Source="ctrl://PinMAME/display?id=5"', text)
        self.assertIn('Style="Green LED"', text)
        self.assertIn('X="20" Y="20" W="100" H="40"', text)
        # A document declaring a non-UTF-8 encoding still previews (the XML
        # parser honours the declaration) but is refused for in-file editing.
        latin = self.base / "Latin.directb2s"
        latin.write_bytes(('<?xml version="1.0" encoding="ISO-8859-1"?>\n'
                           '<DirectB2SData><!-- caf\xe9 --><Images>'
                           f'<DMDImage Value="{png()}"/></Images></DirectB2SData>').encode("latin-1"))
        row = b.inspect_batch(latin)[0]
        self.assertEqual(row.status, "Ready", row.reason)
        with self.assertRaisesRegex(ValueError, "Only UTF-8"):
            b.save_into_b2s(latin, [(b.picture_candidates(latin)[0], rect, view)],
                            "Red LED", b.OMIT_SOURCE, (64, 16))

    def test_save_both_targets(self):
        # DMD art and backglass art can carry overlays at the same time: the
        # plugin renders each <DMD> record on its own view.
        dual = fixture(self.base, "Dual", ("DMDImage", "BackglassImage"))
        dmd_pic, back_pic = b.picture_candidates(dual)
        original = fingerprint(dual)
        backup = b.save_into_b2s(
            dual, [(dmd_pic, (10, 10, 320, 80), None),
                   (back_pic, (50, 60, 400, 100), None)],
            "Red LED", b.OMIT_SOURCE, (64, 16))
        self.assertEqual(fingerprint(backup), original)
        text = dual.read_text()
        self.assertEqual(text.count("<Displays"), 1)
        self.assertEqual(text.count("<DMD "), 2)
        self.assertIn('<DMD Target="ScoreView" X="10" Y="10" W="320" H="80" '
                      'Style="Red LED" Dots="64,16"/>', text)
        self.assertIn('<DMD Target="Backglass" X="50" Y="60" W="400" H="100" '
                      'Style="Red LED" Dots="64,16"/>', text)
        self.assertLess(text.index('Target="ScoreView"'), text.index('Target="Backglass"'))
        ET.fromstring(dual.read_text())
        # A save without any overlay is refused instead of wiping <Displays>.
        with self.assertRaisesRegex(ValueError, "No DMD position"):
            b.save_into_b2s(dual, [], "Red LED", b.OMIT_SOURCE, (64, 16))
        self.assertEqual(dual.read_text(), text)

    def test_save_into_b2s_encodings(self):
        pic = b.picture_candidates(self.source)[0]
        rect, view = (10, 10, 320, 80), (800, 450)
        # CRLF documents keep their line endings in the appended section.
        crlf = self.base / "Crlf.B2SPro"
        crlf.write_bytes(self.source.read_bytes().replace(b"</Images>", b"</Images>\r\n"))
        b.save_into_b2s(crlf, [(pic, rect, view)], "Red LED", b.OMIT_SOURCE, (64, 16))
        self.assertIn(b"\r\n<Displays>", crlf.read_bytes())
        # UTF-8 BOM documents keep their BOM.
        bom = self.base / "Bom.directb2s"
        original = codecs.BOM_UTF8 + self.source.read_bytes()
        bom.write_bytes(original)
        backup = b.save_into_b2s(bom, [(pic, rect, view)], "Red LED", b.OMIT_SOURCE, (64, 16))
        self.assertEqual(backup.read_bytes(), original)
        saved = bom.read_bytes()
        self.assertTrue(saved.startswith(codecs.BOM_UTF8))
        self.assertIn("<Displays>", saved.decode("utf-8-sig"))
        # Symlinks are never edited in place.
        link = self.base / "Linked.B2SPro"
        try:
            link.symlink_to(self.source)
        except OSError:
            self.skipTest("Symlinks unavailable")
        with self.assertRaisesRegex(ValueError, "linked"):
            b.save_into_b2s(link, [(pic, rect, view)], "Red LED", b.OMIT_SOURCE, (64, 16))

    def test_authored_displays_are_skipped(self):
        # Empty <Displays/> sections are not authored overlays.
        self.assertEqual(b.read_existing_displays("<DirectB2SData><Displays/></DirectB2SData>"),
                         (False, None))
        self.assertEqual(b.read_existing_displays("<DirectB2SData><Images/></DirectB2SData>"),
                         (False, None))
        authored, attrs = b.read_existing_displays(
            '<DirectB2SData><Displays Foo="1"><DMD Target=\'ScoreView\' X="5" Style="Red LED"/>'
            '<Other/></Displays></DirectB2SData>')
        self.assertTrue(authored)
        self.assertEqual((attrs["target"], attrs["x"], attrs["style"]), ("ScoreView", "5", "Red LED"))
        # Batch leaves files with authored <Displays> alone, in both modes.
        text = self.source.read_text()
        displays = ('<Displays><DMD Target="ScoreView" X="1" Y="2" W="300" H="80" '
                    'Style="Red LED" Dots="64,16"/></Displays>')
        authored_file = self.base / "Authored.directb2s"
        authored_file.write_text(text.replace("</DirectB2SData>", displays + "</DirectB2SData>"))
        rows = {r.source.name: r for r in self.scan()}
        row = rows["Authored.directb2s"]
        self.assertEqual(row.status, "Skipped")
        self.assertIn("<Displays>", row.reason)
        self.assertEqual(rows["Single.directb2s"].status, "Ready")
        results = self.generate([row], in_file=True)
        self.assertEqual(results[0].status, "Skipped")
        self.assertEqual(len(list(self.base.glob("*.bak-*"))), 0)
        # rewrite_displays keeps children of other display kinds.
        updated = b.rewrite_displays(
            '<DirectB2SData><Displays><Other/><DMD Target="Backglass" X="0" Y="0" W="9" H="9"/>'
            '</Displays></DirectB2SData>', ['<DMD Target="ScoreView"/>'])
        self.assertIn("<Other/>", updated)
        self.assertEqual(updated.count("<DMD "), 1)
        self.assertIn('Target="ScoreView"', updated)

    def test_b2spro_files_are_found(self):
        fixture(self.base, "Pro", suffix=".B2SPro")
        fixture(self.base, "Upper", suffix=".B2SPRO")
        rows = self.scan()
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(r.status == "Ready" for r in rows), [r.reason for r in rows])
        results = self.generate(rows, in_file=True)
        self.assertEqual([r.status for r in results], ["Saved"] * 3)
        self.assertEqual(len(list(self.base.glob("*.bak-*"))), 3)
        self.assertEqual(list(self.base.glob("*.png")), [])

    def test_batch_summary_order(self):
        rows = [b.BatchItem(Path("a"), status="Saved"), b.BatchItem(Path("b"), status="Skipped"),
                b.BatchItem(Path("c"), status="Failed"), b.BatchItem(Path("d"), status="Needs Review"),
                b.BatchItem(Path("e"), status="Generated")]
        self.assertEqual(b.batch_summary(rows, True),
                         "Generated 1     Saved 1     Skipped 1     Failed 1     Needs Review 1")
        self.assertEqual(b.batch_summary(rows, False),
                         "Ready 0     Saved 1     Skipped 1     Failed 1     Needs Review 1")

    def test_gui_batch(self):
        gc.collect()
        root = tk.Tk()
        root.attributes("-alpha", 0.0)
        root.tk.call("tk", "scaling", 144/72)
        self.addCleanup(root.destroy)
        errors = []
        root.report_callback_exception = lambda *args: errors.append(args[1])
        with patch.object(tk, "Tk", return_value=root):
            app = b.create_app()
        root.update()
        app.batch_button.invoke()
        batch = app.batch
        batch.window.attributes("-alpha", 0.0)
        batch.window.geometry("900x540")
        root.update()
        def wait():
            deadline = time.monotonic() + 10
            while batch.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            root.update()
            self.assertFalse(batch.busy)
            self.assertEqual(errors, [])
        folder = self.base / "Nested"
        uncertain = fixture(folder, "Two", value=png(openings=2))
        with patch.object(filedialog, "askdirectory", side_effect=[self.base, self.base, folder]):
            for _ in range(3):
                batch.add_button.invoke()
        self.assertEqual(batch.folders, [self.base, folder])
        batch.sub_check.invoke()
        batch.scan_button.invoke()
        wait()
        self.assertEqual(len(batch.tree.get_children()), 2)
        self.assertIn("Needs Review 1", batch.summary.get())
        self.assertTrue(batch.generate_button.winfo_ismapped())
        self.assertGreaterEqual(batch.generate_button.winfo_width(), batch.generate_button.winfo_reqwidth())
        idx = next(i for i,r in enumerate(batch.rows) if r.source == uncertain)
        batch.tree.selection_set(str(idx))
        root.update()
        self.assertIn(uncertain.name, batch.detail.get())
        batch.edit_button.invoke()
        root.update()
        self.assertEqual(app.source, uncertain)
        self.assertEqual(len(app.detections), 2)
        # The row loads into the editor while the batch window stays open;
        # only the modal grab lifts, so the editor is usable right away.
        self.assertTrue(batch.window.winfo_viewable())
        self.assertIsNone(batch.window.grab_current())
        app.batch_button.invoke()
        root.update()
        # The editor's Batch button makes the window modal again.
        self.assertEqual(str(batch.window.grab_current()), str(batch.window))
        batch.style.current(3)
        app.dmd_source.set("ctrl://PinMAME/display?id=2")
        with patch.object(messagebox,"askyesno", side_effect=[False, True]) as prompt, \
             patch.object(messagebox,"showinfo") as info, \
             patch.object(b, "notify") as speaker:
            batch.generate_button.invoke()
            self.assertFalse(self.source.with_suffix(".nix").exists())
            batch.generate_button.invoke()
            wait()
            self.assertEqual(prompt.call_count, 2)
            self.assertIn("Generated 1", info.call_args.args[1])
            speaker.assert_called_once_with(True)
        layout = self.source.with_suffix(".nix").read_text()
        self.assertIn("display?id=2", layout)
        self.assertIn("\n            Style: Green LED\n", layout)
        self.assertFalse(uncertain.with_suffix(".nix").exists())
        batch.scan_button.invoke()
        wait()
        self.assertTrue(batch.generate_button.instate(["disabled"]))
        batch.replace_check.invoke()
        with patch.object(messagebox, "askyesno", return_value=False) as prompt:
            batch.generate_button.invoke()
            self.assertIn("Replace 2 existing", prompt.call_args.args[1])
        self.assertFalse(list(self.base.glob("*.bak-*")))
        batch.scan_button.invoke()
        batch.cancel_button.invoke()
        wait()
        self.assertIn("Cancelled", batch.summary.get())
        self.assertTrue(batch.generate_button.instate(["disabled"]))
        batch.close()
        self.assertEqual(errors, [])

    def test_gui_batch_in_file(self):
        gc.collect()
        root = tk.Tk()
        root.attributes("-alpha", 0.0)
        root.tk.call("tk", "scaling", 144 / 72)
        self.addCleanup(root.destroy)
        errors = []
        root.report_callback_exception = lambda *args: errors.append(args[1])
        with patch.object(tk, "Tk", return_value=root):
            app = b.create_app()
        root.update()
        app.batch_button.invoke()
        batch = app.batch
        batch.window.attributes("-alpha", 0.0)
        batch.window.geometry("900x540")
        root.update()
        before = fingerprint(self.source)
        with patch.object(filedialog, "askdirectory", return_value=self.base):
            batch.add_button.invoke()
        batch.scan_button.invoke()
        self.wait(batch)
        self.assertIn("Ready 1", batch.summary.get())
        # In-file mode hides the replace option and rewrites the confirmation.
        batch.mode.set("b2s")
        batch.refresh()
        self.assertTrue(batch.replace_check.instate(["disabled"]))
        self.assertFalse(batch.generate_button.instate(["disabled"]))
        with patch.object(messagebox, "askyesno", return_value=True) as prompt, \
             patch.object(messagebox, "showinfo") as info, \
             patch.object(b, "notify") as speaker:
            batch.generate_button.invoke()
            self.assertIn("Write the overlay into 1 ready B2S file(s)", prompt.call_args.args[1])
            self.wait(batch)
            self.assertEqual(prompt.call_count, 1)
            self.assertIn("Saved 1", info.call_args.args[1])
            speaker.assert_called_once_with(True)
        self.assertNotEqual(fingerprint(self.source), before)
        self.assertIn('<DMD Target="ScoreView"', self.source.read_text())
        backups = list(self.base.glob("*.bak-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(fingerprint(backups[0]), before)
        self.assertEqual(list(self.base.glob("*.png")), [])
        self.assertEqual(list(self.base.glob("*.nix")), [])
        self.assertIn("Saved 1", batch.summary.get())
        self.assertTrue(batch.generate_button.instate(["disabled"]))
        batch.close()
        self.assertEqual(errors, [])

    def test_gui_batch_sort(self):
        gc.collect()
        root = tk.Tk()
        root.attributes("-alpha", 0.0)
        root.tk.call("tk", "scaling", 144/72)
        self.addCleanup(root.destroy)
        errors = []
        root.report_callback_exception = lambda *args: errors.append(args[1])
        with patch.object(tk, "Tk", return_value=root):
            app = b.create_app()
        root.update()
        app.batch_button.invoke()
        batch = app.batch
        batch.window.attributes("-alpha", 0.0)
        batch.window.geometry("900x540")
        root.update()
        child = self.base / "Sorted"
        for name in ("Zebra", "Apple", "Mango"):
            fixture(child, name)
        with patch.object(filedialog, "askdirectory", return_value=child):
            batch.add_button.invoke()
        batch.scan_button.invoke()
        self.wait(batch)
        root.update()

        def tree_names():
            return [batch.tree.set(i, "Table / B2S") for i in batch.tree.get_children()]

        self.assertEqual(sorted(tree_names()),
                         ["Apple.directb2s", "Mango.directb2s", "Zebra.directb2s"])
        # Clicking the heading sorts by that column; the arrow marks the active one.
        batch.window.tk.call(batch.tree.heading("Table / B2S", "command"))
        root.update()
        self.assertEqual(tree_names(), ["Apple.directb2s", "Mango.directb2s", "Zebra.directb2s"])
        self.assertEqual(batch.tree.heading("Table / B2S", "text"), "Table / B2S ▲")
        # Clicking the same heading again reverses the order.
        batch.sort_by("Table / B2S")
        root.update()
        self.assertEqual(tree_names(), ["Zebra.directb2s", "Mango.directb2s", "Apple.directb2s"])
        self.assertEqual(batch.tree.heading("Table / B2S", "text"), "Table / B2S ▼")
        # Another column sorts independently and moves the arrow.
        batch.sort_by("Status")
        root.update()
        self.assertEqual(batch.tree.heading("Table / B2S", "text"), "Table / B2S")
        self.assertEqual(batch.tree.heading("Status", "text"), "Status ▲")
        # Selection and editing still map to the right row after sorting.
        batch.sort_by("Table / B2S")
        target = next(r for r in batch.rows if r.source.stem == "Mango")
        batch.tree.selection_set(str(batch.rows.index(target)))
        root.update()
        self.assertIn("Mango", batch.detail.get())
        batch.edit_button.invoke()
        root.update()
        self.assertEqual(app.source.stem, "Mango")
        batch.close()
        self.assertEqual(errors, [])

    def test_installed_samples_read_only(self):
        if not os.environ.get("NIXIE_TEST_TABLES"):
            self.skipTest("Optional sample directory not configured")
        tables = Path(os.environ["NIXIE_TEST_TABLES"])
        names = ["AC-DC LUCI Premium (Stern 2013)", "Ghostbusters LE (Stern 2016)",
                 "World Cup Soccer (Bally 1994)"]
        paths = [tables / name / (name+".directb2s") for name in names]
        if not all(p.exists() for p in paths):
            self.skipTest("Installed examples unavailable")
        before = {p:fingerprint(p) for p in paths}
        originals = [b.inspect_batch(p)[0] for p in paths]
        copies = []
        for path in paths:
            dest = self.base / path.stem
            dest.mkdir()
            shutil.copyfile(path, dest / path.name)
            copies.append(dest)
        rows = self.scan(copies)
        self.assertEqual(len(rows), len(copies))
        for r in rows:
            self.assertIn(self.base, r.source.parents)
            self.assertEqual(r.status, "Ready", r.reason)
            sample = next(orig for orig in originals if orig.source.name == r.source.name)
            self.assertEqual(sample.best, r.best)
            self.assertEqual(sample.names, r.names)
        results = self.generate(rows)
        for result in results:
            self.assertEqual(result.status, "Generated", result.reason)
            pic = b.picture_candidates(result.source)[0]
            with Image.open(result.source.parent / result.names[0]) as saved:
                self.assertEqual(saved.size, pic.image.size)
                self.assertEqual(saved.tobytes(), pic.image.tobytes())
            self.assertEqual(fingerprint(result.source), before[tables / result.source.stem / result.source.name])
        self.assertEqual(before, {p:fingerprint(p) for p in paths})


def seg_fixture(folder, name, scores, displays="", tags=("BackglassImage",)):
    """A B2S file whose scoring comes from <Scores> reels, like a seg table."""
    source = fixture(folder, name, tags=tags)
    text = source.read_text()
    text = text.replace("</DirectB2SData>",
                        f"<Scores>{scores}</Scores>{displays}</DirectB2SData>")
    source.write_text(text)
    return source


class SegBatchTests(unittest.TestCase):
    """<Score> metadata routes a file to SegDisplay, ahead of everything else."""

    REEL = ('<Score Parent="Backglass" ID="1" Digits="16" Spacing="5" '
            'LocX="100" LocY="200" Width="400" Height="80"/>')

    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.stop = threading.Event()
        self.log = []

    def generate(self, rows, **kwargs):
        return b.generate_batch(rows, kwargs.pop("replace", False), b.NO_STYLE,
                                b.OMIT_SOURCE, (128, 32), self.stop,
                                self.log.append, **kwargs)

    def test_score_metadata_beats_authored_displays(self):
        displays = ('<Displays><DMD Target="Backglass" X="1" Y="2" W="300" H="80"/>'
                    '</Displays>')
        source = seg_fixture(self.base, "Mixed", self.REEL, displays)
        before = fingerprint(source)
        row, _ = b.inspect_batch(source)
        # The authored <Displays> skip must not fire: metadata wins.
        self.assertEqual(row.status, "Ready", row.reason)
        self.assertTrue(row.seg)
        self.assertIn("reel", row.detection)
        results = self.generate([row])
        self.assertEqual(results[0].status, "Generated", results[0].reason)
        layout = source.with_suffix(".nix").read_text()
        self.assertIn("- SegDisplay", layout)
        self.assertIn("Rect: [100,200,400,80]", layout)
        # No PNG is ever extracted for a seg file, and the B2S stays untouched.
        self.assertFalse((self.base / b.suggest_png_name(source)).exists())
        self.assertEqual(fingerprint(source), before)
        # In-file mode only writes DMD overlays; seg rows are skipped there.
        rows = b.scan_batch([self.base], True, self.stop, self.log.append)
        results = self.generate(rows, in_file=True)
        self.assertEqual(results[0].status, "Skipped")
        self.assertIn(".nix", results[0].reason)

    def test_out_of_bounds_reels_need_review(self):
        bad = '<Score Digits="16" Spacing="5" LocX="700" LocY="10" Width="400" Height="80"/>'
        source = seg_fixture(self.base, "Bounds", self.REEL + bad)
        row, _ = b.inspect_batch(source)
        self.assertEqual(row.status, "Needs Review")
        self.assertIn("do not fit", row.reason)
        self.assertEqual(len(row.reels), 1)

    def test_score_reels_without_artwork_are_skipped(self):
        source = seg_fixture(self.base, "NoArt", self.REEL, tags=())
        row, _ = b.inspect_batch(source)
        self.assertEqual(row.status, "Skipped")
        self.assertIn("artwork", row.reason)

    def test_dmd_parented_reels_with_authored_displays_seg_route(self):
        # RUSH-style: every reel sits on the DMD art. Metadata still wins
        # over the authored <Displays> skip: the file becomes a seg file
        # whose ScoreView section spans the DMD art in DMD coordinates.
        reel = ('<Score Parent="DMD" Digits="14" Spacing="5" '
                'LocX="15" LocY="11" Width="444" Height="55"/>')
        displays = ('<Displays><DMD Target="Backglass" X="397" Y="1361" '
                    'W="937" H="205"/></Displays>')
        source = seg_fixture(self.base, "Rush", reel, displays, tags=("DMDImage",))
        row, _ = b.inspect_batch(source)
        self.assertTrue(row.seg)
        self.assertEqual(row.status, "Ready", row.reason)
        results = self.generate([row])
        self.assertEqual(results[0].status, "Generated", results[0].reason)
        layout = source.with_suffix(".nix").read_text()
        self.assertIn("- ScoreView", layout)
        self.assertIn("Rect: [15,11,444,55]", layout)
        self.assertNotIn("- Backglass", layout)

    def test_dmd_only_reels_emit_scoreview_section(self):
        # Sword of Fury style: DMD-parented reels are seg-routed too, never
        # dropped and never sent to DMD image detection.
        reel = ('<Score Parent="DMD" Digits="7" Spacing="5" '
                'LocX="78" LocY="40" Width="399" Height="69"/>')
        source = seg_fixture(self.base, "Sof", reel, tags=("DMDImage",))
        row, _ = b.inspect_batch(source)
        self.assertTrue(row.seg)
        self.assertEqual(row.status, "Ready", row.reason)
        results = self.generate([row])
        self.assertEqual(results[0].status, "Generated", results[0].reason)
        layout = source.with_suffix(".nix").read_text()
        self.assertIn("- ScoreView", layout)
        self.assertIn("Rect: [78,40,399,69]", layout)

    def test_mixed_parents_emit_both_sections_in_batch(self):
        # Dark Chaos style: one backglass reel plus DMD reels produce both
        # sections; each spans its own artwork.
        reels = (self.REEL +
                 '<Score Parent="DMD" Digits="16" Spacing="5" '
                 'LocX="15" LocY="11" Width="444" Height="55"/>')
        source = seg_fixture(self.base, "Chaos", reels,
                             tags=("BackglassImage", "DMDImage"))
        row, _ = b.inspect_batch(source)
        self.assertTrue(row.seg)
        self.assertEqual(row.status, "Ready", row.reason)
        results = self.generate([row])
        self.assertEqual(results[0].status, "Generated", results[0].reason)
        layout = source.with_suffix(".nix").read_text()
        self.assertIn("- Backglass", layout)
        self.assertIn("- ScoreView", layout)
        self.assertIn("Rect: [100,200,400,80]", layout)
        self.assertIn("Rect: [15,11,444,55]", layout)

    def test_seated_dmd_reels_emit_backglass_grill_rects(self):
        # Cyclone style: DMD-parented reels plus a non-zero
        # <DMDDefaultLocation> seat the reels in the backglass grill. The
        # seated copies join the Backglass section ahead of the ScoreView
        # originals; the authored reel count stays one.
        reel = ('<Score Parent="DMD" Digits="7" Spacing="5" '
                'LocX="15" LocY="11" Width="444" Height="55"/>')
        source = seg_fixture(self.base, "Cyc", reel,
                             tags=("BackglassImage", "DMDImage"))
        source.write_text(source.read_text().replace(
            "</DirectB2SData>",
            '<DMDDefaultLocation LocX="100" LocY="250" /></DirectB2SData>'))
        before = fingerprint(source)
        row, _ = b.inspect_batch(source)
        self.assertTrue(row.seg)
        self.assertEqual(row.status, "Ready", row.reason)
        self.assertIn("1 reel(s)", row.detection)
        results = self.generate([row])
        self.assertEqual(results[0].status, "Generated", results[0].reason)
        layout = source.with_suffix(".nix").read_text()
        backglass, scoreview = layout.split("- ScoreView", 1)
        self.assertIn("Rect: [115,261,444,55]", backglass)
        self.assertIn("Rect: [15,11,444,55]", scoreview)
        self.assertIn("Src: ctrl://default/seg?id=0", backglass)
        self.assertIn("Src: ctrl://default/seg?id=1", scoreview)
        self.assertEqual(fingerprint(source), before)

    def test_zero_dmd_default_location_seats_nothing(self):
        # (0, 0) is the unset default (Dark Chaos, STNG): the DMD reels
        # stay ScoreView-only and no Backglass section appears.
        reel = ('<Score Parent="DMD" Digits="7" Spacing="5" '
                'LocX="15" LocY="11" Width="444" Height="55"/>')
        source = seg_fixture(self.base, "Zero", reel,
                             tags=("BackglassImage", "DMDImage"))
        source.write_text(source.read_text().replace(
            "</DirectB2SData>",
            '<DMDDefaultLocation LocX="0" LocY="0" /></DirectB2SData>'))
        row, _ = b.inspect_batch(source)
        self.assertEqual(row.status, "Ready", row.reason)
        results = self.generate([row])
        self.assertEqual(results[0].status, "Generated", results[0].reason)
        layout = source.with_suffix(".nix").read_text()
        self.assertNotIn("- Backglass", layout)
        self.assertIn("- ScoreView", layout)

    def test_hybrid_file_with_saved_stamp_exports_dmd_visual(self):
        # Dark Chaos style: score reels plus a saved <DMD> stamp on the DMD
        # art. Batch picks the stamp up and leads the ScoreView section with
        # the DMD art as Picture plus the DMD visual.
        reels = (self.REEL +
                 '<Score Parent="DMD" Digits="16" Spacing="5" '
                 'LocX="15" LocY="11" Width="444" Height="55"/>')
        displays = ('<Displays><DMD Target="ScoreView" X="16" Y="256" '
                    'W="768" H="100" Dots="128,32"/></Displays>')
        source = seg_fixture(self.base, "Chaos", reels, displays,
                             tags=("BackglassImage", "DMDImage"))
        before = fingerprint(source)
        row, pic = b.inspect_batch(source)
        self.assertTrue(row.seg)
        self.assertEqual(row.status, "Ready", row.reason)
        self.assertEqual(row.seg_dmd, (16, 256, 768, 100))
        self.assertIn("DMD stamp", row.detection)
        # Generation exports the DMD art, not the backglass art.
        self.assertEqual(pic.element_name, "DMDImage")
        results = self.generate([row])
        self.assertEqual(results[0].status, "Generated", results[0].reason)
        self.assertTrue((source.parent / row.names[0]).is_file())
        layout = source.with_suffix(".nix").read_text()
        self.assertIn("- Backglass", layout)
        scoreview = layout.split("- ScoreView", 1)[1]
        self.assertIn("- Picture:", scoreview)
        self.assertIn(f"Image: ./{row.names[0]}", scoreview)
        self.assertIn("- DMD:", scoreview)
        self.assertIn("Rect: [16,256,768,100]", scoreview)
        self.assertIn("Size: [128,32]", scoreview)
        # The DMD-parented reel follows the DMD visual in the same section.
        self.assertIn("Rect: [15,11,444,55]", scoreview)
        self.assertEqual(fingerprint(source), before)

    def test_hybrid_without_usable_stamp_stays_nix_only(self):
        # A stamp that does not fit the DMD art is ignored: no PNG export,
        # no DMD visual — just the reel sections.
        reels = (self.REEL +
                 '<Score Parent="DMD" Digits="16" Spacing="5" '
                 'LocX="15" LocY="11" Width="444" Height="55"/>')
        displays = ('<Displays><DMD Target="ScoreView" X="700" Y="400" '
                    'W="768" H="100"/></Displays>')
        source = seg_fixture(self.base, "Chaos2", reels, displays,
                             tags=("BackglassImage", "DMDImage"))
        row, _ = b.inspect_batch(source)
        self.assertEqual(row.status, "Ready", row.reason)
        self.assertIsNone(row.seg_dmd)
        self.assertNotIn("DMD stamp", row.detection)
        results = self.generate([row])
        self.assertEqual(results[0].status, "Generated", results[0].reason)
        self.assertFalse((source.parent / row.names[0]).exists())
        layout = source.with_suffix(".nix").read_text()
        self.assertNotIn("- Picture:", layout)
        self.assertNotIn("- DMD:", layout)

    def test_seg_family_combo_overrides_digit_detection(self):
        # 16-digit reels auto-classify as Williams; the batch combo wins.
        source = seg_fixture(self.base, "Family", self.REEL)
        row, _ = b.inspect_batch(source)
        results = self.generate([row], seg_family="Gottlieb")
        self.assertEqual(results[0].status, "Generated", results[0].reason)
        self.assertIn("Type: Gottlieb", source.with_suffix(".nix").read_text())

    def test_seg_generation_backs_up_existing_nix(self):
        source = seg_fixture(self.base, "Rerun", self.REEL)
        row, _ = b.inspect_batch(source)
        self.assertEqual(row.status, "Ready", row.reason)
        self.generate([row])
        nix = source.with_suffix(".nix")
        nix.write_bytes(b"personal settings")
        rows = b.scan_batch([self.base], True, self.stop, self.log.append)
        # Replacement off: the existing .nix holds the row back.
        self.assertEqual(rows[0].existing, ".nix")
        results = self.generate(rows)
        self.assertEqual(results[0].status, "Skipped")
        results = self.generate(rows, replace=True)
        self.assertEqual(results[0].status, "Generated", results[0].reason)
        self.assertEqual(next(self.base.glob("*.nix.bak-*")).read_bytes(), b"personal settings")


if __name__ == "__main__":
    unittest.main()
