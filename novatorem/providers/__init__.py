"""Music provider implementations and registry."""

from __future__ import annotations

from .base import MusicProvider, synthesize_audio_profile
from .lastfm import LastFmProvider
from .listenbrainz import ListenBrainzProvider
from .registry import ProviderRegistry
from .spotify import SpotifyProvider

__all__ = [
    "LastFmProvider",
    "ListenBrainzProvider",
    "MusicProvider",
    "ProviderRegistry",
    "SpotifyProvider",
    "synthesize_audio_profile",
]
