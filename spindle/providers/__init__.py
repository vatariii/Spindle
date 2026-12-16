"""Provider contracts: Apple Music and Spotify (the streamer's own Spotify app)."""
from .contracts import (APPLE_MUSIC, SPOTIFY, SYNTHETIC, Availability, CallMeter, Capability, Device, MusicProvider,
                        Outcome, PlaybackSnapshot, ProviderError, ProviderId, ProviderMismatch, ProviderTrack,
                        Provenance, QueueSnapshot, Rating, SubmitResult, TrackRef, Unsupported, require, submit)

__all__ = ['APPLE_MUSIC', 'SPOTIFY', 'SYNTHETIC', 'Availability', 'CallMeter', 'Capability', 'Device', 'MusicProvider',
           'Outcome', 'PlaybackSnapshot', 'ProviderError', 'ProviderId', 'ProviderMismatch', 'ProviderTrack',
           'Provenance', 'QueueSnapshot', 'Rating', 'SubmitResult', 'TrackRef', 'Unsupported', 'require', 'submit']
