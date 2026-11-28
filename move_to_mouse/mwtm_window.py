try:
    import win32gui
    import win32con
    import win32api
    import win32process
    import win32security
    import ctypes
    from ctypes import windll, c_uint
    import sys
except Exception:
    print("Missing dependency: pywin32. Install with: pip install pywin32")
    raise


def _enum_top_level_windows() -> list[int]:
    hwnds = []

    def _cb(hwnd, extra):
        hwnds.append(hwnd)
        return True

    win32gui.EnumWindows(_cb, None)
    return hwnds


def _is_window_admin(hwnd: int) -> bool:
    """Check whether the window's process has an elevated token."""
    _, process_id = win32process.GetWindowThreadProcessId(hwnd)
    process = win32api.OpenProcess(
        win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, process_id
    )
    try:
        token = win32security.OpenProcessToken(process, win32con.TOKEN_QUERY)
        try:
            return bool(win32security.GetTokenInformation(
                token, win32security.TokenElevation
            ))
        finally:
            token.Close()  # type: ignore[attr-defined]
    finally:
        process.Close()  # type: ignore[attr-defined]


def check_admin_windows_exist() -> bool:
    """Check if any admin windows exist that would need elevation to move."""
    hwnds = _enum_top_level_windows()
    for hwnd in hwnds:
        try:
            if not _is_valid_window(hwnd, include_minimized=True):
                continue
            if _is_window_admin(hwnd):
                return True
        except win32api.error as exc:
            print(f"Could not check window {hwnd} for elevation: {exc}", file=sys.stderr)
    return False


def enable_dpi_awareness() -> None:
    """Use physical coordinates and per-monitor DPI for window operations."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
        return
    error = ctypes.get_last_error()
    awareness = ctypes.c_int()
    result = windll.shcore.GetProcessDpiAwareness(None, ctypes.byref(awareness))
    if result == 0 and awareness.value == 2:
        return
    raise OSError(error, "Could not enable per-monitor DPI awareness")


def _get_monitor_dpi(hmonitor) -> float:
    """Get the effective DPI scaling factor for a monitor."""
    dpi_x = c_uint()
    dpi_y = c_uint()
    result = windll.shcore.GetDpiForMonitor(
        ctypes.c_void_p(int(hmonitor)),
        0,  # MDT_EFFECTIVE_DPI
        ctypes.byref(dpi_x),
        ctypes.byref(dpi_y),
    )
    if result != 0:
        raise OSError(f"GetDpiForMonitor failed: 0x{result & 0xFFFFFFFF:08X}")
    return dpi_x.value / 96.0


def _is_valid_window(hwnd: int, include_minimized: bool = False) -> bool:
    if not win32gui.IsWindowVisible(hwnd):
        return False
    if win32gui.IsIconic(hwnd) and not include_minimized:
        return False
    if hwnd == win32gui.GetDesktopWindow():
        return False
    style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
    if style & win32con.WS_CHILD:
        return False
    try:
        if win32gui.GetClassName(hwnd) in [
            "Shell_TrayWnd",
            "Shell_SecondaryTrayWnd",
            "Button",
            "Progman",
        ]:
            return False
    except Exception:
        pass
    return True


def _rect_center(rect: tuple[int, int, int, int]) -> tuple[float, float]:
    l, t, r, b = rect
    return ((l + r) / 2.0, (t + b) / 2.0)


def move_windows_to_display(
    target_display: tuple[int, int, int, int], verbose: bool = False
) -> int:
    hwnds = _enum_top_level_windows()
    moved = 0

    for hwnd in hwnds:
        try:
            is_minimized = win32gui.IsIconic(hwnd)
            if not _is_valid_window(hwnd, include_minimized=True):
                continue
            
            window_title = win32gui.GetWindowText(hwnd)
            
            if verbose:
                state = " (minimized)" if is_minimized else ""
                print(f"Moving window {hwnd}: {window_title}{state}")
            
            rect = win32gui.GetWindowRect(hwnd)
            w = rect[2] - rect[0]
            h = rect[3] - rect[1]
            center = _rect_center(rect)

            cur_disp = win32api.MonitorFromPoint((int(center[0]), int(center[1])))
            cur_info = win32api.GetMonitorInfo(cur_disp)
            cur_monitor = cur_info["Monitor"]
            cur_rect = (cur_monitor[0], cur_monitor[1], cur_monitor[2], cur_monitor[3])

            # Get DPI scaling factors for source and target monitors
            cur_dpi = _get_monitor_dpi(cur_disp)
            target_disp = win32api.MonitorFromPoint((target_display[0], target_display[1]))
            target_dpi = _get_monitor_dpi(target_disp)
            dpi_ratio = target_dpi / cur_dpi

            rel_x = (center[0] - cur_rect[0]) * dpi_ratio
            rel_y = (center[1] - cur_rect[1]) * dpi_ratio

            # Preserve the window's relative position when mapping to target display.
            new_center_x = target_display[0] + rel_x
            new_center_y = target_display[1] + rel_y

            # Adjust window size based on DPI difference
            new_w = int(w * dpi_ratio)
            new_h = int(h * dpi_ratio)

            new_left = int(new_center_x - new_w / 2)
            new_top = int(new_center_y - new_h / 2)

            left, top, right, bottom = target_display
            max_left = max(left, right - new_w)
            max_top = max(top, bottom - new_h)
            # Clamp so the full window remains on the target display.
            if new_left < left:
                new_left = left
            if new_top < top:
                new_top = top
            if new_left > max_left:
                new_left = max_left
            if new_top > max_top:
                new_top = max_top

            flags = win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE
            if cur_disp != target_disp:
                # Let the window handle its DPI change before enforcing the final size.
                initial_left = min(max(new_left, left - w // 2), right - 1 - w // 2)
                initial_top = min(max(new_top, top - h // 2), bottom - 1 - h // 2)
                win32gui.SetWindowPos(
                    hwnd, None, initial_left, initial_top, 0, 0,
                    flags | win32con.SWP_NOSIZE,
                )
            win32gui.SetWindowPos(hwnd, None, new_left, new_top, new_w, new_h, flags)
            moved += 1
        except OSError as exc:
            print(f"Could not move window {hwnd}: {exc}", file=sys.stderr)

    return moved
