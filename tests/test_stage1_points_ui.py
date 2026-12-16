"""Stage 1, B5 in the window: the Channel Points section in Settings, the Twitch client it builds,
and what Clear Pending says and does about paid requests.

Offscreen, in a throwaway profile; no Twitch call is made (the client is a stand-in), and nothing
changes on any channel.
"""
from spindle import ui
from spindle.channel_points import MANAGE_SCOPE, READ_SCOPE, Redemption
from spindle.models import Track
from tests.test_gui_shell import pump, window  # noqa: F401  (the shared window fixture)

SONGS = [Track(f'Song {i}', f'Artist {i}', 'Album', 180_000, str(2000 + i),
               url=f'https://music.apple.com/us/song/x/{2000 + i}') for i in range(4)]


class FakeClient:
    made = []

    def __init__(self, client_id, engine, on_status, on_message, on_device_code=None, rewards=None,
                 extra_scopes='', ask_extra_scopes=False):
        self.rewards, self.extra_scopes, self.ask_extra_scopes = rewards, extra_scopes, ask_extra_scopes
        self.running, self.user_id, self.granted_scopes = False, None, None
        self.stopped = False
        FakeClient.made.append(self)

    async def run(self):
        return None

    def stop(self):
        self.stopped = True

    def watch_stream(self):
        pass


def connect(window, monkeypatch):
    FakeClient.made = []
    monkeypatch.setattr(ui, 'TwitchClient', FakeClient)
    window.settings.twitch_client_id = 'abcdefghijklmnopqrstuvwxyz0123'


def paid(window, track, redemption, managed=True):
    """A request admitted from a Channel Points redemption, as the Twitch worker records it."""
    ledger = window.points.ledger
    item = Redemption('b-1', 'reward-1', redemption, managed=managed, user_id='v', user_name='fan',
                      user_input=track.title, reward_title='Request a song', cost=500,
                      points='awaiting' if managed else 'external')     # as ChannelPoints.process records it
    assert ledger.receive(item)
    with window.store.admission_hook(ledger.admission_hook(item.key)):
        request_id, _ = window.store.add(track, 'v', 'fan', cooldown_seconds=0, max_per_viewer=10)
    return request_id


def test_channel_points_are_off_and_the_client_asks_for_nothing_extra(qapp, window, monkeypatch):
    connect(window, monkeypatch)
    assert window.settings.channel_points_enabled is False
    window.connect_twitch()
    client = FakeClient.made[-1]
    assert client.rewards is None and client.extra_scopes == '' and client.ask_extra_scopes is False


def test_turning_it_on_saves_and_the_next_connection_takes_redemptions(qapp, window, monkeypatch):
    connect(window, monkeypatch)
    window.show_page('settings')
    section = window.settings_page.points_section
    assert not section.enabled.isChecked()
    section.enabled.setChecked(True)
    pump(qapp)
    assert window.settings.channel_points_enabled is True
    assert section.allow_button.isVisible()             # the permission is not known to be given
    assert 'Choose the reward' in section.state.text()
    window.connect_twitch()
    client = FakeClient.made[-1]
    assert client.rewards is window.points
    assert client.extra_scopes == MANAGE_SCOPE and client.ask_extra_scopes is False   # never asked unprompted


def test_allow_asks_first_and_then_signs_in_with_the_one_extra_permission(qapp, window, monkeypatch):
    connect(window, monkeypatch)
    window.settings.channel_points_enabled = True
    window.show_page('settings')
    section = window.settings_page.points_section
    asked = []
    monkeypatch.setattr(window, 'confirm', lambda title, body, confirm, detail='': asked.append(title) or False)
    section.allow()
    assert asked == ['Allow Channel Points on Twitch?'] and FakeClient.made == []     # declined: nothing
    monkeypatch.setattr(window, 'confirm', lambda *a, **k: True)
    section.allow()
    client = FakeClient.made[-1]
    assert client.ask_extra_scopes is True and client.extra_scopes == MANAGE_SCOPE
    window.reconnect_twitch()                            # the next connection does not ask again
    assert FakeClient.made[-1].ask_extra_scopes is False and client.stopped


def test_a_read_only_reward_needs_only_the_read_permission(qapp, window, monkeypatch):
    connect(window, monkeypatch)
    window.settings.channel_points_enabled = True
    window.show_page('settings')
    section = window.settings_page.points_section
    section._finished('list', [{'id': 'r-own', 'title': 'Song please', 'cost': 300, 'managed': False,
                                'enabled': True, 'input_required': True, 'skips_queue': False},
                               {'id': 'r-sp', 'title': 'Request a song', 'cost': 500, 'managed': True,
                                'enabled': True, 'input_required': True, 'skips_queue': False}])
    assert section.list.count() == 2 and 'read only' in section.list.item(0).text()
    section._choose(section.list.item(0))
    s = window.settings
    assert (s.channel_points_reward_id, s.channel_points_reward_title, s.channel_points_reward_managed) == \
        ('r-own', 'Song please', False)
    assert 'Chosen: Song please (read only)' == section.chosen.text()
    window.connect_twitch()
    assert FakeClient.made[-1].extra_scopes == READ_SCOPE


def test_creating_a_reward_needs_a_connection_and_a_confirmation(qapp, window, monkeypatch):
    connect(window, monkeypatch)
    window.settings.channel_points_enabled = True
    window.show_page('settings')
    section = window.settings_page.points_section
    created = []
    import spindle.channel_points as cp
    monkeypatch.setattr(cp, 'create_reward', lambda client, bid, cost=500: created.append((bid, cost)) or
                        {'id': 'new', 'title': 'Request a song', 'cost': cost, 'managed': True})
    section.create()                                     # not connected: nothing asked or created
    assert 'Connect Twitch first' in section.state.text() and created == []
    window.twitch = FakeClient('id', None, None, None)
    window.twitch.running, window.twitch.user_id = True, 'b-1'
    monkeypatch.setattr(window, 'confirm', lambda *a, **k: False)
    section.create()
    assert created == []
    monkeypatch.setattr(window, 'confirm', lambda *a, **k: True)
    section.cost.setValue(750)
    section.create()
    for _ in range(100):
        pump(qapp, 0.02)
        if window.settings.channel_points_reward_id:
            break
    assert created == [('b-1', 750)]
    assert window.settings.channel_points_reward_id == 'new' and window.settings.channel_points_reward_managed


def test_clear_pending_says_what_happens_to_the_points_and_hands_them_back(qapp, window, monkeypatch):
    window.settings.channel_points_auto_refund = True
    chat_id, _ = window.store.add(SONGS[0], 'c', 'chatter', cooldown_seconds=0, max_per_viewer=10)
    mine = paid(window, SONGS[1], 'red-1', managed=True)
    other = paid(window, SONGS[2], 'red-2', managed=False)
    details = []
    monkeypatch.setattr(window, 'confirm', lambda title, body, confirm, detail='': details.append(detail) or True)
    removed = window.clear_waiting()
    assert sorted(removed) == sorted([chat_id, mine, other])
    assert '1 paid with Channel Points gets the points back.' in details[0]
    assert 'did not create' in details[0]
    rows = {r.redemption_id: r.points for r in window.points.ledger.select('1')}
    assert rows['red-1'].startswith('refund_')           # queued for Twitch; sent by the sync, not here
    assert rows['red-2'] == 'external'                   # Spindle never touches a reward it did not create


def test_the_switches_show_the_saved_state_after_a_reload(qapp, window):
    """A Switch draws its knob from its own toggled signal: loading must not silence it."""
    window.show_page('settings')
    section = window.settings_page.points_section
    window.settings.channel_points_enabled = True
    window.settings.channel_points_auto_refund = False
    section.refresh()
    pump(qapp, 0.4)
    assert section.enabled.isChecked() and section.enabled._pos > 0.9
    assert not section.auto_refund.isChecked() and section.auto_refund._pos < 0.1
