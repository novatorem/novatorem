"""Spotify Web API provider with token caching, episode/local support, and 403 fallback."""

from __future__ import annotations

import random
from base64 import b64encode
from typing import Any, Callable, Optional, TypeVar
from urllib.parse import quote

import httpx

from ..cache import ExpiringTokenStore, FlagRegistry
from ..config import SpotifyConfig, validate_http_url
from ..exceptions import APIError, AuthenticationError, NoTracksError
from ..models import AudioProfile, NowPlayingTrack
from .base import run_parallel, synthesize_audio_profile

TImg = TypeVar("TImg")


class SpotifyProvider:
    """MusicProvider implementation for Spotify."""

    name = "spotify"

    def __init__(
        self,
        config: SpotifyConfig,
        client: httpx.Client,
        token_store: ExpiringTokenStore,
        unsupported_flags: FlagRegistry,
    ) -> None:
        self._config = config
        self._client = client
        self._tokens = token_store
        self._unsupported = unsupported_flags

    def is_configured(self) -> bool:
        return self._config.is_configured()

    @property
    def _token_cache_key(self) -> str:
        return f"spotify:{self._config.client_id}:{self._config.refresh_token[:12]}"

    @property
    def _audio_disabled_key(self) -> str:
        return f"spotify_audio_disabled:{self._config.client_id}"

    def _auth_header(self) -> str:
        credentials = f"{self._config.client_id}:{self._config.client_secret}"
        return b64encode(credentials.encode("utf-8")).decode("ascii")

    def _refresh_access_token(self) -> str:
        try:
            resp = self._client.post(
                self._config.token_url,
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": self._config.refresh_token,
                },
                headers={"Authorization": f"Basic {self._auth_header()}"},
            )
            if resp.status_code in (400, 401):
                raise AuthenticationError("Spotify", resp.text)
            if not resp.is_success:
                raise AuthenticationError("Spotify", f"HTTP {resp.status_code}")
            payload = resp.json()
            token = payload.get("access_token")
            if not token:
                raise AuthenticationError("Spotify", "No access_token in response")
            expires_in = float(payload.get("expires_in", 3600))
            self._tokens.set(self._token_cache_key, str(token), max(60.0, expires_in - 60.0))
            return str(token)
        except httpx.RequestError as exc:
            raise AuthenticationError("Spotify", str(exc)) from exc
        except ValueError as exc:
            raise AuthenticationError("Spotify", "Invalid JSON token response") from exc

    def _get_token(self) -> str:
        cached = self._tokens.get(self._token_cache_key)
        if cached:
            return cached
        return self._refresh_access_token()

    def _api_get(self, url: str, retry_on_auth_error: bool = True) -> dict[str, Any]:
        token = self._get_token()
        try:
            resp = self._client.get(url, headers={"Authorization": f"Bearer {token}"})
        except httpx.RequestError as exc:
            raise APIError("Spotify", 0, str(exc)) from exc

        if resp.status_code == 401:
            if retry_on_auth_error:
                self._tokens.invalidate(self._token_cache_key)
                return self._api_get(url, retry_on_auth_error=False)
            raise AuthenticationError("Spotify", "Unauthorized after token refresh")

        if resp.status_code == 204:
            raise NoTracksError("Spotify")

        if not resp.is_success:
            raise APIError("Spotify", resp.status_code, resp.text)

        try:
            data = resp.json()
        except ValueError as exc:
            raise APIError("Spotify", resp.status_code, "Invalid JSON payload") from exc

        if not isinstance(data, dict):
            raise APIError("Spotify", resp.status_code, "Unexpected JSON structure")
        return data

    def search_track(self, query: str) -> dict[str, Any]:
        """Search Spotify tracks for enrichment."""
        url = f"{self._config.search_url}?q={quote(query)}&type=track&limit=1"
        return self._api_get(url)

    def fetch_audio_profile(
        self,
        track_id: str,
        artist: str,
        title: str,
    ) -> AudioProfile:
        """
        Fetch Spotify audio features, memoizing 401/403 restrictions so
        subsequent requests skip dead round-trips and use synthesized profiles.
        """
        if not track_id or self._unsupported.is_marked(self._audio_disabled_key):
            return synthesize_audio_profile(artist, title)

        token = self._get_token()
        url = f"{self._config.audio_features_url}/{quote(track_id, safe='')}"
        try:
            resp = self._client.get(url, headers={"Authorization": f"Bearer {token}"})
            if resp.status_code in (401, 403):
                self._unsupported.mark(self._audio_disabled_key)
                return synthesize_audio_profile(artist, title)
            if not resp.is_success:
                return synthesize_audio_profile(artist, title)
            data = resp.json()
            if not isinstance(data, dict) or "tempo" not in data:
                return synthesize_audio_profile(artist, title)
            energy_raw = data.get("energy")
            dance_raw = data.get("danceability")
            return AudioProfile(
                bpm=float(data.get("tempo") or 120.0),
                energy=float(energy_raw) if energy_raw is not None else 0.6,
                danceability=float(dance_raw) if dance_raw is not None else 0.6,
            )
        except (httpx.RequestError, ValueError, TypeError):
            return synthesize_audio_profile(artist, title)

    @staticmethod
    def _select_cover_url(images: list[dict[str, Any]]) -> Optional[str]:
        """Pick medium (~300px) or smaller thumbnail to keep SVG payload compact."""
        if not images:
            return None
        candidate = images[1] if len(images) > 1 else images[-1]
        url = validate_http_url(candidate.get("url"))
        if url:
            return url
        for img in images:
            fallback = validate_http_url(img.get("url"))
            if fallback:
                return fallback
        return None

    def _parse_item(
        self,
        item: dict[str, Any],
        is_playing: bool,
        progress_ms: int = 0,
        playing_type: str = "track",
    ) -> tuple[NowPlayingTrack, str]:
        is_episode = playing_type == "episode" or item.get("type") == "episode"
        is_local = bool(item.get("is_local", False))

        if is_episode:
            show = item.get("show") or {}
            title = str(item.get("name") or "Unknown Episode")
            artist = str(show.get("publisher") or show.get("name") or "Unknown Podcast")
            album = str(show.get("name") or "")
            cover_url = self._select_cover_url(item.get("images") or show.get("images") or [])
            track_url = validate_http_url((item.get("external_urls") or {}).get("spotify"))
            artist_url = validate_http_url((show.get("external_urls") or {}).get("spotify"))
            track_id = ""  # Spotify audio-features does not apply to podcast episodes
        else:
            artists = item.get("artists") or []
            first_artist = artists[0] if artists and isinstance(artists[0], dict) else {}
            album_obj = item.get("album") or {}

            title = str(item.get("name") or "Unknown Track")
            artist = str(first_artist.get("name") or "Unknown Artist")
            album = str(album_obj.get("name") or "")
            cover_url = self._select_cover_url(album_obj.get("images") or [])
            track_url = validate_http_url((item.get("external_urls") or {}).get("spotify"))
            artist_url = validate_http_url((first_artist.get("external_urls") or {}).get("spotify"))

            raw_id = item.get("id") or ""
            if not raw_id and not is_local:
                uri = str(item.get("uri") or "")
                if uri.startswith("spotify:track:"):
                    raw_id = uri.split(":")[-1]
            track_id = "" if is_local else str(raw_id)

        duration_ms = int(item.get("duration_ms") or 0)
        base_track = NowPlayingTrack(
            provider=self.name,
            title=title,
            artist=artist,
            album=album,
            is_playing=is_playing,
            track_url=track_url,
            artist_url=artist_url,
            cover_url=cover_url,
            duration_ms=duration_ms,
            progress_ms=progress_ms,
            audio=synthesize_audio_profile(artist, title),
        )
        return base_track, track_id

    def _fetch_raw_now_playing(self) -> tuple[NowPlayingTrack, str]:
        """Fetch currently playing item or fall back to recently played tracks."""
        is_playing = False
        progress_ms = 0
        playing_type = "track"
        item: Optional[dict[str, Any]] = None

        try:
            data = self._api_get(self._config.now_playing_url)
            if data and isinstance(data.get("item"), dict):
                item = data["item"]
                is_playing = bool(data.get("is_playing", False))
                progress_ms = int(data.get("progress_ms") or 0)
                playing_type = str(data.get("currently_playing_type") or "track")
        except NoTracksError:
            item = None

        if item is None:
            recent = self._api_get(f"{self._config.recently_played_url}?limit=10")
            items = recent.get("items") or []
            if not items:
                raise NoTracksError("Spotify")
            selected = items[random.randint(0, len(items) - 1)]
            item = selected.get("track") if isinstance(selected, dict) else None
            if not isinstance(item, dict):
                raise NoTracksError("Spotify")
            is_playing = False
            progress_ms = 0
            playing_type = str(item.get("type") or "track")

        return self._parse_item(item, is_playing, progress_ms, playing_type)

    @staticmethod
    def _with_audio(track: NowPlayingTrack, audio: AudioProfile) -> NowPlayingTrack:
        return NowPlayingTrack(
            provider=track.provider,
            title=track.title,
            artist=track.artist,
            album=track.album,
            is_playing=track.is_playing,
            track_url=track.track_url,
            artist_url=track.artist_url,
            cover_url=track.cover_url,
            duration_ms=track.duration_ms,
            progress_ms=track.progress_ms,
            audio=audio,
        )

    def fetch_now_playing(self) -> NowPlayingTrack:
        """Fetch normalized playback state with audio profile."""
        track, track_id = self._fetch_raw_now_playing()
        audio = self.fetch_audio_profile(track_id, track.artist, track.title)
        return self._with_audio(track, audio)

    def fetch_with_image(
        self, load_image: Callable[[Optional[str]], TImg]
    ) -> tuple[NowPlayingTrack, TImg]:
        """Fetch audio profile and cover image concurrently after track lookup."""
        track, track_id = self._fetch_raw_now_playing()
        audio, image = run_parallel(
            lambda: self.fetch_audio_profile(track_id, track.artist, track.title),
            lambda: load_image(track.cover_url),
        )
        return self._with_audio(track, audio), image
