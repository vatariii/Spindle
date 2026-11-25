"""Animated album artwork for Spindle's presentation layer.

Presentation only. Nothing in this package touches request delivery, Twitch,
the queue store or Apple Music's queue. It looks up an album's official
animated cover (Apple's own motion artwork, served from Apple's CDN), caches
the finite video locally and plays it muted.

Method credit: the lookup and caching approach follows the method documented
by Tonearm (https://github.com/m8tec/tonearm, GPL-2.0-or-later). This package
is an independent Python implementation of that method; no Tonearm source code
is included. See NOTICE.md at the repository root.

Privacy: only the playing album's artist and album title (and, for the public
iTunes catalog fallback, those same words or a numeric album ID) leave the
machine. No Twitch identity, requester name, credential, Apple Music token or
request history is sent. Nothing is looked up until the streamer has seen the
artwork notice.
"""
