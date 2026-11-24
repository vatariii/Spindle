"""Generate the original sample album covers used in the Spindle redesign mockups.

All covers are abstract compositions invented for the mockups. They are not
real album artwork. Run: python make_covers.py  (writes covers/*.svg)
"""
from pathlib import Path

OUT = Path(__file__).with_name('covers')
OUT.mkdir(exist_ok=True)

GRAIN = '''<filter id="grain" x="0" y="0" width="100%" height="100%">
  <feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="2" stitchTiles="stitch"/>
  <feColorMatrix values="0 0 0 0 1  0 0 0 0 1  0 0 0 0 1  0 0 0 0.09 0"/>
</filter>'''


def cover(name: str, defs: str, body: str):
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 600" width="600" height="600">'
           f'<defs>{GRAIN}{defs}</defs>{body}'
           f'<rect width="600" height="600" filter="url(#grain)"/></svg>')
    (OUT / f'{name}.svg').write_text(svg, encoding='utf-8')


# Low Tide Choir: teal dusk, a low peach sun, layered tide bands.
cover('low-tide-choir', '''
<linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">
  <stop offset="0" stop-color="#0d2a3a"/><stop offset=".55" stop-color="#1f6a73"/><stop offset="1" stop-color="#f1b48c"/>
</linearGradient>
<radialGradient id="sun" cx=".5" cy=".5" r=".5">
  <stop offset="0" stop-color="#ffe2c6"/><stop offset=".7" stop-color="#f6a982"/><stop offset="1" stop-color="#f6a982" stop-opacity="0"/>
</radialGradient>''', '''
<rect width="600" height="600" fill="url(#sky)"/>
<circle cx="300" cy="372" r="150" fill="url(#sun)"/>
<path d="M0 390 C120 360 200 420 300 395 S480 360 600 392 V600 H0Z" fill="#17505b" opacity=".92"/>
<path d="M0 438 C110 412 220 470 320 444 S500 410 600 440 V600 H0Z" fill="#103d48"/>
<path d="M0 488 C140 462 230 516 340 492 S520 462 600 486 V600 H0Z" fill="#0b2b36"/>
<path d="M0 540 C150 520 260 566 360 546 S520 520 600 540 V600 H0Z" fill="#071d26"/>
<g stroke="#f7c7a3" stroke-opacity=".35" stroke-width="2" fill="none">
  <path d="M60 455 C150 440 210 470 290 458"/><path d="M330 505 C410 492 470 512 560 500"/>
</g>''')

# Paper Comets: indigo night with three cream streaks.
cover('paper-comets', '''
<linearGradient id="n" x1="0" y1="0" x2="1" y2="1">
  <stop offset="0" stop-color="#1b1c4a"/><stop offset="1" stop-color="#0b0b1f"/>
</linearGradient>
<linearGradient id="streak" x1="0" y1="0" x2="1" y2="0">
  <stop offset="0" stop-color="#f6ead6" stop-opacity="0"/><stop offset="1" stop-color="#f6ead6"/>
</linearGradient>''', '''
<rect width="600" height="600" fill="url(#n)"/>
<g transform="rotate(-28 300 300)">
  <rect x="40" y="200" width="380" height="10" rx="5" fill="url(#streak)"/>
  <rect x="140" y="300" width="300" height="7" rx="3.5" fill="url(#streak)" opacity=".8"/>
  <rect x="20" y="390" width="440" height="14" rx="7" fill="url(#streak)"/>
  <circle cx="420" cy="205" r="12" fill="#fff6e6"/><circle cx="440" cy="303" r="8" fill="#fff6e6"/>
  <circle cx="460" cy="397" r="16" fill="#fff6e6"/>
</g>
<g fill="#f6ead6" opacity=".7"><circle cx="80" cy="90" r="2"/><circle cx="520" cy="70" r="1.5"/>
<circle cx="470" cy="520" r="2"/><circle cx="120" cy="480" r="1.5"/><circle cx="300" cy="60" r="1.2"/></g>''')

# Velvet Interstate: burgundy to amber, a road to the horizon.
cover('velvet-interstate', '''
<linearGradient id="v" x1="0" y1="0" x2="0" y2="1">
  <stop offset="0" stop-color="#3a0d1f"/><stop offset=".5" stop-color="#8c2a3a"/><stop offset=".62" stop-color="#f0a460"/>
  <stop offset=".63" stop-color="#2a0b17"/><stop offset="1" stop-color="#14050b"/>
</linearGradient>''', '''
<rect width="600" height="600" fill="url(#v)"/>
<path d="M285 378 L315 378 L470 600 L130 600Z" fill="#1e0810"/>
<g stroke="#f3c27a" stroke-width="5" stroke-linecap="round">
  <line x1="300" y1="392" x2="300" y2="405"/><line x1="300" y1="430" x2="300" y2="452"/>
  <line x1="300" y1="490" x2="300" y2="525"/><line x1="300" y1="565" x2="300" y2="600"/>
</g>
<ellipse cx="300" cy="376" rx="220" ry="18" fill="#ffcf8a" opacity=".35"/>''')

# Glasshouse: mint and lavender panes.
cover('glasshouse', '''
<linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
  <stop offset="0" stop-color="#cfeee0"/><stop offset="1" stop-color="#b9b0ec"/>
</linearGradient>''', '''
<rect width="600" height="600" fill="url(#g)"/>
<g fill="#ffffff" fill-opacity=".38" stroke="#5f5a8c" stroke-opacity=".35" stroke-width="3">
  <rect x="70" y="80" width="200" height="200"/><rect x="290" y="80" width="240" height="140"/>
  <rect x="290" y="240" width="110" height="280"/><rect x="420" y="240" width="110" height="130"/>
  <rect x="70" y="300" width="200" height="220"/><rect x="420" y="390" width="110" height="130"/>
</g>
<circle cx="190" cy="200" r="64" fill="#7b6fd0" opacity=".55"/>
<circle cx="460" cy="440" r="40" fill="#5fb894" opacity=".6"/>''')

# Northbound in July: wheat field and pale sky.
cover('northbound-in-july', '''
<linearGradient id="s" x1="0" y1="0" x2="0" y2="1">
  <stop offset="0" stop-color="#9cc7e6"/><stop offset="1" stop-color="#e9f1f2"/>
</linearGradient>
<linearGradient id="f" x1="0" y1="0" x2="0" y2="1">
  <stop offset="0" stop-color="#e2b24d"/><stop offset="1" stop-color="#a6701f"/>
</linearGradient>''', '''
<rect width="600" height="600" fill="url(#s)"/>
<rect y="330" width="600" height="270" fill="url(#f)"/>
<rect y="326" width="600" height="6" fill="#4b3a1c" opacity=".55"/>
<g stroke="#8d5c18" stroke-opacity=".45" stroke-width="2">
  <line x1="0" y1="380" x2="600" y2="372"/><line x1="0" y1="440" x2="600" y2="430"/><line x1="0" y1="510" x2="600" y2="498"/>
</g>
<rect x="408" y="286" width="44" height="42" fill="#7d2a20"/><path d="M402 290 L430 266 L458 290Z" fill="#5a1d17"/>''')

# Undertow: blue-grey ripples.
cover('undertow', '''
<radialGradient id="u" cx=".45" cy=".55" r=".7">
  <stop offset="0" stop-color="#6f8fa8"/><stop offset="1" stop-color="#1c2a36"/>
</radialGradient>''', '''
<rect width="600" height="600" fill="url(#u)"/>
<g fill="none" stroke="#dfe9f2" stroke-opacity=".25" stroke-width="3">
  <circle cx="270" cy="330" r="40"/><circle cx="270" cy="330" r="90"/><circle cx="270" cy="330" r="150"/>
  <circle cx="270" cy="330" r="220"/><circle cx="270" cy="330" r="300"/>
</g>''')

# Lantern Weather: deep green with warm lantern dots.
cover('lantern-weather', '''
<linearGradient id="l" x1="0" y1="0" x2="0" y2="1">
  <stop offset="0" stop-color="#0f2a22"/><stop offset="1" stop-color="#06140f"/>
</linearGradient>
<radialGradient id="glow"><stop offset="0" stop-color="#ffd19a"/><stop offset=".4" stop-color="#f08a3e"/>
<stop offset="1" stop-color="#f08a3e" stop-opacity="0"/></radialGradient>''', '''
<rect width="600" height="600" fill="url(#l)"/>
<path d="M0 150 Q300 230 600 140" stroke="#3b5a4c" stroke-width="2" fill="none"/>
<circle cx="110" cy="170" r="34" fill="url(#glow)"/><circle cx="250" cy="196" r="44" fill="url(#glow)"/>
<circle cx="400" cy="190" r="38" fill="url(#glow)"/><circle cx="520" cy="160" r="28" fill="url(#glow)"/>
<circle cx="300" cy="430" r="120" fill="url(#glow)" opacity=".25"/>''')
# Champagne Hour: warm gold bokeh, soft rose light (warm, nostalgic).
cover('champagne-hour', '''
<radialGradient id="ch" cx=".35" cy=".3" r=".9">
  <stop offset="0" stop-color="#f6e1b8"/><stop offset=".45" stop-color="#c9975a"/><stop offset="1" stop-color="#3a2614"/>
</radialGradient>
<radialGradient id="bk"><stop offset="0" stop-color="#fff4dc" stop-opacity=".9"/><stop offset="1" stop-color="#fff4dc" stop-opacity="0"/></radialGradient>
<radialGradient id="rose"><stop offset="0" stop-color="#f1b9a8" stop-opacity=".8"/><stop offset="1" stop-color="#f1b9a8" stop-opacity="0"/></radialGradient>''', '''
<rect width="600" height="600" fill="url(#ch)"/>
<circle cx="460" cy="430" r="190" fill="url(#rose)"/>
<g fill="url(#bk)"><circle cx="150" cy="140" r="58"/><circle cx="300" cy="96" r="34"/><circle cx="420" cy="180" r="46"/>
<circle cx="110" cy="330" r="28"/><circle cx="520" cy="300" r="22"/><circle cx="240" cy="420" r="40"/><circle cx="380" cy="520" r="30"/></g>
<rect x="0" y="520" width="600" height="80" fill="#2a1a0d" opacity=".35"/>''')

# Soft Hours: blush and peach with a bloom of light (intimate, romantic).
cover('soft-hours', '''
<linearGradient id="sh" x1="0" y1="0" x2="1" y2="1">
  <stop offset="0" stop-color="#f7d6cf"/><stop offset=".5" stop-color="#e9a3a6"/><stop offset="1" stop-color="#9c5a6e"/>
</linearGradient>
<radialGradient id="bloom" cx=".5" cy=".5" r=".5"><stop offset="0" stop-color="#fff3ea"/><stop offset=".55" stop-color="#ffd9c4" stop-opacity=".6"/>
<stop offset="1" stop-color="#ffd9c4" stop-opacity="0"/></radialGradient>''', '''
<rect width="600" height="600" fill="url(#sh)"/>
<circle cx="250" cy="260" r="210" fill="url(#bloom)"/>
<path d="M300 600 C292 470 310 400 290 300" stroke="#7a3d4f" stroke-width="5" fill="none" opacity=".7"/>
<path d="M291 330 C250 300 236 262 250 236 C276 250 296 284 291 330Z" fill="#b8566c" opacity=".85"/>
<path d="M296 360 C338 338 360 300 350 270 C320 282 300 318 296 360Z" fill="#c96a7b" opacity=".8"/>''')

# Undercurrent: ink blue with cold light rays and rising bubbles (submerged, moody).
cover('undercurrent', '''
<linearGradient id="uc" x1="0" y1="0" x2="0" y2="1">
  <stop offset="0" stop-color="#1d4f86"/><stop offset=".55" stop-color="#0b2147"/><stop offset="1" stop-color="#030a1a"/>
</linearGradient>
<linearGradient id="ray" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#9fe6f2" stop-opacity=".45"/>
<stop offset="1" stop-color="#9fe6f2" stop-opacity="0"/></linearGradient>''', '''
<rect width="600" height="600" fill="url(#uc)"/>
<g fill="url(#ray)"><path d="M220 0 L270 0 L200 420 L150 420Z"/><path d="M330 0 L360 0 L330 380 L290 380Z"/>
<path d="M420 0 L470 0 L470 330 L420 330Z" opacity=".6"/></g>
<g fill="none" stroke="#bdeef7" stroke-opacity=".55" stroke-width="2.5"><circle cx="300" cy="470" r="9"/><circle cx="320" cy="420" r="6"/>
<circle cx="292" cy="372" r="4"/><circle cx="330" cy="330" r="3"/></g>
<path d="M190 600 C210 520 260 500 300 520 S380 560 400 600Z" fill="#020712" opacity=".8"/>''')
print('covers written to', OUT)
