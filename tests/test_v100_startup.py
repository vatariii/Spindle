"""Starting: the player is watched only once the window has had time to paint."""
import time

from spindle.gui import atmosphere


def _services_window(qapp, tmp_path, monkeypatch):
    from spindle.ui import SpindleWindow
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    started = []
    monkeypatch.setattr(SpindleWindow, 'start_monitor', lambda self: started.append('monitor'))
    monkeypatch.setattr('spindle.auto_queue.AutoQueueService.start', lambda self: None)
    monkeypatch.setattr(type(qapp), 'quit', lambda *a: None)
    return SpindleWindow(start_services=True), started


def _run(qapp, seconds, until=lambda: False):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not until():
        qapp.processEvents()
        time.sleep(0.005)


def test_the_player_is_watched_after_the_window_is_up(qapp, tmp_path, monkeypatch):
    window, started = _services_window(qapp, tmp_path, monkeypatch)
    window.show()
    assert started == []
    _run(qapp, 20, until=lambda: started)       # a busy PC may need long for the first pass alone
    _run(qapp, 0.3)
    assert started == ['monitor']
    window.close()
    window.deleteLater()


def test_a_window_closed_at_once_never_starts_watching(qapp, tmp_path, monkeypatch):
    window, started = _services_window(qapp, tmp_path, monkeypatch)
    window.show()
    window.close()
    _run(qapp, 0.4)
    assert started == []
    window.deleteLater()


def test_the_noise_tile_is_faint_and_always_the_same(monkeypatch):
    tiles = []
    for _ in range(2):
        monkeypatch.setattr(atmosphere, '_DITHER', None)
        tiles.append(atmosphere.dither_tile())
    assert tiles[0] == tiles[1] and tiles[0].width() == tiles[0].height() == 128
    seen = {tiles[0].pixel(x, y) for x in range(128) for y in range(128)}
    # nothing, or white or black at one or two levels of 255 (premultiplied)
    assert seen == {0x00000000, 0x01010101, 0x01000000, 0x02020202, 0x02000000}
