"""PyInstaller-safe application entry point."""
import sys

if __name__ == '__main__':
    from spindle.running_mutex import hold
    hold()                                  # Setup and the uninstaller see that Spindle is open
    from spindle.restore import RESTORE_FLAG
    if RESTORE_FLAG in sys.argv:            # the offline restore: Spindle itself is not started
        from spindle.restore import run_with_dialogs
        raise SystemExit(run_with_dialogs(sys.argv))
    from spindle.ui import launch
    raise SystemExit(launch())
