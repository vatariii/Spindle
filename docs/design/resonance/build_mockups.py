"""Build the Spindle redesign mockups (HTML) for review.

Design mockups only: invented sample tracks, viewers and generated sample
artwork (covers/*.svg). Nothing here is production code or real data.
Run: python build_mockups.py  ->  writes *.html next to this file.
"""
from pathlib import Path

HERE = Path(__file__).parent

# ------------------------------------------------------------------ shared parts

SPRITE = '''<svg width="0" height="0" style="position:absolute" aria-hidden="true">
<defs>
<symbol id="i-now" viewBox="0 0 24 24"><path d="M9 18V5l11-2v13" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/><circle cx="6.5" cy="18" r="2.6" fill="none" stroke="currentColor" stroke-width="1.7"/><circle cx="17.5" cy="16" r="2.6" fill="none" stroke="currentColor" stroke-width="1.7"/></symbol>
<symbol id="i-queue" viewBox="0 0 24 24"><path d="M4 6h12M4 12h12M4 18h8M19 15v6M16 18h6" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></symbol>
<symbol id="i-activity" viewBox="0 0 24 24"><path d="M3 12h4l3-7 4 14 3-7h4" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></symbol>
<symbol id="i-stats" viewBox="0 0 24 24"><path d="M5 20V11M12 20V4M19 20v-6" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></symbol>
<symbol id="i-settings" viewBox="0 0 24 24"><circle cx="12" cy="12" r="3.2" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M12 2.8v2.6M12 18.6v2.6M21.2 12h-2.6M5.4 12H2.8M18.5 5.5l-1.8 1.8M7.3 16.7l-1.8 1.8M18.5 18.5l-1.8-1.8M7.3 7.3 5.5 5.5" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></symbol>
<symbol id="i-listen" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="13" rx="2" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M8 21h8" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></symbol>
<symbol id="i-compact" viewBox="0 0 24 24"><rect x="6" y="3" width="12" height="18" rx="2" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M10 7h4" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></symbol>
<symbol id="i-search" viewBox="0 0 24 24"><circle cx="11" cy="11" r="6.5" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="m16 16 4.5 4.5" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></symbol>
<symbol id="i-open" viewBox="0 0 24 24"><path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></symbol>
<symbol id="i-check" viewBox="0 0 24 24"><path d="m5 12.5 4.5 4.5L19 7.5" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></symbol>
<symbol id="i-x" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6 6 18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></symbol>
<symbol id="i-retry" viewBox="0 0 24 24"><path d="M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></symbol>
<symbol id="i-chat" viewBox="0 0 24 24"><path d="M4 5h16v11h-9l-5 4v-4H4z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/></symbol>
<symbol id="i-play" viewBox="0 0 24 24"><path d="M8 5.5v13l10.5-6.5z" fill="currentColor"/></symbol>
<symbol id="i-motion" viewBox="0 0 24 24"><rect x="3.5" y="3.5" width="17" height="17" rx="3" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M10 9v6l5-3z" fill="currentColor"/></symbol>
<symbol id="i-back" viewBox="0 0 24 24"><path d="M15 5l-7 7 7 7" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></symbol>
<symbol id="i-pause" viewBox="0 0 24 24"><path d="M8 5v14M16 5v14" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/></symbol>
</defs></svg>'''


def icon(name, size=18, extra=''):
    return f'<svg class="ic {extra}" width="{size}" height="{size}"><use href="#i-{name}"/></svg>'


BASE_CSS = '''
* { box-sizing: border-box; margin: 0; padding: 0; }
html, body { width: WIDTHpx; height: HEIGHTpx; overflow: hidden; }
body { font-family: "Segoe UI Variable Text", "Segoe UI", sans-serif; -webkit-font-smoothing: antialiased; }
img { display: block; }
.ic { flex: none; display: inline-block; vertical-align: middle; }
.titlebar { height: 32px; display: flex; align-items: center; padding-left: 14px; font-size: 12px; user-select: none; }
.titlebar .caps { margin-left: auto; display: flex; height: 100%; }
.titlebar .caps span { width: 46px; display: grid; place-items: center; font-family: "Segoe Fluent Icons", "Segoe MDL2 Assets"; font-size: 10px; }
.tnum { font-variant-numeric: tabular-nums; }
'''


def titlebar(label='Spindle'):
    return (f'<div class="titlebar"><span>{label}</span><div class="caps">'
            '<span>&#xE921;</span><span>&#xE922;</span><span>&#xE8BB;</span></div></div>')


def page(name, width, height, css, body, title):
    html = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<title>{title}</title><style>'
            + BASE_CSS.replace('WIDTH', str(width)).replace('HEIGHT', str(height))
            + css + '</style></head><body>' + SPRITE + body + '</body></html>')
    (HERE / f'{name}.html').write_text(html, encoding='utf-8')


def cover(name):
    return f'covers/{name}.svg'


# Invented sample data, shared by all concepts.
NOW = dict(title='Saltwater Hymn', artist='Mira Okafor', album='Low Tide Choir', cover='low-tide-choir',
           requester='night_owl_gg', ago='6 minutes ago', elapsed='1:27', remaining='2:15', length='3:42',
           progress=39)
QUEUE = [
    dict(title='Paper Comets', artist='Juniper Vale', cover='paper-comets', who='lofi_luna', length='3:18',
         group='apple', state='Confirmed in Playing Next'),
    dict(title='Velvet Interstate', artist='The Night Ferries', cover='velvet-interstate', who='tank_mom',
         length='4:05', group='line', state='Goes in when Paper Comets starts'),
    dict(title='Glasshouse (feat. Ren Aoki)', artist='Sola Park', cover='glasshouse', who='pixelfox',
         length='2:57', group='line', state='Waiting in line'),
    dict(title='Northbound in July', artist='Hollis & The Quiet', cover='northbound-in-july', who=None,
         length='3:51', group='line', state='Waiting in line'),
    dict(title='Undertow (Live)', artist='Mara Lindqvist', cover='undertow', who='driftwood_k', length='5:12',
         group='attention', state='No exact match in Apple Music search'),
]
ACTIVITY = [
    ('21:14', 'ok', 'Paper Comets was confirmed in Apple Music Playing Next.'),
    ('21:13', 'chat', '@lofi_luna requested Paper Comets by Juniper Vale.'),
    ('21:09', 'now', 'Saltwater Hymn started playing. It was requested by @night_owl_gg.'),
    ('21:06', 'warn', 'Undertow (Live) has no exact match in Apple Music search, so nothing was added.'),
    ('21:02', 'chat', 'Connected to Twitch chat.'),
]


def who_text(item):
    return '@' + item['who'] if item['who'] else 'you'


# ============================================================== A. RESONANCE

A_CSS = '''
:root { --bg:#110e18; --panel:#16121e; --raised:#1f1a29; --line:rgba(243,237,231,.07); --line2:rgba(243,237,231,.12);
  --text:#f3ede7; --muted:#a59eb4; --faint:#716a83; --apricot:#f2b58c; --lavender:#b9a5ef;
  --sage:#8fd1ad; --honey:#e4c27b; --coral:#ef9183; --art1:31,106,115; --art2:241,180,140; }
body { background: var(--bg); color: var(--text); font-size: 13.5px; line-height: 1.45; }
.titlebar { background: #0c0a11; color: var(--muted); }
.titlebar .caps span { color: var(--muted); }
.app { display: flex; height: calc(100% - 32px); }
.rail { width: 76px; flex: none; display: flex; flex-direction: column; align-items: center; padding: 18px 0 16px;
  gap: 4px; border-right: 1px solid var(--line); background: #0f0c15; }
.rail a { width: 60px; padding: 9px 0 7px; border-radius: 10px; display: flex; flex-direction: column; align-items: center;
  gap: 4px; color: var(--faint); font-size: 11px; text-decoration: none; }
.rail a.on { color: var(--text); background: rgba(243,237,231,.06); }
.rail a.on .ic { color: var(--apricot); }
.rail .grow { flex: 1; }
.main { flex: 1; position: relative; overflow: hidden; display: flex; flex-direction: column; }
.atmos { position: absolute; inset: 0 0 auto 0; height: 470px; pointer-events: none;
  background:
    radial-gradient(55% 75% at 14% 34%, rgba(var(--art1), .46), transparent 72%),
    radial-gradient(45% 65% at 52% 6%, rgba(var(--art2), .15), transparent 70%),
    linear-gradient(to bottom, transparent 62%, var(--bg)); }
.hero { position: relative; display: grid; grid-template-columns: 300px 1fr 268px; gap: 34px; padding: 34px 40px 30px; }
.art { width: 300px; height: 300px; border-radius: 14px; overflow: hidden;
  box-shadow: 0 28px 60px -18px rgba(0,0,0,.7), 0 0 0 1px rgba(255,255,255,.06); }
.art img { width: 100%; height: 100%; }
.meta { display: flex; flex-direction: column; padding-top: 6px; min-width: 0; }
.meta h1 { font-family: "Sitka Display", "Sitka Heading", Georgia, serif; font-weight: 600; font-size: 50px;
  line-height: 1.04; letter-spacing: -.5px; }
.meta .artist { font-size: 20px; margin-top: 10px; }
.meta .album { font-size: 15px; color: var(--muted); margin-top: 2px; }
.req { display: flex; align-items: center; gap: 11px; margin-top: 22px; }
.ring { width: 34px; height: 34px; border-radius: 50%; padding: 1.5px;
  background: linear-gradient(135deg, var(--apricot), var(--lavender)); flex: none; }
.ring b { display: grid; place-items: center; width: 100%; height: 100%; border-radius: 50%; background: #241d2e;
  font-size: 13px; font-weight: 600; color: var(--text); }
.req .l1 { font-size: 14px; } .req .l1 strong { font-weight: 600; }
.req .l2 { font-size: 12.5px; color: var(--muted); }
.progress { margin-top: auto; }
.bar { height: 4px; border-radius: 2px; background: rgba(243,237,231,.13); overflow: hidden; }
.bar i { display: block; height: 100%; width: 39%; border-radius: 2px;
  background: linear-gradient(90deg, rgb(var(--art2)), #ffd9bf); }
.times { display: flex; justify-content: space-between; margin-top: 8px; font-size: 12.5px; color: var(--muted); }
.times .state { color: var(--text); display: flex; align-items: center; gap: 6px; }
.motion-note { display: flex; align-items: center; gap: 7px; margin-top: 14px; font-size: 12px; color: var(--muted); }
.health { align-self: start; background: rgba(17,14,24,.55); border: 1px solid var(--line2); border-radius: 14px; padding: 16px 16px 14px; }
.health h2 { font-size: 13px; font-weight: 600; margin-bottom: 10px; }
.hrow { display: grid; grid-template-columns: 10px 1fr; gap: 10px; align-items: start; padding: 7px 0; }
.hrow + .hrow { border-top: 1px solid var(--line); }
.dot { width: 8px; height: 8px; border-radius: 50%; margin-top: 6px; }
.dot.ok { background: var(--sage); box-shadow: 0 0 0 3px rgba(143,209,173,.13); }
.dot.wait { background: var(--honey); } .dot.bad { background: var(--coral); }
.hrow .k { font-size: 13px; } .hrow .v { font-size: 12.5px; color: var(--muted); }
.attn { margin-top: 12px; width: 100%; display: flex; align-items: center; gap: 8px; padding: 9px 11px; border-radius: 10px;
  background: rgba(239,145,131,.10); border: 1px solid rgba(239,145,131,.28); color: #f6c1b8; font-size: 12.5px; }
.lower { position: relative; flex: 1; display: grid; grid-template-columns: 1.42fr 1fr; gap: 0; margin: 0 40px 28px; min-height: 0;
  background: var(--panel); border: 1px solid var(--line); border-radius: 16px; overflow: hidden; }
.col { padding: 20px 22px; min-height: 0; overflow: hidden; }
.col + .col { border-left: 1px solid var(--line); }
.colhead { display: flex; align-items: baseline; gap: 12px; margin-bottom: 10px; }
.colhead h2 { font-size: 16px; font-weight: 600; }
.colhead .sum { color: var(--muted); font-size: 12.5px; }
.group { font-size: 12px; color: var(--faint); font-weight: 600; margin: 12px 0 4px; }
.row { display: grid; grid-template-columns: 40px 1fr 118px 40px 196px; gap: 14px; align-items: center;
  padding: 7px 8px; margin: 0 -8px; border-radius: 10px; }
.row.hover { background: var(--raised); }
.row img { width: 40px; height: 40px; border-radius: 6px; }
.row .t { font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.row .a { color: var(--muted); font-size: 12.5px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.row .who { font-size: 12.5px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.row .len { font-size: 12.5px; color: var(--muted); text-align: right; }
.st { font-size: 12.5px; display: flex; align-items: center; gap: 7px; white-space: nowrap; overflow: hidden; }
.st.ok { color: var(--sage); } .st.wait { color: var(--muted); } .st.bad { color: #f4aa9e; }
.acts { display: flex; gap: 4px; }
.btn { display: inline-flex; align-items: center; gap: 6px; height: 30px; padding: 0 10px; border-radius: 8px;
  border: 1px solid var(--line2); color: var(--text); font-size: 12.5px; background: transparent; }
.btn.icon { width: 30px; padding: 0; justify-content: center; }
.field { display: flex; gap: 8px; margin-bottom: 18px; }
.input { flex: 1; height: 38px; border-radius: 10px; background: #100d16; border: 1px solid var(--line2);
  display: flex; align-items: center; gap: 9px; padding: 0 12px; color: var(--faint); font-size: 13px; }
.primary { height: 38px; padding: 0 16px; border-radius: 10px; font-weight: 600; color: #1d1424; display: grid; place-items: center;
  background: linear-gradient(120deg, #f6c09c, #c8b3f4); }
.feed { display: flex; flex-direction: column; }
.ev { display: grid; grid-template-columns: 42px 16px 1fr; gap: 10px; padding: 8px 0; font-size: 12.8px; }
.ev + .ev { border-top: 1px solid var(--line); }
.ev .time { color: var(--faint); }
.ev .ic { margin-top: 2px; color: var(--faint); }
.ev.ok .ic { color: var(--sage); } .ev.warn .ic { color: var(--coral); } .ev.now .ic { color: var(--apricot); }
.session { margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--line); color: var(--muted); font-size: 12.5px; }
'''


def a_rail(active='now'):
    items = [('now', 'Now'), ('queue', 'Queue'), ('activity', 'Activity'), ('stats', 'Stats')]
    links = ''.join(f'<a class="{"on" if k == active else ""}">{icon(k, 20)}<span>{label}</span></a>' for k, label in items)
    bottom = (f'<a>{icon("listen", 20)}<span>Listen</span></a><a>{icon("compact", 20)}<span>Compact</span></a>'
              f'<a>{icon("settings", 20)}<span>Settings</span></a>')
    return f'<nav class="rail">{links}<div class="grow"></div>{bottom}</nav>'


def a_state_class(item):
    return {'apple': 'ok', 'line': 'wait', 'attention': 'bad'}[item['group']]


def a_row(item, hover=False):
    cls = a_state_class(item)
    mark = icon('check', 14) if cls == 'ok' else ''
    if hover:
        tail = (f'<div class="acts"><span class="btn icon" title="Open song link">{icon("open", 15)}</span>'
                f'<span class="btn icon" title="Mark played">{icon("check", 15)}</span>'
                f'<span class="btn icon" title="Remove from Spindle">{icon("x", 15)}</span></div>')
    elif cls == 'bad':
        tail = (f'<div class="acts"><span class="btn">{icon("retry", 14)}Retry</span>'
                f'<span class="btn icon" title="Remove from Spindle">{icon("x", 15)}</span></div>')
    else:
        tail = f'<div class="st {cls}">{mark}{item["state"]}</div>'
    who = 'Requested by you' if not item['who'] else '@' + item['who']
    return (f'<div class="row{" hover" if hover else ""}"><img src="{cover(item["cover"])}" alt="">'
            f'<div style="min-width:0"><div class="t">{item["title"]}</div><div class="a">{item["artist"]}</div></div>'
            f'<div class="who">{who}</div><div class="len tnum">{item["length"]}</div>{tail}</div>')


def a_dashboard():
    groups = [('apple', 'In Apple Music Playing Next'), ('line', "Waiting in Spindle's line"),
              ('attention', 'Needs a look')]
    rows = ''
    for key, label in groups:
        items = [q for q in QUEUE if q['group'] == key]
        rows += f'<div class="group">{label}</div>'
        rows += ''.join(a_row(q, hover=(q['title'] == 'Velvet Interstate')) for q in items)
    feed = ''.join(
        f'<div class="ev {kind}"><span class="time tnum">{t}</span>'
        f'{icon({"ok": "check", "chat": "chat", "now": "now", "warn": "retry"}[kind], 15)}<span>{text}</span></div>'
        for t, kind, text in ACTIVITY)
    body = f'''{titlebar()}<div class="app">{a_rail()}<main class="main"><div class="atmos"></div>
<section class="hero">
  <div class="art"><img src="{cover(NOW['cover'])}" alt="Album artwork"></div>
  <div class="meta">
    <h1>{NOW['title']}</h1>
    <div class="artist">{NOW['artist']}</div>
    <div class="album">{NOW['album']}</div>
    <div class="req"><span class="ring"><b>N</b></span>
      <div><div class="l1">Requested by <strong>@{NOW['requester']}</strong></div>
      <div class="l2">In Twitch chat, {NOW['ago']}</div></div></div>
    <div class="motion-note">{icon('motion', 15)}Animated cover from Apple Music</div>
    <div class="progress"><div class="bar"><i></i></div>
      <div class="times tnum"><span>{NOW['elapsed']}</span><span class="state">{icon('play', 12)}Playing</span><span>&minus;{NOW['remaining']}</span></div></div>
  </div>
  <aside class="health"><h2>Stream</h2>
    <div class="hrow"><i class="dot ok"></i><div><div class="k">Twitch chat</div><div class="v">Connected, requests are open</div></div></div>
    <div class="hrow"><i class="dot ok"></i><div><div class="k">Apple Music</div><div class="v">Ready, running minimized</div></div></div>
    <div class="hrow"><i class="dot ok"></i><div><div class="k">Background delivery</div><div class="v">On, last confirmed at 21:14</div></div></div>
    <div class="attn">{icon('retry', 15)}One request needs a look</div>
  </aside>
</section>
<section class="lower">
  <div class="col"><div class="colhead"><h2>Up next</h2><span class="sum">1 in Apple Music, 3 waiting, 1 needs a look</span></div>{rows}</div>
  <div class="col"><div class="colhead"><h2>Request a song</h2></div>
    <div class="field"><div class="input">{icon('search', 16)}Search Apple's catalog or paste a song link</div><div class="primary">Add</div></div>
    <div class="colhead"><h2>Activity</h2></div><div class="feed">{feed}</div>
    <div class="session">This session, 12 requests were delivered and confirmed for 9 different viewers.</div>
  </div>
</section></main></div>'''
    page('a-resonance-dashboard', 1440, 900, A_CSS, body, 'A. Resonance dashboard (mockup)')


# ---------------------------------------------- A. immersive listening view

A_IMM_CSS = A_CSS + '''
.imm { position: relative; height: calc(100% - 32px); overflow: hidden; }
.imm .atmos { height: 100%;
  background:
    radial-gradient(48% 70% at 24% 46%, rgba(var(--art1), .58), transparent 74%),
    radial-gradient(40% 60% at 70% 18%, rgba(var(--art2), .20), transparent 72%),
    radial-gradient(60% 50% at 80% 100%, rgba(13,42,58,.55), transparent 70%); }
.topbar { position: absolute; top: 28px; left: 40px; right: 40px; display: flex; align-items: center; }
.ghost { display: inline-flex; align-items: center; gap: 8px; height: 36px; padding: 0 14px 0 10px; border-radius: 10px;
  color: var(--text); font-size: 13px; background: rgba(17,14,24,.35); border: 1px solid var(--line2); }
.ghost kbd { font-family: inherit; font-size: 11.5px; color: var(--muted); border: 1px solid var(--line2); border-radius: 5px; padding: 1px 6px; margin-left: 4px; }
.quiet { margin-left: auto; display: flex; gap: 22px; font-size: 13px; color: var(--muted); }
.quiet span { display: flex; align-items: center; gap: 8px; }
.quiet .dot { margin-top: 0; }
.stage { position: absolute; left: 220px; right: 200px; top: 50%; transform: translateY(-50%);
  display: grid; grid-template-columns: 600px 1fr; gap: 72px; align-items: center; }
.big { width: 600px; height: 600px; border-radius: 18px; overflow: hidden;
  box-shadow: 0 50px 110px -30px rgba(0,0,0,.8), 0 0 0 1px rgba(255,255,255,.07); }
.big img { width: 100%; height: 100%; }
.imeta h1 { font-family: "Sitka Display", Georgia, serif; font-weight: 600; font-size: 84px; line-height: 1.0; letter-spacing: -1px; }
.imeta .artist { font-size: 32px; margin-top: 18px; }
.imeta .album { font-size: 21px; color: var(--muted); margin-top: 4px; }
.imeta .req { margin-top: 34px; } .imeta .ring { width: 42px; height: 42px; }
.imeta .req .l1 { font-size: 17px; } .imeta .req .l2 { font-size: 14px; }
.imeta .progress { margin-top: 54px; max-width: 760px; }
.imeta .bar { height: 5px; } .imeta .times { font-size: 15px; margin-top: 12px; }
.next { position: absolute; right: 40px; bottom: 34px; display: flex; align-items: center; gap: 14px; padding: 12px 18px 12px 12px;
  border-radius: 14px; background: rgba(17,14,24,.45); border: 1px solid var(--line2); }
.next img { width: 56px; height: 56px; border-radius: 8px; }
.next .lbl { font-size: 12.5px; color: var(--muted); } .next .t { font-size: 16px; font-weight: 600; }
.next .a { font-size: 13px; color: var(--muted); }
'''


def a_immersive():
    nxt = QUEUE[0]
    body = f'''{titlebar('Spindle')}<div class="imm"><div class="atmos"></div>
<div class="topbar"><span class="ghost">{icon('back', 16)}Back to dashboard<kbd>Esc</kbd></span>
  <div class="quiet"><span><i class="dot ok"></i>Twitch chat connected</span><span><i class="dot ok"></i>Background delivery on</span></div></div>
<div class="stage"><div class="big"><img src="{cover(NOW['cover'])}" alt="Album artwork"></div>
  <div class="imeta"><h1>{NOW['title']}</h1><div class="artist">{NOW['artist']}</div><div class="album">{NOW['album']}</div>
    <div class="req"><span class="ring"><b>N</b></span><div><div class="l1">Requested by <strong>@{NOW['requester']}</strong></div>
      <div class="l2">In Twitch chat, {NOW['ago']}</div></div></div>
    <div class="progress"><div class="bar"><i></i></div><div class="times tnum"><span>{NOW['elapsed']}</span><span>&minus;{NOW['remaining']}</span></div></div>
  </div></div>
<div class="next"><img src="{cover(nxt['cover'])}" alt=""><div><div class="lbl">Up next, requested by @{nxt['who']}</div>
  <div class="t">{nxt['title']}</div><div class="a">{nxt['artist']}</div></div></div>
</div>'''
    page('a-resonance-immersive', 1920, 1080, A_IMM_CSS, body, 'A. Resonance immersive listening (mockup)')


# ---------------------------------------------------- A. compact window

A_CMP_CSS = A_CSS + '''
.cmp { position: relative; height: calc(100% - 32px); padding: 18px 18px 16px; display: flex; flex-direction: column; overflow: hidden; }
.cmp .atmos { height: 300px; background:
    radial-gradient(80% 90% at 18% 28%, rgba(var(--art1), .5), transparent 74%),
    radial-gradient(60% 70% at 85% 0%, rgba(var(--art2), .16), transparent 70%),
    linear-gradient(to bottom, transparent 60%, var(--bg)); }
.top { position: relative; display: grid; grid-template-columns: 132px 1fr; gap: 16px; align-items: start; }
.top .art { width: 132px; height: 132px; border-radius: 10px; }
.top h1 { font-family: "Sitka Display", Georgia, serif; font-weight: 600; font-size: 25px; line-height: 1.08; }
.top .artist { font-size: 14.5px; margin-top: 6px; } .top .album { font-size: 12.5px; color: var(--muted); }
.top .reqs { margin-top: 10px; font-size: 12.5px; color: var(--muted); } .top .reqs strong { color: var(--text); font-weight: 600; }
.cmp .progress { position: relative; margin-top: 16px; }
.cmp .times { font-size: 12px; }
.cnext { position: relative; margin-top: 16px; padding: 10px; border-radius: 12px; background: var(--panel); border: 1px solid var(--line);
  display: grid; grid-template-columns: 40px 1fr; gap: 12px; align-items: center; }
.cnext img { width: 40px; height: 40px; border-radius: 6px; }
.cnext .lbl { font-size: 11.5px; color: var(--muted); } .cnext .t { font-weight: 600; font-size: 13px; }
.cnext .a { font-size: 12px; color: var(--muted); }
.cstat { margin-top: 12px; display: flex; flex-direction: column; gap: 6px; font-size: 12.5px; color: var(--muted); }
.cstat span { display: flex; align-items: center; gap: 9px; } .cstat .dot { margin-top: 0; }
.cstat .attnline { color: #f4aa9e; }
.cmp .field { margin: auto 0 0; }
.cmp .input, .cmp .primary { height: 34px; font-size: 12.5px; }
.expand { position: absolute; right: 18px; top: 18px; color: var(--muted); }
'''


def a_compact():
    nxt = QUEUE[0]
    body = f'''{titlebar('Spindle')}<div class="cmp"><div class="atmos"></div>
<div class="top"><div class="art"><img src="{cover(NOW['cover'])}" alt="Album artwork"></div>
  <div style="min-width:0"><h1>{NOW['title']}</h1><div class="artist">{NOW['artist']}</div><div class="album">{NOW['album']}</div>
  <div class="reqs">Requested by <strong>@{NOW['requester']}</strong></div></div></div>
<div class="progress"><div class="bar"><i></i></div><div class="times tnum"><span>{NOW['elapsed']}</span><span>&minus;{NOW['remaining']}</span></div></div>
<div class="cnext"><img src="{cover(nxt['cover'])}" alt=""><div><div class="lbl">Up next, confirmed in Apple Music</div>
  <div class="t">{nxt['title']}</div><div class="a">{nxt['artist']} for @{nxt['who']}</div></div></div>
<div class="cstat"><span><i class="dot ok"></i>Twitch chat connected</span><span><i class="dot ok"></i>Background delivery on</span>
  <span class="attnline"><i class="dot bad"></i>One request needs a look</span></div>
<div class="field"><div class="input">{icon('search', 15)}Request a song</div><div class="primary">Add</div></div>
</div>'''
    page('a-resonance-compact', 400, 640, A_CMP_CSS, body, 'A. Resonance compact window (mockup)')


# ======================================================= B. BROADCAST STUDIO

B_CSS = '''
:root { --bg:#131218; --panel:#19181f; --raised:#212029; --line:#2a2833; --line2:#363442; --text:#ecebf1; --muted:#9591a3;
  --faint:#6d6979; --violet:#a690ff; --live:#ff9f6b; --ok:#7fd3a8; --wait:#e8c26e; --bad:#f2877a; }
body { background: var(--bg); color: var(--text); font-size: 13px; line-height: 1.4; }
.titlebar { background: #0f0e13; color: var(--muted); } .titlebar .caps span { color: var(--muted); }
.din { font-family: "Bahnschrift", "Segoe UI", sans-serif; font-variant-numeric: tabular-nums; }
.bar0 { height: 50px; display: flex; align-items: center; gap: 22px; padding: 0 20px; border-bottom: 1px solid var(--line); background: #16151b; }
.brand { font-family: "Bahnschrift"; font-weight: 600; font-size: 16px; letter-spacing: .2px; }
.tabs { display: flex; gap: 4px; }
.tabs span { padding: 6px 12px; border-radius: 7px; color: var(--muted); font-size: 13px; }
.tabs span.on { background: var(--raised); color: var(--text); }
.strip { margin-left: auto; display: flex; align-items: center; height: 100%; }
.strip > div { display: flex; align-items: center; gap: 8px; padding: 0 16px; height: 26px; border-left: 1px solid var(--line); font-size: 12.5px; color: var(--muted); }
.strip b { color: var(--text); font-weight: 600; }
.sq { width: 8px; height: 8px; border-radius: 2px; }
.sq.ok { background: var(--ok); } .sq.live { background: var(--live); } .sq.bad { background: var(--bad); }
.toggle { width: 30px; height: 17px; border-radius: 9px; background: var(--violet); position: relative; }
.toggle::after { content: ''; position: absolute; right: 2px; top: 2px; width: 13px; height: 13px; border-radius: 50%; background: #fff; }
.grid { display: grid; grid-template-columns: 318px 1fr 304px; height: calc(100% - 32px - 50px); }
.pane { border-right: 1px solid var(--line); display: flex; flex-direction: column; min-height: 0; }
.pane:last-child { border-right: none; }
.ph { display: flex; align-items: baseline; justify-content: space-between; padding: 14px 18px 10px; }
.ph h2 { font-size: 14px; font-weight: 600; } .ph .c { font-size: 12px; color: var(--muted); }
.inc { padding: 10px 18px; border-top: 1px solid var(--line); display: grid; grid-template-columns: 1fr auto; gap: 2px 10px; }
.inc .u { font-weight: 600; font-size: 12.8px; } .inc .tm { font-size: 12px; color: var(--faint); }
.inc .cmd { grid-column: 1 / 3; font-size: 12.5px; color: var(--muted); }
.inc .res { grid-column: 1 / 3; font-size: 12.5px; display: flex; align-items: center; gap: 7px; margin-top: 3px; }
.res.ok { color: var(--ok); } .res.wait { color: var(--wait); } .res.bad { color: var(--bad); } .res.info { color: var(--muted); }
.np { display: grid; grid-template-columns: 176px 1fr; gap: 22px; padding: 18px 22px 20px; border-bottom: 1px solid var(--line); }
.np .art { width: 176px; height: 176px; border-radius: 10px; overflow: hidden; box-shadow: 0 0 0 1px rgba(255,255,255,.06); }
.np .art img { width: 100%; height: 100%; }
.np .lbl { display: flex; align-items: center; gap: 8px; font-size: 12px; color: var(--muted); }
.np h1 { font-family: "Segoe UI Variable Display", "Segoe UI"; font-weight: 600; font-size: 30px; line-height: 1.1; margin-top: 6px; }
.np .ar { font-size: 16px; margin-top: 4px; } .np .al { font-size: 13px; color: var(--muted); }
.np .by { margin-top: 12px; font-size: 13px; color: var(--muted); } .np .by b { color: var(--text); }
.np .prog { margin-top: 16px; display: grid; grid-template-columns: auto 1fr auto; gap: 12px; align-items: center; font-size: 13px; color: var(--muted); }
.track { height: 4px; border-radius: 2px; background: var(--line2); }
.track i { display: block; height: 100%; width: 39%; background: var(--violet); border-radius: 2px; }
table { width: 100%; border-collapse: collapse; }
th { text-align: left; font-family: "Bahnschrift SemiCondensed", "Bahnschrift"; font-weight: 400; font-size: 12px; color: var(--faint);
  padding: 10px 10px 6px; border-bottom: 1px solid var(--line); }
td { padding: 6px 10px; border-bottom: 1px solid var(--line); vertical-align: middle; font-size: 13px; }
tr.sel td { background: #1f1d28; }
td.edge { width: 3px; padding: 0; } td.edge i { display: block; width: 3px; height: 44px; }
td.th img { width: 36px; height: 36px; border-radius: 5px; }
.tt { font-weight: 600; } .ta { color: var(--muted); font-size: 12px; }
.pill { font-size: 12.5px; display: flex; align-items: center; gap: 7px; }
.pill.ok { color: var(--ok); } .pill.wait { color: var(--muted); } .pill.bad { color: var(--bad); }
.mini { display: inline-flex; width: 28px; height: 28px; border-radius: 7px; border: 1px solid var(--line2); align-items: center; justify-content: center; color: var(--muted); margin-left: 4px; }
.sect { padding: 14px 18px; border-bottom: 1px solid var(--line); }
.sect h2 { font-size: 14px; font-weight: 600; margin-bottom: 10px; }
.steps { display: flex; flex-direction: column; gap: 0; }
.step { display: grid; grid-template-columns: 16px 1fr auto; gap: 10px; font-size: 12.8px; padding: 5px 0; align-items: center; }
.step .k { width: 9px; height: 9px; border-radius: 50%; border: 2px solid var(--ok); }
.step.done .k { background: var(--ok); }
.step .tm { color: var(--faint); font-size: 12px; }
.nums { display: grid; grid-template-columns: 1fr 1fr; gap: 14px 10px; }
.num b { display: block; font-family: "Bahnschrift"; font-weight: 600; font-size: 30px; line-height: 1; }
.num span { font-size: 12px; color: var(--muted); }
.list { font-size: 12.8px; } .list div { display: flex; justify-content: space-between; padding: 4px 0; }
.list div span:last-child { color: var(--muted); }
.mod { display: flex; flex-direction: column; gap: 9px; font-size: 12.8px; }
.mod div { display: flex; align-items: center; justify-content: space-between; }
.mod .muted { color: var(--muted); }
.add { margin: 12px 18px 16px; height: 36px; border-radius: 9px; border: 1px solid var(--line2); background: #111016;
  display: flex; align-items: center; gap: 8px; padding: 0 10px; color: var(--faint); font-size: 12.8px; }
'''


def b_dashboard():
    incoming = [
        ('lofi_luna', '21:13', '!sr paper comets juniper vale', 'ok', 'Confirmed in Playing Next'),
        ('tank_mom', '21:12', '!sr velvet interstate', 'wait', 'Waiting in line, 1 ahead'),
        ('pixelfox', '21:10', '!sr glasshouse sola park ren aoki', 'wait', 'Waiting in line, 2 ahead'),
        ('driftwood_k', '21:06', '!sr undertow live mara lindqvist', 'bad', 'No exact match in Apple Music'),
        ('night_owl_gg', '21:03', '!sr saltwater hymn', 'info', 'Played at 21:09'),
        ('mossy_rae', '20:58', '!sr cherry static', 'info', 'Declined: longer than the 12-minute limit'),
    ]
    inc = ''.join(
        f'<div class="inc"><span class="u">@{u}</span><span class="tm din">{t}</span><span class="cmd">{c}</span>'
        f'<span class="res {k}">{icon({"ok": "check", "wait": "queue", "bad": "retry", "info": "now"}[k], 13)}{r}</span></div>'
        for u, t, c, k, r in incoming)
    color = {'apple': 'var(--ok)', 'line': 'var(--line2)', 'attention': 'var(--bad)'}
    pcls = {'apple': 'ok', 'line': 'wait', 'attention': 'bad'}
    rows = ''
    for i, q in enumerate(QUEUE):
        acts = (f'<span class="mini">{icon("retry", 14)}</span><span class="mini">{icon("x", 14)}</span>'
                if q['group'] == 'attention' else
                f'<span class="mini">{icon("open", 14)}</span><span class="mini">{icon("check", 14)}</span><span class="mini">{icon("x", 14)}</span>')
        rows += (f'<tr class="{"sel" if i == 1 else ""}"><td class="edge"><i style="background:{color[q["group"]]}"></i></td>'
                 f'<td class="th"><img src="{cover(q["cover"])}" alt=""></td>'
                 f'<td><div class="tt">{q["title"]}</div><div class="ta">{q["artist"]}</div></td>'
                 f'<td>{who_text(q)}</td><td class="din">{q["length"]}</td>'
                 f'<td><span class="pill {pcls[q["group"]]}">{q["state"]}</span></td>'
                 f'<td style="text-align:right;white-space:nowrap">{acts}</td></tr>')
    body = f'''{titlebar()}<div class="bar0"><span class="brand">Spindle</span>
<div class="tabs"><span class="on">Live</span><span>Queue</span><span>Activity</span><span>Stats</span><span>Settings</span></div>
<div class="strip"><div><span class="sq live"></span><b>Twitch chat</b> connected</div>
  <div><b>Requests</b><span class="toggle"></span></div>
  <div><span class="sq ok"></span><b>Apple Music</b> ready</div>
  <div><span class="sq ok"></span><b>Delivery</b> on</div>
  <div><span class="sq bad"></span><b>1</b> needs a look</div></div></div>
<div class="grid">
<section class="pane"><div class="ph"><h2>Incoming from chat</h2><span class="c din">6 in the last 20 min</span></div>{inc}
  <div class="add">{icon('search', 15)}Add a request yourself</div></section>
<section class="pane">
  <div class="np"><div class="art"><img src="{cover(NOW['cover'])}" alt=""></div>
    <div><div class="lbl">{icon('play', 11)}Playing in Apple Music</div><h1>{NOW['title']}</h1>
    <div class="ar">{NOW['artist']}</div><div class="al">{NOW['album']}</div>
    <div class="by">Requested by <b>@{NOW['requester']}</b> in Twitch chat</div>
    <div class="prog din"><span>{NOW['elapsed']}</span><div class="track"><i></i></div><span>{NOW['length']}</span></div></div></div>
  <div class="ph"><h2>Up next</h2><span class="c">1 in Apple Music, 3 waiting, 1 needs a look</span></div>
  <div style="padding:0 12px"><table><thead><tr><th></th><th></th><th>Song</th><th>Requested by</th><th>Length</th><th>Status</th><th></th></tr></thead>
  <tbody>{rows}</tbody></table></div>
</section>
<section class="pane">
  <div class="sect"><h2>Last delivery</h2><div class="steps">
    <div class="step done"><i class="k"></i><span>Read Playing Next</span><span class="tm din">21:14:02</span></div>
    <div class="step done"><i class="k"></i><span>Found the explicit version</span><span class="tm din">21:14:05</span></div>
    <div class="step done"><i class="k"></i><span>Sent Play Next</span><span class="tm din">21:14:07</span></div>
    <div class="step done"><i class="k"></i><span>Confirmed at the top of Playing Next</span><span class="tm din">21:14:10</span></div></div>
    <div style="margin-top:8px;font-size:12px;color:var(--muted)">Apple Music stayed minimized. One mouse capture notice was recorded.</div></div>
  <div class="sect"><h2>This session</h2><div class="nums">
    <div class="num"><b>12</b><span>delivered and confirmed</span></div><div class="num"><b>9</b><span>different requesters</span></div>
    <div class="num"><b>1</b><span>needs a look</span></div><div class="num"><b>2</b><span>declined by your rules</span></div></div></div>
  <div class="sect"><h2>Most requested artists</h2><div class="list"><div><span>Juniper Vale</span><span class="din">3</span></div>
    <div><span>Mira Okafor</span><span class="din">2</span></div><div><span>Sola Park</span><span class="din">2</span></div></div></div>
  <div class="sect" style="border-bottom:none"><h2>Request rules</h2><div class="mod">
    <div><span>Song requests in chat</span><span class="toggle"></span></div>
    <div><span class="muted">Per viewer</span><span>2 waiting at a time</span></div>
    <div><span class="muted">Longest song</span><span>12 minutes</span></div>
    <div><span class="muted">Cooldown</span><span>90 seconds</span></div></div></div>
</section></div>'''
    page('b-broadcast-studio-dashboard', 1440, 900, B_CSS, body, 'B. Broadcast Studio dashboard (mockup)')


# =========================================================== C. AFTER HOURS

C_CSS = '''
:root { --bg:#151311; --panel:#1d1a17; --metal:#24211d; --edge:#36312b; --text:#ebe5dc; --muted:#948b80; --faint:#6b645b;
  --led:#f0a46e; --led2:#a99bea; --ok:#9ccf9f; --bad:#ee8f7d; }
body { background: var(--bg); color: var(--text); font-size: 13.5px; line-height: 1.5; }
.titlebar { background: var(--bg); color: var(--faint); } .titlebar .caps span { color: var(--faint); }
.hdr { display: flex; align-items: center; padding: 18px 56px 0; }
.hdr .name { font-family: "Segoe UI Variable Display"; font-weight: 300; font-size: 19px; letter-spacing: 1px; color: var(--muted); }
.nav { margin-left: auto; display: flex; gap: 28px; font-size: 13px; color: var(--faint); }
.nav .on { color: var(--text); }
.wrap { display: grid; grid-template-columns: 1fr 380px; gap: 64px; padding: 0 56px; height: 650px; align-items: center; }
.listen { display: grid; grid-template-columns: 392px 1fr; gap: 44px; align-items: center; }
.frame { width: 392px; height: 392px; border-radius: 6px; padding: 10px; background: linear-gradient(160deg, #2b2722, #1a1714);
  box-shadow: inset 0 1px 0 rgba(255,255,255,.08), 0 30px 70px -30px rgba(0,0,0,.9); }
.frame img { width: 372px; height: 372px; border-radius: 3px; }
.cm h1 { font-family: "Segoe UI Variable Display"; font-weight: 300; font-size: 46px; line-height: 1.06; letter-spacing: -.5px; }
.cm .artist { font-size: 19px; margin-top: 12px; } .cm .album { color: var(--muted); font-size: 15px; }
.cm .by { margin-top: 22px; font-size: 13.5px; color: var(--muted); } .cm .by b { color: var(--text); font-weight: 500; }
.scale { margin-top: 30px; }
.ticks { height: 9px; background: repeating-linear-gradient(90deg, var(--edge) 0 1px, transparent 1px 12px); }
.hair { height: 2px; background: var(--edge); position: relative; margin-top: 4px; }
.hair i { position: absolute; left: 0; top: 0; height: 2px; width: 39%; background: var(--led); }
.hair i::after { content: ''; position: absolute; right: -4px; top: -3px; width: 8px; height: 8px; border-radius: 50%; background: var(--led);
  box-shadow: 0 0 10px rgba(240,164,110,.6); }
.tl { display: flex; justify-content: space-between; margin-top: 8px; font-family: "Bahnschrift"; font-size: 12.5px; color: var(--muted); }
.side h2 { font-family: "Bahnschrift"; font-weight: 400; font-size: 13px; color: var(--muted); letter-spacing: .3px; margin-bottom: 8px; }
.qi { display: grid; grid-template-columns: 44px 1fr auto; gap: 14px; align-items: center; padding: 11px 0; border-top: 1px solid #25221e; }
.qi img { width: 44px; height: 44px; border-radius: 4px; filter: saturate(.85); }
.qi .t { font-size: 14px; } .qi .a { font-size: 12.5px; color: var(--muted); }
.qi .s { font-size: 12px; color: var(--faint); text-align: right; } .qi .s.ok { color: var(--ok); } .qi .s.bad { color: var(--bad); }
.panel { position: absolute; left: 56px; right: 56px; bottom: 30px; height: 92px; border-radius: 8px;
  background: linear-gradient(180deg, #26221e, #1c1916); box-shadow: inset 0 1px 0 rgba(255,255,255,.07), inset 0 -1px 0 rgba(0,0,0,.5);
  display: flex; align-items: center; padding: 0 26px; gap: 34px; }
.knurl { width: 22px; height: 60px; border-radius: 3px; background: repeating-linear-gradient(0deg, #3a352f 0 2px, #1d1a17 2px 4px); opacity: .9; }
.led { display: flex; align-items: center; gap: 10px; }
.led i { width: 9px; height: 9px; border-radius: 50%; background: #3b352e; box-shadow: inset 0 1px 1px rgba(0,0,0,.6); }
.led i.on { background: var(--ok); box-shadow: 0 0 9px rgba(156,207,159,.7); } .led i.warn { background: var(--bad); box-shadow: 0 0 9px rgba(238,143,125,.7); }
.led .lg { font-family: "Bahnschrift SemiCondensed", "Bahnschrift"; font-size: 12px; color: var(--muted); letter-spacing: .4px; }
.led .vl { font-size: 13px; }
.slot { margin-left: auto; width: 360px; height: 40px; border-radius: 6px; background: #13110f; box-shadow: inset 0 1px 3px rgba(0,0,0,.7);
  display: flex; align-items: center; gap: 10px; padding: 0 14px; color: var(--faint); font-size: 13px; }
.slot .go { margin-left: auto; color: var(--led); font-weight: 600; }
'''


def c_dashboard():
    items = ''.join(
        f'<div class="qi"><img src="{cover(q["cover"])}" alt=""><div><div class="t">{q["title"]}</div>'
        f'<div class="a">{q["artist"]}, for {who_text(q)}</div></div>'
        f'<div class="s {"ok" if q["group"] == "apple" else "bad" if q["group"] == "attention" else ""}">'
        f'{ {"apple": "In Apple Music", "line": "Waiting", "attention": "Needs a look"}[q["group"]] }</div></div>'
        for q in QUEUE)
    body = f'''{titlebar()}<div style="position:relative;height:calc(100% - 32px)">
<div class="hdr"><span class="name">Spindle</span><div class="nav"><span class="on">Listening</span><span>Queue</span><span>Activity</span><span>Settings</span></div></div>
<div class="wrap"><div class="listen"><div class="frame"><img src="{cover(NOW['cover'])}" alt=""></div>
  <div class="cm"><h1>{NOW['title']}</h1><div class="artist">{NOW['artist']}</div><div class="album">{NOW['album']}</div>
  <div class="by">Requested by <b>@{NOW['requester']}</b>, {NOW['ago']}</div>
  <div class="scale"><div class="ticks"></div><div class="hair"><i></i></div>
  <div class="tl"><span>{NOW['elapsed']}</span><span>{NOW['length']}</span></div></div></div></div>
  <div class="side"><h2>Next</h2>{items}</div></div>
<div class="panel"><div class="knurl"></div>
  <div class="led"><i class="on"></i><div><div class="lg">Twitch chat</div><div class="vl">Connected</div></div></div>
  <div class="led"><i class="on"></i><div><div class="lg">Apple Music</div><div class="vl">Ready</div></div></div>
  <div class="led"><i class="on"></i><div><div class="lg">Delivery</div><div class="vl">On, confirmed 21:14</div></div></div>
  <div class="led"><i class="warn"></i><div><div class="lg">Attention</div><div class="vl">1 request</div></div></div>
  <div class="slot">{icon('search', 15)}Request a song<span class="go">Add</span></div><div class="knurl"></div></div>
</div>'''
    page('c-after-hours-dashboard', 1440, 900, C_CSS, body, 'C. After Hours dashboard (mockup)')


if __name__ == '__main__':
    a_dashboard()
    a_immersive()
    a_compact()
    b_dashboard()
    c_dashboard()
    print('mockups written to', HERE)
