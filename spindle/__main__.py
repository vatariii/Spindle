"""Run `python -m spindle` on Windows."""
import sys

if __name__ == '__main__':
    from .restore import RESTORE_FLAG
    if RESTORE_FLAG in sys.argv:            # the offline restore: Spindle itself is not started
        from .restore import run_with_dialogs
        sys.exit(run_with_dialogs(sys.argv))
    from .ui import launch
    sys.exit(launch())
