"""Development-only tests. Run with py -3 -B -m unittest -v test_builder."""
from pathlib import Path
import base64
import hashlib
import io
import os
import shutil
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
        # In-file save tests change the source on purpose; they verify the
        # change is surgical themselves. Every other test must leave it alone.
        self.source_written = False

    def tearDown(self):
        if not self.source_written:
            self.assertEqual(self.original, self.source.read_bytes())

    def write_displays(self, dmd='<DMD Target="ScoreView" Source="ctrl://PinMAME/display?id=3" '
                                 'X="100" Y="70" W="600" H="150" Style="Red LED" Dots="64,16"/>'):
        """Give the fixture file an authored <Displays> section."""
        self.source_written = True
        text = self.source.read_text()
        self.source.write_text(text.replace("</DirectB2SData>",
                                            f"<Displays>{dmd}</Displays></DirectB2SData>"))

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

    def test_detection_minimum_width_share(self):
        # A dark panel narrower than DMD_MIN_WIDTH_SHARE of the artwork is
        # grill art or a light slot, never a DMD opening (Star Trek TNG's
        # 18%-wide false candidate). The same panel widened past the share
        # is detected.
        for width, expected in ((100, False), (300, True)):
            high = round(width / b.DMD_ASPECT_CENTER)
            im = Image.new("RGB", (640, 360), "white")
            ImageDraw.Draw(im).rectangle((20, 30, 19 + width, 29 + high),
                                         fill="black")
            hits = b.detect_dmd_openings(im)
            self.assertEqual(bool(hits), expected, f"width {width}")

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

    def test_dark_boost_image(self):
        # Identical tones keep exactly the same colour ...
        flat = Image.new("RGB", (32, 8), (5, 5, 5))
        boosted = b.dark_boost_image(flat)
        self.assertEqual(boosted.getpixel((2, 4)), boosted.getpixel((29, 4)))
        # ... while near-identical dark tones come out completely
        # different. The images are big enough for the median filter to
        # behave; 5 and 8 fall in neighbouring bands (width 8).
        img = Image.new("RGB", (32, 8), (5, 5, 5))
        for x in range(16, 32):
            for y in range(8):
                img.putpixel((x, y), (8, 8, 8))
        boosted = b.dark_boost_image(img)
        first, second = boosted.getpixel((2, 4)), boosted.getpixel((29, 4))
        self.assertGreater(max(abs(a - c) for a, c in zip(first, second)), 60)
        # An alpha band is passed through unchanged.
        rgba = Image.new("RGBA", (16, 16), (5, 5, 5, 128))
        self.assertEqual(b.dark_boost_image(rgba).getchannel("A").getextrema(),
                         (128, 128))

    def test_cli(self):
        args = [sys.executable, "-B", b.__file__, str(self.source), "--rect", "10", "15", "320", "80",
                "--source", "ctrl://PinMAME/display?id=1", "--dots", "64", "16", "--image", "BackglassImage"]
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

    def test_cli_b2spro(self):
        pro = self.folder / "Nested" / "Table.B2SPro"
        pro.parent.mkdir()
        shutil.copyfile(self.source, pro)
        done = subprocess.run([sys.executable, "-B", b.__file__, str(pro),
                               "--rect", "10", "15", "320", "80"], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((pro.parent / "Table_FullDMD-Nixie.png").is_file())
        self.assertTrue(pro.with_suffix(".nix").is_file())
        self.assertEqual(self.original, self.source.read_bytes())
        bad = self.folder / "notes.txt"
        bad.write_text("hello")
        rejected = subprocess.run([sys.executable, "-B", b.__file__, str(bad),
                                   "--rect", "1", "1", "10", "10"], capture_output=True, text=True)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn(".directb2s or .B2SPro", rejected.stderr)

    def test_overlay_helpers(self):
        pics = b.picture_candidates(self.source)
        self.assertEqual([p.element_name for p in pics], ["DMDImage", "BackglassImage"])
        self.assertEqual(b.overlay_target("DMDImage"), "ScoreView")
        self.assertEqual(b.overlay_target("DMDOffImage"), "ScoreView")
        self.assertEqual(b.overlay_target("BackglassImage"), "Backglass")
        self.assertEqual(b.overlay_image_index(pics, "ScoreView"), 0)
        self.assertEqual(b.overlay_image_index(pics, "Backglass"), 1)
        self.assertIsNone(b.overlay_image_index(pics[:1], "Backglass"))
        self.assertEqual(b.overlay_view_dims(pics, "ScoreView"), (800, 600))
        self.assertEqual(b.overlay_view_dims(pics, "Backglass"), (1920, 1080))
        self.assertIsNone(b.overlay_view_dims(pics[:1], "Backglass"))
        self.assertEqual(b.scale_rect((100, 60, 400, 80), 800, 600, 1600, 1200), (200, 120, 800, 160))
        self.assertEqual(b.scale_rect((1, 2, 3, 4), 800, 600, 800, 600), (1, 2, 3, 4))
        element = b.overlay_dmd_element("ScoreView", (10, 20, 300, 80), "Red LED", b.OMIT_SOURCE, (64, 16))
        # The plugin omits Source for the default display.
        self.assertEqual(element, '<DMD Target="ScoreView" X="10" Y="20" W="300" H="80" '
                                  'Style="Red LED" Dots="64,16"/>')
        element = b.overlay_dmd_element("Backglass", (1, 2, 3, 4), "Green LED",
                                        "ctrl://PinMAME/display?id=7", (128, 32))
        self.assertIn('Source="ctrl://PinMAME/display?id=7"', element)
        for bad in (("Legacy VPX", b.OMIT_SOURCE), ("Neon Plasma", "http://example.com")):
            with self.assertRaises(ValueError):
                b.overlay_dmd_element("ScoreView", (1, 2, 3, 4), bad[0], bad[1], (64, 16))
        # Source validation: empty and the sentinel mean "plugin default",
        # everything else must be a plain ctrl:// controller URI.
        self.assertEqual(b.validate_source(""), b.OMIT_SOURCE)
        self.assertEqual(b.validate_source(b.OMIT_SOURCE), b.OMIT_SOURCE)
        self.assertEqual(b.validate_source("ctrl://FlexDMD/display?id=0"), "ctrl://FlexDMD/display?id=0")
        for bad in ("http://example.com", "ctrl://a b", "ctrl://a<b>", "ctrl://" + "x" * 200):
            with self.assertRaises(ValueError):
                b.validate_source(bad)
        # The .nix layout omits Src for the default display and carries any
        # other URI verbatim.
        layout = b.render_layout("t.png", 800, 450, (0, 0, 800, 200), "Red LED")
        self.assertNotIn("Src:", layout)
        layout = b.render_layout("t.png", 800, 450, (0, 0, 800, 200), "Red LED", "ctrl://default/seg?id=2")
        self.assertIn("Src: ctrl://default/seg?id=2", layout)

    def test_saved_overlay_prefill(self):
        self.write_displays()
        app = self.app()
        app.root.update()
        self.check_box(app, (100, 70, 600, 150))
        self.assertEqual(app.style.get(), "Red LED")
        self.assertEqual((app.dots_x.get(), app.dots_y.get()), ("64", "16"))
        self.assertEqual(app.dmd_source.get(), "ctrl://PinMAME/display?id=3")
        self.assertIn("Loaded the overlay", app.status.get())
        # Auto-detect must still work after a saved load, and the file's own
        # saved rectangle is proposed as candidate 1.
        app.auto_detect()
        app.root.update()
        self.check_box(app, (100, 70, 600, 150))
        self.assertIn("Candidate 1/3", app.status.get())
        self.assertIn("already saves", app.status.get())

    def test_saved_overlay_bad_rect_falls_back(self):
        self.write_displays('<DMD Target="ScoreView" X="-5" Y="70" W="600" H="150"/>')
        app = self.app()
        app.root.update()
        self.check_box(app, (100, 70, 600, 150))
        self.assertIn("The saved rectangle was unusable.", app.status.get())

    def test_saved_overlay_prefill_both_targets(self):
        # A file with a ScoreView and a Backglass record restores both at once.
        self.write_displays('<DMD Target="ScoreView" X="100" Y="70" W="600" H="150" Dots="64,16"/>'
                            '<DMD Target="Backglass" X="200" Y="300" W="800" H="200" Dots="128,32"/>')
        app = self.app()
        app.root.update()
        self.assertEqual(app.rects_by_image[0], (100, 70, 600, 150))
        self.assertEqual(app.rects_by_image[1], (200, 300, 800, 200))
        self.check_box(app, (100, 70, 600, 150))
        app.source_menu.current(1)
        app.select_image(autodetect=False)
        app.root.update()
        self.check_box(app, (200, 300, 800, 200))
        # Shared settings come from the first record.
        self.assertEqual((app.dots_x.get(), app.dots_y.get()), ("64", "16"))

    def test_two_positions_survive_image_switch(self):
        # Positioning DMD art and backglass art must not remove each other,
        # and an in-file save writes both <DMD> records.
        self.source_written = True
        app = self.app()
        app.output_mode.set("b2s")
        app.update_mode()
        self.use_dmd(app)
        app.set_rect((100, 70, 600, 150), "DMD opening placed.")
        app.source_menu.current(1)
        app.select_image()
        app.root.update()
        # The plain white backglass art offers no detection; place it by hand.
        self.assertIsNone(app.rect)
        app.set_rect((200, 300, 800, 200), "Backglass opening placed.")
        # Switching back restores the DMD position instead of clearing it.
        app.source_menu.current(0)
        app.select_image()
        app.root.update()
        self.check_box(app, (100, 70, 600, 150))
        app.generate_button.invoke()
        app.root.update()
        text = self.source.read_text()
        self.assertEqual(text.count("<Displays"), 1)
        self.assertEqual(text.count("<DMD "), 2)
        self.assertIn('<DMD Target="ScoreView" X="100" Y="70" W="600" H="150" '
                      'Dots="128,32"/>', text)
        self.assertIn('<DMD Target="Backglass" X="200" Y="300" W="800" H="200" '
                      'Dots="128,32"/>', text)
        self.assertEqual(app.rects_by_image[0], (100, 70, 600, 150))
        self.assertEqual(app.rects_by_image[1], (200, 300, 800, 200))
        self.assertIn("Saved the DMD overlay into", self.log_text(app))

    def test_gui_save_into_b2s(self):
        app = self.app()
        self.source_written = True
        self.use_dmd(app)
        self.assertEqual(app.generate_button.cget("text"), "Generate PNG + .nix")
        app.output_mode.set("b2s")
        app.update_mode()
        self.assertEqual(app.generate_button.cget("text"), "Save into B2S file")
        # Saving asks nothing: the log strip above the action bar records it.
        app.generate_button.invoke()
        app.root.update()
        self.askyesno.assert_not_called()
        self.showinfo.assert_not_called()
        self.notify.assert_called_once_with(True)
        backups = [p for p in self.folder.iterdir() if ".bak-" in p.name]
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), self.original)
        text = self.source.read_text()
        # The default style "(none)" leaves no Style attribute behind.
        self.assertIn('<DMD Target="ScoreView" X="100" Y="70" W="600" H="150" '
                      'Dots="128,32"/>', text)
        self.assertNotIn("Style=", text)
        self.assertIn("Saved the DMD overlay into", self.log_text(app))
        self.assertIn("Backup: " + backups[0].name, self.log_text(app))
        # An explicit style is still written as a Style attribute.
        app.style.set("Red LED")
        app.generate_button.invoke()
        app.root.update()
        self.assertIn('Style="Red LED"', self.source.read_text())
        # Everything outside the new <Displays> section is byte-identical.
        original_text = self.original.decode()
        head = original_text[:original_text.index("</DirectB2SData>")]
        self.assertTrue(text.startswith(head))
        self.assertTrue(text.endswith("</DirectB2SData>"))
        self.assertIn("<Displays>", text)
        self.assertEqual([p.name for p in self.folder.iterdir()
                          if p.suffix in (".png", ".nix")], [])
        self.assertIn("Saved the overlay", app.status.get())
        # With Make backup off, saving replaces the file without a backup.
        app.backup.set(False)
        app.generate_button.invoke()
        app.root.update()
        self.assertEqual(len([p for p in self.folder.iterdir() if ".bak-" in p.name]), 2)
        self.assertIn("No backup", self.log_text(app))
        self.assertIn("No backup", app.status.get())
        # PNG/.nix mode still works afterwards and never touches the source.
        app.output_mode.set("files")
        app.update_mode()
        app.generate_button.invoke()
        app.root.update()
        self.assertTrue((self.folder / PNG).is_file())
        self.assertEqual(len(list(self.folder.glob("*.bak-*"))), 2)

    def log_text(self, app):
        return "\n".join(app.log_list.get(0, "end"))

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
        # Never let a test run beep through the speakers.
        speaker = patch.object(b, "notify")
        self.notify = speaker.start()
        self.addCleanup(speaker.stop)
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

    def use_dmd(self, app):
        # The default view is the backglass art; tests that position DMD
        # art select it explicitly, just like the sidebar buttons do.
        app.source_menu.current(0)
        app.select_image()
        app.root.update()

    def test_gui_keys(self):
        app = self.app()
        root = app.root
        self.use_dmd(app)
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
        # The default view is the backglass art; switch to the DMD art and
        # back so the switch itself is exercised.
        app.source_menu.current(0)
        app.source_menu.event_generate("<<ComboboxSelected>>")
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

    def test_quick_switch_buttons(self):
        # The fixture has a DMD image and a backglass image.
        app = self.app()
        app.root.update()
        # Backglass art is shown first.
        self.assertEqual(app.current.element_name, "BackglassImage")
        self.assertEqual(app.source_menu.current(), 1)
        # Both buttons are live because the file has both kinds.
        self.assertFalse(app.image_buttons["dmd"].instate(["disabled"]))
        self.assertFalse(app.image_buttons["back"].instate(["disabled"]))
        # Switching to the DMD art and back works both ways.
        app.image_buttons["dmd"].invoke()
        app.root.update()
        self.assertEqual(app.current.element_name, "DMDImage")
        self.check_box(app, (100, 70, 600, 150))
        app.image_buttons["back"].invoke()
        app.root.update()
        self.assertEqual(app.current.element_name, "BackglassImage")
        # The combobox still reflects the button choice.
        self.assertEqual(app.source_menu.current(), 1)

    def test_quick_switch_button_greyed_when_kind_absent(self):
        # A file with only DMD art greys out the Backglass button and shows
        # the DMD art by default.
        self.source_written = True
        tree = ET.parse(self.source)
        images = tree.getroot().find("Images")
        for node in [c for c in images if c.tag == "BackglassImage"]:
            images.remove(node)
        tree.write(self.source)
        app = self.app()
        app.root.update()
        self.assertTrue(app.image_buttons["back"].instate(["disabled"]))
        self.assertFalse(app.image_buttons["dmd"].instate(["disabled"]))
        self.assertEqual(app.current.element_name, "DMDImage")
        self.check_box(app, (100, 70, 600, 150))

    def press(self, app, keysym, state=0, widget=None):
        """Send a key through the real bindings, or straight to the handler
        when event_generate cannot express the combination (synthetic Shift +
        plus becomes asterisk, synthetic equal and KP keys do not dispatch
        at all)."""
        if widget is None:
            app.canvas.event_generate("<KeyPress-" + keysym + ">", state=state)
            app.root.update()
            return
        class Event:
            pass
        event = Event()
        event.keysym, event.state, event.widget = keysym, state, widget
        app.resize_from_key(event)
        app.root.update()

    def test_gui_resize_keys_and_loupe(self):
        app = self.app()
        root = app.root
        self.use_dmd(app)
        app.canvas.focus_force()
        root.update()
        self.check_box(app, (100, 70, 600, 150))
        # Bare keys change both edges by 1 px from the top left.
        self.press(app, "plus")
        self.check_box(app, (100, 70, 601, 151))
        self.press(app, "minus")
        self.check_box(app, (100, 70, 600, 150))
        # On a US layout the bare + key reports the Tk keysym "equal".
        self.press(app, "equal", widget=app.canvas)
        self.check_box(app, (100, 70, 601, 151))
        # Shift changes the width only (Shift + - is Tk keysym
        # "underscore"), Ctrl the height only — always 1 px.
        self.press(app, "underscore", state=1, widget=app.canvas)
        self.check_box(app, (100, 70, 600, 151))
        self.press(app, "equal", state=4, widget=app.canvas)
        self.check_box(app, (100, 70, 600, 152))
        # Both modifiers change both edges again.
        self.press(app, "equal", state=5, widget=app.canvas)
        self.check_box(app, (100, 70, 601, 153))
        self.press(app, "minus", state=1, widget=app.canvas)
        self.check_box(app, (100, 70, 600, 153))
        self.press(app, "minus", state=4, widget=app.canvas)
        self.check_box(app, (100, 70, 600, 152))
        # Numpad keys change both edges.
        self.press(app, "KP_Add", widget=app.canvas)
        self.check_box(app, (100, 70, 601, 153))
        self.press(app, "KP_Subtract", widget=app.canvas)
        self.check_box(app, (100, 70, 600, 152))
        app.set_rect((100, 70, 600, 150), "Reset for the field test.")
        # Text fields keep their own + and -.
        entry = next(w for w in widgets(root) if w.winfo_class() == "TEntry")
        entry.focus_force()
        root.update()
        self.assertIs(root.focus_get(), entry)
        self.press(app, "plus", widget=entry)
        self.check_box(app, (100, 70, 600, 150))
        # The minimum side never shrinks below 4 px.
        app.set_rect((10, 10, 4, 4), "Tiny.")
        self.press(app, "minus", widget=app.canvas)
        self.check_box(app, (10, 10, 4, 4))
        self.press(app, "plus", widget=app.canvas)
        self.check_box(app, (10, 10, 5, 5))
        # The magnifier is fixed at the bottom of the right panel and is
        # always visible; it magnifies the artwork under the cursor.
        self.assertTrue(app.loupe_canvas.winfo_viewable())
        self.assertIsNone(app.loupe_img)
        ox, oy, sw, sh = app.preview_bounds
        app.canvas.event_generate("<Motion>", x=ox + sw // 2, y=oy + sh // 2)
        root.update()
        self.assertIsNotNone(app.loupe_img)
        # The magnified square fills the whole loupe canvas.
        self.assertEqual(app.loupe_canvas.bbox("all"),
                         (0, 0, b.LOUPE_SIZE, b.LOUPE_SIZE))
        # Moving the mouse magnifies another spot in the same place.
        app.canvas.event_generate("<Motion>", x=ox + 20, y=oy + 20)
        root.update()
        self.assertTrue(app.loupe_canvas.winfo_viewable())
        # Moving or resizing the app keeps it in the panel.
        for size in ("880x540+120+90", "930x580"):
            root.geometry(size)
            root.update()
            self.assertTrue(app.loupe_canvas.winfo_viewable())
        # The resizes above triggered a redraw, so refresh the geometry.
        ox, oy, sw, sh = app.preview_bounds
        # While the selection is dragged the loupe follows the moving
        # (second) corner of the rectangle, not the raw cursor: Tk reports
        # that motion as <B1-Motion>.
        app.canvas.event_generate("<ButtonPress-1>", x=ox + 5, y=oy + 5)
        # Drag about 100x100 source px down-right. The 4:1 lock clamps the
        # height to a quarter of the width, so the corner must snap away
        # from the cursor position.
        width, height = app.current.width, app.current.height
        drag_x = ox + 5 + round(100 * sw / width)
        drag_y = oy + 5 + round(100 * sh / height)
        app.canvas.event_generate("<B1-Motion>", x=drag_x, y=drag_y)
        root.update()
        x0, y0 = app.drag_start
        px = round((drag_x - ox) * width / sw)
        py = round((drag_y - oy) * height / sh)
        quarter = min(py - y0, (px - x0) // 4)
        self.assertEqual(app.loupe_focus, (x0 + 4 * quarter, y0 + quarter))
        self.assertNotEqual(app.loupe_focus, (px, py))
        app.canvas.event_generate("<ButtonRelease-1>", x=drag_x, y=drag_y)
        # With no button held the loupe follows the plain cursor again, and
        # holding the right (or middle) button keeps it updating too.
        app.canvas.event_generate("<B3-Motion>", x=ox + 20, y=oy + 20)
        root.update()
        self.assertEqual(app.loupe_focus,
                         (round(20 * width / sw), round(20 * height / sh)))
        # The weird-colour mode re-renders the preview and the loupe.
        plain_preview, plain_loupe = app.preview_img, app.loupe_img
        app.dark_boost.set(True)
        app.toggle_dark_boost()
        root.update()
        self.assertIsNot(app.preview_img, plain_preview)
        self.assertIsNot(app.loupe_img, plain_loupe)

    def test_styles_and_backups(self):
        app = self.app()
        self.use_dmd(app)
        self.assertEqual(app.style.get(), b.NO_STYLE)
        self.assertEqual(app.png_name.get(), PNG)
        app.png_name.set("Edited.png")
        png, nix = self.folder / "Edited.png", self.source.with_suffix(".nix")
        combo = next(w for w in widgets(app.root) if w.winfo_class() == "TCombobox"
                     and tuple(w["values"]) == b.STYLE_OPTIONS)
        self.assertEqual(tuple(combo["values"]), b.STYLE_OPTIONS)
        for i, style in enumerate(b.STYLE_OPTIONS):
            combo.current(i)
            app.generate_button.invoke()
            if i == 0:
                self.askyesno.assert_not_called()
                self.assertIn("Created Edited.png", self.log_text(app))
            else:
                self.assertIn("Replaced Edited.png", self.log_text(app))
                self.assertIn("Backup Edited.png.bak-", self.log_text(app))
                self.assertTrue(any(p.read_bytes() == previous for p in self.folder.glob("*.nix.bak-*")))
            previous = nix.read_bytes()
            layout = previous.decode()
            lines = [line.strip() for line in layout.splitlines() if "Style:" in line]
            self.assertEqual(lines[0], "# Style: Legacy VPX (unsupported in VPX 10.9 build 7328)")
            self.assertEqual(lines[1:], [("" if alt == style else "# ") + "Style: " + alt for alt in b.STYLES])
            for line in ("Image: ./Edited.png", "Size: [128,32]",
                         "Rect: [0,0,800,600]", "Rect: [100,70,600,150]", "Fit: Contain"):
                self.assertIn(line, layout)
            # The default display source omits the Src line entirely.
            self.assertNotIn("Src:", layout)
        backups = list(self.folder.glob("*.png.bak-*"))
        self.assertEqual(len(backups), 6)
        for path in backups:
            self.assertRegex(path.name, r"\.bak-\d{8}-\d{6}-\d{6}$")
            self.assertEqual(path.read_bytes(), png.read_bytes())
        app.backup.set(False)
        app.style.set("Neon Plasma")
        app.generate_button.invoke()
        self.assertEqual(nix.read_bytes(), previous)
        self.assertEqual(len(list(self.folder.glob("*.bak-*"))), 12)
        self.assertIn("Make backup is off", self.log_text(app))
        self.showerror.assert_not_called()
        self.showwarning.assert_not_called()

    def check_dpi(self, dpi):
        app = self.app(dpi)
        root = app.root
        self.use_dmd(app)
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


    def write_scores(self, reels):
        """Give the fixture file a <Scores> section with the given reels."""
        self.source_written = True
        text = self.source.read_text()
        self.source.write_text(text.replace("</DirectB2SData>",
                                            f"<Scores>{reels}</Scores></DirectB2SData>"))

    def write_dmd_location(self, x, y):
        """Give the fixture file a <DMDDefaultLocation> header element."""
        self.source_written = True
        text = self.source.read_text()
        self.source.write_text(text.replace(
            "</DirectB2SData>",
            f'<DMDDefaultLocation LocX="{x}" LocY="{y}" /></DirectB2SData>'))

    def test_gui_seg_mode_is_metadata_readonly(self):
        self.write_scores(
            '<Score Parent="Backglass" ID="1" Digits="16" Spacing="5" '
            'LocX="100" LocY="200" Width="600" Height="100"/>'
            '<Score Parent="Backglass" ID="2" Digits="16" Spacing="5" '
            'LocX="100" LocY="350" Width="600" Height="100"/>')
        with_scores = self.source.read_bytes()
        app = self.app()
        self.assertTrue(app.seg_mode)
        # The reels come from the metadata: nothing is selectable or editable.
        self.assertEqual(len(app.seg_reels), 2)
        self.assertIsNone(app.rect)
        self.assertTrue(app.canvas.find_withtag("reel"))
        self.assertTrue(app.autodetect_button.instate(["disabled"]))
        self.assertTrue(app.apply_button.instate(["disabled"]))
        self.assertTrue(all(e.instate(["disabled"]) for e in app.coord_entries))
        # The image switch stays available in seg mode: DMD-parented reels
        # are marked on the DMD art, backglass reels on the backglass art.
        self.assertFalse(app.source_menu.instate(["disabled"]))
        self.assertEqual(app.generate_button.cget("text"), "Generate .nix")
        # Dragging over a marked reel must not create a DMD selection.
        ox, oy, sw, sh = app.preview_bounds
        app.start_drag(type("E", (), {"x": ox + sw // 2, "y": oy + sh // 2})())
        app.root.update()
        self.assertIsNone(app.rect)
        # Generation writes only the .nix with the metadata rectangles.
        app.generate_button.invoke()
        app.root.update()
        nix = self.folder / (TITLE + ".nix")
        self.assertTrue(nix.is_file())
        layout = nix.read_text()
        self.assertIn("Rect: [100,200,600,100]", layout)
        self.assertIn("Rect: [100,350,600,100]", layout)
        self.assertIn("Type: Williams", layout)
        self.assertFalse((self.folder / PNG).exists())
        self.assertIn("Created", self.log_text(app))
        self.assertEqual(with_scores, self.source.read_bytes())

    def test_gui_seg_hybrid_keeps_dmd_workflow(self):
        # Dark Chaos style: backglass and DMD reels plus a saved <DMD> stamp
        # on the DMD art. The reel marks stay metadata-driven, but on the
        # DMD view the rectangle workflow lives: the saved stamp is prefilled,
        # auto-detect proposes it first, coords stay editable, and generation
        # exports the DMD art as PNG beside the combined layout.
        self.write_scores(
            '<Score Parent="Backglass" ID="1" Digits="16" Spacing="5" '
            'LocX="100" LocY="200" Width="600" Height="100"/>'
            '<Score Parent="DMD" ID="2" Digits="16" Spacing="5" '
            'LocX="56" LocY="422" Width="700" Height="100"/>')
        self.write_displays('<DMD Target="ScoreView" X="100" Y="70" '
                            'W="600" H="150" Dots="128,32"/>')
        with_hybrid = self.source.read_bytes()
        app = self.app()
        self.assertTrue(app.seg_mode)
        self.assertEqual(len(app.seg_reels), 2)
        dmd_index = next(i for i, p in enumerate(app.pictures)
                         if p.element_name.lower() == "dmdimage")
        self.assertEqual(app.seg_dmd_index, dmd_index)
        # The saved stamp is prefilled for the DMD view, dots included.
        self.assertEqual(app.rects_by_image[dmd_index], (100, 70, 600, 150))
        self.assertEqual(app.saved_rects_by_image[dmd_index], (100, 70, 600, 150))
        self.assertEqual((app.dots_x.get(), app.dots_y.get()), ("128", "32"))
        self.assertEqual(app.generate_button.cget("text"), "Generate PNG + .nix")
        # The backglass view is shown first and stays metadata-only.
        self.assertEqual(app.current.element_name.lower(), "backglassimage")
        self.assertIsNone(app.rect)
        self.assertTrue(app.autodetect_button.instate(["disabled"]))
        self.assertTrue(all(e.instate(["disabled"]) for e in app.coord_entries))
        # Switching to the DMD view restores the saved stamp and revives
        # the rectangle workflow.
        app.source_menu.current(dmd_index)
        app.select_image()
        app.root.update()
        self.check_box(app, (100, 70, 600, 150))
        self.assertFalse(app.autodetect_button.instate(["disabled"]))
        self.assertFalse(app.apply_button.instate(["disabled"]))
        self.assertFalse(all(e.instate(["disabled"]) for e in app.coord_entries))
        self.assertTrue(app.canvas.find_withtag("reel"))
        # Auto-detect proposes the file's own stamp as candidate 1.
        app.autodetect_button.invoke()
        app.root.update()
        self.assertEqual(app.rect, (100, 70, 600, 150))
        self.assertIn("already saves", app.status.get())
        # Generation writes the DMD art as PNG plus the combined layout.
        app.generate_button.invoke()
        app.root.update()
        nix = self.folder / (TITLE + ".nix")
        self.assertTrue(nix.is_file())
        self.assertTrue((self.folder / PNG).is_file())
        layout = nix.read_text()
        self.assertIn("- Backglass", layout)
        scoreview = layout.split("- ScoreView", 1)[1]
        self.assertIn("- Picture:", scoreview)
        self.assertIn(f"Image: ./{PNG}", scoreview)
        self.assertIn("- DMD:", scoreview)
        self.assertIn("Rect: [100,70,600,150]", scoreview)
        self.assertIn("Size: [128,32]", scoreview)
        self.assertIn("Rect: [56,422,700,100]", scoreview)
        self.assertIn("Created " + PNG, self.log_text(app))
        self.assertEqual(with_hybrid, self.source.read_bytes())

    def test_gui_seg_dmd_reels_seat_on_backglass_grill(self):
        # Cyclone style: every reel is DMD-parented, and a non-zero
        # <DMDDefaultLocation> seats the DMD section in the backglass
        # grill. The seated copies are marked on the backglass view too,
        # and generation emits them in the Backglass section ahead of the
        # ScoreView originals.
        self.write_scores(
            '<Score Parent="DMD" ID="1" Digits="16" Spacing="5" '
            'LocX="56" LocY="422" Width="700" Height="100"/>')
        self.write_dmd_location(200, 300)
        app = self.app()
        self.assertTrue(app.seg_mode)
        # One authored reel; the seated copy is a mark, not a display.
        self.assertEqual(len(app.seg_reels), 1)
        back_index = next(i for i, p in enumerate(app.pictures)
                          if p.element_name.lower() == "backglassimage")
        seated = [m for m in app.seg_reel_marks if m[0] == back_index]
        self.assertEqual([(m[1], m[2], m[3], m[4]) for m in seated],
                         [(256, 722, 700, 100)])
        # The backglass view opens first: the grill reads as Score.
        self.assertEqual(app.current_index, back_index)
        self.assertTrue(app.canvas.find_withtag("reel"))
        self.assertIn("seat in the backglass grill", app.status.get())
        # Generation writes the seated rect into the Backglass section and
        # the original into ScoreView; the id counter runs across both.
        app.generate_button.invoke()
        app.root.update()
        nix = self.folder / (TITLE + ".nix")
        self.assertTrue(nix.is_file())
        layout = nix.read_text()
        backglass, scoreview = layout.split("- ScoreView", 1)
        self.assertIn("Rect: [256,722,700,100]", backglass)
        self.assertIn("Rect: [56,422,700,100]", scoreview)
        self.assertIn("Src: ctrl://default/seg?id=0", backglass)
        self.assertIn("Src: ctrl://default/seg?id=1", scoreview)
        self.assertFalse((self.folder / PNG).exists())

    def test_gui_plain_file_stays_in_dmd_mode(self):
        app = self.app()
        self.assertFalse(app.seg_mode)
        self.assertEqual(app.generate_button.cget("text"), "Generate PNG + .nix")


class SegDisplayTests(unittest.TestCase):
    """Metadata-driven SegDisplay output: reels in, Backglass .nix out."""

    REELS = (
        '<Score Parent="Backglass" ID="1" ReelType="Dream7LED14" Digits="16" '
        'Spacing="5" LocX="778" LocY="1800" Width="950" Height="76"/>',
        '<Score Parent="Backglass" ID="2" ReelType="Dream7LED8" Digits="16" '
        'Spacing="5" LocX="778" LocY="1942" Width="950" Height="76"/>',
        '<Score Parent="Backglass" ID="3" ReelType="Dream7LED8" Digits="1" '
        'Spacing="5" LocX="10" LocY="10" Width="48" Height="76"/>',
    )

    def reels(self, *texts):
        return b.read_seg_reels("".join(texts or self.REELS))

    def test_read_seg_reels_lowercases_and_keeps_order(self):
        found = self.reels()
        self.assertEqual([r["id"] for r in found], ["1", "2", "3"])
        self.assertEqual(found[0]["digits"], "16")
        self.assertEqual(found[0]["reeltype"], "Dream7LED14")

    def test_file_without_scores_section_has_no_reels(self):
        self.assertEqual(b.read_seg_reels("<Displays/>"), [])

    def test_both_parents_qualify_others_are_dropped(self):
        # DMD-parented reels qualify too: they position on the DMD art and
        # are emitted as a ScoreView section (Sword of Fury's grill windows,
        # RUSH's score strip). Any other Parent cannot be placed and drops.
        found = b.read_seg_reels(
            '<Score Parent="DMD" Digits="14" Spacing="5" '
            'LocX="15" LocY="11" Width="444" Height="55"/>'
            '<Score Parent="Backglass" Digits="16" Spacing="5" '
            'LocX="100" LocY="200" Width="400" Height="80"/>'
            '<Score Parent="Topper" Digits="4" Spacing="5" '
            'LocX="0" LocY="0" Width="100" Height="50"/>')
        self.assertEqual([r["digits"] for r in found], ["14", "16"])
        self.assertEqual([r.get("parent") for r in found], ["DMD", "Backglass"])
        # A reel without a Parent counts as a backglass reel.
        bare = b.read_seg_reels('<Score Digits="16" Spacing="5" '
                                'LocX="0" LocY="0" Width="400" Height="80"/>')
        self.assertEqual(len(bare), 1)

    def test_stern_scores_wrapper_without_reels_is_not_a_seg_file(self):
        # Stern B2S files carry a self-closing <Scores .../> attribute element
        # with no <Score> reels; that must not route the file to SegDisplay.
        self.assertEqual(b.read_seg_reels(
            '<Scores ReelCountOfIntermediates="0" ReelRollingDirection="Up" '
            'ReelRollingInterval="0" />'), [])

    def test_classify_family(self):
        self.assertEqual(b.classify_display_family(self.reels()), "Williams")
        self.assertEqual(b.classify_display_family(self.reels(), "Gottlieb"),
                         "Gottlieb")
        # A 7-digit reel (Williams 1986 High Speed style) carries no hint.
        seven = b.read_seg_reels(
            '<Score Digits="7" Spacing="5" LocX="0" LocY="0" '
            'Width="500" Height="93"/>')
        self.assertEqual(b.classify_display_family(seven), "")

    def test_seg_x_offsets(self):
        # High Speed reel: 500 px, 7 digits, 5 px gap -> 67.14 wide, 72.14 pitch.
        offsets = b.seg_x_offsets(500, 7, 5)
        self.assertEqual(len(offsets), 7)
        self.assertEqual(offsets[0], 0.0)
        self.assertEqual(offsets[1], 72.14)
        self.assertEqual(b.seg_x_offsets(500, 1, 5), [0.0])

    def test_layout_round_trips_through_the_plugin_mirror(self):
        import nixie_layout as nl
        layout = b.render_seg_layout([("Backglass", 2500, 2269, self.reels())],
                                     b.NO_STYLE, "Williams")
        parsed = nl.parse_layouts(layout)
        self.assertEqual(parsed[0].window, "Backglass")
        visuals = parsed[0].visuals
        self.assertEqual([v.n_elements for v in visuals], [16, 16, 1])
        self.assertEqual(visuals[0].seg_family, "Williams")
        self.assertEqual(len(visuals[0].x_offsets), 16)
        self.assertIn("Src: ctrl://default/seg?id=0", layout)
        self.assertIn("Rect: [778,1800,950,76]", layout)

    def test_mixed_parents_emit_both_sections(self):
        # Sword of Fury / Dark Chaos style: backglass reels and DMD-parented
        # reels in one file produce a Backglass and a ScoreView section, and
        # the seg id counter runs across both in output order.
        import nixie_layout as nl
        reels = b.read_seg_reels(
            '<Score Parent="Backglass" Digits="8" Spacing="5" '
            'LocX="10" LocY="10" Width="400" Height="80"/>'
            '<Score Parent="DMD" Digits="16" Spacing="5" '
            'LocX="15" LocY="11" Width="444" Height="55"/>')
        layout = b.render_seg_layout(
            [("Backglass", 1920, 1080, reels[:1]),
             ("ScoreView", 932, 173, reels[1:])],
            b.NO_STYLE, "Gottlieb")
        parsed = nl.parse_layouts(layout)
        self.assertEqual([section.window for section in parsed],
                         ["Backglass", "ScoreView"])
        self.assertIn("Rect: [15,11,444,55]", layout)
        self.assertEqual(parsed[1].visuals[0].n_elements, 16)
        self.assertIn("Src: ctrl://default/seg?id=1", layout)

    def test_read_dmd_default_location(self):
        # Cyclone seats its DMD section in the backglass grill.
        self.assertEqual(b.read_dmd_default_location(
            '<DMDDefaultLocation LocX="504" LocY="1320" />'), (504, 1320))
        # A missing element or unusable numbers read as None; (0, 0) is
        # the unset default (Dark Chaos, STNG) and parses faithfully.
        self.assertIsNone(b.read_dmd_default_location('<Name Value="Cyclone" />'))
        self.assertIsNone(b.read_dmd_default_location('<DMDDefaultLocation LocX="5" />'))
        self.assertEqual(b.read_dmd_default_location(
            '<DMDDefaultLocation LocX="0" LocY="0" />'), (0, 0))

    def test_seat_dmd_reels_shifts_dmd_reels_onto_the_backglass(self):
        reels = b.read_seg_reels(
            '<Score Parent="DMD" Digits="7" Spacing="5" '
            'LocX="29" LocY="25" Width="404" Height="57"/>'
            '<Score Parent="Backglass" Digits="16" Spacing="5" '
            'LocX="100" LocY="200" Width="400" Height="80"/>')
        seated = b.seat_dmd_reels(reels, (504, 1320))
        # Only the DMD reel seats; the copy lands at seat + reel position.
        self.assertEqual(len(seated), 1)
        self.assertEqual((seated[0]["locx"], seated[0]["locy"]), ("533", "1345"))
        self.assertEqual(seated[0]["parent"], "backglass")
        self.assertEqual(seated[0]["seated"], "1")
        self.assertEqual(seated[0]["digits"], "7")
        # A missing or (0, 0) seat yields no copies.
        self.assertEqual(b.seat_dmd_reels(reels, None), [])
        self.assertEqual(b.seat_dmd_reels(reels, (0, 0)), [])

    def test_seated_copies_join_the_backglass_group(self):
        reels = b.read_seg_reels(
            '<Score Parent="DMD" Digits="7" Spacing="5" '
            'LocX="29" LocY="25" Width="404" Height="57"/>')
        blank = Image.new("RGB", (8, 8))
        pics = [b.PictureCandidate("BackglassImage", 2000, 1660, blank, 0),
                b.PictureCandidate("DMDImage", 800, 600, blank, 1)]
        groups = b.seg_layout_groups(reels, pics,
                                     b.seat_dmd_reels(reels, (504, 1320)))
        # Backglass first, then ScoreView — the seated copy joins the
        # backglass group at the shifted position, marked seated.
        self.assertEqual([g[1] for g in groups], ["Backglass", "ScoreView"])
        bg_parsed = groups[0][4]
        self.assertEqual(len(bg_parsed), 1)
        self.assertEqual((bg_parsed[0]["locx"], bg_parsed[0]["locy"]), (533, 1345))
        self.assertTrue(bg_parsed[0]["seated"])
        sv_parsed = groups[1][4]
        self.assertEqual((sv_parsed[0]["locx"], sv_parsed[0]["locy"]), (29, 25))
        self.assertFalse(sv_parsed[0]["seated"])

    def test_seated_layout_renders_grill_rects(self):
        # Cyclone: the seated copy renders in the Backglass section at the
        # grill position, the original in ScoreView at the DMD position;
        # the id counter runs across both sections in output order.
        import nixie_layout as nl
        reels = b.read_seg_reels(
            '<Score Parent="DMD" Digits="7" Spacing="5" '
            'LocX="29" LocY="25" Width="404" Height="57"/>')
        seated = b.parse_seg_reels(b.seat_dmd_reels(reels, (504, 1320)),
                                   2000, 1660)
        original = b.parse_seg_reels(reels, 800, 600)
        layout = b.render_seg_layout([("Backglass", 2000, 1660, seated),
                                      ("ScoreView", 800, 600, original)],
                                     b.NO_STYLE)
        backglass, scoreview = layout.split("- ScoreView", 1)
        self.assertIn("Rect: [533,1345,404,57]", backglass)
        self.assertIn("Rect: [29,25,404,57]", scoreview)
        self.assertIn("Src: ctrl://default/seg?id=0", backglass)
        self.assertIn("Src: ctrl://default/seg?id=1", scoreview)
        parsed = nl.parse_layouts(layout)
        self.assertEqual([section.window for section in parsed],
                         ["Backglass", "ScoreView"])
        self.assertEqual([v.n_elements for section in parsed for v in section.visuals],
                         [7, 7])

    def test_style_and_family_validation(self):
        single = [("Backglass", 2500, 2269, self.reels(self.REELS[0]))]
        self.assertIn("Style: Blue VFD",
                      b.render_seg_layout(single, "Blue VFD"))
        with self.assertRaises(ValueError):
            b.render_seg_layout(single, "LCD")
        with self.assertRaises(ValueError):
            b.render_seg_layout(single, b.NO_STYLE, "Sega")
        with self.assertRaises(ValueError):
            b.render_seg_layout([], b.NO_STYLE)


if __name__ == "__main__":
    unittest.main()
