"""Build v2/motion-demo.html: an interactive prototype of Spindle's motion design.

Prototype only: invented tracks and generated sample covers, embedded as data
URIs so the page works anywhere. The moving oceanic cover is a simulated
stand-in for an Apple motion cover; the real app plays Apple's own video.
Run: python build_motion.py
"""
import base64
import re
from pathlib import Path

HERE = Path(__file__).parent
COVERS = HERE / 'covers'


def uri(name):
    raw = (COVERS / f'{name}.svg').read_bytes()
    return 'data:image/svg+xml;base64,' + base64.b64encode(raw).decode('ascii')


def animated_low_tide():
    """The oceanic sample cover with its tide bands drifting (simulated motion)."""
    svg = (COVERS / 'low-tide-choir.svg').read_text(encoding='utf-8')
    durations = iter(['11s', '9s', '13s', '10s'])

    def wrap(match):
        dur = next(durations, '12s')
        return (f'<g>{match.group(0)}<animateTransform attributeName="transform" type="translate" '
                f'values="0 0; -22 3; 0 0; 18 -2; 0 0" dur="{dur}" repeatCount="indefinite"/></g>')

    svg = re.sub(r'<path d="M0 [^>]*/>', wrap, svg)
    svg = svg.replace('<circle cx="300" cy="372" r="150" fill="url(#sun)"/>',
                      '<circle cx="300" cy="372" r="150" fill="url(#sun)"><animate attributeName="r" '
                      'values="150;156;150" dur="7s" repeatCount="indefinite"/></circle>')
    return 'data:image/svg+xml;base64,' + base64.b64encode(svg.encode('utf-8')).decode('ascii')


MOODS = [
    dict(key='oceanic', title='Saltwater Hymn', artist='Mira Okafor', album='Low Tide Choir', cover='low-tide-choir',
         who='night_owl_gg', base='8,20,26', f1='31,106,115', f2='241,180,140', accent='#f3b48e', hi='#ffe0c8',
         ring='#7fd0cf', veil=0, art=.38, motion=True),
    dict(key='champagne', title='Gold Leaf Summer', artist='Odette Vance', album='Champagne Hour', cover='champagne-hour',
         who='', base='24,17,10', f1='201,152,90', f2='240,190,170', accent='#f2cf96', hi='#fff1d6', ring='#f0cf98',
         veil=.42, art=.22, motion=False),
    dict(key='romantic', title='Write It On Your Hands', artist='Lena Marchetti', album='Soft Hours', cover='soft-hours',
         who='lofi_luna', base='27,13,20', f1='214,120,140', f2='247,196,170', accent='#f6b9b2', hi='#ffe6dd',
         ring='#f6b7b0', veil=.38, art=.24, motion=False),
    dict(key='submerged', title='Pressure & Light', artist='Ivy Hale', album='Undercurrent', cover='undercurrent',
         who='driftwood_k', base='4,9,20', f1='28,62,128', f2='70,200,215', accent='#86d9ea', hi='#d6f6fb',
         ring='#6eaae6', veil=0, art=.38, motion=False),
]
QUEUE = [
    dict(title='Gold Leaf Summer', artist='Odette Vance', cover='champagne-hour', who='', length='3:33', state='next'),
    dict(title='Write It On Your Hands', artist='Lena Marchetti', cover='soft-hours', who='lofi_luna', length='3:02', state='line'),
    dict(title='Pressure & Light', artist='Ivy Hale', cover='undercurrent', who='driftwood_k', length='4:11', state='line'),
    dict(title='Velvet Interstate', artist='The Night Ferries', cover='velvet-interstate', who='tank_mom', length='4:05', state='line'),
]
ARRIVALS = [
    dict(title='Paper Comets', artist='Juniper Vale', cover='paper-comets', who='pixelfox', length='3:18', state='line'),
    dict(title='Northbound in July', artist='Hollis & The Quiet', cover='northbound-in-july', who='mossy_rae', length='3:51', state='line'),
    dict(title='Glasshouse (feat. Ren Aoki)', artist='Sola Park', cover='glasshouse', who='night_owl_gg', length='2:57', state='line'),
]

CSS = '''
@property --accent { syntax: '<color>'; inherits: true; initial-value: #f3b48e; }
@property --hi { syntax: '<color>'; inherits: true; initial-value: #ffe0c8; }
@property --ringc { syntax: '<color>'; inherits: true; initial-value: #7fd0cf; }
* { box-sizing: border-box; margin: 0; padding: 0; }
html, body { background: #07080c; color: #f4eee8; font-family: "Segoe UI Variable Text", "Segoe UI", sans-serif; }
body { --text:#f4eee8; --muted:rgba(244,238,232,.62); --faint:rgba(244,238,232,.40); --hair:rgba(244,238,232,.09);
  --hair2:rgba(244,238,232,.15); --ok:#93d6b0; --bad:#f1907f; --wait:#e6c47c;
  --t-fast: 140ms; --t-mid: 260ms; --t-slow: 520ms; --t-mood: 1400ms; --ease: cubic-bezier(.2,.7,.2,1);
  transition: --accent var(--t-mood) ease, --hi var(--t-mood) ease, --ringc var(--t-mood) ease; }
body.reduce { --t-fast: 1ms; --t-mid: 1ms; --t-slow: 1ms; --t-mood: 1ms; }
.controls { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; padding: 14px 20px; position: sticky; top: 0; z-index: 50;
  background: rgba(7,8,12,.9); border-bottom: 1px solid var(--hair); }
.controls b { font-family: "Sitka Display", Georgia, serif; font-size: 18px; margin-right: 10px; }
.controls button { font: inherit; font-size: 13px; color: var(--text); background: #161820; border: 1px solid var(--hair2);
  border-radius: 9px; padding: 7px 12px; cursor: pointer; }
.controls button:hover, .controls button:focus-visible { border-color: var(--accent); outline: none; }
.controls label { font-size: 13px; color: var(--muted); display: flex; gap: 6px; align-items: center; margin-left: 6px; }
.controls .note { font-size: 12px; color: var(--faint); margin-left: auto; max-width: 420px; }
.viewport { padding: 20px; display: flex; justify-content: center; }
.sizer { position: relative; flex: none; }
.stage { position: absolute; left: 0; top: 0; width: 1440px; height: 868px; overflow: hidden; border-radius: 12px; transform-origin: top left;
  box-shadow: 0 30px 80px -30px rgba(0,0,0,.9), 0 0 0 1px var(--hair); }
.field { position: absolute; inset: 0; transition: opacity var(--t-mood) ease; }
.field img { position: absolute; width: 130%; height: 130%; left: -15%; top: -15%; object-fit: cover; filter: blur(110px) saturate(1.3); }
.field .glow, .field .veil { position: absolute; inset: 0; }
.grain { position: absolute; inset: 0; opacity: .05; mix-blend-mode: overlay; pointer-events: none;
  background-image: url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='220' height='220'><filter id='n'><feTurbulence type='fractalNoise' baseFrequency='.85' numOctaves='2' stitchTiles='stitch'/><feColorMatrix values='0 0 0 0 1  0 0 0 0 1  0 0 0 0 1  0 0 0 .55 0'/></filter><rect width='220' height='220' filter='url(%23n)'/></svg>"); }
.rings { position: absolute; left: -246px; top: -204px; width: 1132px; height: 1132px; pointer-events: none; transform-origin: 566px 566px; }
.rings circle { fill: none; stroke: var(--ringc); }
.rings.pulse { animation: ringpulse calc(var(--t-mood) * 1.1) var(--ease); }
@keyframes ringpulse { 0% { transform: scale(.86); opacity: .2; } 100% { transform: scale(1); opacity: 1; } }
.rail { position: absolute; left: 0; top: 0; bottom: 0; width: 64px; background: rgba(0,0,0,.18); border-right: 1px solid var(--hair); }
.rail i { position: absolute; left: 0; top: 96px; width: 2px; height: 30px; background: var(--accent); border-radius: 2px; }
.rail span { position: absolute; left: 0; right: 0; top: 18px; text-align: center; font-family: "Sitka Display", Georgia, serif; font-style: italic; font-size: 22px;
  background: linear-gradient(120deg, #f2b58c, #b9a5ef); -webkit-background-clip: text; color: transparent; }
.signal { position: absolute; right: 40px; top: 22px; display: flex; gap: 22px; font-size: 12.8px; color: var(--muted); }
.signal span { display: flex; align-items: center; gap: 8px; transition: color var(--t-mid) ease; }
.dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; background: var(--ok); transition: background var(--t-mid) ease; position: relative; }
.dot.wait { background: var(--wait); animation: breathe 2.4s ease-in-out infinite; }
.dot.bad { background: var(--bad); }
.dot.ripple::after { content: ''; position: absolute; inset: -2px; border-radius: 50%; border: 2px solid var(--ok); animation: ripple var(--t-slow) ease-out forwards; }
@keyframes breathe { 50% { opacity: .35; } }
@keyframes ripple { from { transform: scale(1); opacity: .9; } to { transform: scale(3.2); opacity: 0; } }
body.reduce .dot.wait { animation: none; }
.attn { color: #f6b3a8; opacity: 0; transition: opacity var(--t-mid) ease; }
.attn.on { opacity: 1; }
.art { position: absolute; left: 124px; top: 104px; width: 392px; height: 392px; border-radius: 16px; overflow: hidden;
  box-shadow: 0 40px 90px -30px rgba(0,0,0,.85), 0 0 0 1px rgba(255,255,255,.07); }
.art img { position: absolute; inset: 0; width: 100%; height: 100%; transition: opacity var(--t-slow) ease; }
.meta { position: absolute; left: 560px; top: 110px; width: 400px; }
.meta > * { transition: opacity var(--t-mid) ease, transform var(--t-mid) var(--ease); }
.meta.out > * { opacity: 0; transform: translateY(-8px); }
.meta.in > * { opacity: 0; transform: translateY(10px); transition: none; }
.meta h1 { font-family: "Sitka Display", Georgia, serif; font-weight: 600; font-size: 60px; line-height: .98; letter-spacing: -.8px; }
.meta .artist { font-family: "Segoe UI Variable Display"; font-size: 22px; margin-top: 16px; transition-delay: 40ms; }
.meta .album { font-family: "Sitka Text", Georgia, serif; font-style: italic; font-size: 17px; color: var(--muted); transition-delay: 70ms; }
.meta .attr { margin-top: 24px; font-size: 15.5px; transition-delay: 100ms; }
.meta .attr em { font-family: "Sitka Text", Georgia, serif; color: var(--muted); }
.handle { font-weight: 600; color: var(--accent); }
.mc { position: absolute; left: 560px; top: 502px; width: 400px; font-size: 12px; color: var(--faint); display: flex; justify-content: space-between; }
.track { position: absolute; left: 560px; top: 478px; width: 400px; height: 3px; border-radius: 2px; background: rgba(244,238,232,.14); overflow: hidden; }
.track i { display: block; height: 100%; width: 8%; background: linear-gradient(90deg, var(--accent), var(--hi)); transition: width 1s linear; }
.thread { position: absolute; left: 1032px; right: 40px; top: 96px; }
.thread h2 { font-family: "Segoe UI Variable Display"; font-size: 17px; font-weight: 600; }
.sum { font-size: 12.5px; color: var(--faint); margin-top: 2px; display: inline-block; }
.sum.pulse { animation: sumpulse var(--t-slow) ease; }
@keyframes sumpulse { 40% { color: var(--accent); } }
.spine { position: absolute; left: 7px; top: 70px; bottom: -380px; width: 1px;
  background: linear-gradient(to bottom, var(--accent), rgba(244,238,232,.1)); }
.items { position: relative; margin-top: 18px; }
.it { position: relative; display: grid; grid-template-columns: 16px 46px 1fr auto; gap: 14px; align-items: center;
  padding: 9px 10px 9px 0; border-radius: 12px; overflow: hidden; max-height: 90px;
  transition: max-height var(--t-slow) var(--ease), opacity var(--t-slow) ease, transform var(--t-slow) var(--ease), padding var(--t-slow) ease; }
.it.enter { max-height: 0; opacity: 0; transform: translateY(14px); padding-top: 0; padding-bottom: 0; }
.it.leave { max-height: 0; opacity: 0; padding-top: 0; padding-bottom: 0; }
.node { width: 15px; height: 15px; border-radius: 50%; border: 1.5px solid rgba(244,238,232,.42); background: #0b0d12; position: relative;
  transition: background var(--t-mid) ease, border-color var(--t-mid) ease, transform var(--t-mid) ease, border-radius var(--t-mid) ease; }
.node.next { border-color: var(--ok); background: var(--ok); }
.node.placing { border-color: var(--accent); animation: placing 1.1s ease-in-out infinite; }
@keyframes placing { 50% { box-shadow: 0 0 0 5px color-mix(in srgb, var(--accent) 30%, transparent); } }
.node.bad { border-radius: 3px; transform: rotate(45deg) scale(.82); border-color: var(--bad); background: rgba(241,144,127,.25); }
.node.bad.flash { animation: badflash 1.1s ease 2; }
@keyframes badflash { 50% { box-shadow: 0 0 0 6px rgba(241,144,127,.25); } }
.node.ripple::after { content: ''; position: absolute; inset: -3px; border-radius: 50%; border: 2px solid var(--ok); animation: ripple var(--t-slow) ease-out forwards; }
body.reduce .node.placing, body.reduce .node.bad.flash { animation: none; }
.it img { width: 46px; height: 46px; border-radius: 7px; }
.it .t { font-family: "Sitka Text", Georgia, serif; font-weight: 600; font-size: 15px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.it .a { font-size: 12.5px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.it .s { font-size: 12px; margin-top: 2px; transition: color var(--t-mid) ease; }
.s.ok { color: var(--ok); } .s.line { color: var(--faint); } .s.bad { color: #f6b3a8; } .s.placing { color: var(--accent); }
.it .len { font-family: "Bahnschrift"; font-size: 12.5px; color: var(--faint); }
.flyer { position: absolute; z-index: 20; border-radius: 7px; overflow: hidden; pointer-events: none;
  transition: left var(--t-slow) var(--ease), top var(--t-slow) var(--ease), width var(--t-slow) var(--ease), height var(--t-slow) var(--ease), border-radius var(--t-slow) ease; }
.flyer img { width: 100%; height: 100%; }
.ribbon { position: absolute; left: 108px; top: 556px; width: 852px; bottom: 26px; border-top: 1px solid var(--hair); padding-top: 18px; }
.ribbon h2 { font-family: "Segoe UI Variable Display"; font-size: 15px; font-weight: 600; margin-bottom: 8px; }
.ev { display: grid; grid-template-columns: 46px 1fr; gap: 8px; padding: 5px 0; font-size: 13px; color: rgba(244,238,232,.85);
  transition: opacity var(--t-mid) ease, transform var(--t-mid) var(--ease); }
.ev.enter { opacity: 0; transform: translateY(-8px); }
.ev .tm { font-family: "Bahnschrift"; color: var(--faint); font-size: 12.5px; }
.song { font-family: "Sitka Text", Georgia, serif; font-weight: 600; }
.recap { position: absolute; left: 108px; width: 852px; bottom: 26px; padding: 18px 20px; border-radius: 16px; z-index: 10;
  background: rgba(0,0,0,.45); box-shadow: inset 0 0 0 1px var(--hair2); transform: translateY(140%); opacity: 0;
  transition: transform var(--t-slow) var(--ease), opacity var(--t-slow) ease; display: grid; grid-template-columns: 1fr auto; gap: 16px; align-items: center; }
.recap.on { transform: none; opacity: 1; }
.recap h3 { font-family: "Sitka Display", Georgia, serif; font-size: 22px; font-weight: 600; }
.recap p { color: var(--muted); font-size: 13.5px; margin-top: 4px; }
.recap .nums { display: flex; gap: 22px; font-family: "Bahnschrift"; }
.recap .nums b { font-size: 26px; display: block; } .recap .nums span { font-family: "Segoe UI"; font-size: 12px; color: var(--muted); }
.label { position: absolute; left: 124px; top: 504px; font-size: 12px; color: var(--faint); }
'''

JS = r'''
const MOODS = __MOODS__;
const ARRIVALS = __ARRIVALS__;
let queue = __QUEUE__;
let moodIndex = 0, arrivalIndex = 0, progress = 8, events = 0;
const $ = s => document.querySelector(s);
const stage = $('.stage');

function fit() {
  const s = Math.min(1, (window.innerWidth - 40) / 1440);
  stage.style.transform = `scale(${s})`;
  const sizer = $('.sizer'); sizer.style.width = (1440 * s) + 'px'; sizer.style.height = (868 * s) + 'px';
}
window.addEventListener('resize', fit);

function applyMood(m, instant) {
  document.body.style.setProperty('--accent', m.accent);
  document.body.style.setProperty('--hi', m.hi);
  document.body.style.setProperty('--ringc', m.ring);
  const old = document.querySelector('.field.cur');
  const f = document.createElement('div');
  f.className = 'field cur';
  f.style.opacity = instant ? 1 : 0;
  f.innerHTML = `<img src="${m.coverUri}" alt="" style="opacity:${m.art}"><div class="glow" style="background:
    radial-gradient(40% 58% at 22% 40%, rgba(${m.f1},.55), transparent 72%),
    radial-gradient(36% 46% at 76% 6%, rgba(${m.f2},.20), transparent 72%),
    radial-gradient(130% 100% at 40% 40%, transparent 52%, rgba(${m.base},.88) 100%)"></div>
    <div class="veil" style="background:rgba(${m.base},${m.veil})"></div>`;
  f.style.background = `rgb(${m.base})`;
  stage.insertBefore(f, $('.grain'));
  if (old) { old.classList.remove('cur'); requestAnimationFrame(() => { f.style.opacity = 1; });
    setTimeout(() => old.remove(), 1600); }
}

function renderItem(q, extra = '') {
  const node = q.state === 'next' ? 'next' : q.state === 'bad' ? 'bad' : q.state === 'placing' ? 'placing' : '';
  const status = q.state === 'next' ? ['ok', 'Next in Apple Music, confirmed'] :
    q.state === 'placing' ? ['placing', 'Placing with Play Next'] :
    q.state === 'bad' ? ['bad', 'Needs a look: no exact match in Apple Music'] : ['line', 'In Spindle\'s line'];
  const who = q.who ? '@' + q.who : 'you';
  const el = document.createElement('div');
  el.className = 'it ' + extra;
  el.innerHTML = `<i class="node ${node}"></i><img src="${q.coverUri}" alt=""><div style="min-width:0"><div class="t">${q.title}</div>
    <div class="a">${q.artist} for <span class="handle">${who}</span></div><div class="s ${status[0]}">${status[1]}</div></div>
    <span class="len">${q.length}</span>`;
  return el;
}

function renderQueue() {
  const box = $('.items'); box.innerHTML = '';
  queue.forEach(q => box.appendChild(renderItem(q)));
  updateSummary(false);
}

function updateSummary(pulse) {
  const next = queue.filter(q => q.state === 'next' || q.state === 'placing').length;
  const line = queue.filter(q => q.state === 'line').length;
  const bad = queue.filter(q => q.state === 'bad').length;
  const sum = $('.sum');
  sum.textContent = `${next} next in Apple Music, ${line} in Spindle's line` + (bad ? `, ${bad} needs a look` : '');
  if (pulse) { sum.classList.remove('pulse'); void sum.offsetWidth; sum.classList.add('pulse'); }
  $('.attn').classList.toggle('on', bad > 0);
}

function log(html) {
  const minutes = 21 * 60 + 14 + events++;
  const tm = String(Math.floor(minutes / 60)).padStart(2, '0') + ':' + String(minutes % 60).padStart(2, '0');
  const el = document.createElement('div'); el.className = 'ev enter';
  el.innerHTML = `<span class="tm">${tm}</span><span>${html}</span>`;
  const box = $('.events'); box.prepend(el);
  requestAnimationFrame(() => requestAnimationFrame(() => el.classList.remove('enter')));
  while (box.children.length > 5) box.lastChild.remove();
}

function fillMeta(m) {
  $('.meta h1').textContent = m.title; $('.meta .artist').textContent = m.artist; $('.meta .album').textContent = m.album;
  $('.meta .attr').innerHTML = m.who ? `<em>requested by</em> <span class="handle">@${m.who}</span>` : '<em>picked by you</em> in Apple Music';
}

function setNow(m, instant) {
  const meta = $('.meta');
  if (instant) { fillMeta(m); const img = document.createElement('img'); img.src = m.motion ? m.motionUri : m.coverUri;
    $('.art').appendChild(img); $('.label').textContent = m.motion ? 'Simulated motion cover (stand-in for an Apple motion cover)' : 'Still cover: this album has no motion cover';
    return; }
  meta.classList.add('out');
  setTimeout(() => {
    fillMeta(m);
    meta.classList.remove('out'); meta.classList.add('in');
    requestAnimationFrame(() => requestAnimationFrame(() => meta.classList.remove('in')));
  }, parseFloat(getComputedStyle(document.body).getPropertyValue('--t-mid')) || 260);
  const imgs = document.querySelectorAll('.art img');
  const fresh = document.createElement('img');
  fresh.src = m.motion ? m.motionUri : m.coverUri; fresh.style.opacity = 0; $('.art').appendChild(fresh);
  requestAnimationFrame(() => { fresh.style.opacity = 1; });
  setTimeout(() => imgs.forEach(i => i.remove()), 700);
  $('.label').textContent = m.motion ? 'Simulated motion cover (stand-in for an Apple motion cover)' : 'Still cover: this album has no motion cover';
  const rings = $('.rings'); rings.classList.remove('pulse'); void rings.offsetWidth; rings.classList.add('pulse');
  progress = 2; $('.track i').style.width = progress + '%';
}

function placeNext() {
  const idx = queue.findIndex(q => q.state === 'line');
  if (idx < 0 || queue.some(q => q.state === 'next' || q.state === 'placing')) return;
  queue[idx].state = 'placing';
  const el = $('.items').children[idx];
  el.replaceWith(renderItem(queue[idx]));
  updateSummary(false);
  setTimeout(() => {
    queue[idx].state = 'next';
    const fresh = renderItem(queue[idx]);
    $('.items').children[idx].replaceWith(fresh);
    fresh.querySelector('.node').classList.add('ripple');
    log(`<span class="song">${queue[idx].title}</span> is next in Apple Music. Play Next was confirmed.`);
    updateSummary(true);
  }, document.body.classList.contains('reduce') ? 300 : 1800);
}

function nextSong() {
  const idx = queue.findIndex(q => q.state === 'next');
  if (idx < 0) return;
  const item = queue[idx];
  const m = MOODS.find(x => x.title === item.title) || MOODS[(moodIndex + 1) % MOODS.length];
  const el = $('.items').children[idx];
  const sr = stage.getBoundingClientRect(), scale = sr.width / 1440;
  const ir = el.querySelector('img').getBoundingClientRect();
  const flyer = document.createElement('div'); flyer.className = 'flyer';
  flyer.innerHTML = `<img src="${item.coverUri}" alt="">`;
  Object.assign(flyer.style, { left: (ir.left - sr.left) / scale + 'px', top: (ir.top - sr.top) / scale + 'px', width: '46px', height: '46px' });
  stage.appendChild(flyer);
  requestAnimationFrame(() => requestAnimationFrame(() => Object.assign(flyer.style, { left: '124px', top: '104px', width: '392px', height: '392px', borderRadius: '16px' })));
  el.classList.add('leave');
  setTimeout(() => {
    flyer.remove();
    moodIndex = MOODS.indexOf(m);
    applyMood(m, false); setNow(m);
    queue.splice(idx, 1); renderQueue();
    log(`<span class="song">${m.title}</span> started playing` + (m.who ? ` for <span class="handle">@${m.who}</span>.` : '. You picked it in Apple Music.'));
    setTimeout(placeNext, 500);
  }, document.body.classList.contains('reduce') ? 10 : 560);
}

function arrive() {
  const q = Object.assign({}, ARRIVALS[arrivalIndex++ % ARRIVALS.length]);
  const badIdx = queue.findIndex(x => x.state === 'bad');
  const at = badIdx < 0 ? queue.length : badIdx;
  queue.splice(at, 0, q);
  const el = renderItem(q, 'enter');
  const box = $('.items'); box.insertBefore(el, box.children[at] || null);
  requestAnimationFrame(() => requestAnimationFrame(() => el.classList.remove('enter')));
  log(`<span class="handle">@${q.who}</span> requested <span class="song">${q.title}</span> by ${q.artist}.`);
  updateSummary(true);
  setTimeout(placeNext, 400);
}

function needsLook() {
  const idx = queue.map(q => q.state).lastIndexOf('line');
  if (idx < 0) return;
  queue[idx].state = 'bad';
  const fresh = renderItem(queue[idx]);
  $('.items').children[idx].replaceWith(fresh);
  fresh.querySelector('.node').classList.add('flash');
  log(`<span class="song">${queue[idx].title}</span> has no exact match in Apple Music search, so nothing was added.`);
  updateSummary(true);
}

function reconnect() {
  const s = $('.tw'), d = s.querySelector('.dot');
  d.className = 'dot wait'; s.lastChild.textContent = 'Reconnecting to Twitch chat';
  setTimeout(() => { d.className = 'dot ripple'; s.lastChild.textContent = 'Twitch chat connected'; log('Reconnected to Twitch chat.'); },
    document.body.classList.contains('reduce') ? 400 : 3000);
}

function recap() { $('.recap').classList.toggle('on'); }

document.getElementById('reduce').addEventListener('change', e => {
  document.body.classList.toggle('reduce', e.target.checked);
  document.querySelectorAll('.art img').forEach(i => { if (e.target.checked && MOODS[moodIndex].motion) i.src = MOODS[moodIndex].coverUri; });
});
setInterval(() => { if (progress < 98) { progress += 1.2; $('.track i').style.width = progress + '%'; } }, 1000);

applyMood(MOODS[0], true); setNow(MOODS[0], true); renderQueue(); fit();
[['21:02', 'Connected to Twitch chat.'],
 ['21:09', '<span class="song">Saltwater Hymn</span> started playing for <span class="handle">@night_owl_gg</span>.'],
 ['21:11', '<span class="song">Gold Leaf Summer</span> is next in Apple Music. Play Next was confirmed.']].forEach(([tm, html]) => {
  const el = document.createElement('div'); el.className = 'ev'; el.innerHTML = `<span class="tm">${tm}</span><span>${html}</span>`;
  $('.events').prepend(el); });
'''


def build():
    for m in MOODS:
        m['coverUri'] = uri(m['cover'])
        m['motionUri'] = animated_low_tide() if m['motion'] else m['coverUri']
    for q in QUEUE + ARRIVALS:
        q['coverUri'] = uri(q['cover'])
    import json
    js = (JS.replace('__MOODS__', json.dumps(MOODS)).replace('__ARRIVALS__', json.dumps(ARRIVALS))
          .replace('__QUEUE__', json.dumps(QUEUE)))
    ring_circles = ''.join(
        f'<circle cx="566" cy="566" r="{230 + i * 54}" stroke-opacity="{max(.17 - i * .017, .02):.3f}" stroke-width="1"/>'
        for i in range(9))
    html = f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Spindle motion prototype</title><style>{CSS}</style></head><body>
<div class="controls"><b>Motion prototype</b>
<button onclick="nextSong()">Next song starts</button><button onclick="arrive()">New request arrives</button>
<button onclick="needsLook()">A request needs a look</button><button onclick="reconnect()">Twitch reconnects</button>
<button onclick="recap()">Session recap</button><label><input type="checkbox" id="reduce"> Reduce motion</label>
<span class="note">Prototype with invented songs and generated covers. Timings match the motion plan; the real app uses Qt animations.</span></div>
<div class="viewport"><div class="sizer"><div class="stage">
<div class="grain"></div>
<svg class="rings" viewBox="0 0 1132 1132">{ring_circles}</svg>
<div class="rail"><span>S</span><i></i></div>
<div class="signal"><span class="tw"><i class="dot"></i><span>Twitch chat connected</span></span><span><i class="dot"></i>Apple Music ready</span>
  <span><i class="dot"></i>Background delivery on</span><span class="attn"><i class="dot bad"></i>1 needs a look</span></div>
<div class="art"></div><div class="label"></div>
<div class="meta"><h1></h1><div class="artist"></div><div class="album"></div><div class="attr"></div></div>
<div class="track"><i></i></div>
<section class="thread"><h2>Up next</h2><span class="sum"></span><div class="spine"></div><div class="items"></div></section>
<section class="ribbon"><h2>Activity</h2><div class="events"></div></section>
<div class="recap"><div><h3>Tonight so far</h3><p>Juniper Vale was requested most. One request needed a look and was removed.</p></div>
  <div class="nums"><div><b>12</b><span>delivered</span></div><div><b>9</b><span>viewers</span></div><div><b>48</b><span>minutes live</span></div></div></div>
</div></div></div>
<script>{js}</script></body></html>'''
    out = HERE / 'v2' / 'motion-demo.html'
    out.write_text(html, encoding='utf-8')
    print('wrote', out, round(len(html) / 1e3), 'KB')


if __name__ == '__main__':
    build()
