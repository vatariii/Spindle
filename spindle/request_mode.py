"""How viewers may request songs: in chat (free), with Channel Points, or both.

The mode is derived from two settings, so an earlier version still reads the file correctly:
``channel_points_enabled`` (off: chat only) and ``channel_points_only`` (with it on: chat is closed to
viewers). The streamer and moderators can always use the chat command. "Requests on or off"
(``requests_enabled``) is a separate switch and closes every way at once.
"""
from __future__ import annotations

CHAT, POINTS, BOTH = 'chat', 'points', 'both'
MODES = ((CHAT, 'Chat only'), (POINTS, 'Channel Points only'), (BOTH, 'Both'))

# What a sentence about a Channel Points problem says about chat, and what is true instead when
# viewers can only use Channel Points (see ``about_chat``).
CHAT_WORKS = 'Chat requests keep working.'
CHAT_CLOSED = 'Until then viewers cannot request songs: requests are set to Channel Points only.'


def request_mode(settings) -> str:
    if getattr(settings, 'channel_points_enabled', False) is not True:
        return CHAT
    return POINTS if getattr(settings, 'channel_points_only', False) is True else BOTH


def set_request_mode(settings, mode: str) -> None:
    """Raises ValueError for a mode that does not exist; the caller saves the settings."""
    if mode not in dict(MODES):
        raise ValueError(mode)
    settings.channel_points_enabled = mode != CHAT
    settings.channel_points_only = mode == POINTS


def about_chat(settings, sentence: str) -> str:
    """``sentence`` as it is true now: with Channel Points only, chat requests do not keep working."""
    return sentence.replace(CHAT_WORKS, CHAT_CLOSED) if request_mode(settings) == POINTS else sentence


def reward_name(settings) -> str:
    """The chosen reward in quotation marks, or '' when none is chosen (or its name is not known)."""
    if not getattr(settings, 'channel_points_reward_id', ''):
        return ''
    title = str(getattr(settings, 'channel_points_reward_title', '') or '').strip()
    return f'"{title}"' if title else ''


def how_viewers_request(settings, problem: str = '', closed: str = '') -> str:
    """For the guide and the empty lists. ``problem``: why Channel Points requests are not taken now.
    ``closed``: how the reward was closed in Twitch ('paused', 'turned off') when Spindle last saw it."""
    mode, reward = request_mode(settings), reward_name(settings) or 'your reward'
    if mode == BOTH and problem:
        return 'Viewers can type !sr and a song in chat. Channel Points requests are not being taken right now.'
    if mode == POINTS and problem:
        return problem
    seen = f' It was {closed} in Twitch when Spindle last checked.' if closed else ''
    if mode == POINTS:
        return f'Viewers redeem {reward} with Channel Points and type a song.{seen}'
    if mode == BOTH:
        return (f'Viewers can type !sr and a song in chat, or redeem {reward} with Channel Points.'
                + seen.replace(' It was', ' The reward was'))
    return 'Viewers can type !sr followed by a song and artist in chat.'


def use_the_reward(settings, open_now: bool, closed: str = '') -> str:
    """The answer to a viewer's chat request while only Channel Points are taken. ``closed``: the reward
    was paused or turned off in Twitch when Spindle last saw it, and may be open again by now."""
    if not open_now:
        return 'Song requests use Channel Points here, and they cannot be taken right now.'
    reward = reward_name(settings)
    where = f'Redeem {reward}' if reward else 'Redeem the song request reward'
    return f'Song requests use Channel Points here. {where}{" when it is available" if closed else ""} and type your song.'
