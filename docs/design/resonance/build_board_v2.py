"""Build v2/index.html: one self-contained page presenting the refined Spindle package.

Images are embedded as data URIs and the motion prototype is embedded with
iframe srcdoc, so the single file works anywhere. Run after build_v2.py,
build_motion.py and the screenshots: python build_board_v2.py
"""
import base64
import html
from pathlib import Path

V2 = Path(__file__).parent / 'v2'


def jpeg(path, quality=88):
    """Re-encode a screenshot as JPEG with Qt (already a dependency) to keep the page light."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QImage
    image = QImage(str(path))
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    if image.isNull() or not image.save(buf, 'JPEG', quality):
        return 'image/png', path.read_bytes()
    return 'image/jpeg', bytes(data)


def img(name, alt, cls=''):
    mime, raw = jpeg(V2 / 'png' / f'{name}.png')
    src = f'data:{mime};base64,' + base64.b64encode(raw).decode('ascii')
    return f'<img class="{cls}" src="{src}" alt="{alt}" loading="lazy">'


CSS = '''
:root { --bg:#0b0a10; --panel:#14121b; --line:rgba(244,238,232,.09); --text:#f4eee8; --muted:#a8a1b6; --faint:#726b84;
  --apricot:#f2b58c; --lavender:#b9a5ef; }
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text); font: 15px/1.6 "Segoe UI Variable Text", "Segoe UI", system-ui, sans-serif; }
.page { max-width: 1280px; margin: 0 auto; padding: 56px 28px 90px; }
h1, h2, h3 { margin: 0; }
.hero h1 { font-family: "Sitka Display", Georgia, serif; font-weight: 600; font-size: 46px; line-height: 1.05; letter-spacing: -.4px; }
.hero .mark { font-family: "Sitka Display", Georgia, serif; font-style: italic;
  background: linear-gradient(120deg, var(--apricot), var(--lavender)); -webkit-background-clip: text; color: transparent; }
.hero p { color: var(--muted); max-width: 72ch; margin: 14px 0 0; font-size: 16px; }
.note { margin-top: 18px; padding: 12px 14px; border-radius: 12px; border: 1px solid var(--line); background: var(--panel);
  color: var(--muted); font-size: 13.5px; max-width: 80ch; }
nav { display: flex; flex-wrap: wrap; gap: 8px; margin: 28px 0 0; }
nav a { color: var(--text); text-decoration: none; padding: 7px 12px; border-radius: 9px; border: 1px solid var(--line); font-size: 13.5px; }
nav a:hover, nav a:focus-visible { border-color: rgba(242,181,140,.6); outline: none; }
section { margin-top: 72px; scroll-margin-top: 20px; }
section > h2 { font-family: "Sitka Display", Georgia, serif; font-weight: 600; font-size: 30px; }
section > p, .lead { color: var(--muted); max-width: 74ch; margin: 8px 0 18px; }
.pillars { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 14px; margin-top: 18px; }
.pillar { padding: 16px 18px; border-radius: 14px; background: var(--panel); border: 1px solid var(--line); }
.pillar h3 { font-size: 15.5px; font-weight: 600; margin-bottom: 6px; } .pillar p { margin: 0; color: var(--muted); font-size: 13.8px; }
.shot { display: block; border-radius: 12px; overflow: hidden; border: 1px solid var(--line); box-shadow: 0 26px 70px -30px rgba(0,0,0,.9); background: #000; }
.shot img { display: block; width: 100%; height: auto; }
.grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
.grid2 figure, figure { margin: 0; }
figcaption { font-size: 13px; color: var(--faint); margin-top: 8px; }
.small { display: flex; flex-wrap: wrap; gap: 28px; align-items: flex-start; }
.small .shot { display: inline-block; }
.small .mini img { width: 320px; } .small .micro img { width: 380px; }
.demo { width: 100%; height: 980px; border: 1px solid var(--line); border-radius: 12px; background: #07080c; }
table { width: 100%; border-collapse: collapse; font-size: 14px; }
th, td { text-align: left; padding: 10px 12px; border-bottom: 1px solid var(--line); vertical-align: top; }
th { color: var(--faint); font-weight: 600; font-size: 13px; }
td:first-child { font-weight: 600; white-space: nowrap; } td:last-child { color: var(--muted); white-space: nowrap; }
ol, ul { color: var(--muted); max-width: 80ch; padding-left: 22px; } li { margin: 6px 0; } li b { color: var(--text); font-weight: 600; }
footer { margin-top: 72px; color: var(--faint); font-size: 13px; border-top: 1px solid var(--line); padding-top: 18px; }
@media (max-width: 900px) { .grid2 { grid-template-columns: 1fr; } .hero h1 { font-size: 36px; } }
'''


def main():
    demo = (V2 / 'motion-demo.html').read_text(encoding='utf-8')
    moods = ''.join(
        f'<figure><a class="shot">{img("dashboard-" + k, label + " mood")}</a><figcaption>{label}</figcaption></figure>'
        for k, label in [('oceanic', 'Oceanic: deep, cinematic, cool and fluid'),
                         ('champagne', 'Champagne: warm, nostalgic, soft glow (a song you picked yourself)'),
                         ('romantic', 'Soft: intimate, romantic and warm'),
                         ('submerged', 'Submerged: moody, dramatic and deep')])
    page = f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Spindle, refined redesign</title><style>{CSS}</style></head><body><div class="page">
<header class="hero"><h1><span class="mark">Spindle</span>, refined</h1>
<p>The room becomes the record. The current album's colours, light and texture fill the window, and Spindle's
requests, status and history sit inside that atmosphere with quiet, editorial confidence.</p>
<div class="note">Design mockups and a prototype. Every song, artist, viewer and number is invented, covers are generated
sample art, and mood palettes are hand-set to show what colour extraction would produce. No production code has changed.</div>
<nav aria-label="Sections"><a href="#strategy">Strategy</a><a href="#moods">Album moods</a><a href="#studio">Studio</a>
<a href="#immersive">Immersive</a><a href="#compact">Mini and micro</a><a href="#artwork">Animated artwork</a>
<a href="#motion">Motion</a><a href="#plan">Implementation</a></nav></header>

<section id="strategy"><h2>Strategy</h2><p>Resonance's atmosphere, Broadcast Studio's management clarity and After Hours' restraint,
with a much stronger identity.</p><div class="pillars">
<div class="pillar"><h3>Album as atmosphere</h3><p>A blurred copy of the cover, light from its position and fine grain fill the
window. The album tints glow, rings, thread, progress, selection, handles, focus and the primary button. Status colours never change.</p></div>
<div class="pillar"><h3>Resonance rings and the thread</h3><p>Hairline rings radiate from the cover and expand once on each new
song. Up next hangs on a thread spooling from the cover, its nodes showing each request's real state.</p></div>
<div class="pillar"><h3>Editorial type grammar</h3><p>Music is serif (Sitka titles, italic albums), people are sans semibold,
system text is Segoe UI Variable, numbers are Bahnschrift. One grammar across every view.</p></div>
<div class="pillar"><h3>Calm intelligence</h3><p>Truthful, quiet status that speaks up only when something needs you. Only the
current cover moves continuously.</p></div></div></section>

<section id="moods"><h2>Resonance dashboard in four album moods</h2><p>The same screen with four different albums playing.
The atmosphere changes meaningfully; text, layout and status colours stay steady.</p><div class="grid2">{moods}</div></section>

<section id="studio"><h2>Studio</h2><p>The operational view: request table with tabs, an inspector with each request's journey and the
existing actions, live chat with outcomes, the last delivery's steps, request rules and diagnostics.</p>
<figure><a class="shot">{img("studio", "Studio view")}</a></figure></section>

<section id="immersive"><h2>Immersive listening</h2><p>A second-monitor room: a large square cover in its own light, strong
typography, attribution, progress, quiet status and a still preview of the next song. Controls fade back after three seconds.</p>
<figure><a class="shot">{img("immersive", "Immersive listening, idle")}</a><figcaption>Idle, controls hidden</figcaption></figure>
<figure style="margin-top:16px"><a class="shot">{img("immersive-controls", "Immersive listening with controls")}</a>
<figcaption>After moving the mouse: Dashboard, Full screen and Keep on top</figcaption></figure></section>

<section id="compact"><h2>Mini and micro players</h2><p>Both can stay on top without ever taking focus, and neither has a text
field. The mini player is artwork-forward; the micro player lives at the edge of the screen.</p>
<div class="small"><figure><a class="shot mini">{img("mini", "Mini player")}</a><figcaption>Mini, 320 × 480</figcaption></figure>
<figure><a class="shot micro">{img("micro", "Micro player")}</a><figcaption>Micro, 380 × 120</figcaption></figure></div></section>

<section id="artwork"><h2>Animated artwork</h2><p>On by default. Only the current song's cover moves, and only where it's
shown at a useful size; everything else shows its still cover. Retrieval follows Tonearm 0.2.0's real approach.</p>
<ol><li><b>Still first.</b> The still cover appears at once; a lookup runs on a worker thread.</li>
<li><b>Validated, then faded in.</b> A video is used only after the exact album and artist are confirmed and its first frame is
decoded, then fades in over the still cover in 460 ms.</li>
<li><b>Never stale.</b> A track change drops the old video at once; the same album keeps playing across its tracks.</li>
<li><b>Quiet when unseen.</b> Paused music freezes the frame; minimized or hidden windows stop decoding; Reduce motion keeps covers still.</li>
<li><b>Private by design.</b> Only the artist and album name go to the lookup service, videos come from Apple's servers and are
cached on the PC, and Settings says so plainly.</li></ol>
<figure><a class="shot">{img("settings-artwork", "Appearance and artwork settings")}</a></figure></section>

<section id="motion"><h2>Motion</h2><p>One orchestrated moment per event, always answering a real state change. Try it below; Reduce
motion turns everything into instant changes.</p>
<iframe class="demo" title="Spindle motion prototype" srcdoc="{html.escape(demo, quote=True)}"></iframe>
<table style="margin-top:22px"><thead><tr><th>Moment</th><th>What happens</th><th>Timing</th></tr></thead><tbody>
<tr><td>New request</td><td>Opens into the thread, node appears, the count tints once, activity line drops in</td><td>520 ms</td></tr>
<tr><td>Being placed</td><td>Node pulses while Spindle places it with Play Next</td><td>only while placing</td></tr>
<tr><td>Confirmed</td><td>Node fills sage with one ripple</td><td>520 ms</td></tr>
<tr><td>Needs a look</td><td>Node becomes a coral diamond with two soft pulses</td><td>2 × 1.1 s</td></tr>
<tr><td>Next song starts</td><td>Its cover flies into the hero, text changes in a stagger, rings expand once</td><td>520 ms, rings 1.5 s</td></tr>
<tr><td>Album atmosphere</td><td>Colours interpolate and the backdrop crossfades</td><td>1.4 s</td></tr>
<tr><td>Twitch connection</td><td>Amber dot breathes while reconnecting, sage ripple when back</td><td>2.4 s period</td></tr>
<tr><td>Views and immersive</td><td>Crossfade with a small slide; the cover scales into immersive</td><td>200 to 450 ms</td></tr>
<tr><td>Session recap</td><td>A recap card rises at the end of a stream or on demand</td><td>520 ms</td></tr></tbody></table></section>

<section id="plan"><h2>Implementation in the existing Qt app</h2><p>Presentation only: the delivery, queue and moderation code stay
unchanged, and the 333 existing tests stay green after every phase.</p>
<ol><li><b>Baseline numbers</b> from the current build before any change.</li>
<li><b>Theme engine:</b> tokens, palette extraction, adaptive colours, Windows fonts, dark caption, a reduce-motion aware animation hub.</li>
<li><b>Shell:</b> rail and pages (Now, Studio, Activity, Stats, Settings) reusing today's handlers.</li>
<li><b>View models</b> for now playing, the queue, activity and session numbers, read from existing state.</li>
<li><b>Painted components:</b> field, rings, cover surface, thread list, signal line, command palette for existing actions.</li>
<li><b>Media reader:</b> playback position and the Windows cover thumbnail, read-only.</li>
<li><b>Animated covers:</b> Tonearm's resolver, index and cache ported to Python; Qt Multimedia playback; its tests ported.</li>
<li><b>Immersive, mini and micro</b> windows that never take focus.</li>
<li><b>Settings</b> regrouped with backward-compatible new appearance options.</li>
<li><b>Quality pass:</b> scaling, keyboard, contrast, edge cases, cleanup, packaging, before and after numbers.</li></ol></section>

<footer>Full design package: docs/superpowers/specs/2026-11-24-resonance-refined-design.md</footer>
</div></body></html>'''
    out = V2 / 'index.html'
    out.write_text(page, encoding='utf-8')
    print('wrote', out, round(len(page) / 1e6, 2), 'MB')


if __name__ == '__main__':
    main()
