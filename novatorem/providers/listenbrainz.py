"""ListenBrainz API provider with Cover Art Archive, metadata lookup, and Deezer fallback."""

from __future__ import annotations

from typing import Any, Callable, Optional, TypeVar
from urllib.parse import quote

import httpx

from ..cache import ThreadSafeTTLCache
from ..config import ListenBrainzConfig, validate_http_url
from ..exceptions import APIError, AuthenticationError, NoTracksError
from ..models import AudioProfile, NowPlayingTrack
from .base import (
    enrich_with_spotify,
    extract_spotify_track_id,
    fetch_deezer_cover,
    run_parallel,
    synthesize_audio_profile,
)
from .spotify import SpotifyProvider

TImg = TypeVar("TImg")


class ListenBrainzProvider:
    """MusicProvider implementation for ListenBrainz."""

    name = "listenbrainz"

    def __init__(
        self,
        config: ListenBrainzConfig,
        client: httpx.Client,
        spotify_provider: Optional[SpotifyProvider] = None,
    ) -> None:
        self._config = config
        self._client = client
        self._spotify = spotify_provider
        self._apple_music_cache: ThreadSafeTTLCache[str, str] = ThreadSafeTTLCache(
            maxsize=256, ttl=3600
        )

    def is_configured(self) -> bool:
        return self._config.is_configured()

    def _headers(self) -> dict[str, str]:
        headers = {
            "User-Agent": self._config.user_agent,
            "Accept": "application/json",
        }
        if self._config.user_token:
            headers["Authorization"] = f"Token {self._config.user_token}"
        return headers

    @staticmethod
    def _extract_error(resp: httpx.Response) -> str:
        try:
            data = resp.json()
            if isinstance(data, dict):
                return str(data.get("error") or data.get("message") or resp.text)
        except ValueError:
            pass
        return resp.text

    def _api_get(self, endpoint: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        url = f"{self._config.api_url.rstrip('/')}/{endpoint.lstrip('/')}"
        try:
            resp = self._client.get(url, headers=self._headers(), params=params)
        except httpx.RequestError as exc:
            raise APIError("ListenBrainz", 0, str(exc)) from exc

        if resp.status_code == 401:
            raise AuthenticationError("ListenBrainz", self._extract_error(resp))
        if not resp.is_success:
            raise APIError("ListenBrainz", resp.status_code, self._extract_error(resp))

        try:
            data = resp.json()
        except ValueError as exc:
            raise APIError("ListenBrainz", resp.status_code, "Invalid JSON payload") from exc

        if not isinstance(data, dict):
            raise APIError("ListenBrainz", resp.status_code, "Unexpected JSON structure")
        return data

    def _fetch_caa_cover(
        self,
        release_mbid: str = "",
        release_group_mbid: str = "",
    ) -> Optional[str]:
        base = self._config.cover_art_archive_url.rstrip("/")
        for entity, mbid in (("release", release_mbid), ("release-group", release_group_mbid)):
            if not mbid:
                continue
            url = f"{base}/{entity}/{quote(mbid, safe='')}"
            try:
                resp = self._client.get(url, headers={"User-Agent": self._config.user_agent})
                if not resp.is_success:
                    continue
                images = resp.json().get("images") or []
                if not images:
                    continue
                front = [img for img in images if img.get("front")]
                selected = front[0] if front else images[0]
                thumbs = selected.get("thumbnails") or {}
                candidate = (
                    thumbs.get("250")
                    or thumbs.get("500")
                    or thumbs.get("large")
                    or selected.get("image")
                )
                valid = validate_http_url(candidate)
                if valid:
                    return valid
            except (httpx.RequestError, ValueError):
                continue
        return None

    def _lookup_metadata(self, artist: str, title: str, album: str) -> dict[str, Any]:
        if not self._config.user_token or not artist or not title:
            return {}
        params: dict[str, str] = {
            "artist_name": artist,
            "recording_name": title,
        }
        if album:
            params["release_name"] = album
        try:
            return self._api_get("metadata/lookup/", params=params)
        except (APIError, AuthenticationError):
            return {}

    def _resolve_cover_url(
        self,
        mbid_mapping: dict[str, Any],
        additional_info: dict[str, Any],
        artist: str,
        title: str,
    ) -> Optional[str]:
        caa_id = mbid_mapping.get("caa_id")
        caa_release = mbid_mapping.get("caa_release_mbid") or ""
        if caa_id is not None and caa_release:
            base = self._config.cover_art_archive_url.rstrip("/")
            return f"{base}/release/{quote(str(caa_release), safe='')}/{caa_id}-250.jpg"

        release_mbid = str(
            mbid_mapping.get("release_mbid") or additional_info.get("release_mbid") or ""
        )
        release_group_mbid = str(
            mbid_mapping.get("release_group_mbid")
            or additional_info.get("release_group_mbid")
            or ""
        )
        if release_mbid or release_group_mbid:
            caa_cover = self._fetch_caa_cover(release_mbid, release_group_mbid)
            if caa_cover:
                return caa_cover

        return fetch_deezer_cover(self._client, artist, title, self._config.deezer_search_url)

    @staticmethod
    def _extract_artist_mbid(
        mbid_mapping: dict[str, Any],
        additional_info: dict[str, Any],
    ) -> str:
        for container in (mbid_mapping, additional_info):
            mbids = container.get("artist_mbids")
            if isinstance(mbids, list) and mbids and isinstance(mbids[0], str) and mbids[0]:
                return mbids[0]
        artists = mbid_mapping.get("artists")
        if isinstance(artists, list) and artists and isinstance(artists[0], dict):
            val = artists[0].get("artist_mbid")
            if isinstance(val, str) and val:
                return val
        single = additional_info.get("artist_mbid")
        return single if isinstance(single, str) else ""

    def _build_track_url(
        self,
        recording_mbid: str,
        release_mbid: str,
        additional_info: dict[str, Any],
        artist: str,
        title: str,
    ) -> str:
        if recording_mbid:
            return f"https://listenbrainz.org/track/{quote(recording_mbid, safe='')}/"
        for key in ("origin_url", "spotify_id"):
            valid = validate_http_url(additional_info.get(key))
            if valid:
                return valid
        if release_mbid:
            return f"https://listenbrainz.org/release/{quote(release_mbid, safe='')}/"
        apple_music_url = self._apple_music_track_url(artist, title)
        if apple_music_url:
            return apple_music_url
        return f"https://listenbrainz.org/user/{quote(self._config.username, safe='')}/"

    def _apple_music_track_url(self, artist: str, title: str) -> str:
        term = f"{artist} {title}".strip()
        if not term:
            return ""

        cache_key = f"{artist.strip().casefold()}\0{title.strip().casefold()}"
        cached_url = self._apple_music_cache.get(cache_key)
        if cached_url is not None:
            return cached_url

        search_url = f"https://music.apple.com/search?term={quote(term, safe='')}"
        try:
            resp = self._client.get(
                "https://itunes.apple.com/search",
                params={"term": term, "entity": "song", "limit": 5},
                timeout=1.5,
            )
            if not resp.is_success:
                return search_url
            data = resp.json()
        except (httpx.RequestError, ValueError):
            return search_url

        if not isinstance(data, dict):
            return search_url
        results = data.get("results")
        if not isinstance(results, list):
            return search_url
        expected_artist = artist.strip().casefold()
        expected_title = title.strip().casefold()
        for result in results:
            if not isinstance(result, dict):
                continue
            result_artist = str(result.get("artistName") or "").casefold()
            result_title = str(result.get("trackName") or "").strip().casefold()
            if result_title != expected_title or expected_artist not in result_artist:
                continue
            valid_url = validate_http_url(result.get("trackViewUrl"))
            if valid_url:
                self._apple_music_cache.set(cache_key, valid_url)
                return valid_url
        self._apple_music_cache.set(cache_key, search_url)
        return search_url

    @staticmethod
    def _build_artist_url(artist_mbid: str, artist_name: str) -> str:
        if artist_mbid:
            return f"https://listenbrainz.org/artist/{quote(artist_mbid, safe='')}/"
        if artist_name:
            return f"https://musicbrainz.org/search?query={quote(artist_name)}&type=artist"
        return ""

    def _fetch_base_track(self) -> tuple[NowPlayingTrack, str]:
        encoded_user = quote(self._config.username, safe="")
        listen: Optional[dict[str, Any]] = None
        is_playing = False

        try:
            now_data = self._api_get(f"user/{encoded_user}/playing-now")
            now_listens = (now_data.get("payload") or {}).get("listens") or []
            if now_listens:
                listen = now_listens[0]
                is_playing = True
        except APIError as exc:
            if 400 <= exc.upstream_status < 500:
                raise

        if listen is None:
            recent_data = self._api_get(f"user/{encoded_user}/listens", params={"count": 1})
            recent_listens = (recent_data.get("payload") or {}).get("listens") or []
            if not recent_listens:
                raise NoTracksError("ListenBrainz")
            listen = recent_listens[0]
            is_playing = False

        meta = listen.get("track_metadata") or {}
        additional_info = meta.get("additional_info") or {}
        mbid_mapping = meta.get("mbid_mapping") or {}

        title = str(meta.get("track_name") or "Unknown Track")
        artist = str(meta.get("artist_name") or "Unknown Artist")
        album = str(meta.get("release_name") or mbid_mapping.get("release_name") or "")

        if not mbid_mapping and not additional_info.get("release_mbid"):
            mbid_mapping = self._lookup_metadata(artist, title, album)

        recording_mbid = str(
            mbid_mapping.get("recording_mbid") or additional_info.get("recording_mbid") or ""
        )
        release_mbid = str(
            mbid_mapping.get("release_mbid") or additional_info.get("release_mbid") or ""
        )
        artist_mbid = self._extract_artist_mbid(mbid_mapping, additional_info)

        cover_url = self._resolve_cover_url(mbid_mapping, additional_info, artist, title)
        track_url = self._build_track_url(
            recording_mbid, release_mbid, additional_info, artist, title
        )
        artist_url = self._build_artist_url(artist_mbid, artist)

        duration_ms = int(additional_info.get("duration_ms") or 0)
        if not duration_ms and additional_info.get("duration"):
            try:
                duration_ms = int(float(additional_info["duration"]) * 1000)
            except (TypeError, ValueError):
                duration_ms = 0

        spotify_id = extract_spotify_track_id(
            str(additional_info.get("spotify_id") or additional_info.get("origin_url") or "")
        )

        base = NowPlayingTrack(
            provider=self.name,
            title=title,
            artist=artist,
            album=album,
            is_playing=is_playing,
            track_url=track_url,
            artist_url=artist_url,
            cover_url=cover_url,
            duration_ms=duration_ms,
            audio=synthesize_audio_profile(artist, title),
        )
        return base, spotify_id

    def _enrich_track(self, base: NowPlayingTrack, spotify_id: str) -> NowPlayingTrack:
        audio, spotify_url = enrich_with_spotify(
            self._spotify, base.artist, base.title, spotify_track_id=spotify_id
        )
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
            duration_ms=base.duration_ms,
            audio=final_audio,
        )

    def fetch_now_playing(self) -> NowPlayingTrack:
        base, spotify_id = self._fetch_base_track()
        return self._enrich_track(base, spotify_id)

    def fetch_with_image(
        self, load_image: Callable[[Optional[str]], TImg]
    ) -> tuple[NowPlayingTrack, TImg]:
        base, spotify_id = self._fetch_base_track()
        enriched, image = run_parallel(
            lambda: self._enrich_track(base, spotify_id),
            lambda: load_image(base.cover_url),
        )
        return enriched, image
