"""The pet's window keeps its outline, also when Windows makes it anew. Every call to
Windows is made up here: no real window is looked for, read or changed. H numbers: see
docs/architecture.md. Run: python -m pytest tests/test_window_shape.py"""
import asyncio
import json
import struct
import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent)]
from mindful.api import app as api  # noqa: E402
from mindful.platform import clickthrough as ct  # noqa: E402
from mindful.platform import geometry  # noqa: E402
from test_clickthrough import FOREIGN, Desktop, form  # noqa: E402

RECTS = [[10, 20, 30, 40], [12, 40, 28, 50]]
NAN, INF = float("nan"), float("inf")


class Shapes(Desktop):
    """Also remembers which windows have a region, and how large they are."""

    def add(self, hwnd, *args, size=(300, 400), **more):
        super().add(hwnd, *args, **more)
        self.windows[hwnd].update(size=size, region=None)

    def GetClientRect(self, hwnd, rect):
        if hwnd not in self.windows:
            return 0
        rect._obj.right, rect._obj.bottom = self.windows[hwnd]["size"]
        return 1

    def GetWindowRgnBox(self, hwnd, rect):
        return 3 if self.windows.get(hwnd, {}).get("region") else 0


@unittest.skipUnless(sys.platform == "win32", "about Windows' windows")
class WindowShapeTest(unittest.TestCase):
    def setUp(self):
        self.desktop, self.windll = Shapes(), MagicMock()
        self.made, self.plain, self.freed = [], [], []
        self.windll.gdi32.ExtCreateRegion.side_effect = self.make
        self.windll.gdi32.DeleteObject.side_effect = self.freed.append
        self.windll.user32.SetWindowRgn.side_effect = self.cut
        self.windll.dwmapi.DwmSetWindowAttribute.side_effect = lambda hwnd, *rest: self.plain.append(hwnd.value) or 0
        self.window = SimpleNamespace(native=form(10))
        for change in (patch.object(ct, "_api", lambda: self.desktop), patch.object(ct.ctypes, "windll", self.windll),
                       patch.object(api, "_window", self.window), patch.object(api, "_shaper", ct.WindowShaper(lambda: api._window)),
                       redirect_stdout(StringIO())):
            change.__enter__()
            self.addCleanup(change.__exit__, None, None, None)

    def make(self, _, size, data):
        """Region number n is self.made[n - 1]: (bounds, rectangles)."""
        count = struct.unpack_from("<4L", data.raw)[2]
        numbers = struct.unpack_from(f"<{4 + 4 * count}l", data.raw, 16)
        parts = [numbers[i:i + 4] for i in range(0, len(numbers), 4)]
        self.made.append((parts[0], parts[1:]))
        return len(self.made)

    def cut(self, hwnd, region, redraw):
        self.desktop.windows[hwnd.value]["region"] = region
        return 1

    def region(self, hwnd=10):
        return self.desktop.windows[hwnd]["region"]

    def send(self, rects=RECTS, w=300, h=400):
        """As the page does. Returns whether it worked."""
        answer = asyncio.run(api.window_shape(api.WindowShapeRequest(rects=rects, inner_w=w, inner_h=h)))
        return json.loads(answer.body)["ok"]

    def anew(self, hwnd):
        """What Windows Forms does: the same form gets another native window."""
        self.desktop.windows.clear()
        self.desktop.add(hwnd)
        self.window.native = form(hwnd)

    def nothing_happened(self):
        self.windll.user32.SetWindowRgn.assert_not_called()
        self.assertEqual((self.plain, self.desktop.changes), ([], []))
        self.assertEqual(len(self.freed), len(self.made))           # and no region is left behind

    def test_its_own_window_gets_the_shape(self):
        """H01"""
        large = 0x1_0000_000A
        self.anew(large)
        self.desktop.add(large & 0xFFFFFFFF)
        self.assertTrue(self.send())
        self.assertEqual(self.made, [((10, 20, 30, 50), [tuple(r) for r in RECTS])])
        self.assertEqual((self.region(large), self.region(10), self.plain, self.freed), (1, None, [large], []))

    def test_no_window_to_shape(self):
        """H02: also not one of the others."""
        self.desktop.add(10)
        for window in (None, SimpleNamespace(), SimpleNamespace(native=None), SimpleNamespace(native=form(10, disposed=True)),
                       SimpleNamespace(native=form(10, created=False)), SimpleNamespace(native=form(99))):
            with self.subTest(window=window), patch.object(api, "_window", window):
                self.assertFalse(self.send())
                self.assertIsNone(api._shaper.shaped())
        self.nothing_happened()

    def test_a_handle_that_became_another_programs(self):
        """H03"""
        self.desktop.add(10, FOREIGN)
        self.assertFalse(self.send())
        self.assertIsNone(api._shaper.shaped())
        self.nothing_happened()

    def test_the_old_handle_is_another_window_of_ours_now(self):
        """H04"""
        self.desktop.add(10)
        self.assertTrue(self.send())
        self.anew(12)
        self.desktop.add(10)
        self.plain.clear()
        self.assertTrue(self.send())
        self.assertEqual((self.region(10), self.region(12), self.plain), (None, 2, [12]))
        self.window.native = form(12, disposed=True)
        self.assertFalse(self.send())
        self.assertIsNone(self.region(10))

    def test_a_window_made_anew(self):
        """H05: it gets the shape and loses the backdrop at once. Also with the same number."""
        self.desktop.add(10)
        self.assertTrue(self.send())
        self.assertTrue(self.send())
        self.assertEqual(self.plain, [10])                          # not at every request
        for hwnd in (12, 12):
            self.anew(hwnd)
            self.plain.clear()
            self.assertTrue(self.send())
            self.assertTrue(self.region(hwnd))
            self.assertEqual(self.plain, [hwnd])

    def test_made_anew_while_the_shape_is_worked_out(self):
        """H06: the old one is left alone, and so is what has its number by now."""
        for moment in ("size", "region"):
            with self.subTest(moment=moment):
                self.anew(10)
                self.plain.clear()
                self.windll.user32.SetWindowRgn.reset_mock()
                self.freed.clear()
                self.made.clear()

                def change():
                    self.window.native = form(12)
                    self.desktop.add(12)

                size, make = self.desktop.GetClientRect, self.make
                with patch.object(self.desktop, "GetClientRect", lambda *a: (size(*a), moment == "size" and change())[0]), \
                        patch.object(self.windll.gdi32, "ExtCreateRegion", lambda *a: (make(*a), moment == "region" and change())[0]):
                    self.assertFalse(self.send())
                self.windll.user32.SetWindowRgn.assert_not_called()
                self.assertEqual(self.plain, [] if moment == "size" else [10])
                self.assertEqual(len(self.freed), len(self.made))
                self.assertTrue(self.send())                        # the next one reaches the new window
                self.assertTrue(self.region(12))

    def test_another_window_is_bound(self):
        """H07: before a request, or during one."""
        self.desktop.add(10)
        self.desktop.add(20)
        other = SimpleNamespace(native=form(20))
        self.assertTrue(self.send())
        api.set_window(other)
        self.assertTrue(self.send())
        self.assertEqual((self.region(10), self.region(20), self.plain), (1, 2, [10, 20]))

        def make(*args):
            api.set_window(self.window)
            return self.make(*args)

        with patch.object(self.windll.gdi32, "ExtCreateRegion", make):
            self.assertFalse(self.send())
        self.assertEqual((self.region(10), self.region(20), self.freed), (1, 2, [3]))

    def test_screen_scaling(self):
        """H08: the small window sends real pixels, the one with the chat those of the page."""
        expected = {1: (10, 20, 30, 50), 1.25: (12, 25, 38, 63), 1.5: (15, 30, 45, 75), 2: (20, 40, 60, 100)}
        for scale, bounds in expected.items():
            with self.subTest(scale=scale):
                w, h = int(300 * scale), int(400 * scale)
                self.desktop.add(10, size=(w, h))
                self.assertTrue(self.send())
                self.assertEqual(self.made[-1][0], bounds)
                self.assertTrue(self.send(w=w, h=h))
                self.assertEqual(self.made[-1][0], (10, 20, 30, 50))
        self.desktop.add(10, size=(600, 400))                       # each direction has its own scale
        self.assertTrue(self.send())
        self.assertEqual(self.made[-1][0], (20, 20, 60, 50))

    def test_numbers_that_make_no_sense(self):
        """H09"""
        self.desktop.add(10)
        for w, h in ((0, 400), (300, 0), (-300, 400), (NAN, 400), (300, INF)):
            with self.subTest(w=w, h=h):
                self.assertFalse(self.send(w=w, h=h))
        for wrong in ([1, 2, 3], [1, 2, 3, 4, 5], [], [NAN, 0, 5, 5], [0, 0, INF, 5], [5, 0, 5, 5], [0, 9, 5, 5], [0, 0, 1e12, 5]):
            with self.subTest(rect=wrong):
                self.assertFalse(self.send(rects=[[0, 0, 5, 5], wrong]))
        for size in ((0, 0), (300, 0), (-1, 400)):
            with self.subTest(size=size):
                self.desktop.windows[10]["size"] = size
                self.assertFalse(self.send())
        with patch.object(self.desktop, "GetClientRect", return_value=0):
            self.assertFalse(self.send())
        for scale in (0, -1, NAN, INF):
            self.assertFalse(ct.set_window_shape(10, RECTS, scale, 1))
        self.nothing_happened()

    def test_the_page_hears_that_the_shape_is_gone(self):
        """H10, the half of the server. The page's half is in tests/shape.test.js."""
        rect = SimpleNamespace(x=0, y=0, width=300, height=400)
        senses = MagicMock()
        senses.cursor_pos.return_value = senses.get.return_value = None
        senses.idle_seconds.return_value = 0

        def shaped():
            return json.loads(asyncio.run(api.pet_sense()).body)["shaped"]

        with patch.object(api, "_window_mod", senses), patch.object(geometry, "pet_geometry", lambda: rect), \
                patch.object(geometry, "_windows_work_area", lambda: (0, 0, 1920, 1040)):
            self.assertIsNone(shaped())                             # no window yet
            self.desktop.add(10)
            self.assertIs(shaped(), False)
            for hwnd in (12, 12):                                   # also with the same number
                self.send()
                self.assertIs(shaped(), True)
                self.anew(hwnd)
                self.assertIs(shaped(), False)
            with patch.object(self.desktop, "GetWindowRgnBox", side_effect=OSError):
                self.assertIsNone(shaped())

    def test_the_overlay_styles_are_another_matter(self):
        """H11: on or off, shaping never touches them."""
        for on in (True, False):
            with patch.object(ct, "OVERLAY_STYLES", on):
                self.anew(10)
                self.assertTrue(self.send())
        self.assertEqual((self.desktop.changes, self.desktop.opacity), ([], []))

    def test_what_fails_can_be_tried_again(self):
        """H12: the backdrop too."""
        self.desktop.add(10)
        cut = self.windll.user32.SetWindowRgn
        for failure in (OSError, lambda *args: 0):
            with self.subTest(failure=failure):
                cut.side_effect = failure
                self.plain.clear()
                self.freed.clear()
                self.assertFalse(self.send())
                self.assertEqual((len(self.freed), self.region()), (1, None))
                self.assertIs(api._shaper.shaped(), False)
        cut.side_effect = self.cut
        self.plain.clear()
        self.assertTrue(self.send())
        self.assertEqual(self.plain, [10])

    def test_an_empty_list_takes_the_shape_away(self):
        self.desktop.add(10)
        self.assertTrue(self.send())
        self.assertTrue(self.send(rects=[]))
        self.assertIsNone(self.region())
        self.assertFalse(ct.set_window_shape(10, [], still=lambda: False))

    def test_made_anew_while_looking_at_the_region(self):
        """H13: the backdrop of what has the old handle now is left alone."""
        self.desktop.add(10)
        self.assertTrue(self.send())
        self.plain.clear()

        def look(*args):
            self.window.native = form(12)
            self.desktop.add(12)
            return 0

        with patch.object(self.desktop, "GetWindowRgnBox", look):
            self.assertFalse(self.send())
        self.assertEqual((self.plain, len(self.made)), ([], 1))
        self.assertTrue(self.send())
        self.assertEqual((self.plain, self.region(12)), ([12], 2))

    def test_a_shape_that_was_taken_away_on_purpose(self):
        """H14: the page isn't told to bring it back, until it sends one itself."""
        self.desktop.add(10)
        self.assertTrue(self.send())
        self.assertTrue(self.send(rects=[]))
        self.assertIsNone(api._shaper.shaped())
        self.anew(12)
        self.assertIsNone(api._shaper.shaped())
        self.assertTrue(self.send())
        self.assertIs(api._shaper.shaped(), True)
        self.anew(14)
        self.assertIs(api._shaper.shaped(), False)
        self.assertTrue(self.send(rects=[]))
        other = SimpleNamespace(native=form(14))                    # it was about that window only
        with patch.object(api, "_window", other):
            self.assertIs(api._shaper.shaped(), False)

    def test_looking_at_the_region_fails(self):
        """H15: the shape stays, and the page doesn't keep sending it."""
        self.desktop.add(10)
        for broken in ({"side_effect": OSError}, {"return_value": 0}):
            with self.subTest(**broken), patch.object(self.desktop, "GetWindowRgnBox", **broken):
                self.assertTrue(self.send())
                self.assertTrue(self.region())
                self.assertIsNone(api._shaper.shaped())
        with patch.object(self.desktop, "GetWindowRgnBox", return_value=0):
            self.assertTrue(self.send())
            self.anew(12)
            self.assertIs(api._shaper.shaped(), False)              # another window: worth one try
            self.assertTrue(self.send())
            self.assertIsNone(api._shaper.shaped())
        self.assertTrue(self.send())
        self.assertIs(api._shaper.shaped(), True)

    def test_the_backdrop_is_switched_off_again_now_and_then(self):
        self.desktop.add(10)
        with patch.object(ct.WindowShaper, "BACKDROP_EVERY", 3):
            for _ in range(7):
                self.assertTrue(self.send())
        self.assertEqual(self.plain, [10] * 3)


    def test_confirmed_disabled_backdrop_skips_periodic_write_only(self):
        self.desktop.add(10)
        values = []

        def read(hwnd, attribute, value, size):
            self.assertEqual((hwnd.value, attribute, size), (10, 38, 4))
            value._obj.value = 1
            values.append(1)
            return 0

        self.windll.dwmapi.DwmGetWindowAttribute.side_effect = read
        with patch.object(ct.WindowShaper, "BACKDROP_EVERY", 3):
            for _ in range(7):
                self.assertTrue(self.send())
        self.assertEqual(self.plain, [10])
        self.assertEqual(values, [1, 1])
        self.assertEqual(len(self.made), 7)
        self.assertEqual(len(set(tuple(rects) for _, rects in self.made)), 1)

    def test_backdrop_reappears_or_query_fails_and_is_restored(self):
        for result, value in ((0, 2), (-1, 1), (OSError(), 1)):
            with self.subTest(result=result, value=value):
                self.anew(10)
                self.plain.clear()

                def read(hwnd, attribute, out, size):
                    if isinstance(result, Exception):
                        raise result
                    out._obj.value = value
                    return result

                self.windll.dwmapi.DwmGetWindowAttribute.side_effect = read
                with patch.object(ct.WindowShaper, "BACKDROP_EVERY", 1):
                    self.assertTrue(self.send())
                    self.assertTrue(self.send())
                self.assertEqual(self.plain, [10, 10])

    def test_periodic_query_rechecks_native_binding_before_write_or_shape(self):
        self.desktop.add(10)
        self.assertTrue(self.send())

        def read(hwnd, attribute, out, size):
            self.anew(12)
            out._obj.value = 2
            return 0

        self.windll.dwmapi.DwmGetWindowAttribute.side_effect = read
        with patch.object(ct.WindowShaper, "BACKDROP_EVERY", 1):
            self.assertFalse(self.send())
        self.assertEqual(self.plain, [10])
        self.assertEqual(len(self.made), 1)
        self.assertTrue(self.send())
        self.assertEqual(self.plain, [10, 12])


if __name__ == "__main__":
    unittest.main()
