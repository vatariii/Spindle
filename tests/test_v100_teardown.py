"""D-15: a closed window is really gone. Nothing process-wide may keep one."""
import gc
import weakref

from PySide6.QtCore import QCoreApplication, QEvent

from spindle import ui
from spindle.gui import system


def _open_and_tear_down(qapp, compact):
    window = ui.SpindleWindow(start_services=False)
    window.resize(1000, 700)
    window.show()
    if compact:
        window.open_mini()
        window.open_micro()
        window.open_listen()
    for _ in range(5):
        qapp.processEvents()
    children = [c for c in (window.mini_window, window.micro_window, window.listen_window) if c is not None]
    for child in children:
        child.close()
    qapp.processEvents()
    window.session.shutdown()
    window.thumbs.stop()
    if window.tray is not None:
        window.tray.hide()
    window.history.close()
    window.store.close()
    window.hide()
    window.deleteLater()
    for child in children:          # windows of their own, so the main window does not take them along
        child.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
    qapp.processEvents()
    return weakref.ref(window)


def test_a_closed_window_is_freed(qapp):
    plain = _open_and_tear_down(qapp, compact=False)
    with_compact_views = _open_and_tear_down(qapp, compact=True)
    gc.collect()        # the window's own parts refer to each other; only a reference from outside could keep it
    assert plain() is None
    assert with_compact_views() is None


def test_watching_the_system_theme_makes_no_new_class_per_window(qapp):
    # Qt for Python keeps every QObject class until the process ends, with whatever its methods close over.
    from PySide6.QtWidgets import QWidget
    first, second = QWidget(), QWidget()
    assert type(system.watch_appearance(first, lambda: None)) is type(system.watch_appearance(second, lambda: None))
