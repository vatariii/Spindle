"""Provider contracts for a future multi-provider Spindle. Not used by the released app yet."""
from .contracts import (APPLE_MUSIC, SYNTHETIC, Availability, CallMeter, Capability, Device, MusicProvider,
                        Outcome, PlaybackSnapshot, ProviderError, ProviderId, ProviderMismatch, ProviderTrack,
                        Provenance, QueueSnapshot, Rating, SubmitResult, TrackRef, Unsupported, require, submit)

__all__ = ['APPLE_MUSIC', 'SYNTHETIC', 'Availability', 'CallMeter', 'Capability', 'Device', 'MusicProvider',
           'Outcome', 'PlaybackSnapshot', 'ProviderError', 'ProviderId', 'ProviderMismatch', 'ProviderTrack',
           'Provenance', 'QueueSnapshot', 'Rating', 'SubmitResult', 'TrackRef', 'Unsupported', 'require', 'submit']
