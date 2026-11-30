"""Admin privilege handling and UAC elevation."""

import os
import subprocess
import sys


def is_admin() -> bool:
    """Check if the current process has admin privileges."""
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def show_elevation_reason(admin_window_titles: list[str]) -> None:
    """Display a message box explaining why admin privileges are required."""
    try:
        import ctypes
        from ctypes import wintypes
        
        # Format the list of admin windows
        window_list = "\n".join(f"  • {title}" for title in admin_window_titles[:5])
        if len(admin_window_titles) > 5:
            window_list += f"\n  ... and {len(admin_window_titles) - 5} more"
        
        message = (
            "Admin privileges are required to move the following protected windows:\n\n"
            f"{window_list}\n\n"
            "Click OK to continue with elevated privileges."
        )
        
        # MB_OKCANCEL=1, MB_ICONINFORMATION=64, MB_TOPMOST=0x40000
        flags = 1 | 64 | 0x40000
        
        result = ctypes.windll.user32.MessageBoxW(
            None, message, "Move Windows - Admin Privileges Required", flags
        )
        
        # If user clicked Cancel (result == 2), raise an exception to stop elevation
        if result == 2:
            raise PermissionError("User cancelled admin elevation")
    except Exception as exc:
        print(f"Warning: Could not display elevation reason: {exc}", file=sys.stderr)


def elevate_and_relaunch(target_point: tuple[int, int], admin_window_titles: list[str] | None = None) -> None:
    """Re-launch the script with admin privileges."""
    try:
        import ctypes
        
        # Show reason dialog before triggering UAC
        if admin_window_titles:
            show_elevation_reason(admin_window_titles)
        
        script_path = os.path.abspath(sys.argv[0])
        arguments = subprocess.list2cmdline(
            [script_path, *sys.argv[1:], "--target-point", *map(str, target_point)]
        )

        result = ctypes.windll.shell32.ShellExecuteW(
            None,
            "runas",
            sys.executable,
            arguments,
            None,
            1,  # SW_SHOWNORMAL
        )
        
        if result > 32:
            sys.exit(0)
        else:
            print("Failed to elevate privileges. Run the script as administrator to move admin windows.")
            sys.exit(1)
    except Exception as exc:
        print(f"Failed to elevate: {exc}")
        sys.exit(1)
