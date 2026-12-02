"""Provider resolution and fallback registry."""

from __future__ import annotations

from typing import Optional

import httpx

from ..cache import ExpiringTokenStore, FlagRegistry
from ..config import AppConfig
from ..exceptions import ServiceNotConfiguredError
from .base import MusicProvider
from .lastfm import LastFmProvider
from .listenbrainz import ListenBrainzProvider
from .spotify import SpotifyProvider

PROVIDER_DISPLAY_NAMES: dict[str, str] = {
    "spotify": "Spotify",
    "lastfm": "Last.fm",
    "listenbrainz": "ListenBrainz",
}


class ProviderRegistry:
    """Manages provider instances and selects the active provider."""

    def __init__(
        self,
        config: AppConfig,
        client: httpx.Client,
        token_store: ExpiringTokenStore,
        unsupported_flags: FlagRegistry,
    ) -> None:
        self._config = config
        self._spotify = SpotifyProvider(config.spotify, client, token_store, unsupported_flags)
        self._lastfm = LastFmProvider(config.lastfm, client, spotify_provider=self._spotify)
        self._listenbrainz = ListenBrainzProvider(
            config.listenbrainz, client, spotify_provider=self._spotify
        )
        self._providers: tuple[MusicProvider, ...] = (
            self._spotify,
            self._lastfm,
            self._listenbrainz,
        )
        self._by_name: dict[str, MusicProvider] = {p.name: p for p in self._providers}

    def configured_names(self) -> list[str]:
        """Return ordered list of configured provider identifiers."""
        return [p.name for p in self._providers if p.is_configured()]

    def resolve(self, preferred: Optional[str] = None) -> MusicProvider:
        """
        Resolve the active provider using an explicit preference, MUSIC_SERVICE env var,
        or priority order (spotify -> lastfm -> listenbrainz).
        """
        candidate = (preferred or self._config.music_service or "").strip().lower()
        if candidate and candidate in self._by_name:
            provider = self._by_name[candidate]
            if provider.is_configured():
                return provider

        for provider in self._providers:
            if provider.is_configured():
                return provider

        raise ServiceNotConfiguredError()
