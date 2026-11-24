"""Spindle redesign, refined package (v2): mockups and a motion prototype.

Design mockups only. Every track, artist, viewer and number is invented, and
the covers are generated sample artwork (covers/*.svg). Palettes are hand-set
to show what artwork colour extraction would produce.
Run: python build_v2.py  ->  writes v2/*.html
"""
import sys
from pathlib import Path

HERE = Path(__file__).parent
OUT = HERE / 'v2'
OUT.mkdir(exist_ok=True)
sys.path.insert(0, str(HERE))
from build_mockups import QUEUE, SPRITE, icon  # noqa: E402

EXTRA = '''<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs>
<symbol id="i-pin" viewBox="0 0 24 24"><path d="M9 3h6l-1 6 4 4H6l4-4zM12 13v8" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round"/></symbol>
<symbol id="i-expand" viewBox="0 0 24 24"><path d="M14 4h6v6M10 20H4v-6M20 4l-7 7M4 20l7-7" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></symbol>
<symbol id="i-close" viewBox="0 0 24 24"><path d="M7 7l10 10M17 7 7 17" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></symbol>
<symbol id="i-studio" viewBox="0 0 24 24"><path d="M4 5h16M4 12h10M4 19h16M17 9.5l3 2.5-3 2.5" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></symbol>
<symbol id="i-shield" viewBox="0 0 24 24"><path d="M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/></symbol>
<symbol id="i-folder" viewBox="0 0 24 24"><path d="M3 7h6l2 2h10v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/></symbol>
</defs></svg>'''

GRAIN = ("url(\"data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='220' height='220'>"
         "<filter id='n'><feTurbulence type='fractalNoise' baseFrequency='.85' numOctaves='2' stitchTiles='stitch'/>"
         "<feColorMatrix values='0 0 0 0 1  0 0 0 0 1  0 0 0 0 1  0 0 0 .55 0'/></filter>"
         "<rect width='220' height='220' filter='url(%23n)'/></svg>\")")

# Representative palettes for four moods (what extraction from each cover would yield).
MOODS = {
    'oceanic': dict(label='Oceanic: deep, cinematic, cool and fluid', base='8,20,26', f1='31,106,115', f2='241,180,140',
                    accent='#f3b48e', hi='#ffe0c8', ring='127,208,207',
                    now=dict(title='Saltwater Hymn', artist='Mira Okafor', album='Low Tide Choir', cover='low-tide-choir',
                             who='night_owl_gg', ago='6 minutes ago')),
    'champagne': dict(label='Champagne: warm, nostalgic, soft glow', base='24,17,10', f1='201,152,90', f2='240,190,170',
                      accent='#f2cf96', hi='#fff1d6', ring='240,207,152', veil=.42, art=.22,
                      now=dict(title='Gold Leaf Summer', artist='Odette Vance', album='Champagne Hour', cover='champagne-hour',
                               who=None, ago='3 minutes ago')),
    'romantic': dict(label='Soft: intimate, romantic, warm', base='27,13,20', f1='214,120,140', f2='247,196,170',
                     accent='#f6b9b2', hi='#ffe6dd', ring='246,183,176', veil=.38, art=.24,
                     now=dict(title='Write It On Your Hands', artist='Lena Marchetti', album='Soft Hours', cover='soft-hours',
                              who='lofi_luna', ago='2 minutes ago')),
    'submerged': dict(label='Submerged: moody, dramatic, deep', base='4,9,20', f1='28,62,128', f2='70,200,215',
                      accent='#86d9ea', hi='#d6f6fb', ring='110,170,230',
                      now=dict(title='Pressure & Light', artist='Ivy Hale', album='Undercurrent', cover='undercurrent',
                               who='driftwood_k', ago='1 minute ago')),
}

EARLIER = [
    dict(title='Lantern Weather', artist='Odessa Grey', cover='lantern-weather', who='mossy_rae', when='20:58'),
]
PREVIOUS = {'oceanic': dict(title='Gold Leaf Summer', cover='champagne-hour', who=None, when='21:05'),
            'other': dict(title='Saltwater Hymn', cover='low-tide-choir', who='night_owl_gg', when='21:05')}


def cv(name, prefix='../'):
    return f'{prefix}covers/{name}.svg'


def vars_css(m):
    return (f':root {{ --base-rgb:{m["base"]}; --base:rgb({m["base"]}); --f1:{m["f1"]}; --f2:{m["f2"]}; '
            f'--accent:{m["accent"]}; --hi:{m["hi"]}; --ring:{m["ring"]}; '
            f'--veil:{m.get("veil", 0)}; --art-op:{m.get("art", .38)}; }}')


TOKENS = '''
* { box-sizing: border-box; margin: 0; padding: 0; }
html, body { width: WIDTHpx; height: HEIGHTpx; overflow: hidden; }
body { background: var(--base); color: #f4eee8; font-family: "Segoe UI Variable Text", "Segoe UI", sans-serif;
  font-size: 13.5px; line-height: 1.45; -webkit-font-smoothing: antialiased; }
img { display: block; }
.ic { flex: none; display: inline-block; vertical-align: middle; }
:root { --text:#f4eee8; --muted:rgba(244,238,232,.62); --faint:rgba(244,238,232,.40); --hair:rgba(244,238,232,.09);
  --hair2:rgba(244,238,232,.15); --ok:#93d6b0; --wait:#e6c47c; --bad:#f1907f; }
.serif { font-family: "Sitka Display", "Sitka Heading", Georgia, serif; }
.serif-text { font-family: "Sitka Text", "Sitka Small", Georgia, serif; }
.num { font-family: "Bahnschrift", "Segoe UI", sans-serif; font-variant-numeric: tabular-nums; }
.song { font-family: "Sitka Text", Georgia, serif; font-weight: 600; }
.alb { font-family: "Sitka Text", Georgia, serif; font-style: italic; }
.handle { font-weight: 600; color: var(--accent); }
.titlebar { position: relative; z-index: 5; height: 32px; display: flex; align-items: center; padding-left: 14px; font-size: 12px;
  color: var(--faint); background: rgba(var(--base-rgb), .55); }
.titlebar .caps { margin-left: auto; display: flex; height: 100%; }
.titlebar .caps span { width: 46px; display: grid; place-items: center; font-family: "Segoe Fluent Icons", "Segoe MDL2 Assets";
  font-size: 10px; color: var(--faint); }
.field { position: absolute; inset: 0; overflow: hidden; background: var(--base); }
.field-art { position: absolute; width: 130%; height: 130%; left: -15%; top: -15%; object-fit: cover;
  filter: blur(110px) saturate(1.3); opacity: var(--art-op, .38); }
.field::after { content: ''; position: absolute; inset: 0; background: rgba(var(--base-rgb), var(--veil, 0)); }
.field-glow { position: absolute; inset: 0; background:
  radial-gradient(40% 58% at var(--gx, 22%) var(--gy, 40%), rgba(var(--f1), .55), transparent 72%),
  radial-gradient(36% 46% at 76% 6%, rgba(var(--f2), .20), transparent 72%),
  radial-gradient(130% 100% at 40% 40%, transparent 52%, rgba(var(--base-rgb), .88) 100%); }
.field-grain { position: absolute; inset: 0; background-image: GRAIN; opacity: .05; mix-blend-mode: overlay; }
.rings { position: absolute; pointer-events: none; }
.dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; flex: none; }
.dot.ok { background: var(--ok); box-shadow: 0 0 0 3px rgba(147,214,176,.14); }
.dot.wait { background: var(--wait); } .dot.bad { background: var(--bad); box-shadow: 0 0 0 3px rgba(241,144,127,.16); }
.ibtn { width: 30px; height: 30px; border-radius: 8px; display: inline-grid; place-items: center; color: var(--muted);
  border: 1px solid var(--hair2); background: rgba(var(--base-rgb), .35); }
.primary { display: inline-grid; place-items: center; height: 36px; padding: 0 16px; border-radius: 10px; font-weight: 600;
  color: rgb(var(--base-rgb)); background: linear-gradient(115deg, var(--accent), var(--hi)); }
.kbd { font-size: 11px; color: var(--faint); border: 1px solid var(--hair2); border-radius: 5px; padding: 1px 6px; }
.track { height: 3px; border-radius: 2px; background: rgba(244,238,232,.14); overflow: hidden; }
.track i { display: block; height: 100%; width: 39%; border-radius: 2px; background: linear-gradient(90deg, var(--accent), var(--hi)); }
.ptimes { display: flex; justify-content: space-between; align-items: center; margin-top: 9px; font-size: 13px; color: var(--muted); }
'''


def caption_bar(label='Spindle'):
    return (f'<div class="titlebar"><span>{label}</span><div class="caps">'
            '<span>&#xE921;</span><span>&#xE922;</span><span>&#xE8BB;</span></div></div>')


def field(cover_name, prefix='../'):
    return (f'<div class="field"><img class="field-art" src="{cv(cover_name, prefix)}" alt="">'
            '<div class="field-glow"></div><div class="field-grain"></div></div>')


def rings(cx, cy, r0=230, step=54, count=9, size=None, alpha=.17):
    size = size or int((r0 + step * count) * 2 + 20)
    half = size / 2
    circles = ''.join(
        f'<circle cx="{half}" cy="{half}" r="{r0 + i * step}" fill="none" '
        f'stroke="rgba(var(--ring),{max(alpha - i * alpha / (count + 1), .018):.3f})" stroke-width="1"/>'
        for i in range(count))
    return (f'<svg class="rings" width="{size}" height="{size}" style="left:{cx - half}px;top:{cy - half}px">'
            f'{circles}</svg>')


def page(name, w, h, mood, css, body, title):
    style = TOKENS.replace('WIDTH', str(w)).replace('HEIGHT', str(h)).replace('GRAIN', GRAIN)
    html = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<title>{title}</title><style>{vars_css(MOODS[mood])}{style}{css}</style></head><body>'
            + SPRITE + EXTRA + body + '</body></html>')
    (OUT / f'{name}.html').write_text(html, encoding='utf-8')


def who_line(item):
    return 'you' if not item.get('who') else '@' + item['who']


# ======================================================================= dashboard

DASH_CSS = '''
.app { position: absolute; inset: 32px 0 0 0; }
.rail { position: absolute; left: 0; top: 0; bottom: 0; width: 64px; display: flex; flex-direction: column; align-items: center;
  padding: 16px 0 14px; gap: 2px; background: rgba(var(--base-rgb), .38); border-right: 1px solid var(--hair); }
.rail .mark { font-family: "Sitka Display", Georgia, serif; font-style: italic; font-size: 22px; margin-bottom: 14px;
  background: linear-gradient(120deg, #f2b58c, #b9a5ef); -webkit-background-clip: text; color: transparent; }
.rail a { position: relative; width: 52px; padding: 8px 0 6px; border-radius: 10px; display: flex; flex-direction: column;
  align-items: center; gap: 3px; color: var(--faint); font-size: 10.5px; }
.rail a.on { color: var(--text); }
.rail a.on::before { content: ''; position: absolute; left: -6px; top: 10px; bottom: 10px; width: 2px; border-radius: 2px;
  background: var(--accent); }
.rail .grow { flex: 1; }
.main { position: absolute; left: 64px; right: 0; top: 0; bottom: 0; }
.top { position: absolute; left: 44px; right: 40px; top: 22px; display: flex; align-items: center; }
.cmd { width: 400px; height: 38px; border-radius: 11px; display: flex; align-items: center; gap: 10px; padding: 0 12px;
  background: rgba(var(--base-rgb), .38); border: 1px solid var(--hair2); color: var(--faint); font-size: 13px; }
.cmd .kbd { margin-left: auto; }
.signal { margin-left: auto; display: flex; gap: 22px; font-size: 12.8px; color: var(--muted); }
.signal span { display: flex; align-items: center; gap: 8px; }
.signal .attn { color: #f6b3a8; text-decoration: underline; text-decoration-color: rgba(241,144,127,.4); text-underline-offset: 4px; }
.art { position: absolute; left: 60px; top: 104px; width: 392px; height: 392px; border-radius: 16px; overflow: hidden;
  box-shadow: 0 40px 90px -30px rgba(0,0,0,.85), 0 0 0 1px rgba(255,255,255,.07); }
.art img { width: 100%; height: 100%; }
.meta { position: absolute; left: 496px; top: 110px; width: 420px; }
.meta h1 { font-family: "Sitka Display", Georgia, serif; font-weight: 600; font-size: 64px; line-height: .98;
  letter-spacing: -.8px; text-wrap: balance; }
.meta .artist { font-family: "Segoe UI Variable Display", "Segoe UI"; font-size: 22px; margin-top: 16px; }
.meta .album { font-size: 17px; color: var(--muted); margin-top: 2px; }
.attrib { display: flex; align-items: center; gap: 12px; margin-top: 26px; }
.ring2 { width: 38px; height: 38px; border-radius: 50%; padding: 1.5px; background: linear-gradient(135deg, var(--accent), var(--hi)); flex: none; }
.ring2 b { display: grid; place-items: center; width: 100%; height: 100%; border-radius: 50%; background: rgb(var(--base-rgb));
  font-size: 13px; font-weight: 600; }
.ring2.you { background: var(--hair2); }
.attrib .l1 { font-size: 15.5px; } .attrib .l1 em { font-family: "Sitka Text", Georgia, serif; color: var(--muted); }
.attrib .l2 { font-size: 12.5px; color: var(--faint); }
.prog { position: absolute; left: 496px; top: 448px; width: 420px; }
.track { height: 3px; border-radius: 2px; background: rgba(244,238,232,.14); overflow: hidden; }
.track i { display: block; height: 100%; width: 39%; border-radius: 2px; background: linear-gradient(90deg, var(--accent), var(--hi)); }
.ptimes { display: flex; justify-content: space-between; align-items: center; margin-top: 9px; font-size: 13px; color: var(--muted); }
.ptimes .mc { display: flex; align-items: center; gap: 6px; font-family: "Segoe UI Variable Text"; font-size: 12px; color: var(--faint); }
.thread { position: absolute; left: 968px; right: 40px; top: 96px; bottom: 26px; }
.thread h2 { font-family: "Segoe UI Variable Display"; font-size: 17px; font-weight: 600; }
.thread .sum { font-size: 12.5px; color: var(--faint); margin-top: 2px; }
.spine { position: absolute; left: 7px; top: 82px; height: 368px; width: 1px;
  background: linear-gradient(to bottom, var(--accent), rgba(var(--ring), .35) 30%, rgba(244,238,232,.12)); }
.items { position: relative; margin-top: 20px; }
.it { position: relative; display: grid; grid-template-columns: 16px 46px 1fr auto; gap: 14px; align-items: center;
  padding: 10px 10px 10px 0; border-radius: 12px; }
.it + .it { margin-top: 4px; }
.it.hover { background: rgba(var(--base-rgb), .45); box-shadow: inset 0 0 0 1px var(--hair); }
.node { width: 15px; height: 15px; border-radius: 50%; border: 1.5px solid rgba(244,238,232,.42); background: rgb(var(--base-rgb)); }
.node.next { border-color: var(--ok); background: var(--ok); box-shadow: 0 0 0 4px rgba(147,214,176,.15); }
.node.bad { border-radius: 3px; transform: rotate(45deg) scale(.82); border-color: var(--bad); background: rgba(241,144,127,.25); }
.it img { width: 46px; height: 46px; border-radius: 7px; }
.it .t { font-family: "Sitka Text", Georgia, serif; font-weight: 600; font-size: 15px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.it .a { font-size: 12.5px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.it .s { font-size: 12px; margin-top: 2px; } .s.ok { color: var(--ok); } .s.line { color: var(--faint); } .s.bad { color: #f6b3a8; }
.it .len { font-size: 12.5px; color: var(--faint); align-self: start; padding-top: 4px; }
.it .acts { display: flex; gap: 4px; }
.earlier { margin-top: 26px; opacity: .55; }
.earlier h3 { font-size: 12.5px; font-weight: 600; color: var(--faint); margin: 0 0 6px 30px; }
.earlier .it img { width: 36px; height: 36px; border-radius: 5px; filter: saturate(.7); }
.ribbon { position: absolute; left: 44px; top: 556px; width: 880px; bottom: 26px; border-top: 1px solid var(--hair);
  display: grid; grid-template-columns: 1fr 250px; gap: 36px; padding-top: 18px; }
.ribbon h2 { font-family: "Segoe UI Variable Display"; font-size: 15px; font-weight: 600; margin-bottom: 8px; }
.ev { display: grid; grid-template-columns: 44px 18px 1fr; gap: 8px; padding: 6px 0; font-size: 13px; color: rgba(244,238,232,.85); }
.ev .tm { color: var(--faint); font-size: 12.5px; }
.ev .ic { color: var(--faint); margin-top: 2px; } .ev.ok .ic { color: var(--ok); } .ev.bad .ic { color: var(--bad); }
.ev.now .ic { color: var(--accent); }
.tonight .n { display: flex; align-items: baseline; gap: 10px; padding: 5px 0; }
.tonight .n b { font-family: "Bahnschrift"; font-weight: 600; font-size: 28px; line-height: 1; min-width: 40px; }
.tonight .n span { font-size: 12.8px; color: var(--muted); }
'''


def dash_rail(active='now'):
    items = [('now', 'Now'), ('studio', 'Studio'), ('activity', 'Activity'), ('stats', 'Stats')]
    links = ''.join(f'<a class="{"on" if k == active else ""}">{icon(k, 19)}<span>{lbl}</span></a>' for k, lbl in items)
    return (f'<nav class="rail"><span class="mark">S</span>{links}<div class="grow"></div>'
            f'<a>{icon("listen", 19)}<span>Listen</span></a><a>{icon("compact", 19)}<span>Mini</span></a>'
            f'<a>{icon("settings", 19)}<span>Settings</span></a></nav>')


def thread_items():
    out = ''
    first_line = True
    for q in QUEUE:
        if q['group'] == 'apple':
            node, state, scls = 'next', 'Next in Apple Music, confirmed', 'ok'
        elif q['group'] == 'line':
            node, scls = '', 'line'
            state = 'In line, goes in when Paper Comets starts' if first_line else 'In line'
            first_line = False
        else:
            node, state, scls = 'bad', 'Needs a look: no exact match in Apple Music', 'bad'
        hover = q['title'] == 'Velvet Interstate'
        tail = (f'<div class="acts"><span class="ibtn" title="Open in Apple Music">{icon("open", 14)}</span>'
                f'<span class="ibtn" title="Mark played">{icon("check", 14)}</span>'
                f'<span class="ibtn" title="Remove from Spindle">{icon("x", 14)}</span></div>' if hover else
                f'<span class="len num">{q["length"]}</span>')
        out += (f'<div class="it{" hover" if hover else ""}"><i class="node {node}"></i><img src="{cv(q["cover"])}" alt="">'
                f'<div style="min-width:0"><div class="t">{q["title"]}</div>'
                f'<div class="a">{q["artist"]} for <span class="handle">{who_line(q)}</span></div>'
                f'<div class="s {scls}">{state}</div></div>{tail}</div>')
    return out


def dashboard(mood):
    m = MOODS[mood]
    now = m['now']
    if now['who']:
        attrib = (f'<div class="attrib"><span class="ring2"><b>{now["who"][0].upper()}</b></span><div>'
                  f'<div class="l1"><em>requested by</em> <span class="handle">@{now["who"]}</span></div>'
                  f'<div class="l2">In Twitch chat, {now["ago"]}</div></div></div>')
    else:
        attrib = ('<div class="attrib"><span class="ring2 you"><b>&#9835;</b></span><div>'
                  '<div class="l1"><em>picked by you</em> in Apple Music</div>'
                  '<div class="l2">Not a viewer request</div></div></div>')
    prev = PREVIOUS['oceanic' if mood == 'oceanic' else 'other']
    earlier = ''.join(
        f'<div class="it"><i class="node" style="opacity:0"></i><img src="{cv(e["cover"])}" alt=""><div style="min-width:0">'
        f'<div class="t" style="font-size:13.5px">{e["title"]}</div><div class="a">Played at {e["when"]} '
        + (f'for <span class="handle" style="color:inherit">@{e["who"]}</span>' if e['who'] else 'from your own picks')
        + '</div></div><span></span></div>' for e in [prev] + EARLIER)
    started = (f'<span class="song">{now["title"]}</span> started playing for <span class="handle">@{now["who"]}</span>.'
               if now['who'] else f'<span class="song">{now["title"]}</span> started playing. You picked it in Apple Music.')
    body = f'''{caption_bar()}<div class="app">{field(now['cover'])}{rings(64 + 60 + 196, 104 + 196)}
{dash_rail()}<main class="main">
<div class="top"><div class="cmd">{icon('search', 16)}Request a song or type a command<span class="kbd">Ctrl K</span></div>
  <div class="signal"><span><i class="dot ok"></i>Twitch chat connected</span><span><i class="dot ok"></i>Apple Music ready</span>
  <span><i class="dot ok"></i>Background delivery on</span><span class="attn"><i class="dot bad"></i>1 needs a look</span></div></div>
<div class="art"><img src="{cv(now['cover'])}" alt="Album artwork"></div>
<div class="meta"><h1>{now['title']}</h1><div class="artist">{now['artist']}</div><div class="album alb">{now['album']}</div>{attrib}</div>
<div class="prog"><div class="track"><i></i></div><div class="ptimes num"><span>1:27</span>
  <span class="mc">{icon('motion', 14)}Animated cover</span><span>&minus;2:15</span></div></div>
<section class="thread"><h2>Up next</h2><div class="sum">1 next in Apple Music, 3 in Spindle's line, 1 needs a look</div>
  <div class="spine"></div><div class="items">{thread_items()}</div>
  <div class="earlier"><h3>Earlier tonight</h3>{earlier}</div></section>
<section class="ribbon"><div><h2>Activity</h2>
  <div class="ev ok"><span class="tm num">21:14</span>{icon('check', 15)}<span><span class="song">Paper Comets</span> is next in Apple Music. Play Next was confirmed.</span></div>
  <div class="ev"><span class="tm num">21:13</span>{icon('chat', 15)}<span><span class="handle">@lofi_luna</span> requested <span class="song">Paper Comets</span> by Juniper Vale.</span></div>
  <div class="ev now"><span class="tm num">21:09</span>{icon('now', 15)}<span>{started}</span></div>
  <div class="ev bad"><span class="tm num">21:06</span>{icon('retry', 15)}<span><span class="song">Undertow (Live)</span> has no exact match in Apple Music search, so nothing was added.</span></div></div>
  <div class="tonight"><h2>Tonight</h2><div class="n"><b>12</b><span>songs delivered and confirmed</span></div>
  <div class="n"><b>9</b><span>viewers requested songs</span></div><div class="n"><b>41</b><span>minutes since chat connected</span></div></div>
</section></main></div>'''
    page(f'dashboard-{mood}', 1440, 900, mood, DASH_CSS, body, f'Resonance dashboard, {mood} (mockup)')


# ========================================================================= studio

STUDIO_CSS = DASH_CSS + '''
.field-art { opacity: .2; } .field-glow { opacity: .55; }
.shead { position: absolute; left: 44px; right: 40px; top: 18px; height: 64px; display: flex; align-items: center; gap: 16px; }
.shead img { width: 52px; height: 52px; border-radius: 9px; box-shadow: 0 0 0 1px rgba(255,255,255,.08); }
.shead .t { font-family: "Sitka Text", Georgia, serif; font-weight: 600; font-size: 17px; }
.shead .a { font-size: 12.8px; color: var(--muted); }
.shead .mini-track { width: 220px; margin-left: 18px; }
.shead .signal { font-size: 12.5px; }
.tabs { position: absolute; left: 44px; top: 96px; display: flex; gap: 4px; }
.tabs span { padding: 7px 13px; border-radius: 9px; font-size: 13px; color: var(--muted); display: flex; gap: 8px; align-items: center; }
.tabs span.on { color: var(--text); background: rgba(var(--base-rgb), .55); box-shadow: inset 0 0 0 1px var(--hair2); }
.tabs .c { font-family: "Bahnschrift"; font-size: 12px; color: var(--faint); }
.tabs .on .c { color: var(--accent); }
.find { position: absolute; left: 616px; top: 94px; width: 260px; height: 34px; border-radius: 9px; border: 1px solid var(--hair2);
  background: rgba(var(--base-rgb), .4); display: flex; align-items: center; gap: 8px; padding: 0 10px; color: var(--faint); font-size: 12.8px; }
.table { position: absolute; left: 44px; top: 144px; width: 832px; }
.th, .tr { display: grid; grid-template-columns: 22px 40px 1fr 128px 54px 214px; gap: 12px; align-items: center; }
.th { font-family: "Bahnschrift SemiCondensed", "Bahnschrift"; font-size: 12px; color: var(--faint); padding: 0 10px 8px; border-bottom: 1px solid var(--hair); }
.tr { padding: 8px 10px; border-bottom: 1px solid var(--hair); }
.tr.sel { background: rgba(var(--f1), .16); box-shadow: inset 2px 0 0 var(--accent); }
.tr .pos { font-family: "Bahnschrift"; color: var(--faint); font-size: 12.5px; }
.tr img { width: 40px; height: 40px; border-radius: 6px; }
.tr .t { font-family: "Sitka Text", Georgia, serif; font-weight: 600; font-size: 14.5px; }
.tr .a { font-size: 12.5px; color: var(--muted); }
.tr .who { font-size: 12.8px; } .tr .len { font-size: 12.8px; color: var(--muted); }
.st { display: flex; align-items: center; gap: 8px; font-size: 12.5px; }
.st.ok { color: var(--ok); } .st.line { color: var(--muted); } .st.bad { color: #f6b3a8; }
.insp { position: absolute; left: 900px; top: 96px; width: 436px; bottom: 26px; border-radius: 16px;
  background: rgba(var(--base-rgb), .52); box-shadow: inset 0 0 0 1px var(--hair), 0 30px 70px -40px rgba(0,0,0,.8);
  padding: 20px 22px; display: grid; grid-template-rows: auto auto 1fr auto; gap: 16px; }
.ihead { display: grid; grid-template-columns: 96px 1fr; gap: 16px; }
.ihead img { width: 96px; height: 96px; border-radius: 10px; }
.ihead .t { font-family: "Sitka Display", Georgia, serif; font-weight: 600; font-size: 26px; line-height: 1.05; }
.ihead .a { font-size: 14px; margin-top: 4px; } .ihead .al { font-size: 13px; color: var(--muted); }
.ihead .req { font-size: 12.8px; color: var(--muted); margin-top: 8px; }
.cmdline { font-size: 12.5px; color: var(--muted); padding: 9px 11px; border-radius: 9px; background: rgba(0,0,0,.22); }
.cmdline b { color: var(--text); font-weight: 600; }
.journey h3, .side h3 { font-size: 13px; font-weight: 600; margin-bottom: 8px; }
.step { display: grid; grid-template-columns: 18px 1fr auto; gap: 10px; align-items: start; padding: 6px 0; font-size: 13px; position: relative; }
.step .k { width: 11px; height: 11px; border-radius: 50%; margin-top: 4px; border: 1.5px solid rgba(244,238,232,.35); }
.step.done .k { background: var(--ok); border-color: var(--ok); }
.step.cur .k { border-color: var(--accent); background: rgba(var(--f1), .5); box-shadow: 0 0 0 4px rgba(var(--f1), .22); }
.step .tm { font-family: "Bahnschrift"; font-size: 12px; color: var(--faint); }
.step .sub { font-size: 12px; color: var(--faint); }
.step.todo { color: var(--faint); }
.iacts { display: flex; gap: 8px; flex-wrap: wrap; }
.btn2 { display: inline-flex; align-items: center; gap: 7px; height: 34px; padding: 0 12px; border-radius: 9px; font-size: 13px;
  border: 1px solid var(--hair2); color: var(--text); background: rgba(var(--base-rgb), .3); }
.inote { font-size: 12px; color: var(--faint); }
.band { position: absolute; left: 44px; width: 832px; top: 560px; bottom: 26px; display: grid; grid-template-columns: 1fr 1fr; gap: 28px;
  border-top: 1px solid var(--hair); padding-top: 16px; }
.band h3 { font-size: 13px; font-weight: 600; margin-bottom: 8px; display: flex; justify-content: space-between; }
.band h3 span { font-weight: 400; color: var(--faint); font-size: 12px; }
.chat { display: grid; grid-template-columns: 42px 1fr; gap: 2px 10px; padding: 6px 0; font-size: 12.8px; border-bottom: 1px solid var(--hair); }
.chat .tm { font-family: "Bahnschrift"; color: var(--faint); font-size: 12px; }
.chat .m { color: var(--muted); } .chat .o { grid-column: 2; font-size: 12px; }
.o.ok { color: var(--ok); } .o.line { color: var(--faint); } .o.bad { color: #f6b3a8; }
.dstep { display: grid; grid-template-columns: 14px 1fr auto; gap: 9px; align-items: center; font-size: 12.8px; padding: 3px 0; }
.dstep i { width: 8px; height: 8px; border-radius: 50%; background: var(--ok); }
.dstep .tm { font-family: "Bahnschrift"; font-size: 12px; color: var(--faint); }
.rules { margin-top: 12px; display: grid; grid-template-columns: 1fr auto; gap: 5px 12px; font-size: 12.8px; }
.rules .k { color: var(--muted); }
.links { display: flex; gap: 8px; margin-top: 12px; }
'''


def studio():
    m = MOODS['oceanic']
    now = m['now']
    tabs = ('<div class="tabs"><span class="on">Up next <span class="c">5</span></span><span>Needs a look <span class="c">1</span></span>'
            '<span>Played <span class="c">12</span></span><span>Removed <span class="c">2</span></span><span>Chat <span class="c">31</span></span></div>')
    rows = ''
    pos = 0
    for q in QUEUE:
        pos += 1
        if q['group'] == 'apple':
            st, cls = f'{icon("check", 14)}Next in Apple Music', 'ok'
        elif q['group'] == 'line':
            st, cls = ('Waits for Paper Comets to start' if q['title'] == 'Velvet Interstate' else 'In Spindle\'s line'), 'line'
        else:
            st, cls = f'{icon("retry", 14)}No exact match in Apple Music', 'bad'
        rows += (f'<div class="tr{" sel" if q["title"] == "Velvet Interstate" else ""}"><span class="pos">{pos}</span>'
                 f'<img src="{cv(q["cover"])}" alt=""><div style="min-width:0"><div class="t">{q["title"]}</div>'
                 f'<div class="a">{q["artist"]}</div></div><div class="who"><span class="handle">{who_line(q)}</span></div>'
                 f'<div class="len num">{q["length"]}</div><div class="st {cls}">{st}</div></div>')
    sel = QUEUE[1]
    body = f'''{caption_bar()}<div class="app">{field(now['cover'])}{dash_rail('studio')}<main class="main">
<div class="shead"><img src="{cv(now['cover'])}" alt=""><div><div class="t">{now['title']}</div>
  <div class="a">{now['artist']} for <span class="handle">@{now['who']}</span></div></div>
  <div class="mini-track"><div class="track"><i></i></div></div><span class="num" style="font-size:12.5px;color:var(--faint)">1:27 / 3:42</span>
  <div class="signal"><span><i class="dot ok"></i>Twitch chat connected</span><span><i class="dot ok"></i>Background delivery on</span>
  <span><i class="dot ok"></i>Requests open</span></div></div>
{tabs}<div class="find">{icon('search', 15)}Find a request or a viewer</div>
<div class="table"><div class="th"><span>#</span><span></span><span>Song</span><span>Requested by</span><span>Length</span><span>Status</span></div>{rows}
  <div style="padding:12px 10px;font-size:12.5px;color:var(--faint)">Spindle places one request at a time with Play Next, so songs play in this order right after the current one.</div></div>
<section class="band"><div><h3>Live chat <span>last 20 minutes</span></h3>
  <div class="chat"><span class="tm">21:13</span><span><span class="handle">@lofi_luna</span> <span class="m">!sr paper comets juniper vale</span></span><span class="o ok">Next in Apple Music</span></div>
  <div class="chat"><span class="tm">21:12</span><span><span class="handle">@tank_mom</span> <span class="m">!sr velvet interstate night ferries</span></span><span class="o line">In Spindle's line, position 2</span></div>
  <div class="chat"><span class="tm">21:06</span><span><span class="handle">@driftwood_k</span> <span class="m">!sr undertow live mara lindqvist</span></span><span class="o bad">No exact match in Apple Music</span></div>
  <div class="chat"><span class="tm">20:58</span><span><span class="handle">@mossy_rae</span> <span class="m">!sr cherry static</span></span><span class="o line">Declined: longer than the 12-minute limit</span></div></div>
<div><h3>Delivery <span>background, Play Next one at a time</span></h3>
  <div class="dstep"><i></i><span>Read Playing Next</span><span class="tm">21:14:02</span></div>
  <div class="dstep"><i></i><span>Found the explicit version in search</span><span class="tm">21:14:05</span></div>
  <div class="dstep"><i></i><span>Sent Play Next</span><span class="tm">21:14:07</span></div>
  <div class="dstep"><i></i><span>Confirmed at the top of Playing Next</span><span class="tm">21:14:10</span></div>
  <div class="rules"><span class="k">Requests in chat</span><span>Open</span><span class="k">Per viewer</span><span>2 waiting</span>
    <span class="k">Cooldown</span><span>90 seconds</span><span class="k">Longest song</span><span>12 minutes</span></div>
  <div class="links"><span class="btn2" style="height:30px;font-size:12.5px">Inspect Apple Music</span><span class="btn2" style="height:30px;font-size:12.5px">Open attempt records</span></div></div></section>
<aside class="insp">
  <div class="ihead"><img src="{cv(sel['cover'])}" alt=""><div><div class="t">{sel['title']}</div><div class="a">{sel['artist']}</div>
    <div class="al alb">Coastline Motels</div><div class="req">Requested by <span class="handle">@{sel['who']}</span> at <span class="num">21:12</span></div></div></div>
  <div class="cmdline">Chat message <b>!sr velvet interstate night ferries</b></div>
  <div class="journey"><h3>Request journey</h3>
    <div class="step done"><i class="k"></i><div>Received in Twitch chat</div><span class="tm">21:12:04</span></div>
    <div class="step done"><i class="k"></i><div>Matched in Apple's catalog<div class="sub">Explicit version preferred, exact title and artist</div></div><span class="tm">21:12:05</span></div>
    <div class="step cur"><i class="k"></i><div>Waiting in Spindle's line, position 2<div class="sub">Goes in when Paper Comets starts playing</div></div><span class="tm">now</span></div>
    <div class="step todo"><i class="k"></i><div>Placed with Play Next and confirmed in Playing Next</div><span></span></div>
    <div class="step todo"><i class="k"></i><div>Played</div><span></span></div></div>
  <div><div class="iacts"><span class="btn2">{icon('open', 15)}Open in Apple Music</span><span class="btn2">{icon('check', 15)}Mark played</span>
    <span class="btn2">{icon('x', 15)}Remove from Spindle</span></div>
    <div class="inote" style="margin-top:10px">Removing it here doesn't touch Apple Music. It hasn't been sent there yet.</div></div>
</aside></main></div>'''
    page('studio', 1440, 900, 'oceanic', STUDIO_CSS, body, 'Studio (mockup)')


# ======================================================================= immersive

IMM_CSS = '''
.field-art { opacity: .55; filter: blur(120px) saturate(1.35); }
.field-glow { --gx: 30%; --gy: 50%; }
.stage { position: absolute; inset: 32px 0 0 0; }
.big { position: absolute; left: 230px; top: 168px; width: 680px; height: 680px; border-radius: 20px; overflow: hidden;
  box-shadow: 0 70px 140px -40px rgba(0,0,0,.9), 0 0 0 1px rgba(255,255,255,.08); }
.big img { width: 100%; height: 100%; }
.imeta { position: absolute; left: 1000px; top: 300px; width: 780px; }
.imeta h1 { font-family: "Sitka Display", Georgia, serif; font-weight: 600; font-size: 104px; line-height: .96; letter-spacing: -1.5px; }
.imeta .artist { font-family: "Segoe UI Variable Display"; font-size: 34px; margin-top: 26px; }
.imeta .album { font-size: 25px; color: var(--muted); margin-top: 4px; }
.imeta .attr { margin-top: 40px; font-size: 19px; } .imeta .attr em { font-family: "Sitka Text", Georgia, serif; color: var(--muted); }
.imeta .prog2 { margin-top: 56px; width: 640px; }
.imeta .track { height: 4px; } .imeta .ptimes { font-size: 16px; margin-top: 12px; }
.quiet { position: absolute; top: 30px; right: 44px; display: flex; gap: 22px; font-size: 13px; color: var(--faint); transition: opacity .3s; }
.quiet span { display: flex; align-items: center; gap: 8px; }
.ctl { position: absolute; top: 24px; left: 40px; display: flex; gap: 10px; }
.ghost { display: inline-flex; align-items: center; gap: 8px; height: 38px; padding: 0 14px 0 11px; border-radius: 11px; font-size: 13.5px;
  color: var(--text); background: rgba(var(--base-rgb), .4); box-shadow: inset 0 0 0 1px var(--hair2); }
.next { position: absolute; right: 44px; bottom: 40px; display: flex; align-items: center; gap: 14px; }
.next img { width: 58px; height: 58px; border-radius: 9px; box-shadow: 0 0 0 1px rgba(255,255,255,.08); }
.next .l { font-size: 12.5px; color: var(--faint); } .next .t { font-family: "Sitka Text", Georgia, serif; font-weight: 600; font-size: 17px; }
.next .a { font-size: 13px; color: var(--muted); }
body.idle .ctl { opacity: 0; } body.idle .quiet { opacity: .7; }
.hint { position: absolute; left: 50%; bottom: 40px; transform: translateX(-50%); font-size: 12.5px; color: var(--faint); }
'''


def immersive(controls):
    now = MOODS['oceanic']['now']
    nxt = QUEUE[0]
    ctl = (f'<div class="ctl"><span class="ghost">{icon("back", 16)}Dashboard<span class="kbd">Esc</span></span>'
           f'<span class="ghost">{icon("expand", 15)}Full screen<span class="kbd">F11</span></span>'
           f'<span class="ghost">{icon("pin", 15)}Keep on top</span></div>')
    hint = '<div class="hint">Move the mouse to show controls</div>' if not controls else ''
    body = f'''{caption_bar()}<div class="stage">{field(now['cover'])}{rings(230 + 340, 168 + 340, r0=410, step=70, count=9, alpha=.15)}
{ctl}<div class="quiet"><span><i class="dot ok"></i>Twitch chat connected</span><span><i class="dot ok"></i>Background delivery on</span></div>
<div class="big"><img src="{cv(now['cover'])}" alt="Album artwork"></div>
<div class="imeta"><h1>{now['title']}</h1><div class="artist">{now['artist']}</div><div class="album alb">{now['album']}</div>
  <div class="attr"><em>requested by</em> <span class="handle">@{now['who']}</span></div>
  <div class="prog2"><div class="track"><i></i></div><div class="ptimes num"><span>1:27</span><span>&minus;2:15</span></div></div></div>
<div class="next"><img src="{cv(nxt['cover'])}" alt=""><div><div class="l">Up next for <span class="handle">@{nxt['who']}</span></div>
  <div class="t">{nxt['title']}</div><div class="a">{nxt['artist']}</div></div></div>{hint}</div>'''
    name = 'immersive-controls' if controls else 'immersive'
    body_cls = '' if controls else 'idle'
    page(name, 1920, 1080, 'oceanic', IMM_CSS, body.replace('', '', 0), f'Immersive listening{" with controls" if controls else ""} (mockup)')
    path = OUT / f'{name}.html'
    path.write_text(path.read_text(encoding='utf-8').replace('<body>', f'<body class="{body_cls}">', 1), encoding='utf-8')


# ========================================================================== mini

MINI_CSS = '''
body { border-radius: 14px; }
.win { position: absolute; inset: 0; border-radius: 14px; overflow: hidden; box-shadow: inset 0 0 0 1px rgba(255,255,255,.08); }
.field-art { opacity: .5; } .field-glow { --gx: 50%; --gy: 30%; }
.bar { position: absolute; top: 10px; left: 12px; right: 10px; display: flex; align-items: center; gap: 6px; z-index: 2; }
.bar .mark { font-family: "Sitka Display", Georgia, serif; font-style: italic; font-size: 15px;
  background: linear-gradient(120deg, #f2b58c, #b9a5ef); -webkit-background-clip: text; color: transparent; }
.bar .sp { flex: 1; }
.mb { width: 26px; height: 26px; border-radius: 7px; display: grid; place-items: center; color: var(--muted); }
.mb.on { color: var(--accent); background: rgba(var(--base-rgb), .45); }
.cover { position: absolute; left: 28px; top: 42px; width: 264px; height: 264px; border-radius: 12px; overflow: hidden;
  box-shadow: 0 30px 60px -25px rgba(0,0,0,.85), 0 0 0 1px rgba(255,255,255,.08); }
.cover img { width: 100%; height: 100%; }
.mt { position: absolute; left: 22px; right: 22px; top: 318px; }
.mt .t { font-family: "Sitka Display", Georgia, serif; font-weight: 600; font-size: 22px; line-height: 1.1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.mt .a { font-size: 13px; color: var(--muted); margin-top: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.mt .track { margin-top: 10px; height: 3px; }
.mt .ptimes { font-size: 11.5px; margin-top: 5px; }
.mn { position: absolute; left: 12px; right: 12px; bottom: 12px; display: grid; grid-template-columns: 34px 1fr auto; gap: 10px;
  align-items: center; padding: 8px; border-radius: 10px; background: rgba(var(--base-rgb), .5); box-shadow: inset 0 0 0 1px var(--hair); }
.mn img { width: 34px; height: 34px; border-radius: 5px; }
.mn .l { font-size: 10.5px; color: var(--faint); } .mn .t { font-family: "Sitka Text", Georgia, serif; font-weight: 600; font-size: 13px; }
.mn .st { display: flex; gap: 6px; }
'''


def mini():
    now = MOODS['oceanic']['now']
    nxt = QUEUE[0]
    body = f'''<div class="win">{field(now['cover'])}
<div class="bar"><span class="mark">Spindle</span><span class="sp"></span><span class="mb on" title="Keep on top">{icon('pin', 15)}</span>
  <span class="mb" title="Open dashboard">{icon('expand', 14)}</span><span class="mb" title="Close">{icon('close', 15)}</span></div>
<div class="cover"><img src="{cv(now['cover'])}" alt="Album artwork"></div>
<div class="mt"><div class="t">{now['title']}</div><div class="a">{now['artist']} for <span class="handle">@{now['who']}</span></div>
  <div class="track"><i></i></div><div class="ptimes num"><span>1:27</span><span>&minus;2:15</span></div></div>
<div class="mn"><img src="{cv(nxt['cover'])}" alt=""><div style="min-width:0"><div class="l">Next in Apple Music</div><div class="t">{nxt['title']}</div></div>
  <div class="st" title="Twitch chat connected. Background delivery on."><i class="dot ok"></i><i class="dot ok"></i></div></div></div>'''
    page('mini', 320, 480, 'oceanic', MINI_CSS, body, 'Mini player (mockup)')


# ========================================================================= micro

MICRO_CSS = '''
.win { position: absolute; inset: 0; border-radius: 14px; overflow: hidden; box-shadow: inset 0 0 0 1px rgba(255,255,255,.09); }
.field-art { opacity: .55; } .field-glow { --gx: 12%; --gy: 50%; }
.cv { position: absolute; left: 12px; top: 12px; width: 96px; height: 96px; border-radius: 10px; overflow: hidden;
  box-shadow: 0 0 0 1px rgba(255,255,255,.08); }
.cv img { width: 100%; height: 100%; }
.tx { position: absolute; left: 122px; right: 50px; top: 16px; }
.tx .t { font-family: "Sitka Display", Georgia, serif; font-weight: 600; font-size: 18.5px; line-height: 1.15; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.tx .a { font-size: 12.5px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.tx .n { font-size: 11.5px; color: var(--faint); margin-top: 8px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.tx .n .song { color: var(--muted); font-weight: 600; }
.side { position: absolute; right: 10px; top: 10px; bottom: 16px; display: flex; flex-direction: column; align-items: center; justify-content: space-between; }
.side .mb { width: 26px; height: 26px; border-radius: 7px; display: grid; place-items: center; color: var(--accent); background: rgba(var(--base-rgb), .45); }
.side .st { display: flex; flex-direction: column; gap: 6px; align-items: center; }
.pbar { position: absolute; left: 122px; right: 14px; bottom: 14px; height: 2px; border-radius: 2px; background: rgba(244,238,232,.14); overflow: hidden; }
.pbar i { display: block; height: 100%; width: 39%; background: linear-gradient(90deg, var(--accent), var(--hi)); }
'''


def micro():
    now = MOODS['oceanic']['now']
    nxt = QUEUE[0]
    body = f'''<div class="win">{field(now['cover'])}
<div class="cv"><img src="{cv(now['cover'])}" alt="Album artwork"></div>
<div class="tx"><div class="t">{now['title']}</div><div class="a">{now['artist']} for <span class="handle">@{now['who']}</span></div>
  <div class="n">Next: <span class="song">{nxt['title']}</span></div></div>
<div class="side"><span class="mb" title="Keep on top">{icon('pin', 14)}</span>
  <div class="st" title="Twitch chat connected. Background delivery on."><i class="dot ok"></i><i class="dot ok"></i></div></div>
<div class="pbar"><i></i></div></div>'''
    page('micro', 380, 120, 'oceanic', MICRO_CSS, body, 'Micro player (mockup)')


# ======================================================================= settings

SET_CSS = DASH_CSS + '''
.field-art { opacity: .16; } .field-glow { opacity: .4; }
.sw { position: absolute; left: 44px; right: 40px; top: 26px; bottom: 26px; display: grid; grid-template-columns: 220px 1fr; gap: 40px; }
.snav h1 { font-family: "Sitka Display", Georgia, serif; font-weight: 600; font-size: 30px; margin-bottom: 18px; }
.snav a { display: flex; align-items: center; gap: 10px; padding: 9px 12px; border-radius: 10px; color: var(--muted); font-size: 13.5px; }
.snav a.on { color: var(--text); background: rgba(var(--base-rgb), .55); box-shadow: inset 0 0 0 1px var(--hair2); }
.spane { max-width: 760px; }
.spane h2 { font-family: "Segoe UI Variable Display"; font-size: 22px; font-weight: 600; }
.spane .lead { color: var(--muted); margin-top: 4px; }
.grp { margin-top: 16px; border-radius: 14px; background: rgba(var(--base-rgb), .5); box-shadow: inset 0 0 0 1px var(--hair); }
.opt { display: grid; grid-template-columns: 1fr auto; gap: 18px; align-items: center; padding: 12px 18px; }
.opt + .opt { border-top: 1px solid var(--hair); }
.opt .n { font-weight: 600; } .opt .d { font-size: 12.8px; color: var(--muted); margin-top: 2px; max-width: 520px; }
.tog { width: 40px; height: 22px; border-radius: 11px; background: linear-gradient(115deg, var(--accent), var(--hi)); position: relative; }
.tog::after { content: ''; position: absolute; right: 3px; top: 3px; width: 16px; height: 16px; border-radius: 50%; background: rgb(var(--base-rgb)); }
.seg { display: flex; padding: 3px; border-radius: 10px; background: rgba(0,0,0,.25); box-shadow: inset 0 0 0 1px var(--hair); }
.seg span { padding: 6px 12px; border-radius: 8px; font-size: 12.8px; color: var(--muted); }
.seg span.on { background: rgba(var(--f1), .45); color: var(--text); box-shadow: inset 0 0 0 1px rgba(var(--ring), .35); }
.fixed { font-size: 12.8px; color: var(--faint); }
.privacy { margin-top: 16px; display: grid; grid-template-columns: 22px 1fr; gap: 12px; padding: 16px 18px; border-radius: 14px;
  background: rgba(var(--f2), .08); box-shadow: inset 0 0 0 1px rgba(var(--f2), .22); font-size: 13px; color: rgba(244,238,232,.86); }
.privacy .ic { color: var(--accent); margin-top: 2px; }
.cache { display: flex; align-items: center; gap: 12px; }
'''


def settings():
    now = MOODS['oceanic']['now']
    nav = ''.join(f'<a class="{"on" if k == "art" else ""}">{icon(i, 17)}{lbl}</a>' for k, i, lbl in [
        ('tw', 'chat', 'Twitch'), ('rules', 'queue', 'Request rules'), ('del', 'shield', 'Delivery'),
        ('art', 'motion', 'Appearance and artwork'), ('diag', 'folder', 'Diagnostics')])
    body = f'''{caption_bar()}<div class="app">{field(now['cover'])}{dash_rail('')}<main class="main"><div class="sw">
<div class="snav"><h1>Settings</h1>{nav}</div>
<div class="spane"><h2>Appearance and artwork</h2><p class="lead">How Spindle looks and how the current song's cover behaves.</p>
<div class="grp">
  <div class="opt"><div><div class="n">Animated artwork</div><div class="d">Plays the album's motion cover for the current song when Apple Music has one. Covers without motion stay still.</div></div><span class="tog"></span></div>
  <div class="opt"><div><div class="n">Motion quality</div><div class="d">Smart picks the smallest video that still looks sharp at the size it's shown, and skips motion on tiny covers.</div></div>
    <div class="seg"><span class="on">Smart</span><span>Balanced</span><span>Maximum</span></div></div>
  <div class="opt"><div><div class="n">When music is paused</div><div class="d">Freezing keeps the cover on its current frame instead of looping.</div></div>
    <div class="seg"><span class="on">Freeze</span><span>Keep looping</span></div></div>
  <div class="opt"><div><div class="n">When Spindle is minimized or hidden</div><div class="d">Video decoding stops until the window is visible again.</div></div><span class="fixed">Always paused</span></div>
  <div class="opt"><div><div class="n">Up next, history and activity covers</div><div class="d">Only the current song can move. Everything else shows its still cover.</div></div><span class="fixed">Always still</span></div>
</div>
<div class="grp">
  <div class="opt"><div><div class="n">Album atmosphere</div><div class="d">Colours from the current cover tint the background, rings, progress and highlights. Status colours never change.</div></div>
    <div class="seg"><span>Off</span><span class="on">Subtle</span><span>Rich</span></div></div>
  <div class="opt"><div><div class="n">Reduce motion</div><div class="d">Follows the Windows animation effects setting. When on, covers stay still and changes happen without movement.</div></div>
    <div class="seg"><span class="on">Follow Windows</span><span>On</span><span>Off</span></div></div>
</div>
<div class="privacy">{icon('shield', 17)}<div>To find motion covers, Spindle sends the current song's artist and album name to artwork.m8tec.top, an independent artwork
lookup service that isn't run by Apple or Spindle. Your Apple ID and listening history are never sent. Videos come from Apple's servers and are kept on this PC
so replays don't look anything up again. Turn off Animated artwork to stop these lookups.
<div class="cache" style="margin-top:12px"><span class="btn2" style="height:32px">Clear motion cache</span><span class="fixed">412 MB used by 23 albums</span></div></div></div>
</div></div></main></div>'''
    page('settings-artwork', 1440, 900, 'oceanic', SET_CSS + STUDIO_CSS.split('.btn2')[0] +
         '.btn2 { display: inline-flex; align-items: center; gap: 7px; height: 34px; padding: 0 12px; border-radius: 9px; font-size: 13px;'
         ' border: 1px solid var(--hair2); color: var(--text); background: rgba(var(--base-rgb), .3); }',
         body, 'Settings, appearance and artwork (mockup)')


if __name__ == '__main__':
    for mood in MOODS:
        dashboard(mood)
    studio()
    immersive(controls=False)
    immersive(controls=True)
    mini()
    micro()
    settings()
    print('v2 mockups written to', OUT)
