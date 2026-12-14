"""Development-only tests. Run with py -3 -B -m unittest -v test_builder."""
from pathlib import Path
import base64
import hashlib
import io
import os
import subprocess
import sys
import tempfile
import tkinter as tk
from tkinter import messagebox
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from PIL import Image, ImageDraw
import b2s_to_nixie as b

TITLE = "AC-DC LUCI Premium (Stern 2013)"
PNG = "ACDC_LUCI_Premium_2013_FullDMD-Nixie.png"
TABLES = os.environ.get("NIXIE_TEST_TABLES")
LIVE = Path(TABLES) / TITLE / (TITLE + ".directb2s") if TABLES else None


def make_file(path):
    root = ET.Element("DirectB2SData")
    images = ET.SubElement(root, "Images")
    art = Image.new("RGB", (800, 600), "#356abc")
    pen = ImageDraw.Draw(art)
    pen.rectangle((100, 70, 699, 219), fill="black")
    pen.rectangle((140, 340, 659, 539), fill="black")
    for name, image in [("BackglassImage", Image.new("RGB", (1920, 1080), "white")),
                        ("DMDImage", art)]:
        out = io.BytesIO()
        image.save(out, format="PNG")
        ET.SubElement(images, name, Value=base64.b64encode(out.getvalue()).decode())
    ET.ElementTree(root).write(path)


def widgets(parent):
    for child in parent.winfo_children():
        yield child
        yield from widgets(child)


class Builder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / TITLE
        self.folder.mkdir()
        self.source = self.folder / (TITLE + ".directb2s")
        make_file(self.source)
        self.original = self.source.read_bytes()

    def tearDown(self):
        self.assertEqual(self.original, self.source.read_bytes())

    def test_names_and_conflicts(self):
        self.assertEqual(b.suggest_png_name(self.source), PNG)
        self.assertEqual(b.suggest_png_name(Path("Café  O'Neil! (Bally 1992).directb2s")),
                         "Cafe_ONeil_1992_FullDMD-Nixie.png")
        name = b.suggest_nix_name(self.source)
        self.assertEqual(name, TITLE + ".nix")
        table = self.folder / (TITLE + " v1.2 rc2.vpx")
        table.touch()
        self.assertFalse(b.layout_notice(self.source, name))
        table.with_suffix(".nix").touch()
        self.assertIn("precedence", b.layout_notice(self.source, name))
        (self.folder / "second version.vpx").touch()
        self.assertIn("2 tables", b.layout_notice(self.source, name))
        for bad in ('"Art.png"', 'a b.png', '../a.png', 'sub\\a.png', 'NUL.png', '.png', 'a.directb2s'):
            with self.assertRaises(ValueError):
                b.validate_filename(bad, ".png")

    def test_detection(self):
        pics = b.picture_candidates(self.source)
        self.assertEqual([p.element_name for p in pics], ["DMDImage", "BackglassImage"])
        self.assertEqual([d.rect for d in b.detect_dmd_openings(pics[0].image)],
                         [(100, 70, 600, 150), (140, 340, 520, 200)])
        for color in ("white", "black", "#090909"):
            im = Image.new("RGB", (640, 360), color)
            self.assertFalse(b.detect_dmd_openings(im))
            if color == "#090909":
                ImageDraw.Draw(im).rectangle((80, 190, 559, 309), fill="black")
                self.assertFalse(b.detect_dmd_openings(im))
        im = Image.new("RGB", (640, 480), "white")
        draw = ImageDraw.Draw(im)
        draw.rectangle((5, 10, 264, 269), fill="black")
        draw.rectangle((90, 310, 549, 429), fill="#181818")
        draw.line((310, 310, 310, 0), fill="black", width=6)
        self.assertEqual(b.detect_dmd_openings(im)[0].rect, (90, 310, 460, 120))

    @unittest.skipUnless(LIVE and LIVE.is_file(), "Optional AC/DC sample unavailable")
    def test_read_only_acdc(self):
        digest = hashlib.sha256(LIVE.read_bytes()).hexdigest()
        pic = b.picture_candidates(LIVE)[0]
        self.assertEqual((pic.element_name, pic.width, pic.height), ("DMDImage", 1920, 1080))
        found = b.detect_dmd_openings(pic.image)[0]
        self.assertGreater(b._overlap_ratio(found.rect, (156, 651, 1606, 363)), .85)
        x, y, w, h = found.rect
        crop = pic.image.crop((x, y, x+w, y+h)).convert("L")
        self.assertGreater(sum(crop.histogram()[:16]) / (w*h), .99)
        # Always use the temporary fixture's destination, never LIVE.
        png, nix, _ = b.save_outputs(pic, self.source, found.rect, "Neon Plasma",
                                     TITLE + ".nix", 0, (128, 32), PNG)
        with Image.open(png) as saved:
            self.assertEqual(saved.size, (1920, 1080))
            self.assertEqual(saved.tobytes(), pic.image.tobytes())
        self.assertIn("Image: ./" + PNG, nix.read_text())
        self.assertEqual(hashlib.sha256(LIVE.read_bytes()).hexdigest(), digest)

    def test_bounds(self):
        for bad in [("", "0", "20", "20"), ("a", "0", "10", "10"), ("-1", "0", "4", "4"),
                    ("0", "0", "3", "4"), ("5", "0", "100", "102")]:
            with self.assertRaises(ValueError):
                b.parse_rectangle_fields(bad, 100, 100)
        rect = (10, 20, 40, 40)
        self.assertEqual(b.resize_rectangle(rect, -100, -100, 100, 100), (10, 20, 4, 4))
        self.assertEqual(b.resize_rectangle(rect, 100, 100, 100, 100), (10, 20, 90, 80))
        self.assertEqual(b.nudge_rectangle(rect, -100, 100, 100, 100), (0, 60, 40, 40))

    def test_cli(self):
        args = [sys.executable, "-B", b.__file__, str(self.source), "--rect", "10", "15", "320", "80",
                "--display-id", "1", "--dots", "64", "16", "--image", "BackglassImage"]
        def run(*flags):
            return subprocess.run(args + list(flags), capture_output=True, text=True)
        first = run()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("Created " + PNG, first.stdout)
        layout = self.source.with_suffix(".nix").read_text()
        for field in ("Width: 1920", "display?id=1", "Size: [64,16]", "Rect: [10,15,320,80]"):
            self.assertIn(field, layout)
        self.assertNotEqual(run().returncode, 0)
        self.assertIn("Replaced " + PNG, run("--backup-existing").stdout)
        self.assertEqual(len(list(self.folder.glob("*.bak-*"))), 2)

    def app(self, dpi=96):
        root = tk.Tk()
        root.attributes("-alpha", 0.0)
        root.tk.call("tk", "scaling", dpi / 72)
        errors = []
        root.report_callback_exception = lambda *args: errors.append(args[1])
        self.addCleanup(self.assertEqual, errors, [])
        self.addCleanup(root.destroy)
        for name in ("askyesno", "showwarning", "showinfo", "showerror"):
            dialog = patch.object(messagebox, name, return_value=True)
            setattr(self, name, dialog.start())
            self.addCleanup(dialog.stop)
        with patch.object(tk, "Tk", return_value=root):
            app = b.create_app()
        root.geometry("930x580")
        root.update()
        app.load_file(self.source)
        root.update()
        return app

    def check_box(self, app, expected):
        self.assertEqual(app.rect, expected)
        self.assertEqual(tuple(int(v.get()) for v in (app.x, app.y, app.w, app.h)), expected)
        x, y, w, h = expected
        ox, oy, sw, sh = app.preview_bounds
        sx, sy = sw / app.current.width, sh / app.current.height
        self.assertEqual(app.canvas.coords("selection"),
                         [ox + x*sx, oy + y*sy, ox + (x+w)*sx, oy + (y+h)*sy])

    def test_gui_keys(self):
        app = self.app()
        root = app.root
        app.canvas.focus_force()
        root.update()
        self.check_box(app, (100, 70, 600, 150))
        app.next_button.invoke()
        self.check_box(app, (140, 340, 520, 200))
        app.next_button.invoke()
        for key, state, expected in [
            ("Right", 0, (101, 70, 600, 150)), ("Down", 1, (101, 80, 600, 150)),
            ("Left", 1, (91, 80, 600, 150)), ("Up", 0, (91, 79, 600, 150)),
            ("Right", 4, (91, 79, 601, 150)), ("Left", 4, (91, 79, 600, 150)),
            ("Down", 4, (91, 79, 600, 151)), ("Up", 4, (91, 79, 600, 150)),
            ("Right", 5, (91, 79, 610, 150)), ("Up", 5, (91, 79, 610, 140)),
            ("Left", 5, (91, 79, 600, 140)), ("Down", 5, (91, 79, 600, 150))]:
            app.canvas.event_generate("<KeyPress-" + key + ">", state=state)
            root.update()
            self.check_box(app, expected)
        for entry in widgets(root):
            if entry.winfo_class() != "TEntry":
                continue
            entry.focus_force()
            root.update()
            self.assertIs(root.focus_get(), entry)
            entry.selection_clear()
            entry.icursor(0)
            entry.event_generate("<KeyPress-Right>", state=0)
            self.assertEqual(entry.index("insert"), 1)
            entry.event_generate("<KeyPress-Left>", state=5)
            self.check_box(app, expected)
        for var, n in zip((app.x, app.y, app.w, app.h), (20, 30, 400, 100)):
            var.set(n)
        app.apply_rect()
        self.check_box(app, (20, 30, 400, 100))
        self.assertEqual(list(self.folder.iterdir()), [self.source])

    def test_preview_mouse_and_fallback(self):
        app = self.app()
        app.canvas.focus_force()
        app.source_menu.current(1)
        app.source_menu.event_generate("<<ComboboxSelected>>")
        app.root.update()
        self.assertIsNone(app.rect)
        self.assertIn("manually", app.status.get())
        app.generate_button.invoke()
        self.showwarning.assert_called_once()
        self.assertEqual(list(self.folder.iterdir()), [self.source])
        app.lock_ratio.set(False)
        c = app.canvas
        def drag(x, y, x2, y2):
            c.event_generate("<ButtonPress-1>", x=x, y=y)
            c.event_generate("<B1-Motion>", x=x2, y=y2)
            c.event_generate("<ButtonRelease-1>", x=x2, y=y2)
            app.root.update()
        for size in ("850x720", "1160x480"):
            app.root.geometry(size)
            app.root.update()
            ox, oy, sw, sh = app.preview_bounds
            self.assertEqual(c.bbox("art"), (ox, oy, ox+sw, oy+sh))
            self.assertEqual((ox, oy), ((c.winfo_width()-sw)//2, (c.winfo_height()-sh)//2))
            self.assertLessEqual(abs(sw - sh*16/9), 1)
            drag(ox+sw, oy+sh, ox, oy)
            self.check_box(app, (0, 0, 1920, 1080))
            drag(0, 0, ox+20, oy+20)
            self.check_box(app, (0, 0, 1920, 1080))
            drag(ox+30, oy+20, ox+sw-30, oy+sh-20)
            x, y = round(30*1920/sw), round(20*1080/sh)
            self.check_box(app, (x, y, 1920-2*x, 1080-2*y))
            c.event_generate("<KeyPress-Left>", state=5)
            self.check_box(app, (x, y, 1910-2*x, 1080-2*y))
        app.lock_ratio.set(True)
        drag(ox, oy, ox+sw, oy+sh)
        self.check_box(app, (0, 0, 1920, 480))
        app.generate_button.invoke()
        with Image.open(self.folder / PNG) as png:
            self.assertEqual(png.size, (1920, 1080))

    def test_styles_and_backups(self):
        app = self.app()
        self.assertEqual(app.style.get(), "Neon Plasma")
        self.assertEqual(app.png_name.get(), PNG)
        app.png_name.set("Edited.png")
        png, nix = self.folder / "Edited.png", self.source.with_suffix(".nix")
        combo = next(w for w in widgets(app.root) if w.winfo_class() == "TCombobox" and w != app.source_menu)
        self.assertEqual(tuple(combo["values"]), b.STYLES)
        for i, style in enumerate(b.STYLES):
            combo.current(i)
            app.generate_button.invoke()
            if i == 0:
                self.askyesno.assert_not_called()
                self.assertIn("Created Edited.png", self.showinfo.call_args.args[1])
            else:
                self.assertIn("Replaced Edited.png", self.showinfo.call_args.args[1])
                self.assertIn("Backup Edited.png.bak-", self.showinfo.call_args.args[1])
                self.assertTrue(any(p.read_bytes() == previous for p in self.folder.glob("*.nix.bak-*")))
            previous = nix.read_bytes()
            layout = previous.decode()
            lines = [line.strip() for line in layout.splitlines() if "Style:" in line]
            self.assertEqual(lines[0], "# Style: Legacy VPX (unsupported in VPX 10.9 build 7328)")
            self.assertEqual(lines[1:], [("" if alt == style else "# ") + "Style: " + alt for alt in b.STYLES])
            for line in ("Image: ./Edited.png", "Src: ctrl://PinMAME/display?id=0", "Size: [128,32]",
                         "Rect: [0,0,800,600]", "Rect: [100,70,600,150]", "Fit: Contain"):
                self.assertIn(line, layout)
        backups = list(self.folder.glob("*.png.bak-*"))
        self.assertEqual(len(backups), 5)
        for path in backups:
            self.assertRegex(path.name, r"\.bak-\d{8}-\d{6}-\d{6}$")
            self.assertEqual(path.read_bytes(), png.read_bytes())
        self.askyesno.return_value = False
        app.style.set("Neon Plasma")
        app.generate_button.invoke()
        self.assertEqual(nix.read_bytes(), previous)
        self.assertEqual(len(list(self.folder.glob("*.bak-*"))), 10)
        self.showerror.assert_not_called()
        self.showwarning.assert_not_called()

    def check_dpi(self, dpi):
        app = self.app(dpi)
        root = app.root
        for size in ("800x480", "1024x600", "1160x700"):
            root.geometry(size)
            root.update()
            for btn in (app.generate_button, app.next_button):
                self.assertTrue(btn.winfo_ismapped())
                self.assertGreaterEqual(btn.winfo_width(), btn.winfo_reqwidth())
                self.assertLessEqual(btn.winfo_rootx()+btn.winfo_width(), root.winfo_rootx()+root.winfo_width())
            btn = app.generate_button
            self.assertLessEqual(btn.winfo_rooty()+btn.winfo_height(), root.winfo_rooty()+root.winfo_height())
            self.assertGreaterEqual(btn.winfo_rooty(), app.canvas.winfo_rooty()+app.canvas.winfo_height())
            app.side_canvas.yview_moveto(1)
            root.update()
            self.assertAlmostEqual(app.side_canvas.yview()[1], 1)
            ox, oy, sw, sh = app.preview_bounds
            self.assertLessEqual(abs(sw - sh*4/3), 1)
            self.assertGreaterEqual(min(ox, oy), 6)
            self.check_box(app, (100, 70, 600, 150))

    def test_100_percent(self):
        self.check_dpi(96)

    def test_125_percent(self):
        self.check_dpi(120)

    def test_150_percent(self):
        self.check_dpi(144)


if __name__ == "__main__":
    unittest.main()
