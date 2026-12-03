try:
    import win32gui
    import win32con
    import win32api
    import win32process
    import win32security
    import pywintypes
    import ctypes
    from ctypes import windll, c_uint
    import sys
except Exception:
    print("Missing dependency: pywin32. Install with: pip install pywin32")
    raise


def _is_minimized_window_on_display(hwnd: int, target_display: tuple[int, int, int, int]) -> bool:
    """Check if a minimized window's restore position overlaps the target display.
    
    For minimized windows, GetWindowRect() returns an off-screen position (-32000, -32000, ...).
    We use GetWindowPlacement() to get the actual restore position (rcNormalPosition).
    """
    try:
        placement = win32gui.GetWindowPlacement(hwnd)
        flags, show_cmd, min_pos, max_pos, normal_rect = placement
        
        if not isinstance(normal_rect, (tuple, list)) or len(normal_rect) != 4:
            return False
        
        left, top, right, bottom = normal_rect
        disp_left, disp_top, disp_right, disp_bottom = target_display
        
        # Check if the restore rect overlaps with the target display
        # Rects overlap if they share any area
        return not (right < disp_left or left > disp_right or 
                   bottom < disp_top or top > disp_bottom)
    except Exception:
        return False


def _move_minimized_window(hwnd: int, target_display: tuple[int, int, int, int]) -> bool:
    """Move a minimized window to the target display by modifying its restore position.
    
    Uses SetWindowPlacement() to change where the window will appear when unminimized,
    since SetWindowPos() doesn't affect minimized windows' restore position.
    
    Returns True if successful, False otherwise.
    """
    try:
        placement = win32gui.GetWindowPlacement(hwnd)
        flags, show_cmd, min_pos, max_pos, normal_rect = placement
        
        # Calculate how much to shift the window (preserve relative position within display)
        old_left, old_top, old_right, old_bottom = normal_rect
        old_width = old_right - old_left
        old_height = old_bottom - old_top
        
        # Get the original display bounds to calculate relative position
        old_center_x = old_left + old_width // 2
        old_center_y = old_top + old_height // 2
        old_disp = win32api.MonitorFromPoint((int(old_center_x), int(old_center_y)))
        
        try:
            old_disp_info = win32api.GetMonitorInfo(old_disp)
            old_disp_rect = old_disp_info["Monitor"]
        except (OSError, pywintypes.error):
            old_disp_rect = (0, 0, 1920, 1080)
        
        # Calculate relative position within the old display
        rel_x = old_center_x - old_disp_rect[0]
        rel_y = old_center_y - old_disp_rect[1]
        
        # Apply the same relative position to the target display
        new_center_x = target_display[0] + rel_x
        new_center_y = target_display[1] + rel_y
        
        # Calculate new window rect, keeping the same size
        new_left = int(new_center_x - old_width / 2)
        new_top = int(new_center_y - old_height / 2)
        new_right = new_left + old_width
        new_bottom = new_top + old_height
        
        # Clamp to target display bounds
        left, top, right, bottom = target_display
        if new_left < left:
            new_left = left
            new_right = new_left + old_width
        if new_top < top:
            new_top = top
            new_bottom = new_top + old_height
        if new_right > right:
            new_right = right
            new_left = new_right - old_width
        if new_bottom > bottom:
            new_bottom = bottom
            new_top = new_bottom - old_height
        
        new_placement = (flags, show_cmd, min_pos, max_pos, (new_left, new_top, new_right, new_bottom))
        win32gui.SetWindowPlacement(hwnd, new_placement)
        
        return True
    except Exception:
        return False



def _is_admin() -> bool:
    """Check if the current process has admin privileges."""
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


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


def _get_window_description(hwnd: int) -> str:
    """Get a descriptive name for a window.
    
    Returns a string describing the window, using (in priority order):
    1. Window title if non-empty
    2. Class name (enclosed in parentheses)
    3. Process executable name
    4. "(unknown window)"
    """
    try:
        title = win32gui.GetWindowText(hwnd)
        if title:
            return title
    except Exception:
        pass
    
    try:
        class_name = win32gui.GetClassName(hwnd)
        if class_name:
            return f"({class_name})"
    except Exception:
        pass
    
    try:
        _, process_id = win32process.GetWindowThreadProcessId(hwnd)
        if process_id is None:
            return "(unknown window)"
        process = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, process_id)
        try:
            exe_name = win32process.GetModuleFileNameEx(process, 0)
            if exe_name:
                return exe_name.split("\\")[-1]
        finally:
            process.Close()  # type: ignore[attr-defined]
    except Exception:
        pass
    
    return "(unknown window)"


def check_admin_windows_need_move(target_display: tuple[int, int, int, int]) -> tuple[bool, list[str]]:
    """Check if any admin windows exist on a different display that would need elevation to move.
    
    Returns:
        (needs_elevation, admin_window_titles): whether elevation is needed and list of admin window titles
    """
    target_disp = win32api.MonitorFromPoint((target_display[0], target_display[1]))
    hwnds = _enum_top_level_windows()
    admin_titles = []
    for hwnd in hwnds:
        try:
            if not _is_valid_window(hwnd, include_minimized=True):
                continue
            if not _is_window_admin(hwnd):
                continue
            # Minimized windows report an off-screen rect; use the restore position instead
            if win32gui.IsIconic(hwnd):
                if not _is_minimized_window_on_display(hwnd, target_display):
                    admin_titles.append(_get_window_description(hwnd))
                continue
            # Check if the admin window is on a different display
            rect = win32gui.GetWindowRect(hwnd)
            center = _rect_center(rect)
            cur_disp = win32api.MonitorFromPoint((int(center[0]), int(center[1])))
            if cur_disp != target_disp:
                admin_titles.append(_get_window_description(hwnd))
        except win32api.error as exc:
            print(f"Could not check window {hwnd} for elevation: {exc}", file=sys.stderr)
    return (len(admin_titles) > 0, admin_titles)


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
    """Check if a window should be considered for moving.
    
    Filters out invisible windows, child windows, the desktop, and system UI windows.
    """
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
    """Move all eligible top-level windows to the target display.
    
    Handles both minimized and normal windows, preserves relative window position
    within the display, and handles DPI scaling when moving between displays.
    
    Args:
        target_display: (left, top, right, bottom) coordinates of the target display
        verbose: If True, print status for each window
        
    Returns:
        Number of windows successfully moved
    """
    hwnds = _enum_top_level_windows()
    moved = 0
    target_disp = win32api.MonitorFromPoint((target_display[0], target_display[1]))
    
    window_statuses = []

    for hwnd in hwnds:
        try:
            is_minimized = win32gui.IsIconic(hwnd)
            if not _is_valid_window(hwnd, include_minimized=True):
                continue
            
            window_title = _get_window_description(hwnd)
            status_msg = None  # Will be set if window is not moved
            
            # For minimized windows, check if restore position is already on target display
            if is_minimized:
                on_target = _is_minimized_window_on_display(hwnd, target_display)
                if on_target:
                    status_msg = "already on target display"
                    if verbose:
                        window_statuses.append((hwnd, window_title, status_msg, is_minimized))
                    continue
                cur_disp = -1  # Sentinel value for "needs moving"
                # For minimized windows, don't get rect (it returns empty); only needed below for non-minimized
                rect = (0, 0, 0, 0)
                w = h = 0
                center = (0, 0)
            else:
                rect = win32gui.GetWindowRect(hwnd)
                w = rect[2] - rect[0]
                h = rect[3] - rect[1]
                center = _rect_center(rect)
                cur_disp = win32api.MonitorFromPoint((int(center[0]), int(center[1])))
            
            if cur_disp == target_disp:
                status_msg = "already on target display"
                if verbose:
                    window_statuses.append((hwnd, window_title, status_msg, is_minimized))
                continue
            
            # Skip admin windows without elevation (they were filtered in main if needed)
            try:
                if _is_window_admin(hwnd):
                    if not _is_admin():
                        status_msg = "admin process (requires elevation)"
                        if verbose:
                            window_statuses.append((hwnd, window_title, status_msg, is_minimized))
                        continue
            except pywintypes.error:
                pass
            
            if is_minimized:
                if _move_minimized_window(hwnd, target_display):
                    moved += 1
                    if verbose:
                        window_statuses.append((hwnd, window_title, None, is_minimized))  # None means moved
                else:
                    status_msg = "could not move"
                    if verbose:
                        window_statuses.append((hwnd, window_title, status_msg, is_minimized))
                continue
            
            # Test if the window can be moved at all by trying to set it to its current position.
            flags = win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE
            try:
                win32gui.SetWindowPos(hwnd, None, rect[0], rect[1], 0, 0, flags | win32con.SWP_NOSIZE)
            except pywintypes.error as exc:
                if exc.winerror == 5:  # ERROR_ACCESS_DENIED (window is protected)
                    status_msg = "protected"
                    if verbose:
                        window_statuses.append((hwnd, window_title, status_msg, is_minimized))
                    continue
                raise

            try:
                cur_info = win32api.GetMonitorInfo(cur_disp)
                cur_monitor = cur_info["Monitor"]
                cur_rect = (cur_monitor[0], cur_monitor[1], cur_monitor[2], cur_monitor[3])
                cur_dpi = _get_monitor_dpi(cur_disp)
            except (OSError, pywintypes.error):
                # Window's monitor handle is invalid; use target display as source.
                cur_rect = target_display
                cur_dpi = 1.0

            # Preserve relative position and handle DPI scaling when moving between monitors
            # Calculate how far the window center is from the source monitor's top-left,
            # accounting for DPI differences, then apply that offset to the target monitor
            target_dpi = _get_monitor_dpi(target_disp)
            dpi_ratio = target_dpi / cur_dpi

            rel_x = (center[0] - cur_rect[0]) * dpi_ratio
            rel_y = (center[1] - cur_rect[1]) * dpi_ratio

            new_center_x = target_display[0] + rel_x
            new_center_y = target_display[1] + rel_y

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
            if verbose:
                window_statuses.append((hwnd, window_title, None, is_minimized))  # None means moved
        except pywintypes.error as exc:
            if exc.winerror != 5:  # ERROR_ACCESS_DENIED (after dry-run, this shouldn't happen)
                print(f"Could not move window {hwnd}: {exc}", file=sys.stderr)
        except OSError as exc:
            print(f"Could not move window {hwnd}: {exc}", file=sys.stderr)

    if verbose:
        for hwnd, title, status_msg, is_minimized in window_statuses:
            minimized_str = " (minimized)" if is_minimized else ""
            if status_msg is None:
                print(f"Window {hwnd}{minimized_str}: {title} (moved)")
            else:
                print(f"Window {hwnd}{minimized_str}: {title} (not moved: {status_msg})")

    return moved
