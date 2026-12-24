"""Mindful may only ever change its own window. Every call to Windows is made up here:
no real window is looked for, read or changed. W numbers: see docs/architecture.md.
Run: python -m pytest tests/test_clickthrough.py"""
import ctypes
import os
import runpy
import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from mindful.platform import clickthrough as ct  # noqa: E402

OURS, FOREIGN = os.getpid(), os.getpid() + 1
OVERLAY = ct._WS_EX_LAYERED | ct._WS_EX_TOOLWINDOW | ct._WS_EX_NOACTIVATE | ct._WS_EX_TOPMOST
ACCESS_DENIED = 5


class Desktop:
    """The few calls to user32 that the module makes. Any other is an AttributeError."""

    def __init__(self):
        self.windows, self.changes, self.fails = {}, [], False
        self.opacity, self.opacity_fails = [], False

    def add(self, hwnd, pid=OURS, style=0x100):
        self.windows[hwnd] = {"pid": pid, "style": style}

    def GetWindowThreadProcessId(self, hwnd, owner):
        window = self.windows.get(hwnd)
        if window is None:
            return 0
        owner._obj.value = window["pid"]
        return 77

    def get_long(self, hwnd, index):
        assert index == ct._GWL_EXSTYLE
        return self.windows[hwnd]["style"]

    def set_long(self, hwnd, index, style):
        assert index == ct._GWL_EXSTYLE
        if self.fails:
            ctypes.set_last_error(ACCESS_DENIED)
            return 0
        self.changes.append(hwnd)
        old, self.windows[hwnd]["style"] = self.windows[hwnd]["style"], style
        return old

    def SetLayeredWindowAttributes(self, hwnd, colour, opacity, flags):
        self.opacity.append((hwnd, opacity, flags))
        return not self.opacity_fails


def form(hwnd, disposed=False, created=True):
    return SimpleNamespace(IsDisposed=disposed, IsHandleCreated=created, Handle=SimpleNamespace(ToInt64=lambda: hwnd))


@unittest.skipUnless(sys.platform == "win32", "about Windows' windows")
class ClickthroughTest(unittest.TestCase):
    def setUp(self):
        self.desktop, self.windll = Desktop(), MagicMock()
        for change in (patch.object(ct, "_api", lambda: self.desktop), patch.object(ct.ctypes, "windll", self.windll),
                       patch.object(ct, "OVERLAY_STYLES", True), redirect_stdout(StringIO())):
            change.__enter__()
            self.addCleanup(change.__exit__, None, None, None)
        self.window = SimpleNamespace(native=form(10))
        self.controller = ct.ClickthroughController(self.window)

    def style(self, hwnd=10):
        return self.desktop.windows[hwnd]["style"]

    def nothing_happened(self):
        self.assertEqual(self.desktop.changes, [])
        self.assertEqual(self.windll.mock_calls, [])

    def test_its_own_window_gets_the_styles(self):
        """W01"""
        self.desktop.add(10)
        self.controller.apply_overlay_styles()
        self.assertEqual(self.style(), 0x100 | OVERLAY)
        self.assertTrue(self.controller.set(True))
        self.assertEqual(self.style(), 0x100 | OVERLAY | ct._WS_EX_TRANSPARENT)
        self.assertTrue(self.controller.set(False))
        self.assertEqual(self.style(), 0x100 | OVERLAY)
        self.assertEqual(self.controller.hwnd, 10)
        self.assertEqual(self.desktop.opacity, [(10, 255, ct._LWA_ALPHA)])      # once, and fully visible

    def test_text_panel_may_accept_focus_without_changing_passive_flags(self):
        self.desktop.add(10)
        self.controller.apply_overlay_styles()
        self.controller.use_window_shape()
        self.assertTrue(self.style() & ct._WS_EX_NOACTIVATE)
        self.assertTrue(self.controller.set_keyboard_input(True))
        active = (0x100 | OVERLAY) & ~ct._WS_EX_NOACTIVATE
        self.assertEqual(self.style(), active)
        self.controller.set(True)
        self.assertEqual(self.style(), active)
        self.controller.set_keyboard_input(False)
        self.assertEqual(self.style(), 0x100 | OVERLAY)
        self.assertEqual(self.desktop.opacity, [(10, 255, ct._LWA_ALPHA)])

    def test_text_panel_mode_follows_recreated_window(self):
        self.desktop.add(10)
        self.controller.apply_overlay_styles()
        self.controller.set_keyboard_input(True)
        self.desktop.add(12)
        self.window.native = form(12)
        self.controller.use_window_shape()
        self.assertTrue(self.controller.set(False))
        self.assertEqual(self.style(12), (0x100 | OVERLAY) & ~ct._WS_EX_NOACTIVATE)
        self.controller.set_keyboard_input(False)
        self.assertEqual(self.style(12), 0x100 | OVERLAY)

    def test_no_focus_style_change_to_foreign_window(self):
        self.desktop.add(10, FOREIGN)
        self.controller.apply_overlay_styles()
        self.assertFalse(self.controller.set_keyboard_input(True))
        self.nothing_happened()

    def test_focus_fallback_does_not_apply_overlay_styles(self):
        self.desktop.add(10)
        with patch.object(ct, "OVERLAY_STYLES", False):
            self.controller.apply_overlay_styles()
            self.assertTrue(self.controller.set_keyboard_input(True))
            self.assertTrue(self.controller.set_keyboard_input(False))
        self.nothing_happened()

    def test_an_ordinary_start(self):
        """W17: what app.py does, without any setting. The styles are on, and the pet can be petted."""
        for value, expected in ((None, True), ("1", True), ("0", False)):
            with patch.dict(os.environ):
                os.environ.pop("MINDFUL_OVERLAY_STYLES", None)
                if value is not None:
                    os.environ["MINDFUL_OVERLAY_STYLES"] = value
                self.assertIs(runpy.run_path(ct.__file__)["OVERLAY_STYLES"], expected)
        self.desktop.add(10)
        self.controller.apply_overlay_styles()
        self.controller.use_window_shape()
        self.assertTrue(self.controller.set(True))
        self.assertEqual(self.style(), 0x100 | OVERLAY)

    def test_never_layered_without_opacity(self):
        """It could be invisible then, so it gets its old styles back."""
        self.desktop.add(10)
        self.desktop.opacity_fails = True
        self.assertFalse(ct._win32_apply_overlay_styles(10))
        self.assertEqual(self.style(), 0x100)

    def test_another_owner_right_after_the_style(self):
        """W18: no opacity for the other's window, and nothing put back on it."""
        self.desktop.add(10)
        write = self.desktop.set_long

        def and_then_it_changes(hwnd, index, style):
            old = write(hwnd, index, style)
            self.desktop.windows[hwnd]["pid"] = FOREIGN
            return old

        with patch.object(self.desktop, "set_long", and_then_it_changes):
            self.assertFalse(ct._win32_apply_overlay_styles(10))
        self.assertEqual((self.desktop.changes, self.desktop.opacity), ([10], []))

    def test_styles_that_fail_are_told_and_tried_again(self):
        """W19: also when click-through itself did work."""
        self.desktop.add(10, style=0x100 | ct._WS_EX_TRANSPARENT)
        self.desktop.opacity_fails = True
        self.controller.apply_overlay_styles()
        self.controller.use_window_shape()
        self.assertFalse(self.controller.set(True))
        self.assertEqual(self.style(), 0x100)               # it can be petted all the same
        self.desktop.opacity_fails = False
        self.assertTrue(self.controller.set(True))
        self.assertEqual(self.style(), 0x100 | OVERLAY)

    def test_opacity_that_raises(self):
        """W20: the old styles come back, but only on its own window."""
        for owner, expected in ((OURS, 0x100), (FOREIGN, 0x100 | OVERLAY)):
            with self.subTest(ours=owner == OURS):
                self.desktop.add(10)

                def fail(*args):
                    self.desktop.windows[10]["pid"] = owner
                    raise OSError

                with patch.object(self.desktop, "SetLayeredWindowAttributes", fail):
                    self.assertFalse(ct._win32_apply_overlay_styles(10))
                self.assertEqual(self.style(), expected)

    def test_another_owner_between_reading_and_writing(self):
        """W13"""
        self.desktop.add(10)
        read = self.desktop.get_long

        def and_then_it_changes(hwnd, index):
            style = read(hwnd, index)
            self.desktop.windows[hwnd]["pid"] = FOREIGN
            return style

        with patch.object(self.desktop, "get_long", and_then_it_changes):
            self.assertFalse(ct._win32_apply_overlay_styles(10))
        self.nothing_happened()

    def test_the_styles_can_be_switched_off(self):
        self.desktop.add(10)
        with patch.object(ct, "OVERLAY_STYLES", False):
            self.controller.apply_overlay_styles()
            self.controller.use_window_shape()
            self.assertTrue(self.controller.set(True))
            self.assertTrue(self.controller.set(False))
        self.nothing_happened()

    def test_no_window_of_its_own_to_be_found(self):
        """W02, W09, W11: then no other window is looked for either, whatever its title."""
        self.desktop.add(20, FOREIGN)
        self.desktop.add(21)
        broken = SimpleNamespace(IsDisposed=False, IsHandleCreated=True, Handle=SimpleNamespace(ToInt64=MagicMock(side_effect=OSError)))
        for window in (None, SimpleNamespace(), SimpleNamespace(native=None), SimpleNamespace(native=broken), SimpleNamespace(native=form(0)),
                       SimpleNamespace(native=form(10)), SimpleNamespace(native=form(21, disposed=True)),
                       SimpleNamespace(native=form(21, created=False))):
            with self.subTest(window=window):
                controller = ct.ClickthroughController(window)
                controller.apply_overlay_styles()
                self.assertFalse(controller.set(True))
                self.assertFalse(controller.set(False))
                self.assertIsNone(controller.hwnd)
        self.nothing_happened()

    def test_a_handle_is_never_asked_from_a_form_without_one(self):
        """That would make one, on the wrong thread."""
        class Form:
            IsDisposed, IsHandleCreated = False, False

            @property
            def Handle(self):
                raise AssertionError("asked for the handle")

        with patch.object(ct, "_log") as log:
            self.assertIsNone(ct._native_hwnd(SimpleNamespace(native=Form())))
        log.assert_not_called()

    def test_a_window_of_another_program(self):
        """W03"""
        self.desktop.add(10, FOREIGN)
        self.controller.apply_overlay_styles()
        self.assertFalse(self.controller.set(True))
        self.nothing_happened()

    def test_another_window_of_the_same_program(self):
        """W04"""
        self.desktop.add(10)
        self.desktop.add(11)
        self.controller.apply_overlay_styles()
        self.controller.set(True)
        self.assertEqual((set(self.desktop.changes), self.style(11)), ({10}, 0x100))

    def test_a_handle_that_became_another_programs(self):
        """W05"""
        self.desktop.add(10)
        self.assertTrue(self.controller.set(True))
        self.desktop.changes.clear()
        for owner in (None, FOREIGN):                   # gone, then given to another program
            self.desktop.windows.clear()
            if owner:
                self.desktop.add(10, owner)
            self.assertFalse(self.controller.set(True))
            self.assertFalse(self.controller.set(False))
        self.nothing_happened()

    def test_a_window_made_anew(self):
        """W06: the same request, but the new window hasn't got it yet. Also with the same number."""
        self.desktop.add(10)
        self.controller.apply_overlay_styles()
        self.controller.set(True)
        for hwnd in (12, 12):
            self.desktop.windows.clear()
            self.desktop.add(hwnd)
            self.window.native = form(hwnd)
            self.assertTrue(self.controller.set(True))
            self.assertEqual(self.style(hwnd), 0x100 | OVERLAY | ct._WS_EX_TRANSPARENT)

    def test_a_change_that_fails_can_be_tried_again(self):
        """W07"""
        self.desktop.add(10)
        self.desktop.fails = True
        self.assertFalse(self.controller.set(True))
        self.assertFalse(self.controller.set(True))
        self.desktop.fails = False
        self.assertTrue(self.controller.set(True))
        self.assertTrue(self.style() & ct._WS_EX_TRANSPARENT)

    def test_a_style_of_nothing_is_no_failure(self):
        self.desktop.add(10, style=0)
        self.assertTrue(self.controller.set(True))
        self.assertEqual(self.style(), ct._WS_EX_LAYERED | ct._WS_EX_TRANSPARENT)

    def test_the_same_request_changes_nothing_again(self):
        self.desktop.add(10)
        self.controller.set(True)
        self.controller.set(True)
        self.assertEqual(self.desktop.changes, [10])

    def test_a_shaped_window_can_always_be_petted(self):
        """W08"""
        self.desktop.add(10, style=0x100 | ct._WS_EX_TRANSPARENT)
        self.controller.use_window_shape()
        self.assertTrue(self.controller.set(True))
        self.assertEqual(self.style(), 0x100)           # and LAYERED isn't added on the way

    def test_not_knowing_whose_it_is(self):
        """W09"""
        self.desktop.add(10)
        with patch.object(self.desktop, "GetWindowThreadProcessId", side_effect=OSError):
            self.assertFalse(self.controller.set(True))
        for wrong in (0, -1, None, "10"):
            self.assertFalse(ct._is_ours(wrong))
        self.nothing_happened()

    def test_shape_and_backdrop_of_another_window(self):
        """W10: the caller gives the handle here, and may have kept an old one."""
        self.desktop.add(20, FOREIGN)
        for hwnd in (20, 30, 0, None):
            with self.subTest(hwnd=hwnd):
                ct.disable_system_backdrop(hwnd)
                self.assertFalse(ct.set_window_shape(hwnd, [[0, 0, 5, 5]]))
                self.assertFalse(ct.set_window_shape(hwnd, []))
                self.assertFalse(ct.apply_startup_shape(hwnd))
                self.assertFalse(ct._win32_apply_color_key(hwnd, 0))
        self.nothing_happened()

    def test_shape_and_backdrop_of_its_own_window(self):
        self.desktop.add(10)
        self.windll.gdi32.ExtCreateRegion.return_value = 5
        self.windll.user32.SetWindowRgn.return_value = 1
        self.assertTrue(ct.set_window_shape(10, [[0, 0, 5, 5]]))
        self.assertTrue(ct.set_window_shape(10, []))
        self.assertEqual([c.args[0].value for c in self.windll.user32.SetWindowRgn.call_args_list], [10, 10])
        ct.disable_system_backdrop(10)
        self.windll.dwmapi.DwmSetWindowAttribute.assert_called_once()
        self.windll.gdi32.DeleteObject.assert_not_called()                      # the region is Windows' now

    def test_another_owner_while_the_region_is_made(self):
        """W14"""
        self.desktop.add(10)

        def and_then_it_changes(*args):
            self.desktop.windows[10]["pid"] = FOREIGN
            return 5

        self.windll.gdi32.ExtCreateRegion.side_effect = and_then_it_changes
        self.assertFalse(ct.set_window_shape(10, [[0, 0, 5, 5]]))
        self.windll.user32.SetWindowRgn.assert_not_called()
        self.windll.gdi32.DeleteObject.assert_called_once_with(5)

    def test_a_region_that_is_refused(self):
        """W15"""
        self.desktop.add(10)
        self.windll.gdi32.ExtCreateRegion.return_value = 5
        for refusal in ({"return_value": 0}, {"side_effect": OSError}):
            with self.subTest(**refusal):
                self.windll.gdi32.DeleteObject.reset_mock()
                self.windll.user32.SetWindowRgn.configure_mock(**refusal)
                self.assertFalse(ct.set_window_shape(10, [[0, 0, 5, 5]]))
                self.windll.gdi32.DeleteObject.assert_called_once_with(5)

    def test_taking_the_region_away_is_refused(self):
        """W16"""
        self.desktop.add(10)
        self.windll.user32.SetWindowRgn.return_value = 0
        self.assertFalse(ct.set_window_shape(10, []))
        self.windll.gdi32.DeleteObject.assert_not_called()

    def test_a_large_handle_stays_whole(self):
        """W12"""
        large = 0x1_0000_000A
        self.desktop.add(large)
        self.desktop.add(large & 0xFFFFFFFF)
        self.window.native = form(large)
        self.assertTrue(self.controller.set(True))
        self.assertEqual(self.desktop.changes, [large])


@unittest.skipUnless(sys.platform == "win32", "about Windows' windows")
class TypesTest(unittest.TestCase):
    def test_nothing_is_cut_to_32_bits(self):
        """W12: how the real calls are declared. None of them is made."""
        with patch.object(ct, "_user32", None):
            api = ct._api()
        self.assertIsNot(api, ctypes.windll.user32)
        size = ctypes.sizeof(ctypes.c_void_p)
        for call in (api.GetWindowThreadProcessId, api.get_long, api.set_long, api.GetClientRect, api.GetWindowRgnBox):
            self.assertEqual(ctypes.sizeof(call.argtypes[0]), size)
        self.assertEqual([ctypes.sizeof(t) for t in (api.get_long.restype, api.set_long.restype, api.set_long.argtypes[2])], [size] * 3)


if __name__ == "__main__":
    unittest.main()
