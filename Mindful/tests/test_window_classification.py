"""Which windows count as ordinary maximized, on made-up values only. No window is looked at.
Run: python -m pytest tests/test_window_classification.py"""
import ast
import sys
import unittest
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mindful.core import window_geometry as g  # noqa: E402

FRAMED = g.WS_MAXIMIZE | g.WS_CAPTION | g.WS_THICKFRAME
SECOND = (1920, 0, 3840, 1080)          # the monitor at the right of the first one


def grown(rect, by):
    return rect[0] - by, rect[1] - by, rect[2] + by, rect[3] + by


def window(monitor=SECOND, work=None, by=8, **change):
    """As reported: maximized with its frame, on a second monitor without a taskbar."""
    work = monitor if work is None else work
    usual = {"hwnd": 77, "pid": 30, "started": 3.0, "cls": "SomeWindow", "style": FRAMED, "show": 3, "raw": grown(work, by),
             "client": work, "frame": work, "monitor": monitor, "work": work, "dpi": 96}
    return g.WindowFrame(**{**usual, **change})


class ClassifyTest(unittest.TestCase):
    def check(self, expected, *windows):
        for w in windows:
            with self.subTest(**vars(w)):
                self.assertEqual(g.classify(w), expected)

    def test_the_reported_window(self):
        self.assertEqual(window().raw, (1912, -8, 3848, 1088))
        self.check(g.COVERING_FRAMED_MAXIMIZED, window(), window(style=0x17CF0000))     # with the usual other bits too

    def test_monitors_left_of_or_above_the_first(self):
        self.check(g.COVERING_FRAMED_MAXIMIZED, window((-1920, 0, 0, 1080)), window((-2560, -1440, 0, 0)), window((0, -1080, 1920, 0)))

    def test_scaled_monitors(self):
        for dpi, by in ((96, 8), (120, 9), (120, 10), (144, 11), (144, 12), (192, 16)):
            self.check(g.COVERING_FRAMED_MAXIMIZED, window((0, 0, 3840, 2160), by=by, dpi=dpi))
        self.check(g.COVERING_UNRESOLVED, window(by=12), window(by=18, dpi=192))        # too much for that scale

    def test_a_window_that_leaves_room(self):
        self.check(g.NONCOVERING, window(work=(1920, 0, 3840, 1040)), window(raw=(2000, 100, 3000, 900)),
                   window(raw=(2000, 100, 3000, 900), style=None, show=None, client=None, frame=None, work=None, dpi=None))

    def test_a_taskbar_that_is_only_a_line(self):
        """Then the window still reaches over the whole monitor."""
        self.check(g.COVERING_FRAMED_MAXIMIZED, window(work=(1920, 0, 3840, 1078)))

    def test_borderless(self):
        for style in (0x16000000, 0x96000000, g.WS_MAXIMIZE, 0x94000000):               # maximized or not
            self.check(g.COVERING_BORDERLESS, window(style=style), window(style=style, raw=SECOND), window(style=style, show=1))

    def test_contradictory_or_incomplete_styles(self):
        for style in (FRAMED & ~g.WS_MAXIMIZE, FRAMED & ~g.WS_THICKFRAME, FRAMED & ~0x00800000, FRAMED & ~0x00400000,
                      FRAMED & ~g.WS_CAPTION, FRAMED | g.WS_MINIMIZE, FRAMED | g.WS_CHILD, FRAMED | g.WS_POPUP, 0x97CF0000, 0, -1, FRAMED - 2**32, 2**32 | FRAMED,
                      None, True, "style", float(FRAMED)):
            self.check(g.COVERING_UNRESOLVED, window(style=style))
        for show in (0, 1, 2, 9, None, True, 3.0, "3"):
            self.check(g.COVERING_UNRESOLVED, window(show=show))

    def test_only_a_small_border_may_be_outside(self):
        self.check(g.COVERING_FRAMED_MAXIMIZED, window(by=1), window(by=9))
        self.check(g.COVERING_UNRESOLVED, window(by=0), window(by=10), window(by=500), window(raw=(1912, -8, 3848, 1180)),
                   window(raw=(1912, 0, 3848, 1088)))

    def test_what_is_drawn_has_to_end_with_the_work_area(self):
        for name in ("client", "frame"):
            self.check(g.COVERING_FRAMED_MAXIMIZED, window(**{name: grown(SECOND, -1)}))
            self.check(g.COVERING_UNRESOLVED, window(**{name: grown(SECOND, -2)}), window(**{name: grown(SECOND, 8)}),
                       window(**{name: (0, 0, 1920, 1080)}))

    def test_impossible_rectangles(self):
        for bad in (None, (), (0, 0, 1920), [1912, -8, 3848, 1088], (3848, -8, 1912, 1088), (1912, 5, 3848, 5), (0, 0, 0, 0),
                    (1912.0, -8, 3848, 1088), (True, -8, 3848, 1088), (-2**31 - 1, -8, 3848, 1088), (1912, -8, float("nan"), 1088)):
            for name in ("raw", "client", "frame", "monitor", "work"):
                self.check(g.COVERING_UNRESOLVED, replace(window(), **{name: bad}))

    def test_a_work_area_that_does_not_fit_the_monitor(self):
        for work in ((1920, 0, 3840, 1081), (1919, 0, 3840, 1080), (0, 0, 1920, 1080)):
            self.check(g.COVERING_UNRESOLVED, replace(window(), work=work))

    def test_unknown_identity_or_scale(self):
        for change in ({"hwnd": 0}, {"hwnd": None}, {"hwnd": True}, {"pid": 0}, {"pid": None}, {"started": None}, {"started": float("nan")},
                       {"started": -1.0}, {"started": 10**400}, {"started": -10**400}, {"started": float("inf")}, {"started": True}, {"cls": ""}, {"cls": " "}, {"cls": None}, {"dpi": 0}, {"dpi": None}, {"dpi": 95}, {"dpi": 5000}, {"dpi": 96.0}):
            self.check(g.COVERING_UNRESOLVED, window(**change))

    def test_something_else_altogether(self):
        for value in (None, True, "framed", {}, (1, 2)):
            self.assertEqual(g.classify(value), g.COVERING_UNRESOLVED)
            self.assertIs(g.known(value), False)

    def test_steady_only_when_nothing_at_all_changed(self):
        self.assertTrue(g.steady(window(), window()))
        for change in ({"hwnd": 78}, {"pid": 31}, {"started": 4.0}, {"cls": "Another"}, {"style": FRAMED | 0x00020000}, {"show": 1},
                       {"raw": grown(SECOND, 7)}, {"client": grown(SECOND, -1)}, {"frame": grown(SECOND, -1)}, {"dpi": 120},
                       {"monitor": (0, 0, 1920, 1080)}, {"work": grown(SECOND, -1)}):
            with self.subTest(**change):
                self.assertFalse(g.steady(window(), window(**change)))
                self.assertFalse(g.steady(window(**change), window()))
        for shape in (None, window(raw=(2000, 100, 3000, 900)), window(style=0x96000000)):     # the same twice, but not that
            self.assertFalse(g.steady(shape, shape))

    def test_it_shows_nothing_and_can_look_at_nothing(self):
        self.assertNotIn("SomeWindow", repr(window()) + str(window()))
        self.assertNotIn("SomeWindow", repr(replace(window(), dpi=120)))
        tree = ast.parse((ROOT / "mindful" / "core" / "window_geometry.py").read_text(encoding="utf-8"))
        imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | \
                   {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertEqual(imported, {"__future__", "dataclasses", "math"})


if __name__ == "__main__":
    unittest.main()
