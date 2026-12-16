"""Spotify, through the streamer's own Spotify developer app (Client ID only, PKCE sign-in).

Spindle has no Spotify app of its own and no Client ID of its own. Each streamer registers a
free app in Spotify's developer dashboard, pastes its Client ID into Settings and signs in with
their own account. Only the official Web API is called (see ``transport.ALLOWED``); nothing
here automates the Spotify app, uses private endpoints or shares credentials.

* ``auth`` / ``tokens`` / ``callback`` / ``pkce``: sign-in, refresh and the saved sign-in.
* ``transport`` / ``api`` / ``limits``: the allowed calls, Retry-After and quota pauses.
* ``parse`` / ``links``: Spotify objects and links, read locally.
* ``provider``: the :class:`~spindle.providers.contracts.MusicProvider` the app delivers to.
* ``account``: what Settings drives (Client ID, sign in, disconnect and delete).
"""
