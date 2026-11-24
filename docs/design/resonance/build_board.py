"""Build index.html: one self-contained page to view all Spindle redesign concepts.

The PNG mockups are embedded as data URIs so the page opens anywhere (browser,
side panel, email) without the png/ folder. Run after build_mockups.py and the
screenshots: python build_board.py
"""
import base64
from pathlib import Path

HERE = Path(__file__).parent

SHOTS = [
    ('a-resonance-dashboard', 'A. Resonance', 'Recommended base',
     'The cover sets the room: a soft glow from its colours sits behind the hero, the title is set in an '
     'editorial serif, and everything else stays quiet. Up next separates songs already in Apple Music from '
     'requests waiting in Spindle\'s line and the one that needs a look.', '1440 × 900'),
    ('b-broadcast-studio-dashboard', 'B. Broadcast Studio', 'Alternative',
     'A graphite control room for busy streams: the live chat feed, now playing above a dense queue table, '
     'the steps of the last delivery, session numbers and your request rules, all on one surface.', '1440 × 900'),
    ('c-after-hours-dashboard', 'C. After Hours', 'Alternative',
     'A quiet listening room: warm charcoal, a framed cover, a hairline progress scale and status lights on '
     'a machined strip, with plenty of space around the music.', '1440 × 900'),
    ('a-resonance-immersive', 'Resonance, immersive listening', 'Second monitor',
     'A large cover beside the title for a second monitor, with requester attribution, progress, quiet '
     'status and a small static preview of the next song. Esc returns to the dashboard.', '1920 × 1080'),
    ('a-resonance-compact', 'Resonance, compact window', 'Small window',
     'The cover stays beside the song details even at 400 pixels wide, with the next song, connection and '
     'delivery status, and a request field.', '400 × 640'),
]


def data_uri(name):
    raw = (HERE / 'png' / f'{name}.png').read_bytes()
    return 'data:image/png;base64,' + base64.b64encode(raw).decode('ascii')


CSS = '''
:root { --bg:#110e18; --panel:#17131f; --line:rgba(243,237,231,.09); --text:#f3ede7; --muted:#a59eb4;
  --faint:#716a83; --apricot:#f2b58c; --lavender:#b9a5ef; }
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text);
  font: 15px/1.55 "Segoe UI Variable Text", "Segoe UI", system-ui, sans-serif; }
.page { max-width: 1240px; margin: 0 auto; padding: 48px 28px 80px; }
header h1 { font-family: "Sitka Display", Georgia, serif; font-weight: 600; font-size: 40px; line-height: 1.1;
  margin: 0; letter-spacing: -.3px; }
header p { color: var(--muted); max-width: 70ch; margin: 12px 0 0; }
.note { margin-top: 18px; padding: 12px 14px; border: 1px solid var(--line); border-radius: 12px; background: var(--panel);
  color: var(--muted); font-size: 13.5px; max-width: 78ch; }
nav { display: flex; flex-wrap: wrap; gap: 8px; margin: 28px 0 8px; }
nav a { color: var(--text); text-decoration: none; padding: 7px 12px; border-radius: 9px; border: 1px solid var(--line);
  font-size: 13.5px; }
nav a:hover, nav a:focus-visible { border-color: rgba(242,181,140,.6); outline: none; }
section { margin-top: 56px; scroll-margin-top: 24px; }
.head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px 14px; }
.head h2 { font-size: 22px; font-weight: 600; margin: 0; }
.tag { font-size: 13px; color: var(--apricot); }
.size { font-size: 13px; color: var(--faint); margin-left: auto; }
section p { color: var(--muted); max-width: 72ch; margin: 8px 0 16px; }
figure { margin: 0; }
.shot { display: block; border-radius: 12px; overflow: hidden; border: 1px solid var(--line);
  box-shadow: 0 24px 60px -24px rgba(0,0,0,.8); background: #0c0a11; }
.shot img { display: block; width: 100%; height: auto; }
.shot.narrow { max-width: 400px; }
.shot:focus-visible { outline: 2px solid var(--lavender); outline-offset: 3px; }
figcaption { font-size: 13px; color: var(--faint); margin-top: 8px; }
footer { margin-top: 64px; color: var(--faint); font-size: 13px; border-top: 1px solid var(--line); padding-top: 18px; }
'''


def main():
    nav = ''.join(f'<a href="#{n}">{t}</a>' for n, t, *_ in SHOTS)
    sections = ''
    for name, title, tag, text, size in SHOTS:
        narrow = ' narrow' if name.endswith('compact') else ''
        sections += (
            f'<section id="{name}"><div class="head"><h2>{title}</h2><span class="tag">{tag}</span>'
            f'<span class="size">{size} window</span></div><p>{text}</p>'
            f'<figure><a class="shot{narrow}" href="{name}.html" title="Open the live mockup page">'
            f'<img src="{data_uri(name)}" alt="{title} mockup"></a>'
            f'<figcaption>Select the image to open the live mockup page at its real size '
            f'(works when this file sits next to the mockup pages).</figcaption></figure></section>')
    html = f'''<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Spindle redesign concepts</title>
<style>{CSS}</style></head><body><div class="page">
<header><h1>Spindle redesign concepts</h1>
<p>Three directions for Spindle's main window, plus the immersive and compact views of the recommended one.
The recommendation is Resonance as the base, with Broadcast Studio's delivery clarity and After Hours' restraint.</p>
<div class="note">These are design mockups. Every track, artist, viewer and number is invented, and the album covers
are generated sample artwork, not real releases. Nothing here is the working app yet.</div></header>
<nav aria-label="Concepts">{nav}</nav>{sections}
<footer>Design notes and the implementation plan: docs/superpowers/specs/2026-11-24-resonance-design.md</footer>
</div></body></html>'''
    (HERE / 'index.html').write_text(html, encoding='utf-8')
    print('wrote', HERE / 'index.html', round(len(html) / 1e6, 2), 'MB')


if __name__ == '__main__':
    main()
