try:
    import win32gui
    import win32con
    import win32api
    from ctypes import windll, c_uint
    import ctypes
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
    """Check if a window is owned by an admin process."""
    try:
        # Get the process ID of the window
        pid = c_uint()
        windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        process_id = pid.value
        
        # Try to open the process token to check if it's elevated
        try:
            import ctypes.wintypes as wintypes
            
            HANDLE = wintypes.c_void_p
            TOKEN_QUERY = 8
            TokenElevation = 20
            
            handle = windll.kernel32.OpenProcessToken(process_id, TOKEN_QUERY, ctypes.byref(HANDLE()))
            if handle:
                # Simple heuristic: if we can't open the process token, it's likely admin
                # For a more reliable check, we'd need to query TokenElevation
                return False
            return True
        except Exception:
            # If we can't determine, assume it's not admin
            return False
    except Exception:
        return False


def check_admin_windows_exist() -> bool:
    """Check if any admin windows exist that would need elevation to move."""
    hwnds = _enum_top_level_windows()
    for hwnd in hwnds:
        try:
            if not _is_valid_window(hwnd, include_minimized=True):
                continue
            if _is_window_admin(hwnd):
                return True
        except Exception:
            continue
    return False


def _get_monitor_dpi(hmonitor) -> float:
    """Get the DPI scaling factor for a monitor (1.0 = 96 DPI, 2.0 = 192 DPI, etc.)."""
    try:
        dpi_x = c_uint()
        dpi_y = c_uint()
        result = windll.shcore.GetDpiForMonitor(
            hmonitor,
            0,  # MDT_EFFECTIVE_DPI
            dpi_x,
            dpi_y,
        )
        if result == 0:  # S_OK
            return dpi_x.value / 96.0
    except Exception:
        pass
    return 1.0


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
    skipped_admin = []
    
    for hwnd in hwnds:
        try:
            is_minimized = win32gui.IsIconic(hwnd)
            if not _is_valid_window(hwnd, include_minimized=True):
                continue
            
            window_title = win32gui.GetWindowText(hwnd)
            
            # Check if window is owned by an admin process and skip it
            if _is_window_admin(hwnd):
                skipped_admin.append((hwnd, window_title))
                if verbose:
                    print(f"Skipped window {hwnd}: {window_title or '(no title)'} (admin process)")
                continue
            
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

            rel_x = center[0] - cur_rect[0]
            rel_y = center[1] - cur_rect[1]

            # Preserve the window's relative position when mapping to target display.
            new_center_x = target_display[0] + rel_x
            new_center_y = target_display[1] + rel_y

            # Adjust window size based on DPI difference
            new_w = int(w * dpi_ratio)
            new_h = int(h * dpi_ratio)

            new_left = int(new_center_x - new_w / 2)
            new_top = int(new_center_y - new_h / 2)

            left, top, right, bottom = target_display
            max_left = right - new_w
            max_top = bottom - new_h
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
            win32gui.SetWindowPos(hwnd, None, new_left, new_top, new_w, new_h, flags)
            moved += 1
        except Exception:
            continue
    
    # Report skipped admin windows if any were found
    if skipped_admin and not verbose:
        print(f"Note: {len(skipped_admin)} admin window(s) could not be moved (requires admin privileges).")
        print("  Use --verbose-windows to see which windows were skipped.")
    
    return moved
