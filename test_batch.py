"""Offline batch tests. All writes are confined to a new temporary tree."""
import base64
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


def fixture(folder, name, tags=("DMDImage",), value=None):
    folder.mkdir(parents=True, exist_ok=True)
    source = folder / (name + ".directb2s")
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

    def generate(self, rows, replace=False, style="Neon Plasma", progress=None):
        return b.generate_batch(rows, replace, style, 0, (128, 32), self.stop, progress or self.log.append)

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
        self.assertFalse(batch.window.winfo_viewable())
        app.batch_button.invoke()
        root.update()
        batch.style.current(2)
        app.dmd_id.set("2")
        with patch.object(messagebox,"askyesno", side_effect=[False, True]) as prompt, \
             patch.object(messagebox,"showinfo") as info:
            batch.generate_button.invoke()
            self.assertFalse(self.source.with_suffix(".nix").exists())
            batch.generate_button.invoke()
            wait()
            self.assertEqual(prompt.call_count, 2)
            self.assertIn("Generated 1", info.call_args.args[1])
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


if __name__ == "__main__":
    unittest.main()
