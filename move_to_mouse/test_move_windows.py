import ctypes
import io
import sys
import unittest
from unittest.mock import MagicMock, call, patch

import move_windows_to_mouse as app
import mwtm_window as windows
import pywintypes


class WindowElevationTests(unittest.TestCase):
    def test_reads_process_token_elevation_and_closes_handles(self):
        process = MagicMock()
        token = MagicMock()
        with (
            patch.object(windows.win32process, "GetWindowThreadProcessId", return_value=(1, 42)),
            patch.object(windows.win32api, "OpenProcess", return_value=process),
            patch.object(windows.win32security, "OpenProcessToken", return_value=token),
            patch.object(windows.win32security, "GetTokenInformation", return_value=1),
        ):
            self.assertTrue(windows._is_window_admin(10))
        process.Close.assert_called_once()
        token.Close.assert_called_once()

    def test_closes_process_if_token_query_fails(self):
        process = MagicMock()
        with (
            patch.object(windows.win32process, "GetWindowThreadProcessId", return_value=(1, 42)),
            patch.object(windows.win32api, "OpenProcess", return_value=process),
            patch.object(windows.win32security, "OpenProcessToken", side_effect=pywintypes.error(5, "OpenProcessToken", "Access denied")),
        ):
            with self.assertRaises(pywintypes.error):
                windows._is_window_admin(10)
        process.Close.assert_called_once()

    def test_reports_failed_elevation_checks(self):
        with (
            patch.object(windows, "_enum_top_level_windows", return_value=[10]),
            patch.object(windows, "_is_valid_window", return_value=True),
            patch.object(windows, "_is_window_admin", side_effect=pywintypes.error(5, "OpenProcess", "Access denied")),
            patch("sys.stderr", new_callable=io.StringIO) as stderr,
        ):
            needs_elevation, titles = windows.check_admin_windows_need_move((0, 0, 1920, 1080))
            self.assertFalse(needs_elevation)
            self.assertEqual(titles, [])
        self.assertIn("Could not check window 10 for elevation", stderr.getvalue())

    def test_skips_admin_windows_already_on_target_display(self):
        with (
            patch.object(windows.win32api, "MonitorFromPoint", return_value=1),
            patch.object(windows, "_enum_top_level_windows", return_value=[10]),
            patch.object(windows, "_is_valid_window", return_value=True),
            patch.object(windows, "_is_window_admin", return_value=True),
            patch.object(windows.win32gui, "GetWindowRect", return_value=(0, 0, 100, 100)),
        ):
            # Admin window is on same display (1 == 1), so no elevation needed
            needs_elevation, titles = windows.check_admin_windows_need_move((0, 0, 1920, 1080))
            self.assertFalse(needs_elevation)
            self.assertEqual(titles, [])

    def test_requires_elevation_for_admin_window_on_different_display(self):
        with (
            patch.object(windows.win32api, "MonitorFromPoint", side_effect=[1, 2]),  # target=1, window=2
            patch.object(windows, "_enum_top_level_windows", return_value=[10]),
            patch.object(windows, "_is_valid_window", return_value=True),
            patch.object(windows, "_is_window_admin", return_value=True),
            patch.object(windows.win32gui, "GetWindowRect", return_value=(1920, 0, 2020, 100)),
            patch.object(windows.win32gui, "GetWindowText", return_value="Protected Window"),
        ):
            # Admin window is on different display (2 != 1), so elevation is needed
            needs_elevation, titles = windows.check_admin_windows_need_move((0, 0, 1920, 1080))
            self.assertTrue(needs_elevation)
            self.assertEqual(titles, ["Protected Window"])

    def test_attempts_to_move_elevated_windows(self):
        gui = MagicMock()
        gui.IsIconic.return_value = False
        gui.GetWindowText.return_value = "Registry Editor"
        gui.GetWindowRect.return_value = (0, 0, 100, 100)
        api = MagicMock()
        api.MonitorFromPoint.side_effect = [1, 2, 1]  # target_disp=1, cur_disp=2, target again for retrieval
        api.GetMonitorInfo.return_value = {"Monitor": (0, 0, 1920, 1080)}
        with (
            patch.object(windows, "win32gui", gui),
            patch.object(windows, "win32api", api),
            patch.object(windows, "_enum_top_level_windows", return_value=[10]),
            patch.object(windows, "_is_valid_window", return_value=True),
            patch.object(windows, "_is_window_admin", return_value=True),
            patch.object(windows, "_is_admin", return_value=True),
            patch.object(windows, "_get_monitor_dpi", side_effect=[1.0, 1.0]),  # source DPI, target DPI
        ):
            self.assertEqual(windows.move_windows_to_display((1920, 0, 3840, 1080)), 1)
        # Calls: dry-run + position change + size adjustment
        self.assertEqual(gui.SetWindowPos.call_count, 3)

    def test_relaunch_preserves_selected_point(self):
        with (
            patch.object(sys, "argv", ["move_windows_to_mouse.py", "move_windows"]),
            patch.object(app, "enable_dpi_awareness"),
            patch.object(app.Display, "pointer_position", return_value=(2000, 400)),
            patch.object(app.Display, "rect_from_point", return_value=(1920, 0, 3840, 1080)),
            patch.object(app, "_is_admin", return_value=False),
            patch.object(app, "check_admin_windows_need_move", return_value=(True, ["Protected App"])),
            patch.object(app, "_elevate_and_relaunch") as relaunch,
        ):
            app.main()
        relaunch.assert_called_once_with((2000, 400), ["Protected App"])

    def test_elevated_run_uses_preserved_point(self):
        with (
            patch.object(sys, "argv", [
                "move_windows_to_mouse.py", "move_windows", "--target-point", "2000", "400"
            ]),
            patch.object(app, "enable_dpi_awareness"),
            patch.object(app.Display, "pointer_position") as pointer,
            patch.object(app.Display, "rect_from_point", return_value=(1920, 0, 3840, 1080)) as rect,
            patch.object(app.Display, "device_name", return_value="display"),
            patch.object(app.Display, "name_from_device", return_value="display"),
            patch.object(app.Display, "set_primary", return_value=("display", None)),
            patch.object(app, "_is_admin", return_value=True),
            patch.object(app, "move_windows_to_display", return_value=1),
        ):
            app.main()
        pointer.assert_not_called()
        rect.assert_called_once_with((2000, 400))


class DpiScalingTests(unittest.TestCase):
    def test_reads_monitor_dpi_using_handle_and_output_pointers(self):
        def get_dpi(handle, dpi_type, x, y):
            self.assertEqual(handle.value, 123)
            ctypes.cast(x, ctypes.POINTER(ctypes.c_uint)).contents.value = 192
            ctypes.cast(y, ctypes.POINTER(ctypes.c_uint)).contents.value = 192
            return 0

        with patch.object(windows.windll.shcore, "GetDpiForMonitor", side_effect=get_dpi):
            self.assertEqual(windows._get_monitor_dpi(123), 2.0)

    def test_reports_dpi_query_failure(self):
        with patch.object(windows.windll.shcore, "GetDpiForMonitor", return_value=-1):
            with self.assertRaisesRegex(OSError, "GetDpiForMonitor failed"):
                windows._get_monitor_dpi(123)

    def test_scales_once_after_moving_between_monitors(self):
        gui = MagicMock()
        gui.IsIconic.return_value = False
        gui.GetWindowText.return_value = "Registry Editor"
        gui.GetWindowRect.return_value = (100, 100, 500, 400)
        api = MagicMock()
        api.MonitorFromPoint.side_effect = [2, 1, 2]  # target=2, win_cur=1, win_target=2
        api.GetMonitorInfo.return_value = {"Monitor": (0, 0, 1920, 1080)}
        flags = windows.win32con.SWP_NOZORDER | windows.win32con.SWP_NOACTIVATE
        with (
            patch.object(windows, "win32gui", gui),
            patch.object(windows, "win32api", api),
            patch.object(windows, "_enum_top_level_windows", return_value=[10]),
            patch.object(windows, "_is_valid_window", return_value=True),
            patch.object(windows, "_is_window_admin", return_value=False),
            patch.object(windows, "_get_monitor_dpi", side_effect=[1.0, 2.0]),
        ):
            self.assertEqual(windows.move_windows_to_display((1920, 0, 5760, 2160)), 1)
        # Calls: dry-run, initial position change, final size adjustment
        self.assertEqual(gui.SetWindowPos.call_count, 3)
        # Verify final call has the scaled dimensions: SetWindowPos(hwnd, None, left, top, width, height, flags)
        final_call = gui.SetWindowPos.call_args_list[-1]
        # args[4] and args[5] are width and height
        self.assertEqual((final_call.args[4], final_call.args[5]), (800, 600))

    def test_scales_down_when_moving_to_lower_dpi(self):
        gui = MagicMock()
        gui.IsIconic.return_value = False
        gui.GetWindowRect.return_value = (2120, 200, 2920, 800)
        api = MagicMock()
        api.MonitorFromPoint.side_effect = [1, 2, 1]  # target=1, win_cur=2, win_target=1
        api.GetMonitorInfo.return_value = {"Monitor": (1920, 0, 5760, 2160)}
        flags = windows.win32con.SWP_NOZORDER | windows.win32con.SWP_NOACTIVATE
        with (
            patch.object(windows, "win32gui", gui),
            patch.object(windows, "win32api", api),
            patch.object(windows, "_enum_top_level_windows", return_value=[10]),
            patch.object(windows, "_is_valid_window", return_value=True),
            patch.object(windows, "_is_window_admin", return_value=False),
            patch.object(windows, "_get_monitor_dpi", side_effect=[2.0, 1.0]),
        ):
            self.assertEqual(windows.move_windows_to_display((0, 0, 1920, 1080)), 1)
        # Calls: dry-run, initial position change, final size adjustment
        self.assertEqual(gui.SetWindowPos.call_count, 3)
        # Verify final call has the scaled-down dimensions: args[4] and args[5] are width and height
        final_call = gui.SetWindowPos.call_args_list[-1]
        self.assertEqual((final_call.args[4], final_call.args[5]), (400, 300))


class WindowMoveErrorTests(unittest.TestCase):
    def test_skips_window_already_on_target_display(self):
        """Windows already on the target display are silently skipped."""
        gui = MagicMock()
        gui.IsIconic.return_value = False
        gui.GetWindowText.return_value = "Window A"
        gui.GetWindowRect.return_value = (0, 0, 100, 100)
        api = MagicMock()
        api.MonitorFromPoint.return_value = 1  # Window on target display
        with (
            patch.object(windows, "win32gui", gui),
            patch.object(windows, "win32api", api),
            patch.object(windows, "_enum_top_level_windows", return_value=[10]),
            patch.object(windows, "_is_valid_window", return_value=True),
        ):
            self.assertEqual(windows.move_windows_to_display((0, 0, 1920, 1080)), 0)
        # SetWindowPos should not be called (window skipped)
        gui.SetWindowPos.assert_not_called()

    def test_skips_unmovable_window_with_dry_run(self):
        """Unmovable windows are detected via dry-run and skipped without elevation."""
        gui = MagicMock()
        gui.IsIconic.return_value = False
        gui.GetWindowText.return_value = "System window"
        gui.GetWindowRect.return_value = (0, 0, 100, 100)
        api = MagicMock()
        api.MonitorFromPoint.side_effect = [1, 2]  # Window on 1, target is 2
        api.GetMonitorInfo.return_value = {"Monitor": (0, 0, 1920, 1080)}
        
        # Dry-run SetWindowPos fails with access denied
        def set_window_pos(hwnd, *args, **kwargs):
            if args[2] == 0 and args[3] == 0:  # dry-run: position is 0, 0
                raise pywintypes.error(5, "SetWindowPos", "Access is denied.")
        
        gui.SetWindowPos.side_effect = set_window_pos
        with (
            patch.object(windows, "win32gui", gui),
            patch.object(windows, "win32api", api),
            patch.object(windows, "_enum_top_level_windows", return_value=[10]),
            patch.object(windows, "_is_valid_window", return_value=True),
            patch.object(windows, "_get_monitor_dpi", return_value=1.0),
            patch("sys.stdout", new_callable=io.StringIO) as stdout,
        ):
            # Should NOT raise; should skip the unmovable window
            self.assertEqual(windows.move_windows_to_display((1920, 0, 3840, 1080), verbose=True), 0)
        self.assertIn("protected", stdout.getvalue())

    def test_continues_with_other_windows_when_one_fails(self):
        gui = MagicMock()
        gui.IsIconic.return_value = False
        gui.GetWindowText.side_effect = ["Window A", "Window B"]
        gui.GetWindowRect.return_value = (0, 0, 100, 100)
        api = MagicMock()
        # Window A: 1, Window B: 1, Target: 2
        api.MonitorFromPoint.side_effect = [1, 1, 2, 1, 2]
        api.GetMonitorInfo.return_value = {"Monitor": (0, 0, 1920, 1080)}
        
        def set_window_pos(hwnd, *args, **kwargs):
            if hwnd == 10:  # First window fails on dry-run
                if args[2] == 0 and args[3] == 0:  # dry-run position
                    raise pywintypes.error(5, "SetWindowPos", "Access is denied.")
        
        gui.SetWindowPos.side_effect = set_window_pos
        with (
            patch.object(windows, "win32gui", gui),
            patch.object(windows, "win32api", api),
            patch.object(windows, "_enum_top_level_windows", return_value=[10, 20]),
            patch.object(windows, "_is_valid_window", return_value=True),
            patch.object(windows, "_is_window_admin", return_value=False),
            patch.object(windows, "_is_admin", return_value=True),
            patch.object(windows, "_get_monitor_dpi", return_value=1.0),
        ):
            self.assertEqual(windows.move_windows_to_display((1920, 0, 3840, 1080)), 1)
        # Window 10: 1 dry-run (fails). Window 20: 1 dry-run + moves = 2+ calls
        self.assertGreaterEqual(gui.SetWindowPos.call_count, 2)

    def test_uses_target_display_when_monitor_handle_invalid(self):
        gui = MagicMock()
        gui.IsIconic.return_value = False
        gui.GetWindowText.return_value = "Window on phantom display"
        gui.GetWindowRect.return_value = (100, 100, 200, 200)
        api = MagicMock()
        api.MonitorFromPoint.side_effect = [2, 0, 2]  # target=2, invalid_win=0, then target=2 again
        api.GetMonitorInfo.side_effect = pywintypes.error(1461, "GetMonitorInfo", "Invalid monitor handle.")
        flags = windows.win32con.SWP_NOZORDER | windows.win32con.SWP_NOACTIVATE
        with (
            patch.object(windows, "win32gui", gui),
            patch.object(windows, "win32api", api),
            patch.object(windows, "_enum_top_level_windows", return_value=[10]),
            patch.object(windows, "_is_valid_window", return_value=True),
            patch.object(windows, "_is_window_admin", return_value=False),
            patch.object(windows, "_get_monitor_dpi", return_value=1.0),
        ):
            self.assertEqual(windows.move_windows_to_display((1920, 0, 3840, 1080)), 1)
        # Calls: dry-run + actual move (GetMonitorInfo failure on retrieval, not on dry-run)
        self.assertGreaterEqual(gui.SetWindowPos.call_count, 2)

    def test_skips_minimized_windows_entirely(self):
        """Minimized windows on the target display should be skipped."""
        gui = MagicMock()
        gui.IsIconic.return_value = True  # Window is minimized
        gui.GetWindowText.return_value = "Test Minimized Window"
        # GetWindowPlacement returns: (flags, showCmd, ptMinPosition, ptMaxPosition, rcNormalPosition)
        # rcNormalPosition is the actual restore rect for minimized windows
        gui.GetWindowPlacement.return_value = (0, 1, (0, 0), (0, 0), (100, 100, 200, 200))
        api = MagicMock()
        api.MonitorFromPoint.return_value = 1
        with (
            patch.object(windows, "win32gui", gui),
            patch.object(windows, "win32api", api),
            patch.object(windows, "_enum_top_level_windows", return_value=[10]),
            patch.object(windows, "_is_valid_window", return_value=True),
            patch("sys.stdout", new_callable=io.StringIO) as stdout,
        ):
            self.assertEqual(windows.move_windows_to_display((0, 0, 1920, 1080), verbose=True), 0)
        self.assertIn("Window 10 (minimized): Test Minimized Window (not moved: already on target display)", stdout.getvalue())

    def test_moves_minimized_windows_to_different_display(self):
        """Minimized windows on a different display should be moved."""
        gui = MagicMock()
        gui.IsIconic.return_value = True  # Window is minimized
        gui.GetWindowText.return_value = "Test Minimized Window"
        # rcNormalPosition is OUTSIDE the target display, so it needs to be moved
        gui.GetWindowPlacement.return_value = (0, 1, (0, 0), (0, 0), (5000, 5000, 5100, 5100))
        api = MagicMock()
        api.MonitorFromPoint.return_value = 1  # target_disp = 1
        api.GetMonitorInfo.return_value = {"Monitor": (0, 0, 1920, 1080)}
        with (
            patch.object(windows, "win32gui", gui),
            patch.object(windows, "win32api", api),
            patch.object(windows, "_enum_top_level_windows", return_value=[10]),
            patch.object(windows, "_is_valid_window", return_value=True),
            patch.object(windows, "_is_window_admin", return_value=False),
            patch("sys.stdout", new_callable=io.StringIO) as stdout,
        ):
            self.assertEqual(windows.move_windows_to_display((0, 0, 1920, 1080), verbose=True), 1)
        self.assertIn("Window 10 (minimized): Test Minimized Window (moved)", stdout.getvalue())
        # Verify SetWindowPlacement was called to move it
        gui.SetWindowPlacement.assert_called_once()

    def test_skips_minimized_window_with_invalid_monitor_on_target_display(self):
        """Minimized windows with rcNormalPosition on target display should be skipped."""
        gui = MagicMock()
        gui.IsIconic.return_value = True  # Window is minimized
        gui.GetWindowText.return_value = "Test Minimized Window"
        # rcNormalPosition is within target display
        gui.GetWindowPlacement.return_value = (0, 1, (0, 0), (0, 0), (100, 100, 200, 200))
        api = MagicMock()
        api.MonitorFromPoint.return_value = 1  # target_disp = 1
        with (
            patch.object(windows, "win32gui", gui),
            patch.object(windows, "win32api", api),
            patch.object(windows, "_enum_top_level_windows", return_value=[10]),
            patch.object(windows, "_is_valid_window", return_value=True),
            patch("sys.stdout", new_callable=io.StringIO) as stdout,
        ):
            # Window's rcNormalPosition (100, 100, 200, 200) is within target display (0, 0, 1920, 1080)
            self.assertEqual(windows.move_windows_to_display((0, 0, 1920, 1080), verbose=True), 0)
        self.assertIn("Window 10 (minimized): Test Minimized Window (not moved: already on target display)", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()

