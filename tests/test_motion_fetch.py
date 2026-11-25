"""Animated artwork retrieval: Apple CDN only, finite and bounded, cached once, never stale.

Everything here runs against a fake CDN and a fake artwork service; no test
touches the network.
"""
import threading
import time
from pathlib import Path

from spindle.motion import hls
from spindle.motion.index import AlbumIndex
from spindle.motion.remote import ARTWORK_HOST, ITUNES_HOST, MotionQuery, Outcome, RemoteSource
from spindle.motion.resolver import MotionResolver

CDN = 'https://mvod.itunes.apple.com/itunes-assets/HLSVideo/a/b/'
MP4 = (Path(__file__).parent / 'fixtures' / 'motion-96.mp4').read_bytes()   # a real, well-formed fragmented MP4


def box(kind: bytes, payload: bytes = b'') -> bytes:
    return (8 + len(payload)).to_bytes(4, 'big') + kind + payload
MASTER = f'''#EXTM3U
#EXT-X-I-FRAME-STREAM-INF:BANDWIDTH=90000,RESOLUTION=3840x3840,CODECS="avc1.640033",URI="iframe.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=900000,RESOLUTION=720x720,CODECS="avc1.640020"
v720.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=4000000,RESOLUTION=2048x2048,CODECS="avc1.640033"
v2048.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=2000000,RESOLUTION=1080x1080,CODECS="hvc1.2.4.L123"
h1080.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=1800000,RESOLUTION=1080x1080,CODECS="avc1.640028"
v1080.m3u8
'''
RANGES = '''#EXTM3U
#EXT-X-VERSION:7
#EXT-X-PLAYLIST-TYPE:VOD
#EXT-X-MAP:URI="clip.mp4",BYTERANGE="800@0"
#EXTINF:4.0,
#EXT-X-BYTERANGE:3000@800
clip.mp4
#EXTINF:4.0,
#EXT-X-BYTERANGE:2208@3800
clip.mp4
#EXT-X-ENDLIST
'''


class FakeCdn:
    def __init__(self, files):
        self.files = files
        self.requests = []

    def __call__(self, url, cap, cancelled):
        self.requests.append(url)
        assert hls.apple_cdn_url(url), url
        data = self.files.get(url)
        if data is None or len(data) > cap:
            return None
        return data.encode() if isinstance(data, str) else data


def test_only_https_apple_hosts_are_trusted():
    assert hls.apple_cdn_url('https://mvod.itunes.apple.com/x/y.m3u8')
    assert hls.apple_cdn_url('https://is1-ssl.mzstatic.com/image/thumb/a.jpg')
    for url in ('http://mvod.itunes.apple.com/x', 'https://apple.com.evil.example/x', 'https://evilapple.com/x',
                'https://user@mvod.itunes.apple.com/x', 'https://mvod.itunes.apple.com:8443/x', 'file:///C:/x.mp4',
                'https://mvod.itunes.apple.com/a b'):
        assert not hls.apple_cdn_url(url), url


def test_playlist_entries_resolve_without_leaving_the_cdn():
    assert hls.absolute_url(CDN + 'master.m3u8', 'v1080.m3u8') == CDN + 'v1080.m3u8'
    assert hls.absolute_url(CDN + 'master.m3u8?x=1', '/root.mp4') == 'https://mvod.itunes.apple.com/root.mp4'
    assert hls.absolute_url(CDN + 'master.m3u8', '//is1-ssl.mzstatic.com/a.mp4') == 'https://is1-ssl.mzstatic.com/a.mp4'
    for bad in ('https://example.com/a.mp4', 'http://mvod.itunes.apple.com/a.mp4', '../../etc/passwd', 'file:///x',
                'data:video/mp4;base64,AAAA', ''):
        assert hls.absolute_url(CDN + 'master.m3u8', bad) is None, bad


def test_quality_picks_the_largest_full_motion_rendition_within_its_cap():
    assert hls.choose_media_playlists(MASTER, CDN + 'master.m3u8', 'balanced') == [CDN + 'v1080.m3u8', CDN + 'v720.m3u8']
    best = hls.choose_media_playlists(MASTER, CDN + 'master.m3u8', 'maximum')
    assert best[0] == CDN + 'v2048.m3u8'
    assert best.index(CDN + 'v1080.m3u8') < best.index(CDN + 'h1080.m3u8')   # H.264 first at equal size
    assert all('iframe' not in u for u in best)


def test_byte_range_cover_is_cached_once_as_one_complete_mp4(tmp_path):
    cdn = FakeCdn({CDN + 'master.m3u8': MASTER, CDN + 'v1080.m3u8': RANGES, CDN + 'clip.mp4': MP4})
    cache = hls.MotionCache(tmp_path, 1 << 30, fetch=cdn)
    video = cache.cache(CDN + 'master.m3u8', 'balanced', threading.Event())
    assert video and video.name == 'artwork.mp4' and video.read_bytes() == MP4
    assert cache.contains(video)
    before = len(cdn.requests)
    assert cache.cache(CDN + 'master.m3u8', 'balanced', threading.Event()) == video
    assert len(cdn.requests) == before            # served from disk, no second download


def test_segment_playlists_are_joined_into_one_file(tmp_path):
    media = '#EXTM3U\n#EXT-X-MAP:URI="init.mp4"\n#EXTINF:2,\nseg1.m4s\n#EXTINF:2,\nseg2.m4s\n#EXT-X-ENDLIST\n'
    init = box(b'ftyp', b'iso6' + b'\x00' * 12) + box(b'moov', b'\x00' * 2000)
    seg1 = box(b'moof', b'\x01' * 100) + box(b'mdat', b'A' * 2000)
    seg2 = box(b'moof', b'\x02' * 100) + box(b'mdat', b'B' * 2000)
    cdn = FakeCdn({CDN + 'v.m3u8': media, CDN + 'init.mp4': init, CDN + 'seg1.m4s': seg1, CDN + 'seg2.m4s': seg2})
    video = hls.MotionCache(tmp_path, 1 << 30, fetch=cdn).cache(CDN + 'v.m3u8', 'balanced', threading.Event())
    assert video.read_bytes() == init + seg1 + seg2


def test_live_encrypted_and_oversized_renditions_are_refused(tmp_path):
    live = RANGES.replace('#EXT-X-ENDLIST\n', '')
    keyed = RANGES.replace('#EXT-X-VERSION:7', '#EXT-X-VERSION:7\n#EXT-X-KEY:METHOD=AES-128,URI="key"')
    huge = RANGES.replace('2208@3800', f'{hls.MAX_ALBUM}@3800')
    for playlist in (live, keyed, huge):
        cdn = FakeCdn({CDN + 'v.m3u8': playlist, CDN + 'clip.mp4': MP4})
        assert hls.MotionCache(tmp_path, 1 << 30, fetch=cdn).cache(CDN + 'v.m3u8', 'balanced', threading.Event()) is None
        assert CDN + 'clip.mp4' not in cdn.requests       # refused before downloading the video
    not_video = FakeCdn({CDN + 'v.m3u8': RANGES, CDN + 'clip.mp4': b'<html>' + b'x' * 6000})
    assert hls.MotionCache(tmp_path, 1 << 30, fetch=not_video).cache(CDN + 'v.m3u8', 'balanced', threading.Event()) is None
    assert not list((tmp_path / 'videos').glob('*/artwork.mp4'))


def test_cache_stays_within_budget_by_evicting_least_recently_used(tmp_path):
    cache = hls.MotionCache(tmp_path, 2 * len(MP4) + 500, fetch=None)
    entries = []
    for n in range(3):
        entry = cache.entry_for(f'u{n}')
        entry.mkdir(parents=True)
        (entry / 'artwork.mp4').write_bytes(MP4)
        (entry / '.complete').write_text('1')
        (entry / '.used').write_text('1')
        entries.append(entry)
        time.sleep(0.02)
    cache.touch(entries[0] / 'artwork.mp4')             # the oldest was just watched again
    cache.prune()
    assert entries[0].exists() and entries[2].exists() and not entries[1].exists()
    assert cache.total_bytes() <= 2 * len(MP4) + 500


def test_album_index_replays_without_lookup_and_never_points_outside_the_cache(tmp_path):
    cdn = FakeCdn({CDN + 'v.m3u8': RANGES, CDN + 'clip.mp4': MP4})
    cache = hls.MotionCache(tmp_path, 1 << 30, fetch=cdn)
    index = AlbumIndex(cache)
    video = cache.cache(CDN + 'v.m3u8', 'balanced', threading.Event())
    assert index.remember('SZA', '', 'SOS', 'balanced', video)
    assert index.lookup('sza', '', 'SOS', 'balanced') == video          # ASCII case does not matter
    assert index.lookup('SZA', '', 'SOS Deluxe: Lana', 'balanced') is None
    assert index.lookup('SZA', '', 'SOS', 'maximum') is None
    outside = tmp_path / 'elsewhere.mp4'
    outside.write_bytes(MP4)
    assert not index.remember('SZA', '', 'Ctrl', 'balanced', outside)
    record = next((tmp_path / 'albums').glob('*.json'))
    record.write_text(record.read_text().replace(video.parent.name, '../../elsewhere'))
    assert index.lookup('SZA', '', 'SOS', 'balanced') is None


class FakeService:
    """The artwork service and the iTunes catalog, answering from tables."""

    def __init__(self, search=None, by_url=None, itunes=None, status=200):
        self.search, self.by_url, self.itunes, self.status = search or {}, by_url or {}, itunes or {}, status
        self.calls = []

    def __call__(self, host, path, cancelled):
        self.calls.append((host, path))
        if self.status != 200:
            return self.status, None
        table = self.itunes if host == ITUNES_HOST else (self.by_url if '/url?' in path else self.search)
        for fragment, answer in table.items():
            if fragment in path:
                return 200, answer
        return 404, None


def source_with(tmp_path, service):
    cdn = FakeCdn({CDN + 'v.m3u8': RANGES, CDN + 'clip.mp4': MP4})
    cache = hls.MotionCache(tmp_path, 1 << 30, fetch=cdn)
    return RemoteSource(cache, AlbumIndex(cache), get=service), cdn


def test_lookup_sends_only_artist_and_album_and_verifies_the_release(tmp_path):
    service = FakeService(search={'album=HIT%20ME%20HARD%20AND%20SOFT': {
        'artist': 'Billie Eilish', 'album': 'HIT ME HARD AND SOFT', 'url': CDN + 'v.m3u8'}})
    source, _ = source_with(tmp_path, service)
    q = MotionQuery('LUNCH', 'Billie Eilish', 'HIT ME HARD AND SOFT')
    outcome = source.resolve(q, threading.Event())
    assert outcome.how == 'service' and outcome.video.name == 'artwork.mp4'
    host, path = service.calls[0]
    assert host == ARTWORK_HOST and path == '/api/v1/artwork/search?artist=Billie%20Eilish&album=HIT%20ME%20HARD%20AND%20SOFT'
    assert 'LUNCH' not in path                                   # not even the song title is sent
    service.calls.clear()
    assert source.resolve(q, threading.Event()).how == 'index'   # replay: no network at all
    assert service.calls == []


def test_a_different_release_or_artist_from_the_service_is_rejected(tmp_path):
    for answer in ({'artist': 'Taylor Swift', 'album': 'Midnights (Deluxe Edition)', 'url': CDN + 'v.m3u8'},
                   {'artist': 'Someone Else', 'album': 'Midnights (3am Edition)', 'url': CDN + 'v.m3u8'},
                   {'artist': 'Taylor Swift', 'album': 'Midnights (3am Edition)', 'url': 'https://cdn.example.com/v.m3u8'}):
        source, cdn = source_with(tmp_path, FakeService(search={'artwork/search': answer}))
        outcome = source.resolve(MotionQuery('Lavender Haze', 'Taylor Swift', 'Midnights (3am Edition)'), threading.Event())
        assert outcome.video is None and cdn.requests == []


def test_rate_limits_stop_the_lookup_at_once(tmp_path):
    service = FakeService(status=429)
    source, _ = source_with(tmp_path, service)
    assert source.resolve(MotionQuery('a', 'SZA', 'SOS'), threading.Event()).how == 'unavailable'
    assert len(service.calls) == 1


def test_catalog_fallback_finds_the_album_id_then_verifies_again(tmp_path):
    service = FakeService(
        itunes={'search?term=Ariana%20Grande%20eternal%20sunshine': {'results': [
            {'collectionId': 7, 'artistName': 'Ariana Grande', 'collectionName': 'eternal sunshine'},
            {'collectionId': 8, 'artistName': 'Ariana Grande', 'collectionName': 'Sweetener'}]}},
        by_url={'album%2F7': {'artist': 'Ariana Grande', 'album': 'eternal sunshine', 'url': CDN + 'v.m3u8'}})
    source, _ = source_with(tmp_path, service)
    outcome = source.resolve(MotionQuery('we can\'t be friends', 'Ariana Grande', 'eternal sunshine'), threading.Event())
    assert outcome.how == 'catalog' and outcome.video
    assert not any('album%2F8' in path for _, path in service.calls)


def test_soundtrack_performer_is_accepted_only_after_catalog_verification(tmp_path):
    album = 'The Little Mermaid (Original Motion Picture Soundtrack)'
    composers = 'Alan Menken & Lin-Manuel Miranda'
    service = FakeService(
        search={'artwork/search': {'artist': composers, 'album': album, 'url': CDN + 'v.m3u8'}},
        itunes={'entity=album&country=US&limit=35': {'results': [
                    {'collectionId': 5, 'artistName': composers, 'collectionName': album}]},
                'lookup?id=5': {'results': [
                    {'collectionId': 5, 'artistName': 'Halle', 'trackName': 'Part of Your World'}]}})
    source, _ = source_with(tmp_path, service)
    assert source.resolve(MotionQuery('Part of Your World', 'Halle', album), threading.Event()).video
    source, _ = source_with(tmp_path / 'b', service)
    assert source.resolve(MotionQuery('Kiss the Girl', 'Halle', album), threading.Event()).video is None


class ScriptedSource:
    def __init__(self, delay=0.0):
        self.delay = delay
        self.seen = []
        self.network = []

    def resolve(self, query, cancelled, allow_network=True):
        self.seen.append(query.album)
        self.network.append(allow_network)
        end = time.monotonic() + self.delay
        while time.monotonic() < end:
            if cancelled.is_set():
                return Outcome(None, 'cancelled')
            time.sleep(0.005)
        if query.album == 'limited':
            return Outcome(None, 'unavailable')
        return Outcome(None, 'none')


def collect():
    got, done = [], threading.Event()

    def deliver(serial, query, outcome):
        got.append((serial, query.album, outcome.how))
        done.set()
    return got, done, deliver


def wait_for(predicate, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def test_worker_cancels_obsolete_lookups_and_answers_only_the_newest():
    got, _, deliver = collect()
    source = ScriptedSource(delay=0.3)
    resolver = MotionResolver(source, deliver)
    try:
        resolver.request(1, MotionQuery('a', 'SZA', 'SOS'))
        assert wait_for(lambda: source.seen == ['SOS'])
        resolver.request(2, MotionQuery('b', 'Billie Eilish', 'HIT ME HARD AND SOFT'))
        assert wait_for(lambda: got)
        assert wait_for(lambda: not resolver.busy)
        assert got == [(2, 'HIT ME HARD AND SOFT', 'none')]          # the stale answer was never delivered
    finally:
        resolver.stop()


def test_worker_coalesces_duplicates_and_remembers_answers_per_album():
    got, _, deliver = collect()
    source = ScriptedSource(delay=0.2)
    resolver = MotionResolver(source, deliver)
    try:
        resolver.request(1, MotionQuery('Kill Bill', 'SZA', 'SOS'))
        assert wait_for(lambda: source.seen)
        resolver.request(2, MotionQuery('Snooze', 'SZA', 'SOS'))       # same album, while running
        assert wait_for(lambda: got) and wait_for(lambda: not resolver.busy)
        resolver.request(3, MotionQuery('Saturn', 'SZA', 'SOS'))       # same album later: remembered
        assert wait_for(lambda: len(got) == 2)
        assert source.seen == ['SOS']
        assert [g[0] for g in got] == [2, 3]
    finally:
        resolver.stop()


def test_worker_stays_off_the_network_after_a_rate_limit():
    got, _, deliver = collect()
    source = ScriptedSource()
    resolver = MotionResolver(source, deliver)
    try:
        resolver.request(1, MotionQuery('a', 'x', 'limited'))
        assert wait_for(lambda: len(got) == 1)
        resolver.request(2, MotionQuery('b', 'SZA', 'SOS'))
        assert wait_for(lambda: len(got) == 2)
        assert source.network == [True, False]                        # cache-only during the quiet period
    finally:
        resolver.stop()


def test_row_covers_send_only_catalog_ids_and_come_from_apple(tmp_path):
    from spindle.motion.stills import StillCovers, sized
    jpeg = b'\xff\xd8\xff\xe0' + b'\x00' * 500
    art = 'https://is1-ssl.mzstatic.com/image/thumb/Music/x/100x100bb.jpg'
    calls = []

    def get(host, path, cancelled):
        calls.append((host, path))
        return 200, {'results': [{'trackId': 11, 'artworkUrl100': art},
                                 {'trackId': 12, 'artworkUrl100': 'https://evil.example.com/100x100bb.jpg'}]}
    cdn = FakeCdn({sized(art): jpeg})
    stills = StillCovers(tmp_path, get=get, fetch=cdn)
    assert stills.fetch_many(['11', '12', 'abc', '11'], threading.Event()) == ['11']
    assert calls == [(ITUNES_HOST, '/lookup?id=11,12')]                 # numeric IDs only, once each
    assert cdn.requests == [sized(art)] and sized(art).endswith('/300x300bb.jpg')
    assert stills.cached('11').read_bytes() == jpeg
    assert stills.wanted(['11', '12']) == []                           # cached, and the miss is remembered


def test_smart_tiers_decode_no_more_than_the_cover_needs():
    ladder = '#EXTM3U\n' + ''.join(
        f'#EXT-X-STREAM-INF:BANDWIDTH={side * 900},RESOLUTION={side}x{side},CODECS="avc1.640028"\nv{side}.m3u8\n'
        for side in (360, 486, 768, 960, 1080)) + \
        '#EXT-X-STREAM-INF:BANDWIDTH=9000000,RESOLUTION=2160x2160,CODECS="hvc1.2.4.L153"\nh2160.m3u8\n'
    first = {tier: hls.choose_media_playlists(ladder, CDN + 'm.m3u8', tier)[0].rsplit('/', 1)[1]
             for tier in ('small', 'medium', 'balanced', 'maximum')}
    assert first == {'small': 'v486.m3u8', 'medium': 'v768.m3u8', 'balanced': 'v1080.m3u8', 'maximum': 'h2160.m3u8'}



class FakeResponse:
    def __init__(self, chunks, length):
        self.chunks, self.status = list(chunks), 200
        self.headers = {'Content-Length': str(length)} if length is not None else {}

    def geturl(self):
        return CDN + 'clip.mp4'

    def read1(self, n):
        return self.chunks.pop(0) if self.chunks else b''

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_a_download_cut_short_is_never_kept(monkeypatch):
    monkeypatch.setattr(hls._opener, 'open', lambda req, timeout=None: FakeResponse([b'x' * 400], 1000))
    assert hls.stream_https(CDN + 'clip.mp4', 10_000, lambda c: None, threading.Event()) is None
    monkeypatch.setattr(hls._opener, 'open', lambda req, timeout=None: FakeResponse([b'x' * 400, b'y' * 600], 1000))
    assert hls.stream_https(CDN + 'clip.mp4', 10_000, lambda c: None, threading.Event()) == 1000


def test_cancel_is_noticed_between_reads(monkeypatch):
    cancelled = threading.Event()
    chunks = []

    def sink(chunk):
        chunks.append(chunk)
        cancelled.set()                      # cancel arrives while the transfer is still going
    monkeypatch.setattr(hls._opener, 'open', lambda req, timeout=None: FakeResponse([b'a' * 10] * 50, None))
    assert hls.stream_https(CDN + 'clip.mp4', 10_000, sink, cancelled) is None
    assert len(chunks) == 1


def test_byte_ranges_must_all_be_present(tmp_path):
    cdn = FakeCdn({CDN + 'v.m3u8': RANGES, CDN + 'clip.mp4': MP4[:5000]})   # shorter than the 6008 bytes listed
    assert hls.MotionCache(tmp_path, 1 << 30, fetch=cdn).cache(CDN + 'v.m3u8', 'balanced', threading.Event()) is None


def test_the_service_may_only_name_apple_motion_playlists():
    assert hls.motion_playlist_url('https://mvod.itunes.apple.com/itunes-assets/HLSVideo/a/P524581196_default.m3u8')
    for url in ('https://is1-ssl.mzstatic.com/image/thumb/a.mp4', 'https://apps.apple.com/x/promo.m3u8',
                'https://mvod.itunes.apple.com/x/clip.mp4', 'https://evil.example/x.m3u8',
                'https://mvod.itunes.apple.com/x\x00/a.m3u8', 'https://evil.com\x00.apple.com/a.m3u8'):
        assert not hls.motion_playlist_url(url), url


def test_smart_falls_back_to_the_smallest_rendition_rather_than_none():
    ladder = ('#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=900000,RESOLUTION=486x486,CODECS="avc1.640028"\nv486.m3u8\n'
              '#EXT-X-STREAM-INF:BANDWIDTH=1800000,RESOLUTION=1080x1080,CODECS="avc1.640028"\nv1080.m3u8\n')
    assert hls.choose_media_playlists(ladder, CDN + 'm.m3u8', 'tiny') == [CDN + 'v486.m3u8']


def test_the_playing_cover_is_never_evicted(tmp_path):
    cache = hls.MotionCache(tmp_path, 100, fetch=None)
    entry = cache.entry_for('playing')
    entry.mkdir(parents=True)
    (entry / 'artwork.mp4').write_bytes(MP4)
    (entry / '.complete').write_text('1')
    cache.pin(entry / 'artwork.mp4')
    cache.prune()
    assert entry.exists()


def test_row_covers_rest_after_a_rate_limit_and_record_no_false_misses(tmp_path):
    from spindle.motion.stills import StillCovers
    calls = []

    def get(host, path, cancelled):
        calls.append(path)
        return 429, None
    stills = StillCovers(tmp_path, get=get, fetch=FakeCdn({}))
    assert stills.fetch_many(['11', '12'], threading.Event()) == []
    assert stills.resting() and stills.wanted(['11', '12']) == ['11', '12']    # not marked as missing
    assert stills.fetch_many(['11'], threading.Event()) == [] and len(calls) == 1   # no retry while resting


def test_resolver_survives_an_unexpected_error():
    got, _, deliver = collect()
    resolver = MotionResolver(ScriptedSource(), deliver)
    try:
        original = resolver._remembered
        state = {'raised': False}

        def flaky(release):
            if not state['raised']:
                state['raised'] = True
                raise PermissionError('access denied')
            return original(release)
        resolver._remembered = flaky
        resolver.request(1, MotionQuery('a', 'SZA', 'SOS'))
        time.sleep(0.8)
        resolver.request(2, MotionQuery('b', 'SZA', 'Ctrl'))
        assert wait_for(lambda: any(g[0] == 2 for g in got))
        assert resolver._thread.is_alive()
    finally:
        resolver.stop()


def test_a_service_answer_outside_apple_motion_playlists_downloads_nothing(tmp_path):
    service = FakeService(search={'artwork/search': {'artist': 'SZA', 'album': 'SOS',
                                                     'url': 'https://is1-ssl.mzstatic.com/promo/clip.m3u8'}})
    source, cdn = source_with(tmp_path, service)
    assert source.resolve(MotionQuery('Kill Bill', 'SZA', 'SOS'), threading.Event()).video is None
    assert cdn.requests == []
