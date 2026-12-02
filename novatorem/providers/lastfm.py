"""Last.fm API provider."""

from __future__ import annotations

from typing import Any, Callable, Optional, TypeVar
from urllib.parse import quote

import httpx

from ..config import LastFmConfig, validate_http_url
from ..exceptions import APIError, NoTracksError
from ..models import AudioProfile, NowPlayingTrack
from .base import enrich_with_spotify, fetch_deezer_cover, run_parallel, synthesize_audio_profile
from .spotify import SpotifyProvider

TImg = TypeVar("TImg")


class LastFmProvider:
    """MusicProvider implementation for Last.fm."""

    name = "lastfm"

    def __init__(
        self,
        config: LastFmConfig,
        client: httpx.Client,
        spotify_provider: Optional[SpotifyProvider] = None,
    ) -> None:
        self._config = config
        self._client = client
        self._spotify = spotify_provider

    def is_configured(self) -> bool:
        return self._config.is_configured()

    def _api_get(self, params: dict[str, Any]) -> dict[str, Any]:
        query = {
            **params,
            "api_key": self._config.api_key,
            "format": "json",
        }
        try:
            resp = self._client.get(self._config.api_url, params=query)
        except httpx.RequestError as exc:
            raise APIError("Last.fm", 0, str(exc)) from exc

        if not resp.is_success:
            raise APIError("Last.fm", resp.status_code, resp.text)

        try:
            data = resp.json()
        except ValueError as exc:
            raise APIError("Last.fm", resp.status_code, "Invalid JSON payload") from exc

        if not isinstance(data, dict):
            raise APIError("Last.fm", resp.status_code, "Unexpected JSON structure")

        if "error" in data:
            raise APIError(
                "Last.fm",
                int(data.get("error") or 0),
                str(data.get("message") or "Unknown error"),
            )
        return data

    @staticmethod
    def _extract_image_url(images: list[dict[str, Any]]) -> Optional[str]:
        """Prefer Last.fm `large` (174s) to keep SVG cover payloads small."""
        for size in ("large", "extralarge", "medium", "small"):
            for img in images:
                if img.get("size") == size:
                    url = validate_http_url(img.get("#text"))
                    if url:
                        return url
        for img in images:
            url = validate_http_url(img.get("#text"))
            if url:
                return url
        return None

    @staticmethod
    def _extract_artist_name(artist_data: Any) -> str:
        if isinstance(artist_data, str) and artist_data:
            return artist_data
        if isinstance(artist_data, dict):
            return str(artist_data.get("name") or artist_data.get("#text") or "Unknown Artist")
        return "Unknown Artist"

    @staticmethod
    def _extract_artist_url(artist_data: Any, artist_name: str) -> str:
        if isinstance(artist_data, dict):
            url = validate_http_url(artist_data.get("url"))
            if url:
                return url
        if artist_name:
            return f"https://www.last.fm/music/{quote(artist_name.replace(' ', '+'), safe='+')}"
        return ""

    def _fetch_base_track(self) -> NowPlayingTrack:
        data = self._api_get(
            {
                "method": "user.getrecenttracks",
                "user": self._config.username,
                "limit": 1,
                "extended": 1,
            }
        )

        tracks = (data.get("recenttracks") or {}).get("track") or []
        if isinstance(tracks, dict):
            tracks = [tracks]
        if not tracks:
            raise NoTracksError("Last.fm")

        track = tracks[0]
        is_playing = (track.get("@attr") or {}).get("nowplaying") == "true"
        title = str(track.get("name") or "Unknown Track")
        artist_data = track.get("artist") or {}
        artist = self._extract_artist_name(artist_data)
        album_data = track.get("album") or {}
        album = str(album_data.get("#text") or "") if isinstance(album_data, dict) else ""

        cover_url = self._extract_image_url(track.get("image") or [])
        if cover_url and self._config.placeholder_hash in cover_url:
            cover_url = None
        if not cover_url:
            cover_url = fetch_deezer_cover(
                self._client, artist, title, self._config.deezer_search_url
            )

        track_url = validate_http_url(track.get("url"))
        artist_url = self._extract_artist_url(artist_data, artist)

        return NowPlayingTrack(
            provider=self.name,
            title=title,
            artist=artist,
            album=album,
            is_playing=is_playing,
            track_url=track_url,
            artist_url=artist_url,
            cover_url=cover_url,
            audio=synthesize_audio_profile(artist, title),
        )

    def _enrich_track(self, base: NowPlayingTrack) -> NowPlayingTrack:
        audio, spotify_url = enrich_with_spotify(self._spotify, base.artist, base.title)
        final_audio: AudioProfile = audio or base.audio
        final_track_url = validate_http_url(spotify_url) or base.track_url
        return NowPlayingTrack(
            provider=base.provider,
            title=base.title,
            artist=base.artist,
            album=base.album,
            is_playing=base.is_playing,
            track_url=final_track_url,
            artist_url=base.artist_url,
            cover_url=base.cover_url,
            audio=final_audio,
        )

    def fetch_now_playing(self) -> NowPlayingTrack:
        return self._enrich_track(self._fetch_base_track())

    def fetch_with_image(
        self, load_image: Callable[[Optional[str]], TImg]
    ) -> tuple[NowPlayingTrack, TImg]:
        base = self._fetch_base_track()
        enriched, image = run_parallel(
            lambda: self._enrich_track(base),
            lambda: load_image(base.cover_url),
        )
        return enriched, image
