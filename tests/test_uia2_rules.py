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


ALBUM = [row(f'Album Song {i}', 'Laufey', 'Bewitched', '3:00') for i in range(20)]
C = row('Lovesick', 'Laufey', 'Bewitched', '3:45')


@pytest.mark.parametrize('before,after', [
    (q(), q(T)), (q(A), q(A, T)), (q(A, B), q(A, B, T)),
    (q(A, B, C), q(A, B, C, T)),                 # longer queues are fine now
    (q(*ALBUM), q(*ALBUM, T)),                   # long playlist in "Manually Added"
    (q(), q(*ALBUM, T)),                         # observed: Add moved the album into the queue
    (q(A, B, C), q(B, C, T)),                    # a song finished playing meanwhile
])
def test_verified_append(before, after):
    assert m.verified_append(before, after, after, TITLE, ARTIST)


@pytest.mark.parametrize('before,first,second', [
    (q(A, B), q(B, A, T), q(B, A, T)),      # reordered tail
    (q(A), q(A, T, T), q(A, T, T)),         # double insertion
    (q(A), q(T), q(T)),                     # no earlier song left to compare with
    (q(A), q(A, T), q(A)),                  # unstable
    (q(T), q(T, T), q(T, T)),               # was already queued
    (q(A), q(A, row('Happier Than Ever (Live)', 'Billie Eilish')),
     q(A, row('Happier Than Ever (Live)', 'Billie Eilish'))),  # wrong recording
    (q(A, B), q(A, T, B), q(A, T, B)),      # not at the end
    (q(), q(T, *ALBUM), q(T, *ALBUM)),      # added somewhere other than the end
    (q(), q(*ALBUM[:5], T, *ALBUM[5:], T), q(*ALBUM[:5], T, *ALBUM[5:], T)),  # two copies
])
def test_unverified_append(before, first, second):
    assert not m.verified_append(before, first, second, TITLE, ARTIST)


@pytest.mark.parametrize('before,after', [
    (q(), q(T)),
    (q(A), q(T, A)),
    (q(A, B, C), q(T, A, B, C)),
    (q(*ALBUM), q(T, *ALBUM)),               # long playlist: request goes first
    (q(), q(T, *ALBUM)),                     # album moved into the queue behind it
])
def test_verified_play_next(before, after):
    assert m.verified_play_next(before, after, after, TITLE, ARTIST)


@pytest.mark.parametrize('before,first,second', [
    (q(A), q(A, T), q(A, T)),                # went to the end, not next
    (q(A, B), q(T, B, A), q(T, B, A)),       # rest of the queue reordered
    (q(A), q(T, T, A), q(T, T, A)),          # two copies
    (q(), q(T, T), q(T, T)),                 # two copies into an empty queue
    (q(A), q(T, A), q(A)),                   # unstable
    (q(T, A), q(T, T, A), q(T, T, A)),       # was already next
    (q(A), q(row('Happier Than Ever (Live)', 'Billie Eilish'), A),
     q(row('Happier Than Ever (Live)', 'Billie Eilish'), A)),  # wrong recording
])
def test_unverified_play_next(before, first, second):
    assert not m.verified_play_next(before, first, second, TITLE, ARTIST)


def test_already_queued_can_look_at_the_tail_only():
    long = q(T, *ALBUM)  # requested song far back in a long playlist
    assert m.already_queued(long, TITLE, ARTIST)
    assert not m.already_queued(long, TITLE, ARTIST, tail=m.TAIL_ROWS)
    assert m.already_queued(q(*ALBUM, T), TITLE, ARTIST, tail=m.TAIL_ROWS)


def test_one_second_duration_drift_in_existing_rows_is_tolerated():
    # Observed live on Nov 23: "My Everything" showed 2:48, then 2:49, while
    # "Tattooed Heart" was appended. The append was real.
    before_row = row('My Everything', 'Ariana Grande', 'My Everything (Bonus Tracks Edition)', '2:48')
    drifted = dict(before_row, duration='2:49')
    added = row('Tattooed Heart', 'Ariana Grande', 'Yours Truly', '3:14')
    assert m.verified_append(q(before_row), q(drifted, added), q(drifted, added),
                             'Tattooed Heart', 'Ariana Grande')
    assert m.same_queue(q(before_row), q(drifted))


@pytest.mark.parametrize('changed', [
    {'duration': '2:51'},            # more than one second
    {'album': 'Other Album'},        # different recording
    {'title': 'Problem'},            # different song
])
def test_real_changes_to_existing_rows_still_fail(changed):
    before_row = row('My Everything', 'Ariana Grande', 'My Everything (Bonus Tracks Edition)', '2:48')
    other = dict(before_row, **changed)
    added = row('Tattooed Heart', 'Ariana Grande', 'Yours Truly', '3:14')
    assert not m.verified_append(q(before_row), q(other, added), q(other, added),
                                 'Tattooed Heart', 'Ariana Grande')
    assert not m.same_queue(q(before_row), q(other))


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


def test_apple_to_front_before_any_write_is_a_switch_not_interference():
    apple = base(foreground=9, foreground_pid=APPLE)
    before = dict(apple, t_ns=100)
    after = dict(apple, t_ns=300)
    # No write happened at all: Spindle cannot have caused it.
    result = focus.evaluate(base(), [before], [], APPLE, first_write_ns=None)
    assert result['interference'] == [] and result['app_switches']
    # Change before the first write, none after.
    result = focus.evaluate(base(), [before, base(t_ns=250)], [], APPLE, first_write_ns=200)
    assert result['interference'] == []
    # Change after the first write still counts.
    result = focus.evaluate(base(), [after], [], APPLE, first_write_ns=200)
    assert result['interference'] == ['Apple Music became the foreground window.']


def test_guard_treats_apple_change_before_writes_as_switch():
    apple = base(foreground=9, foreground_pid=APPLE)
    guard = focus.FocusGuard(base(), APPLE, sampler=lambda: apple)
    with pytest.raises(focus.ForegroundChangedError):
        guard.check(after_write=False)
    with pytest.raises(focus.InterferenceError):
        guard.check(after_write=True)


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


# --------------------------------- the streamer opening Apple Music themselves
# Live, Nov 24, 2026: clicking from Spindle into Apple Music during a request
# switched background delivery off. Spindle writes only into Apple Music, so
# it cannot put the taskbar, Alt+Tab, Start or another app in front.

SPINDLE = 4242
TASKBAR = 555


def test_apple_reached_through_the_taskbar_is_the_streamers_switch():
    samples = [base(t_ns=300, foreground=5, foreground_pid=TASKBAR),
               base(t_ns=310, foreground=9, foreground_pid=APPLE)]
    result = focus.evaluate(base(), samples, [], APPLE, first_write_ns=200, own_pid=SPINDLE)
    assert result['interference'] == []
    assert focus.USER_SWITCH_TO_APPLE in result['app_switches']
    assert result['streamer_switch'] is True


def test_apple_reached_from_spindle_is_the_streamers_switch():
    start = base(foreground=3, foreground_pid=SPINDLE, active=3, active_pid=SPINDLE, focus=3, focus_pid=SPINDLE)
    samples = [base(t_ns=300, foreground=9, foreground_pid=APPLE)]
    result = focus.evaluate(start, samples, [], APPLE, first_write_ns=200, own_pid=SPINDLE)
    assert result['interference'] == [] and result['streamer_switch'] is True


def test_apple_jumping_straight_in_front_of_the_game_is_still_interference():
    samples = [base(t_ns=300), base(t_ns=310, foreground=9, foreground_pid=APPLE)]
    result = focus.evaluate(base(), samples, [], APPLE, first_write_ns=200, own_pid=SPINDLE)
    assert result['interference'] == ['Apple Music became the foreground window.']
    assert result['streamer_switch'] is False


def test_guard_stops_without_pausing_when_the_streamer_opened_apple():
    seq = iter([base(foreground=5, foreground_pid=TASKBAR), base(foreground=9, foreground_pid=APPLE)])
    guard = focus.FocusGuard(base(), APPLE, sampler=lambda: next(seq), own_pid=SPINDLE)
    with pytest.raises(focus.ForegroundChangedError):
        guard.check()  # the taskbar: an ordinary switch
    with pytest.raises(focus.ForegroundChangedError, match='switched to Apple Music'):
        guard.check()  # then Apple Music: still the streamer, not interference


def test_guard_knows_when_the_streamer_brought_apple_forward():
    class Witness:
        samples = [base(), base(foreground=5, foreground_pid=TASKBAR)]
        def samples_since(self, index):
            return self.samples[index:]
    guard = focus.FocusGuard(base(), APPLE, witness=Witness(), sampler=base, own_pid=SPINDLE)
    assert guard.streamer_switched()
    plain = focus.FocusGuard(base(), APPLE, sampler=base, own_pid=SPINDLE)
    assert not plain.streamer_switched()


# ------------------------------------------- "A & B" in the catalog, "A, B" in the app
# Read live on Nov 24, 2026: Apple's catalog credits "Ariana Grande & Mariah
# Carey"; the Apple Music app labels the row "Ariana Grande, Mariah Carey"
# and its accessible name drops the comma.

REMIX, DUO = 'yes, and? (Remix)', 'Ariana Grande & Mariah Carey'


def test_search_row_matches_the_apps_artist_spelling():
    assert m.classify_search_row('yes, and? (Remix) Ariana Grande Mariah Carey Explicit', REMIX, DUO) == 'explicit'
    assert m.classify_search_row('yes, and? (Remix) Ariana Grande, Mariah Carey', REMIX, DUO) == 'unlabeled'


def test_search_row_name_may_list_only_the_lead_artist():
    # Read live: the remix rows' accessible name ends "Ariana Grande Explicit"
    # while their text shows "Ariana Grande, Mariah Carey". The text decides
    # the credit (labels_match); the name only has to agree with the lead.
    assert m.classify_search_row('yes, and? (Remix) Ariana Grande Explicit', REMIX, DUO) == 'explicit'


def test_search_row_still_needs_every_artist_in_order():
    assert m.classify_search_row('yes, and? (Remix) Mariah Carey Explicit', REMIX, DUO) is None
    assert m.classify_search_row('yes, and? (Remix) Mariah Carey Ariana Grande Explicit', REMIX, DUO) is None
    assert m.classify_search_row('yes, and? Ariana Grande Mariah Carey Explicit', REMIX, DUO) is None


def test_same_artist_treats_ampersand_and_comma_alike():
    assert m.same_artist('Ariana Grande, Mariah Carey', DUO)
    assert m.same_artist('Earth, Wind & Fire', 'Earth, Wind & Fire')
    assert not m.same_artist('Ariana Grande', DUO)
    assert not m.same_artist('Mariah Carey, Ariana Grande', DUO)
    assert not m.same_artist('', '')


def test_queue_row_with_the_apps_artist_spelling_matches():
    row = {'title': REMIX, 'artist': 'Ariana Grande, Mariah Carey', 'album': 'x', 'duration': '2:57'}
    assert m.row_matches(row, REMIX, DUO)


def test_search_row_labels_accept_the_apps_artist_spelling():
    labels = [m.norm('yes, and? (Remix)'), m.norm('Ariana Grande, Mariah Carey')]
    assert m.labels_match(labels, REMIX, DUO)
    assert not m.labels_match([m.norm('yes, and? (Remix)'), m.norm('Ariana Grande')], REMIX, DUO)
    assert not m.labels_match([m.norm('yes, and?'), m.norm('Ariana Grande, Mariah Carey')], REMIX, DUO)


# ------------------------------------- rows that leave off the guest artist
# Read live on Nov 24, 2026: Apple Music's song rows for "yes, and? (Remix)"
# credit only "Ariana Grande"; Apple's catalog credits "Ariana Grande & Mariah
# Carey". The lead artist must match and the title must be exact.

def test_same_credit_allows_guests_to_be_left_off_one_side():
    assert m.same_credit('Ariana Grande', DUO)
    assert m.same_credit(DUO, 'Ariana Grande')
    assert m.same_credit('Ariana Grande, Mariah Carey', DUO)
    assert not m.same_credit('Mariah Carey', DUO)
    assert not m.same_credit('Ariana Grande, Nicki Minaj', DUO)
    assert not m.same_credit('', DUO)


def test_queue_row_crediting_only_the_lead_artist_matches_the_exact_title():
    row = {'title': REMIX, 'artist': 'Ariana Grande', 'album': 'x', 'duration': '2:57'}
    assert m.row_matches(row, REMIX, DUO)
    other = {'title': 'yes, and?', 'artist': 'Ariana Grande', 'album': 'x', 'duration': '3:34'}
    assert not m.row_matches(other, REMIX, DUO)


def test_queue_row_whose_name_leaves_off_the_guest_still_parses():
    labels = ['yes, and? (Remix)', 'Ariana Grande, Mariah Carey — eternal sunshine (slightly deluxe)', '2:57']
    for name in ('yes, and? (Remix) Ariana Grande, Mariah Carey — eternal sunshine (slightly deluxe) 2:57 ',
                 'yes, and? (Remix) Ariana Grande Mariah Carey — eternal sunshine (slightly deluxe) 2:57 ',
                 'yes, and? (Remix) Ariana Grande — eternal sunshine (slightly deluxe) 2:57 '):
        row = m.parse_queue_row(name, labels)
        assert row['artist'] == 'Ariana Grande, Mariah Carey'


def test_queue_row_name_for_a_different_song_is_still_refused():
    labels = ['yes, and? (Remix)', 'Ariana Grande, Mariah Carey — eternal sunshine (slightly deluxe)', '2:57']
    with pytest.raises(m.QueueLayoutError):
        m.parse_queue_row('yes, and? Ariana Grande — eternal sunshine (slightly deluxe) 2:57 ', labels)
    with pytest.raises(m.QueueLayoutError):
        m.parse_queue_row('yes, and? (Remix) Mariah Carey — eternal sunshine (slightly deluxe) 2:57 ', labels)
