"""Pure rules for the background delivery alpha (no Windows calls)."""
import pytest

from spindle.uia2 import focus, matching as m

GAME, APPLE, OTHER = 100, 200, 300


def row(title, artist, album='Album', duration='3:00'):
    return {'title': title, 'artist': artist, 'album': album, 'duration': duration}


def q(*rows):
    return {'state': 'visible' if rows else 'empty', 'rows': list(rows)}


A = row('Needed Me', 'Rihanna', 'ANTI', '3:12')
B = row('good 4 u', 'Olivia Rodrigo', 'SOUR', '2:58')
T = row('Happier Than Ever', 'Billie Eilish', 'Happier Than Ever', '4:59')
TITLE, ARTIST = 'Happier Than Ever', 'Billie Eilish'


# ---------------------------------------------------------------- queue rows

def test_parse_row_known_layout():
    parsed = m.parse_queue_row('good 4 u Olivia Rodrigo — SOUR 2:58',
                               ['good 4 u', 'Olivia Rodrigo — SOUR', '2:58'])
    assert parsed == row('good 4 u', 'Olivia Rodrigo', 'SOUR', '2:58')


@pytest.mark.parametrize('labels', [
    ['good 4 u', 'Olivia Rodrigo — SOUR'],
    ['good 4 u', 'Olivia Rodrigo - SOUR', '2:58'],
    ['good 4 u', 'Olivia Rodrigo — SOUR', 'soon'],
    ['', 'Olivia Rodrigo — SOUR', '2:58'],
])
def test_parse_row_refuses_unknown_layouts(labels):
    with pytest.raises(m.QueueLayoutError):
        m.parse_queue_row('good 4 u Olivia Rodrigo — SOUR 2:58', labels)


def test_parse_row_rejects_name_disagreement():
    with pytest.raises(m.QueueLayoutError):
        m.parse_queue_row('Other Song Someone — X 1:00', ['good 4 u', 'Olivia Rodrigo — SOUR', '2:58'])


@pytest.mark.parametrize('before,after', [
    (q(), q(T)), (q(A), q(A, T)), (q(A, B), q(A, B, T)),
])
def test_verified_append(before, after):
    assert m.verified_append(before, after, after, TITLE, ARTIST)


@pytest.mark.parametrize('before,first,second', [
    (q(A, B), q(B, A, T), q(B, A, T)),      # reordered prefix
    (q(A), q(A, T, T), q(A, T, T)),         # double insertion
    (q(A), q(T), q(T)),                     # prefix removed / playback advanced
    (q(A), q(A, T), q(A)),                  # unstable
    (q(T), q(T, T), q(T, T)),               # was already queued
    (q(A, B, row('x', 'y')), q(A, B, row('x', 'y'), T), q(A, B, row('x', 'y'), T)),  # too large
    (q(A), q(A, row('Happier Than Ever (Live)', 'Billie Eilish')),
     q(A, row('Happier Than Ever (Live)', 'Billie Eilish'))),  # wrong recording
])
def test_unverified_append(before, first, second):
    assert not m.verified_append(before, first, second, TITLE, ARTIST)


def test_normalization_is_conservative():
    assert m.norm('  Happier   THAN ever ') == 'happier than ever'
    assert m.norm('Don’t') == m.norm("Don't")
    assert m.norm('Kill Bill') != m.norm('Kill Bill (Live)')
    assert m.norm('Beyoncé') != m.norm('Beyonce')  # accents are not folded


def test_query_length_bound():
    assert m.search_query('needy', 'Ariana Grande') == 'needy Ariana Grande'
    with pytest.raises(ValueError):
        m.search_query('x' * 200, 'y')
    with pytest.raises(ValueError):
        m.search_query('', 'y')


# ------------------------------------------------------- recording selection

@pytest.mark.parametrize('explicitness,clean,expected', [
    ('explicit', False, 'explicit'), ('', False, 'explicit'),
    ('explicit', True, 'clean'), ('cleaned', True, 'clean'),
    # Apple's public search often lists only the clean edition (for example
    # "needy" on thank u, next). That label alone is not a clean request.
    ('cleaned', False, 'explicit'),
    ('notExplicit', False, 'unlabeled'),
])
def test_wanted_variant(explicitness, clean, expected):
    assert m.wanted_variant(explicitness, clean) == expected


def test_classify_search_rows():
    assert m.classify_search_row('Kill Bill SZA Explicit', 'Kill Bill', 'SZA') == 'explicit'
    assert m.classify_search_row('Kill Bill SZA Clean', 'Kill Bill', 'SZA') == 'clean'
    assert m.classify_search_row('Kill Bill SZA', 'Kill Bill', 'SZA') == 'unlabeled'
    assert m.classify_search_row('Kill Bill (Live) SZA Explicit', 'Kill Bill', 'SZA') is None
    assert m.classify_search_row('Kill Bill SZA Remix Explicit', 'Kill Bill', 'SZA') is None


def cand(variant, top, left=0, visible=True, more=True):
    return dict(variant=variant, top=top, left=left, visible=visible, more_eligible=more)


def test_first_visible_explicit_is_chosen():
    chosen = m.choose_candidate([cand('unlabeled', 10), cand('explicit', 300), cand('explicit', 120)],
                                'explicit')
    assert chosen['top'] == 120


def test_unlabeled_is_never_clean_or_explicit():
    assert m.choose_candidate([cand('unlabeled', 10)], 'explicit') is None
    assert m.choose_candidate([cand('unlabeled', 10)], 'clean') is None


def test_hidden_or_unactionable_rows_are_skipped():
    assert m.choose_candidate([cand('explicit', 10, visible=False), cand('explicit', 20, more=False)],
                              'explicit') is None


def test_identical_position_is_ambiguous():
    with pytest.raises(m.AmbiguousSelection):
        m.choose_candidate([cand('explicit', 10, 5), cand('explicit', 10, 5)], 'explicit')


# ------------------------------------------------------------ focus rules

def base(**kw):
    sample = dict(gui_info_ok=True, foreground=1, active=1, focus=2, capture=0,
                  foreground_pid=GAME, active_pid=GAME, focus_pid=GAME, capture_pid=0)
    sample.update(kw)
    return sample


def test_no_change_is_clean():
    assert focus.classify_sample(base(), base(), APPLE) is None


def test_apple_taking_foreground_is_interference():
    kind, _ = focus.classify_sample(base(), base(foreground=9, foreground_pid=APPLE), APPLE)
    assert kind == 'interference'


def test_apple_taking_capture_is_interference():
    kind, _ = focus.classify_sample(base(), base(capture=9, capture_pid=APPLE), APPLE)
    assert kind == 'interference'


def test_user_switching_apps_is_not_interference():
    kind, _ = focus.classify_sample(base(), base(foreground=7, foreground_pid=OTHER), APPLE)
    assert kind == 'switch'


def test_same_app_focus_move_is_ignored():
    assert focus.classify_sample(base(), base(focus=3, focus_pid=GAME), APPLE) is None


def test_apple_already_foreground_is_not_interference():
    start = base(foreground=9, foreground_pid=APPLE, active=9, active_pid=APPLE,
                 focus=10, focus_pid=APPLE)
    assert focus.classify_sample(start, dict(start, focus=11), APPLE) is None


def test_winevents_are_warnings_not_interference():
    events = [dict(event=0x0003, pid=APPLE), dict(event=0x8005, pid=APPLE),
              dict(event=0x0008, pid=APPLE), dict(event=0x0009, pid=APPLE),
              dict(event=0x8002, pid=OTHER)]
    result = focus.evaluate(base(), [base(), base()], events, APPLE)
    assert result['interference'] == []
    assert len(result['warnings']) == 3
    assert result['apple_event_counts']['foreground'] == 1
    assert result['zero_focus_claimed'] is False


def test_guard_raises_on_interference_and_switch():
    current = {'value': base()}
    guard = focus.FocusGuard(base(), APPLE, sampler=lambda: current['value'])
    guard.check()
    current['value'] = base(foreground=9, foreground_pid=APPLE)
    with pytest.raises(focus.InterferenceError):
        guard.check()
    current['value'] = base(foreground=7, foreground_pid=OTHER)
    with pytest.raises(focus.ForegroundChangedError):
        guard.check()


def test_guard_scans_witness_samples_between_checks():
    class Witness:
        def __init__(self):
            self.samples = [base(), base(foreground=9, foreground_pid=APPLE), base()]
        def samples_since(self, index):
            return self.samples[index:]
    guard = focus.FocusGuard(base(), APPLE, witness=Witness(), sampler=base)
    with pytest.raises(focus.InterferenceError):
        guard.check()


def test_guard_refuses_unreadable_baseline():
    with pytest.raises(focus.ForegroundChangedError):
        focus.FocusGuard(base(gui_info_ok=False), APPLE, sampler=base)
