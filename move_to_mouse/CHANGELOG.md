# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.2.0] - 2026-07-23

### Added
- Minimized windows are now repositioned and rehomed to the target screen. When a minimized window is unminimized, it will appear on the selected target display instead of remaining on its original screen.
- Verbose output now indicates minimized windows with a "(minimized)" label for clarity.
- Admin window detection and automatic elevation: Windows owned by admin processes are now automatically moved by elevating the script to admin privileges when needed. Use `--no-elevate` to skip this behavior.

### Fixed
- Suppressed COMError warnings from COM property access when querying the current default audio device. Warnings about property numbers 52, 53, 64, or 65 no longer appear in console output.
- Windows are now scaled based on DPI differences between source and target monitors. When moving windows between displays with different pixel scaling (e.g., 100% and 200%), window sizes are automatically adjusted to maintain proper proportions and usability.

### Changed
- `_is_valid_window()` now accepts an optional `include_minimized` parameter to allow callers to include minimized windows in validation logic.
