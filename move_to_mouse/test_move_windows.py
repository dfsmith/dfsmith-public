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
            self.assertFalse(windows.check_admin_windows_exist())
        self.assertIn("Could not check window 10 for elevation", stderr.getvalue())

    def test_attempts_to_move_elevated_windows(self):
        gui = MagicMock()
        gui.IsIconic.return_value = False
        gui.GetWindowText.return_value = "Registry Editor"
        gui.GetWindowRect.return_value = (0, 0, 100, 100)
        api = MagicMock()
        api.MonitorFromPoint.return_value = 1
        api.GetMonitorInfo.return_value = {"Monitor": (0, 0, 1920, 1080)}
        with (
            patch.object(windows, "win32gui", gui),
            patch.object(windows, "win32api", api),
            patch.object(windows, "_enum_top_level_windows", return_value=[10]),
            patch.object(windows, "_is_valid_window", return_value=True),
            patch.object(windows, "_is_window_admin", return_value=True),
            patch.object(windows, "_get_monitor_dpi", return_value=1.0),
        ):
            self.assertEqual(windows.move_windows_to_display((1920, 0, 3840, 1080)), 1)
        gui.SetWindowPos.assert_called_once()

    def test_relaunch_preserves_selected_point(self):
        with (
            patch.object(sys, "argv", ["move_windows_to_mouse.py", "move_windows"]),
            patch.object(app, "enable_dpi_awareness"),
            patch.object(app.Display, "pointer_position", return_value=(2000, 400)),
            patch.object(app, "_is_admin", return_value=False),
            patch.object(app, "check_admin_windows_exist", return_value=True),
            patch.object(app, "_elevate_and_relaunch") as relaunch,
        ):
            app.main()
        relaunch.assert_called_once_with((2000, 400))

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
        api.MonitorFromPoint.side_effect = [1, 2]
        api.GetMonitorInfo.return_value = {"Monitor": (0, 0, 1920, 1080)}
        flags = windows.win32con.SWP_NOZORDER | windows.win32con.SWP_NOACTIVATE
        with (
            patch.object(windows, "win32gui", gui),
            patch.object(windows, "win32api", api),
            patch.object(windows, "_enum_top_level_windows", return_value=[10]),
            patch.object(windows, "_is_valid_window", return_value=True),
            patch.object(windows, "_get_monitor_dpi", side_effect=[1.0, 2.0]),
        ):
            self.assertEqual(windows.move_windows_to_display((1920, 0, 5760, 2160)), 1)
        self.assertEqual(gui.SetWindowPos.call_args_list, [
            call(10, None, 2120, 200, 0, 0, flags | windows.win32con.SWP_NOSIZE),
            call(10, None, 2120, 200, 800, 600, flags),
        ])

    def test_scales_down_when_moving_to_lower_dpi(self):
        gui = MagicMock()
        gui.IsIconic.return_value = False
        gui.GetWindowRect.return_value = (2120, 200, 2920, 800)
        api = MagicMock()
        api.MonitorFromPoint.side_effect = [2, 1]
        api.GetMonitorInfo.return_value = {"Monitor": (1920, 0, 5760, 2160)}
        flags = windows.win32con.SWP_NOZORDER | windows.win32con.SWP_NOACTIVATE
        with (
            patch.object(windows, "win32gui", gui),
            patch.object(windows, "win32api", api),
            patch.object(windows, "_enum_top_level_windows", return_value=[10]),
            patch.object(windows, "_is_valid_window", return_value=True),
            patch.object(windows, "_get_monitor_dpi", side_effect=[2.0, 1.0]),
        ):
            self.assertEqual(windows.move_windows_to_display((0, 0, 1920, 1080)), 1)
        self.assertEqual(gui.SetWindowPos.call_args_list, [
            call(10, None, 100, 100, 0, 0, flags | windows.win32con.SWP_NOSIZE),
            call(10, None, 100, 100, 400, 300, flags),
        ])


if __name__ == "__main__":
    unittest.main()
