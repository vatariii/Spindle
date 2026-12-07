"""A private, personal-listening Spotify test harness. Developer use only.

Run it with ``python -m experiments.spotify_personal`` (mock mode, no network, the default).
It is not part of the released app, is not packaged, and has no connection to Twitch, OBS,
chat bots, overlays or viewer events. Live mode talks to the Spotify Web API on behalf of the
person running it, for their own listening, and only after they acknowledge that.
"""
