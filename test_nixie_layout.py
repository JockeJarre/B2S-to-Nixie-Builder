"""Tests for the .nix layout parser mirror (nixie_layout.py).

The bundled-plugin layouts under vpinball-main/plugins/nixie/layouts are the
known-good baselines: every one must parse. If that tree is absent (a machine
without the plugin checkout) the baseline tests skip, but the synthetic
rule tests always run.
"""
import os
from pathlib import Path
import unittest

import nixie_layout as nl

PLUGIN_LAYOUTS = Path(r"D:\git\Flipper\vpinball-main\plugins\nixie\layouts")


def section(*lines):
    """Join lines with CRLF, the line ending the plugin's files use."""
    return "\r\n".join(lines) + "\r\n"


class BundledLayoutTests(unittest.TestCase):
    """Every shipped example must parse, and seg ones must auto-space."""

    def setUp(self):
        if not PLUGIN_LAYOUTS.is_dir():
            self.skipTest(f"plugin layout tree not present at {PLUGIN_LAYOUTS}")

    def test_all_bundled_layouts_parse(self):
        files = sorted(PLUGIN_LAYOUTS.glob("*.nix"))
        self.assertTrue(files, "expected bundled .nix examples")
        for path in files:
            with self.subTest(path=path.name):
                layouts = nl.parse_layout_file(path)
                self.assertTrue(layouts)
                for layout in layouts:
                    self.assertIn(layout.window, ("Backglass", "ScoreView", "Topper"))
                    self.assertTrue(layout.visuals)

    def test_seg_layouts_have_consistent_elements(self):
        for path in sorted(PLUGIN_LAYOUTS.glob("*alpha*.nix")):
            with self.subTest(path=path.name):
                for layout in nl.parse_layout_file(path):
                    for visual in layout.visuals:
                        if visual.type != "SegDisplay":
                            continue
                        self.assertGreater(visual.n_elements, 0)
                        self.assertEqual(len(visual.x_offsets), visual.n_elements)

    def test_dmd_layouts_carry_size(self):
        for path in sorted(PLUGIN_LAYOUTS.glob("*dmd*.nix")):
            with self.subTest(path=path.name):
                for layout in nl.parse_layout_file(path):
                    for visual in layout.visuals:
                        if visual.type == "DMD":
                            self.assertIsNotNone(visual.size)
                            self.assertGreaterEqual(visual.size[0], 1)
                            self.assertGreaterEqual(visual.size[1], 1)


class SegDisplayRuleTests(unittest.TestCase):
    def _seg(self, body, n_elements=None, xpos=None):
        lines = ["- ScoreView", "\tWidth: 200", "\tHeight: 40", "\tFit: Contain",
                 "", "\tVisuals:", "\t\t- SegDisplay:", "\t\t\tRect: [0,0,100,32]"]
        if n_elements is not None:
            lines.append(f"\t\t\tNElements: {n_elements}")
        if xpos is not None:
            lines.append("\t\t\tXPos: [" + ", ".join(str(x) for x in xpos) + "]")
        lines.extend(body)
        return section(*lines)

    def test_n_elements_only_auto_spaces_across_rect_width(self):
        layouts = nl.parse_layouts(self._seg([], n_elements=4))
        visual = layouts[0].visuals[0]
        self.assertEqual(visual.n_elements, 4)
        # w * i / n  ==  100 * i / 4  ==  0, 25, 50, 75
        self.assertEqual(visual.x_offsets, [0.0, 25.0, 50.0, 75.0])

    def test_xpos_only_infers_element_count(self):
        layouts = nl.parse_layouts(self._seg([], xpos=[0, 10, 20]))
        visual = layouts[0].visuals[0]
        self.assertEqual(visual.n_elements, 3)
        self.assertEqual(visual.x_offsets, [0, 10, 20])

    def test_xpos_before_nelements_mismatch_rejected(self):
        # XPos parsed first (count still unset), then NElements:4 disagrees.
        text = section("- ScoreView", "\tWidth: 200", "\tHeight: 40",
                       "\tFit: Contain", "", "\tVisuals:", "\t\t- SegDisplay:",
                       "\t\t\tRect: [0,0,100,32]", "\t\t\tXPos: [0, 10]",
                       "\t\t\tNElements: 4")
        with self.assertRaises(nl.NixieFileError):
            nl.parse_layouts(text)

    def test_nelements_before_xpos_mismatch_rejected(self):
        # NElements:3 parsed first, then a 2-entry XPos disagrees.
        text = section("- ScoreView", "\tWidth: 200", "\tHeight: 40",
                       "\tFit: Contain", "", "\tVisuals:", "\t\t- SegDisplay:",
                       "\t\t\tRect: [0,0,100,32]", "\t\t\tNElements: 3",
                       "\t\t\tXPos: [0, 10]")
        with self.assertRaises(nl.NixieFileError):
            nl.parse_layouts(text)

    def test_matching_counts_either_order_pass(self):
        # NElements then XPos.
        layouts = nl.parse_layouts(self._seg([], n_elements=2, xpos=[0, 12]))
        self.assertEqual(layouts[0].visuals[0].n_elements, 2)
        # XPos then NElements.
        text = section("- ScoreView", "\tWidth: 200", "\tHeight: 40",
                       "\tFit: Contain", "", "\tVisuals:", "\t\t- SegDisplay:",
                       "\t\t\tRect: [0,0,100,32]", "\t\t\tXPos: [0, 12]",
                       "\t\t\tNElements: 2")
        layouts = nl.parse_layouts(text)
        self.assertEqual(layouts[0].visuals[0].n_elements, 2)

    def test_neither_xpos_nor_nelements_rejected(self):
        with self.assertRaises(nl.NixieFileError):
            nl.parse_layouts(self._seg([]))

    def test_element_count_capped_at_32(self):
        with self.assertRaises(nl.NixieFileError):
            nl.parse_layouts(self._seg([], n_elements=33))
        # 32 is allowed.
        layouts = nl.parse_layouts(self._seg([], n_elements=32))
        self.assertEqual(layouts[0].visuals[0].n_elements, 32)

    def test_zero_elements_rejected(self):
        with self.assertRaises(nl.NixieFileError):
            nl.parse_layouts(self._seg([], n_elements=0))

    def test_type_family_hint_accepted(self):
        for family in ("Atari", "Bally", "Gottlieb", "Williams"):
            text = self._seg([f"\t\t\tType: {family}"], n_elements=2)
            layouts = nl.parse_layouts(text)
            self.assertEqual(layouts[0].visuals[0].seg_family, family)

    def test_bad_type_family_rejected(self):
        with self.assertRaises(nl.NixieFileError):
            nl.parse_layouts(self._seg(["\t\t\tType: Sega"], n_elements=2))

    def test_seg_style_names(self):
        for style in ("Auto", "Neon Plasma", "Blue VFD", "Green VFD", "Red LED",
                      "Green LED", "Yellow LED", "Generic Plasma", "Generic LED"):
            text = self._seg([f"\t\t\tStyle: {style}"], n_elements=2)
            nl.parse_layouts(text)  # must not raise
        with self.assertRaises(nl.NixieFileError):
            nl.parse_layouts(self._seg(["\t\t\tStyle: LCD"], n_elements=2))


class DisplayVisualRuleTests(unittest.TestCase):
    def _visual(self, key, *fields):
        # Visual keys carry a trailing colon ("- DMD:"), like the plugin files.
        return section("- ScoreView", "\tWidth: 200", "\tHeight: 40",
                       "\tFit: Contain", "", "\tVisuals:", f"\t\t{key}:",
                       *(f"\t\t\t{f}" for f in fields))

    def test_dmd_requires_size(self):
        with self.assertRaises(nl.NixieFileError):
            nl.parse_layouts(self._visual("- DMD", "Rect: [0,0,128,32]"))
        layouts = nl.parse_layouts(
            self._visual("- DMD", "Rect: [0,0,128,32]", "Size: [128, 32]"))
        self.assertEqual(layouts[0].visuals[0].size, (128, 32))

    def test_screen_requires_size_and_lcd_crt_only(self):
        with self.assertRaises(nl.NixieFileError):
            nl.parse_layouts(self._visual("- Screen", "Rect: [0,0,16,9]"))
        nl.parse_layouts(self._visual("- Screen", "Rect: [0,0,16,9]",
                                      "Size: [16, 9]", "Style: LCD"))
        with self.assertRaises(nl.NixieFileError):
            nl.parse_layouts(self._visual("- Screen", "Rect: [0,0,16,9]",
                                          "Size: [16, 9]", "Style: Neon Plasma"))

    def test_picture_requires_image(self):
        with self.assertRaises(nl.NixieFileError):
            nl.parse_layouts(self._visual("- Picture", "Rect: [0,0,200,40]"))
        layouts = nl.parse_layouts(
            self._visual("- Picture", "Rect: [0,0,200,40]", "Image: ./bg.png"))
        self.assertEqual(layouts[0].visuals[0].src, "./bg.png")

    def test_picture_ignores_style(self):
        # A Style line on a Picture matches no type branch and is ignored.
        text = section("- ScoreView", "\tWidth: 200", "\tHeight: 40",
                       "\tFit: Contain", "", "\tVisuals:", "\t\t- Picture:",
                       "\t\t\tRect: [0,0,200,40]", "\t\t\tImage: ./bg.png",
                       "\t\t\tStyle: LCD")
        nl.parse_layouts(text)

    def test_picture_rejects_src(self):
        # Src is display-only; a Picture must use Image, not Src.
        with self.assertRaises(nl.NixieFileError):
            nl.parse_layouts(self._visual("- Picture", "Rect: [0,0,200,40]",
                                          "Src: ctrl://default/display"))


class StructureRuleTests(unittest.TestCase):
    def test_targets(self):
        for target in ("Backglass", "ScoreView", "Topper"):
            text = section(f"- {target}", "\tWidth: 10", "\tHeight: 10",
                           "\tFit: Contain", "", "\tVisuals:", "\t\t- Picture:",
                           "\t\t\tRect: [0,0,10,10]", "\t\t\tImage: ./a.png")
            layouts = nl.parse_layouts(text)
            self.assertEqual(layouts[0].window, target)

    def test_unknown_target_rejected(self):
        with self.assertRaises(nl.NixieFileError):
            nl.parse_layouts(section("- Playfield", "\tWidth: 10"))

    def test_section_without_visuals_rejected(self):
        with self.assertRaises(nl.NixieFileError):
            nl.parse_layouts(section("- ScoreView", "\tWidth: 10",
                                     "\tHeight: 10", "\tFit: Contain"))

    def test_no_section_rejected(self):
        with self.assertRaises(nl.NixieFileError):
            nl.parse_layouts(section("# just a comment", "", "Width: 10"))

    def test_fit_only_contain(self):
        with self.assertRaises(nl.NixieFileError):
            nl.parse_layouts(section("- ScoreView", "\tWidth: 10",
                                     "\tHeight: 10", "\tFit: Cover"))

    def test_width_and_height_min_one(self):
        with self.assertRaises(nl.NixieFileError):
            nl.parse_layouts(section("- ScoreView", "\tWidth: 0.5",
                                     "\tHeight: 10", "\tFit: Contain"))

    def test_missing_colon_rejected(self):
        with self.assertRaises(nl.NixieFileError):
            nl.parse_layouts(section("- ScoreView", "\tWidth 10"))

    def test_missing_key_rejected(self):
        with self.assertRaises(nl.NixieFileError):
            nl.parse_layouts(section("- ScoreView", "\t: 10"))

    def test_indentation_must_be_multiple(self):
        # indent unit is 2 tabs (first indented line uses two); 3 tabs is not
        # a whole multiple of it.
        with self.assertRaises(nl.NixieFileError):
            nl.parse_layouts(section("- ScoreView", "\t\tWidth: 10",
                                     "\t\t\tHeight: 10"))

    def test_indentation_cannot_skip_level(self):
        # indent unit is 1 tab; jumping from indent 1 to indent 2 skips the
        # level the parser expects next.
        with self.assertRaises(nl.NixieFileError):
            nl.parse_layouts(section("- ScoreView", "\tWidth: 10",
                                     "\t\tHeight: 10"))

    def test_comments_ignored_including_indented(self):
        text = section("# leading comment", "- ScoreView", "\tWidth: 10",
                       "\tHeight: 10", "\tFit: Contain", "", "\tVisuals:",
                       "\t\t- SegDisplay:", "\t\t\tRect: [0,0,100,32]",
                       "\t\t\t#Tint: [1,1,1]", "\t\t\tNElements: 2",
                       "\t\t\tGlass:", "\t\t\t\t#Roughness: 0.1",
                       "\t\t\t\tRoughness: 0.2")
        layouts = nl.parse_layouts(text)
        self.assertEqual(layouts[0].visuals[0].glass_roughness, 0.2)

    def test_unknown_keys_ignored(self):
        text = section("- ScoreView", "\tWidth: 10", "\tHeight: 10",
                       "\tFit: Contain", "\tBogus: 5", "", "\tVisuals:",
                       "\t\t- Picture:", "\t\t\tRect: [0,0,10,10]",
                       "\t\t\tImage: ./a.png", "\t\t\tWhatever: off")
        nl.parse_layouts(text)

    def test_multiple_sections(self):
        text = section("- Backglass", "\tWidth: 10", "\tHeight: 10",
                       "\tFit: Contain", "", "\tVisuals:", "\t\t- Picture:",
                       "\t\t\tRect: [0,0,10,10]", "\t\t\tImage: ./a.png",
                       "", "- ScoreView", "\tWidth: 20", "\tHeight: 10",
                       "\tFit: Contain", "", "\tVisuals:", "\t\t- Picture:",
                       "\t\t\tRect: [0,0,20,10]", "\t\t\tImage: ./b.png")
        layouts = nl.parse_layouts(text)
        self.assertEqual([layout.window for layout in layouts],
                         ["Backglass", "ScoreView"])

    def test_pad_must_leave_display_area(self):
        text = section("- ScoreView", "\tWidth: 10", "\tHeight: 10",
                       "\tFit: Contain", "", "\tVisuals:", "\t\t- Picture:",
                       "\t\t\tRect: [0,0,10,10]", "\t\t\tImage: ./a.png",
                       "\t\t\tPad: [6, 0, 6, 0]")
        with self.assertRaises(nl.NixieFileError):
            nl.parse_layouts(text)

    def test_glass_children_indent_four(self):
        # Roughness lives one level under Glass; at the wrong indent it fails.
        bad = section("- ScoreView", "\tWidth: 10", "\tHeight: 10",
                      "\tFit: Contain", "", "\tVisuals:", "\t\t- Picture:",
                      "\t\t\tRect: [0,0,10,10]", "\t\t\tImage: ./a.png",
                      "\t\t\tGlass:", "\t\t\tRoughness: 0.1")
        with self.assertRaises(nl.NixieFileError):
            nl.parse_layouts(bad)


if __name__ == "__main__":
    unittest.main()