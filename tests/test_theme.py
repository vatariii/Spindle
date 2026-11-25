"""Theme engine: real colour extraction, contrast guarantees, intensity and transitions."""
import random

import pytest

from spindle.gui import theme as t


def pixels(*weighted):
    """[(rgb, count), ...] -> flat pixel list, shuffled deterministically."""
    out = []
    for rgb, count in weighted:
        out += [rgb] * count
    random.Random(7).shuffle(out)
    return out


WARM_CHAMPAGNE = pixels(((233, 205, 160), 900), ((201, 152, 90), 700), ((240, 190, 170), 300), ((70, 48, 26), 400))
OCEANIC = pixels(((13, 42, 58), 900), ((31, 106, 115), 800), ((241, 180, 140), 250), ((7, 29, 38), 600))
ROSE = pixels(((247, 214, 207), 700), ((233, 163, 166), 800), ((156, 90, 110), 400), ((255, 243, 234), 300))
SUBMERGED = pixels(((11, 33, 71), 900), ((29, 79, 134), 700), ((3, 10, 26), 800), ((159, 230, 242), 120))
MONOCHROME = pixels(((20, 20, 20), 800), ((128, 128, 128), 800), ((235, 235, 235), 600))
VERY_LIGHT = pixels(((250, 248, 244), 1500), ((236, 232, 226), 600), ((220, 214, 205), 200))
NEON = pixels(((255, 0, 200), 900), ((0, 255, 60), 900), ((20, 0, 30), 500))
ALL = {'champagne': WARM_CHAMPAGNE, 'oceanic': OCEANIC, 'rose': ROSE, 'submerged': SUBMERGED,
       'monochrome': MONOCHROME, 'very_light': VERY_LIGHT, 'neon': NEON}


def test_contrast_ratio_matches_wcag_reference_values():
    assert t.contrast((255, 255, 255), (0, 0, 0)) == pytest.approx(21.0, rel=1e-3)
    assert t.contrast((119, 119, 119), (255, 255, 255)) == pytest.approx(4.48, abs=0.02)


def test_extraction_follows_the_cover_hue():
    warm, ocean, sub = (t.extract(p) for p in (WARM_CHAMPAGNE, OCEANIC, SUBMERGED))
    assert t.hue(warm.accent) < 60 or t.hue(warm.accent) > 330        # warm accent
    assert 150 < t.hue(ocean.field) < 220                              # teal field
    assert 190 < t.hue(sub.field) < 250                                # deep blue field
    assert not warm.neutral and not ocean.neutral


@pytest.mark.parametrize('name', sorted(ALL))
@pytest.mark.parametrize('intensity', ['off', 'subtle', 'rich'])
def test_text_stays_readable_over_the_brightest_composited_background(name, intensity):
    tokens = t.tokens_for(t.extract(ALL[name]), intensity)
    worst = t.brightest_background(tokens)
    assert t.contrast(tokens.text, worst) >= 7.0
    assert t.contrast(t.over(tokens.muted, worst), worst) >= 4.5
    assert t.contrast(t.over(tokens.faint, worst), worst) >= 3.0
    assert t.contrast(tokens.accent, worst) >= 4.5           # handles and links are text
    assert t.contrast(tokens.focus, worst) >= 3.0


@pytest.mark.parametrize('name', sorted(ALL))
def test_status_colours_never_take_the_album_accent(name):
    tokens = t.tokens_for(t.extract(ALL[name]), 'rich')
    assert (tokens.ok, tokens.wait, tokens.bad) == (t.OK, t.WAIT, t.BAD)


def test_monochrome_and_missing_covers_use_the_neutral_vatari_palette():
    mono = t.extract(MONOCHROME)
    assert mono.neutral
    assert t.extract([]).neutral
    assert t.tokens_for(t.NEUTRAL, 'rich').accent == t.tokens_for(t.extract([]), 'rich').accent


def test_bright_covers_get_a_darker_veil_and_quieter_art_layer():
    light = t.tokens_for(t.extract(VERY_LIGHT), 'rich')
    dark = t.tokens_for(t.extract(SUBMERGED), 'rich')
    assert light.veil > dark.veil
    assert light.art_opacity < dark.art_opacity


def test_neon_covers_are_tamed():
    tokens = t.tokens_for(t.extract(NEON), 'rich')
    assert t.saturation(tokens.accent) <= 0.82
    assert t.lightness(tokens.base) <= 0.12


def test_intensity_off_hides_album_layers_but_keeps_text_and_status():
    off = t.tokens_for(t.extract(OCEANIC), 'off')
    rich = t.tokens_for(t.extract(OCEANIC), 'rich')
    assert off.art_opacity == 0 and off.glow == 0
    assert rich.glow > t.tokens_for(t.extract(OCEANIC), 'subtle').glow > 0
    assert off.text == rich.text


def test_interpolation_is_smooth_and_hits_both_ends():
    a = t.tokens_for(t.extract(OCEANIC), 'rich')
    b = t.tokens_for(t.extract(WARM_CHAMPAGNE), 'rich')
    assert t.mix(a, b, 0.0) == a and t.mix(a, b, 1.0) == b
    mid = t.mix(a, b, 0.5)
    for start, end, middle in zip(a.base, b.base, mid.base):
        assert min(start, end) <= middle <= max(start, end)


def test_extraction_is_deterministic():
    assert t.extract(OCEANIC) == t.extract(list(OCEANIC))
