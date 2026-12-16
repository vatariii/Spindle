"""Turns a viewer's text or Spotify link into a request (:class:`spindle.models.Track`).

A link is read only when it is Spotify's own (``open.spotify.com`` or a ``spotify:track:`` URI);
another service's link is never searched for or converted. Short links (``spotify.link``) are
refused rather than followed.
"""
from __future__ import annotations

from ...catalog import CatalogError, CatalogUnavailable
from ..contracts import Availability, ProviderError, RateLimited, Rating, Unsupported
from ..session import track_from_provider

_OWN_PREFIXES = ('spotify:', 'https://open.spotify.com/', 'http://open.spotify.com/', 'open.spotify.com/',
                 'https://spotify.link/', 'spotify.link/', 'https://spotify.app.link/')


class SpotifyCatalog:
    display_name = 'Spotify'

    def __init__(self, provider, covers=None):
        self.provider = provider
        self.covers = covers

    def is_link(self, text: str) -> bool:
        return text.strip().lower().startswith(_OWN_PREFIXES)

    def best(self, query: str, prefer_clean: bool = False):
        query = query.strip()
        link = self.is_link(query)
        try:
            found = [self.provider.resolve(query)] if link else self.provider.search(query, 10)
        except Unsupported as exc:
            raise CatalogError(str(exc)) from None          # a playlist link, a short link, ...
        except RateLimited:
            raise CatalogUnavailable('Spotify asked Spindle to slow down. Try again in a minute.') from None
        except ProviderError:
            if link:
                raise CatalogError('Spotify could not find that song link.') from None
            raise CatalogUnavailable('Spotify search is unavailable right now. Try again shortly.') from None
        found = [t for t in found if t.ref.provider == self.provider.id]
        if not found:
            raise CatalogError('I could not find that song. Try including the artist or pasting a Spotify song link.')
        chosen = found[0]
        if prefer_clean and chosen.rating is Rating.EXPLICIT:
            # Spotify marks explicit recordings only; one not marked is the best clean match it offers.
            title = chosen.title.casefold()
            chosen = next((t for t in found if t.rating is not Rating.EXPLICIT and t.title.casefold() == title),
                          chosen)
        if chosen.availability is Availability.UNAVAILABLE:
            raise CatalogError(f'{chosen.title} cannot be played on Spotify here.')
        if self.covers is not None and chosen.artwork:
            self.covers.remember(chosen.ref.native_id, chosen.artwork)
        return track_from_provider(chosen, self.display_name)
