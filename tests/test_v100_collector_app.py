"""Python's garbage collector and the running app (spindle/gui/collector.py).

Left alone, the collector runs on whichever thread allocates, most often the album palette's worker. When
Qt deletes a dialog whose layouts are nested, PySide 6.12 for a moment leaves a layout pointing at memory
already freed, and lets other threads run in between: a collection that starts there follows that pointer
and ends the process. So in the app only the interface thread collects, between two events."""
import gc
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QTimer

from spindle.gui import collector

ROOT = Path(__file__).resolve().parent.parent

# launch() as it is, around a small window: a worker allocates like the album palette, and leaves a widget
# that only a dead reference cycle holds.
CHILD = r'''
import gc, json, sys, threading
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication, QWidget
from spindle import ui
main, ran, died = threading.main_thread(), [], []
on = lambda: 'interface' if threading.current_thread() is main else 'worker'

class Dead(QWidget):
    def __init__(self):
        super().__init__()
        self.me = self
        self.destroyed.connect(lambda *_: died.append(on()), Qt.ConnectionType.DirectConnection)

class Window(QWidget):
    def __init__(self):
        super().__init__()
        QTimer.singleShot(0, self.begin)
    def shutdown(self):
        pass
    def begin(self):
        gc.callbacks.append(lambda phase, info: ran.append(on()) if phase == 'start' else None)
        Dead()
        self.worker = threading.Thread(target=self.work, daemon=True)
        self.worker.start()
        self.look = QTimer(self, interval=20)
        self.look.timeout.connect(lambda: self.worker.is_alive() or QApplication.quit() if died else None)
        self.look.start()
        QTimer.singleShot(15000, QApplication.quit)
    def work(self):
        kept = []
        for n in range(200000):
            pair = []
            pair.append(pair)
            kept.append((pair, n))

ui._already_running = lambda app: False
ui._listen_for_second_launch = lambda window: None
ui.SpindleWindow = Window
code = ui.launch()
print(json.dumps({'code': code, 'ran': sorted(set(ran)), 'died': died}))
'''


def test_the_running_app_collects_on_the_interface_thread_only(tmp_path):
    env = {**os.environ, 'LOCALAPPDATA': str(tmp_path), 'QT_QPA_PLATFORM': 'offscreen', 'PYTHONPATH': str(ROOT)}
    done = subprocess.run([sys.executable, '-c', CHILD], env=env, text=True, capture_output=True, timeout=60, cwd=tmp_path)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout.splitlines()[-1]) == {'code': 0, 'ran': ['interface'], 'died': ['interface']}


@pytest.fixture
def automatic():
    """Python's own collection as at a start, and put back as it was."""
    was, limits = gc.isenabled(), gc.get_threshold()
    gc.enable()
    yield
    gc.set_threshold(*limits)
    (gc.enable if was else gc.disable)()


@pytest.fixture
def collected():
    seen = []

    def watch(phase, info):
        if phase == 'start':
            seen.append((info['generation'], threading.current_thread() is threading.main_thread()))
    gc.callbacks.append(watch)
    yield seen
    gc.callbacks.remove(watch)


def test_it_collects_when_python_would_have_and_as_much(qapp, automatic, collected):
    """The same three generations and limits: a quiet app is not made to collect, a full collection is rare."""
    mine = collector.Collector(qapp)
    try:
        assert not gc.isenabled()
        gc.collect()
        gc.set_threshold(10_000, 3, 2)
        collected.clear()
        for _ in range(5):
            mine.look()
        assert collected == []
        gc.set_threshold(100, 3, 2)
        for _ in range(48):
            keep = [[] for _ in range(300)]
            mine.look()
            del keep
        generations = [generation for generation, _ in collected]
        assert generations[:5] == [0, 0, 0, 0, 1]
        assert generations.count(0) > generations.count(1) > generations.count(2) >= 1
        assert all(on_interface for _, on_interface in collected)
        gc.set_threshold(0)                             # Python's way to say "never"
        collected.clear()
        keep = [[] for _ in range(300)]
        mine.look()
        assert collected == []
        del keep
    finally:
        mine.stop()
        mine.deleteLater()
    assert gc.isenabled()                               # as it was


def test_it_goes_on_in_a_dialog_and_after_an_error(qapp, automatic, collected, monkeypatch):
    """A dialog runs an event loop of its own inside the call that opened it. An error inside a collection
    (a finalizer, a weak reference's callback) is reported by Python and does not end the timer."""
    from PySide6.QtWidgets import QDialog
    reported = []
    monkeypatch.setattr(sys, 'unraisablehook', lambda args: reported.append(args.exc_type))

    class Broken:
        def __init__(self):
            self.me = self

        def __del__(self):
            raise ValueError('a finalizer that fails')
    mine = collector.Collector(qapp, every=10)
    try:
        gc.collect()
        gc.set_threshold(100, 10, 10)
        Broken()
        kept = []
        dialog = QDialog()
        more = QTimer(dialog, interval=5)
        more.timeout.connect(lambda: kept.extend([] for _ in range(60)))
        more.start()
        collected.clear()
        QTimer.singleShot(300, dialog.accept)
        dialog.exec()
        assert reported == [ValueError] and len(collected) > 3
        dialog.deleteLater()
    finally:
        mine.stop()
        mine.deleteLater()


def test_what_piled_up_while_the_interface_was_busy_goes_in_one_pass(qapp, automatic, collected):
    """No event loop runs, workers make garbage: nothing is collected meanwhile, and all of it right after."""
    import weakref

    class Node:
        def __init__(self):
            self.me = self
    mine = collector.Collector(qapp, every=10)
    try:
        gc.collect()
        collected.clear()
        nodes = weakref.WeakSet()
        worker = threading.Thread(target=lambda: [nodes.add(Node()) for _ in range(20_000)])
        worker.start()
        worker.join()
        assert collected == [] and len(nodes) == 20_000
        end = time.monotonic() + 5
        while len(nodes) and time.monotonic() < end:
            qapp.processEvents()
            time.sleep(0.005)
        assert len(nodes) == 0 and all(on_interface for _, on_interface in collected)
    finally:
        mine.stop()
        mine.deleteLater()


def test_the_tests_collect_between_two_tests_only():
    """They delete windows and dialogs while palette workers may still run, as the app does (conftest.py)."""
    assert not gc.isenabled()
