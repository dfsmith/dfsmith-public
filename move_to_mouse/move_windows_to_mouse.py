#!/usr/bin/env python3
"""Move windows to the monitor containing the mouse pointer.

Example:
    python move_windows_to_mouse.py              # see move_all (default)
    python move_windows_to_mouse.py move_all     # move windows and sound to display
    python move_windows_to_mouse.py move_windows # only move windows to the display
    python move_windows_to_mouse.py move_sound   # only move default audio output to the display
    python move_windows_to_mouse.py install      # add Windows context menu entry
    python move_windows_to_mouse.py uninstall    # remove context menu entry

Install dependencies (includes build tools):
    python -m pip install .
"""

import argparse
import sys
import os
import subprocess

from mwtm_display import Display
from mwtm_audio import move_default_audio_to_display
from mwtm_window import (
    move_windows_to_display, check_admin_windows_need_move, enable_dpi_awareness,
)
from mwtm_registry import ContextMenuRegistry


def _is_admin() -> bool:
    """Check if the current process has admin privileges."""
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _show_elevation_reason(admin_window_titles: list[str]) -> None:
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


def _elevate_and_relaunch(target_point: tuple[int, int], admin_window_titles: list[str] | None = None) -> None:
    """Re-launch the script with admin privileges."""
    try:
        import ctypes
        
        # Show reason dialog before triggering UAC
        if admin_window_titles:
            _show_elevation_reason(admin_window_titles)
        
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


def main():
    parser = argparse.ArgumentParser(
        description="Move windows to the display containing the mouse pointer.",
        epilog=(
            "Commands:\n"
            "  move_all     Move windows, set primary display, and move audio.\n"
            "  move_windows Move windows and set primary display.\n"
            "  move_sound   Move default audio output.\n"
            "  install      Add the script to the desktop background context menu.\n"
            "  uninstall    Remove the context menu entry.\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "cmd",
        nargs="?",
        choices=["install", "uninstall", "move_windows", "move_sound", "move_all"],
        default="move_all",
        help="Command to run (default: move_all).",
    )
    parser.add_argument(
        "--debug-audio", action="store_true", help="Print audio endpoint scoring."
    )
    parser.add_argument(
        "--verbose-windows",
        action="store_true",
        help="Print detailed window move output.",
    )
    parser.add_argument(
        "--no-elevate", action="store_true", help="Do not elevate privileges for admin windows (skip UAC)."
    )
    parser.add_argument("--target-point", nargs=2, type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()

    # Handle context menu subcommands.
    do_move_windows = args.cmd in ("move_windows", "move_all")
    do_move_sound = args.cmd in ("move_sound", "move_all")
    do_setup = args.cmd in ("install", "uninstall")

    if do_setup:
        if args.cmd == "install":
            ContextMenuRegistry.install(os.path.abspath(sys.argv[0]))
        elif args.cmd == "uninstall":
            ContextMenuRegistry.uninstall()
        return

    if do_move_windows:
        enable_dpi_awareness()

    # Preserve the selected display if the UAC prompt moves the pointer.
    pt = tuple(args.target_point) if args.target_point else Display.pointer_position()

    # Determine target display early so we can check if admin windows need to move.
    target_coords = Display.rect_from_point(pt)
    
    # Check for admin windows on different displays and elevate if needed
    if do_move_windows and not args.no_elevate and not _is_admin():
        needs_elevation, admin_titles = check_admin_windows_need_move(target_coords)
        if needs_elevation:
            _elevate_and_relaunch(pt, admin_titles)
            return

    # Move windows to the target display under the pointer.
    target_device_name = Display.device_name(target_coords)
    target_name = Display.name_from_device(target_device_name)

    print(f"Selected display: {target_name}")

    # For move_all, run audio before set_primary so target monitor geometry
    # is still valid for display-to-audio endpoint matching.
    if do_move_sound:
        audio_target_name, move_sound_error = move_default_audio_to_display(
            target_device_name, debug=args.debug_audio
        )
        if audio_target_name:
            print(f"Default audio moved to {audio_target_name}.")
        else:
            print(f"Failed to move default audio for {target_name}: {move_sound_error}")

    if do_move_windows:
        count = move_windows_to_display(target_coords, verbose=args.verbose_windows)
        print(f"Moved {count} windows to display at {target_coords}.")
        primary_display_name, set_primary_error = Display.set_primary(target_coords)
        if primary_display_name:
            print(f"Primary display set to {primary_display_name}.")
        else:
            print(
                f"Failed to set primary display to {target_name}: "
                f"{set_primary_error}"
            )


if __name__ == "__main__":
    main()
