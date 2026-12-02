"""Provider protocol and shared HTTP/metadata helpers."""

from __future__ import annotations

import hashlib
import re
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Callable, Optional, Protocol, TypeVar
from urllib.parse import quote

import httpx

from ..models import AudioProfile, NowPlayingTrack

if TYPE_CHECKING:
    from .spotify import SpotifyProvider

T1 = TypeVar("T1")
T2 = TypeVar("T2")


def run_parallel(fn_a: Callable[[], T1], fn_b: Callable[[], T2]) -> tuple[T1, T2]:
    """Execute two independent I/O tasks concurrently and return both results."""
    with ThreadPoolExecutor(max_workers=2) as executor:
        future_a = executor.submit(fn_a)
        future_b = executor.submit(fn_b)
        return future_a.result(), future_b.result()


DEFAULT_HTTP_TIMEOUT = httpx.Timeout(connect=1.5, read=3.0, write=3.0, pool=3.0)

SPOTIFY_TRACK_PATTERN = re.compile(
    r"(?:https?://open\.spotify\.com/track/|spotify:track:)([A-Za-z0-9]+)"
)


class MusicProvider(Protocol):
    """Formal contract implemented by every music service provider."""

    name: str

    def is_configured(self) -> bool:
        """Return True if all required credentials for this provider are set."""
        ...

    def fetch_now_playing(self) -> NowPlayingTrack:
        """Fetch current or most recently played track."""
        ...


def build_http_client() -> httpx.Client:
    """Create a pooled httpx.Client with strict connect/read timeouts."""
    return httpx.Client(timeout=DEFAULT_HTTP_TIMEOUT, follow_redirects=True)


def synthesize_audio_profile(artist: str, title: str) -> AudioProfile:
    """
    Generate a deterministic, natural-looking AudioProfile seeded by track
    metadata for providers or apps without Spotify audio-features access.
    """
    digest = hashlib.sha256(f"{artist}\0{title}".encode("utf-8")).digest()
    bpm = round(85.0 + (digest[0] / 255.0) * 70.0, 1)  # 85 - 155 BPM
    energy = round(0.35 + (digest[1] / 255.0) * 0.55, 2)  # 0.35 - 0.90
    danceability = round(0.35 + (digest[2] / 255.0) * 0.50, 2)  # 0.35 - 0.85
    return AudioProfile(bpm=bpm, energy=energy, danceability=danceability)


def extract_spotify_track_id(value: str) -> str:
    """Extract a Spotify track ID from an open.spotify.com URL or URI."""
    if not value:
        return ""
    match = SPOTIFY_TRACK_PATTERN.search(value)
    return match.group(1) if match else ""


def fetch_deezer_cover(
    client: httpx.Client,
    artist: str,
    title: str,
    search_url: str = "https://api.deezer.com/search",
) -> Optional[str]:
    """Fetch album art from Deezer's public search API (strict, then relaxed)."""
    if not artist or not title:
        return None

    queries = (
        f'artist:"{artist}" track:"{title}"',
        f"{artist} {title}",
    )

    for query in queries:
        try:
            resp = client.get(search_url, params={"q": query, "limit": 1})
            if not resp.is_success:
                continue
            tracks = resp.json().get("data") or []
            if tracks:
                album = tracks[0].get("album") or {}
                cover = album.get("cover_medium") or album.get("cover_big")
                if cover:
                    return str(cover)
        except (httpx.RequestError, ValueError):
            continue

    return None


def enrich_with_spotify(
    spotify_provider: Optional[SpotifyProvider],
    artist: str,
    title: str,
    spotify_track_id: str = "",
) -> tuple[Optional[AudioProfile], str]:
    """
    Optionally look up audio profile and Spotify track URL when Spotify is also
    configured. Falls back silently on errors.
    """
    if spotify_provider is None or not spotify_provider.is_configured():
        return None, ""

    if spotify_track_id:
        audio = spotify_provider.fetch_audio_profile(spotify_track_id, artist, title)
        return audio, f"https://open.spotify.com/track/{spotify_track_id}"

    fallback_url = f"https://open.spotify.com/search/{quote(f'{artist} {title}')}"
    try:
        search_query = f"artist:{artist} track:{title}"
        data = spotify_provider.search_track(search_query)
        items = (data.get("tracks") or {}).get("items") or []
        if not items:
            return None, fallback_url

        track = items[0]
        track_id = track.get("id") or ""
        track_url = (track.get("external_urls") or {}).get("spotify", "")
        if not track_id:
            return None, track_url or fallback_url

        audio = spotify_provider.fetch_audio_profile(track_id, artist, title)
        return audio, track_url or fallback_url
    except Exception:
        return None, fallback_url
