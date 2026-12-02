"""Centralized configuration loading, placeholder filtering, and validation."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

from dotenv import find_dotenv, load_dotenv

from .models import RGBColor

load_dotenv(find_dotenv())

PLACEHOLDER_VALUES = frozenset(
    {
        "",
        "none",
        "null",
        "your_spotify_client_id_here",
        "your_spotify_client_secret_here",
        "your_spotify_refresh_token_here",
        "your_lastfm_api_key_here",
        "your_lastfm_username_here",
        "your_listenbrainz_username_here",
        "your_listenbrainz_user_token_here",
    }
)

BACKGROUND_TYPES = frozenset({"color", "blur_dark", "blur_light"})
HEX_COLOR_PATTERN = re.compile(r"^[0-9a-fA-F]{6}$")


def clean_env(key: str, *aliases: str, default: str = "") -> str:
    """
    Read an environment variable (checking optional aliases), strip surrounding
    whitespace/quotes, and reject `.env.example` placeholder strings.
    """
    for name in (key, *aliases):
        raw = os.getenv(name)
        if raw is None:
            continue
        cleaned = raw.strip()
        if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
            cleaned = cleaned[1:-1].strip()
        if cleaned.lower() not in PLACEHOLDER_VALUES:
            return cleaned
    return default


@dataclass(frozen=True)
class SpotifyConfig:
    """Spotify API configuration."""

    client_id: str = ""
    client_secret: str = ""
    refresh_token: str = ""
    token_url: str = "https://accounts.spotify.com/api/token"
    now_playing_url: str = (
        "https://api.spotify.com/v1/me/player/currently-playing?additional_types=track,episode"
    )
    recently_played_url: str = "https://api.spotify.com/v1/me/player/recently-played"
    audio_features_url: str = "https://api.spotify.com/v1/audio-features"
    search_url: str = "https://api.spotify.com/v1/search"

    @classmethod
    def from_env(cls) -> SpotifyConfig:
        return cls(
            client_id=clean_env("SPOTIFY_CLIENT_ID"),
            client_secret=clean_env("SPOTIFY_CLIENT_SECRET", "SPOTIFY_SECRET_ID"),
            refresh_token=clean_env("SPOTIFY_REFRESH_TOKEN"),
        )

    def is_configured(self) -> bool:
        return bool(self.client_id and self.client_secret and self.refresh_token)


@dataclass(frozen=True)
class LastFmConfig:
    """Last.fm API configuration."""

    api_key: str = ""
    username: str = ""
    api_url: str = "https://ws.audioscrobbler.com/2.0/"
    deezer_search_url: str = "https://api.deezer.com/search"
    placeholder_hash: str = "2a96cbd8b46e442fc41c2b86b821562f"

    @classmethod
    def from_env(cls) -> LastFmConfig:
        return cls(
            api_key=clean_env("LAST_FM_API_KEY", "LASTFM_API_KEY"),
            username=clean_env("LAST_FM_USERNAME", "LASTFM_USERNAME"),
        )

    def is_configured(self) -> bool:
        return bool(self.api_key and self.username)


@dataclass(frozen=True)
class ListenBrainzConfig:
    """ListenBrainz API configuration."""

    username: str = ""
    user_token: str = ""
    user_agent: str = "novatorem/3.0.0 (https://github.com/novatorem/novatorem)"
    api_url: str = "https://api.listenbrainz.org/1"
    cover_art_archive_url: str = "https://coverartarchive.org"
    deezer_search_url: str = "https://api.deezer.com/search"

    @classmethod
    def from_env(cls) -> ListenBrainzConfig:
        return cls(
            username=clean_env("LISTENBRAINZ_USERNAME", "LISTENBRAINZ_USER"),
            user_token=clean_env("LISTENBRAINZ_TOKEN", "LISTENBRAINZ_USER_TOKEN"),
            user_agent=clean_env(
                "LISTENBRAINZ_USER_AGENT",
                default="novatorem/3.0.0 (https://github.com/novatorem/novatorem)",
            ),
        )

    def is_configured(self) -> bool:
        return bool(self.username)


@dataclass(frozen=True)
class SVGConfig:
    """SVG widget geometry and rendering defaults."""

    width: int = 540
    height: int = 135
    album_art_size: int = 121
    border_radius: int = 5

    widget_padding_top: int = 7
    widget_padding_right: int = 8
    widget_padding_bottom: int = 7
    widget_padding_left: int = 7
    widget_border_width: int = 1
    art_content_gap: int = 7

    eq_spacer_height: int = 45
    eq_spacer_margin_top: int = 15
    artist_margin_top: int = 4

    eq_bar_count: int = 80
    eq_bar_max_height: int = 45
    eq_bar_gap: int = 1
    content_column_height: int = 95

    song_font_size: int = 22
    artist_font_size: int = 16

    default_background: str = "181414"
    default_border: str = "181414"
    default_background_type: str = "color"

    blur_amount: int = 20
    blur_dark_opacity: float = 0.7
    blur_light_opacity: float = 0.5

    default_tempo: float = 120.0
    default_energy: float = 0.6

    default_bar_palette: tuple[RGBColor, ...] = (
        (75, 75, 75),
        (100, 100, 100),
        (125, 125, 125),
        (150, 150, 150),
    )
    default_song_palette: tuple[RGBColor, ...] = (
        (200, 200, 200),
        (150, 150, 150),
    )


@dataclass(frozen=True)
class CompactSVGConfig(SVGConfig):
    """Configuration for compact widget mode."""

    width: int = 400
    height: int = 80
    album_art_size: int = 64

    widget_padding_top: int = 5
    widget_padding_right: int = 5
    widget_padding_bottom: int = 5
    widget_padding_left: int = 5
    art_content_gap: int = 10

    eq_spacer_height: int = 14
    eq_spacer_margin_top: int = 5
    artist_margin_top: int = -3

    eq_bar_count: int = 50
    eq_bar_max_height: int = 14
    content_column_height: int = 54

    song_font_size: int = 16
    artist_font_size: int = 13

    blur_amount: int = 10


PLACEHOLDER_IMAGE_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAGQAAABkCAYAAABw4pVUAAAACXBIWXMAAAsTAAALEwEAmpwYAAAF"
    "EklEQVR4nO2dW4hVVRjHf+OYTpqXLDPLSrqQFUVEPRRFD0EURE9BD0UPQRc6XbQiumhdtIvRTboH"
    "dSGii1FERUVFRPQQQRAFERERQRAEQRBEEMxkM8fZe+01+6y9Zq+z9pr/D4Zhhpn5vrO+/7fW2utd"
    "vUBEREREREREREREREREpE3WAvcCjwK7gRPAbOCywOszwDHgdeBx4EagU/TPlqNHgPeBs8CfwK+5"
    "x1ngJ2AvcBdwSdYxq0kH2AKcJF0+BrengO2l/kZhshtYQ3p5Gngx9aCVYCvwG+nladKbE3YAZ0gv"
    "zwBbswxYDbaTPt4CttV+wpqwFfiJ9HIW2JJlwGqwjfTxNnBblgGrwQ7Sx7u172ytYSfpYxfwUJYB"
    "q8Eu0sdu4MEsA1aD3aSP3bXvbK1hN+ljD7Apy4DVYA/p4z1gY5YBq8Ee0sd7wF1ZBqwGe0kf+4B7"
    "sgxYDfaRPj4Abs8yYDXYT/r4EFiXZcBqsJ/08RFwa5YBq8EB0sfHwC1ZBqwGB0gfB4GNWQasBgdJ"
    "H4eADVkGrAaHSB+HgZuzDFgNDpM+jgAbsgxYDY6QPj4FbsoyYDU4Svo4BtycZcBqcJT0cRy4KcuA"
    "1eAY6eMLYH2WAavBcdLHF8C6LANWg+Okjy+BdVkGrAbHSR9fAeuyDFgNviZ9fA2syzJgNfiG9PEN"
    "cFOWAavBN6SPb4G1WQasBt+SPr4DbsgyYDX4jvTxPbA2y4DV4HvSxw/ADVkGrAY/kD5OAGuzDFgN"
    "fiR9/ASsyTJgNfiJ9HESuD7LgNXgJOnjZ+C6LANWg59JH78A12YZsBr8Qvo4BVybZcBqcIr08Stw"
    "TZYBq8GvpI/TwNVZBqwGp0kfvwFrsAxYDX4jffwOrM4yYDX4nfTxB7A6y4DV4A/SxxngqiwDVoMz"
    "pI+/gKuyDFgN/iJ9nAWuzDJgNThL+jgHrM4yYDU4R/r4G7gyy4DV4G/Sx3lgVZYBq8F50sc/wJVZ"
    "BqwG/5A+LgBXZBmwGlwgfVwErsoycGfpg0v3cBG4OsvAnSUA4FLghiyDNpXLgYtJF+eAK7IM3ERC"
    "9l8ErskyeDMJBbgIXJdl8CaSgADpYx64PsvgzSQA4G/g+iyDN5MATAC/Aud19wtYnWXwZhIA8Ddw"
    "eZbBm0kAwF/ARVkGbiYhABeBf4FVWQZuJgEAfwMXZxm4mQQA/ANclGXgZhIA8C9wYZaBm0kAwH/A"
    "hVkGbiYBAP8DF2QZuJkEAFwALsgycDMJALgAXJBl4GYSAHABuCDLwM0kAOB/4IIsAzeTAID/gQuC"
    "Bm4o0wC+Zzw7bPo/GAUNvJ+m0gXwQ8bAzaQDYG+WAZtJB8BHGQZsJh0An2QZsJl0AHyWYcBm0gHw"
    "eZYBm0kHwBcZBmwmHQBfZhiwmXQAfJVhwGbSAfB1hgGbSQfANxkGbCYdAN9mGLCZdAB8l2HAZtIB"
    "8H2GAZtJB8APGQZsJh0AP2YYsJl0APyUYcBm0gHwc4YBm0kHwC8ZBmwmHQC/ZhiwmXQAnM4wYDPp"
    "ADiTYcBm0gFwNsOAzaQD4FyGAZtJB8D5DAM2kw6ACxkGbCYdABczDNhMOgAuZRiwmXQAzGcYsJl0"
    "AMxnGLCZdADMZxiwmXQAzGcYsJl0AMxnGLCZdADMZxiwmXQAzGcYsJl0AMxnGLCZdADMZxiwmXQA"
    "zGcYsJl0AMxnGLCZdADMZxiwmQSm+h+xH4AJcO6lQAAAAABJRU5ErkJggg=="
)


@dataclass(frozen=True)
class AppConfig:
    """Top-level validated application configuration."""

    spotify: SpotifyConfig = field(default_factory=SpotifyConfig.from_env)
    lastfm: LastFmConfig = field(default_factory=LastFmConfig.from_env)
    listenbrainz: ListenBrainzConfig = field(default_factory=ListenBrainzConfig.from_env)
    music_service: str = ""
    default_theme: str = "dark"
    track_cache_ttl_seconds: float = 10.0
    image_cache_ttl_seconds: float = 300.0

    @classmethod
    def from_env(cls) -> AppConfig:
        return cls(
            spotify=SpotifyConfig.from_env(),
            lastfm=LastFmConfig.from_env(),
            listenbrainz=ListenBrainzConfig.from_env(),
            music_service=clean_env("MUSIC_SERVICE").lower(),
            default_theme=clean_env("NOVATOREM_THEME", default="dark").lower(),
        )


def validate_hex_color(color: str, default: str) -> str:
    """Validate a 6-character hex color string (without #)."""
    cleaned = color.strip().lstrip("#")
    if cleaned and HEX_COLOR_PATTERN.match(cleaned):
        return cleaned.lower()
    return default


def validate_background_type(bg_type: str, default: str) -> str:
    """Validate background type parameter."""
    cleaned = bg_type.strip().lower()
    if cleaned in BACKGROUND_TYPES:
        return cleaned
    return default


def validate_http_url(url: str | None) -> str:
    """
    Validate that a URL uses an explicit http or https scheme with a netloc.
    Rejects javascript:, data:, or malformed URLs from untrusted metadata.
    """
    if not url or not isinstance(url, str):
        return ""
    candidate = url.strip()
    parsed = urlparse(candidate)
    if parsed.scheme in ("http", "https") and bool(parsed.netloc):
        return candidate
    return ""


svg_config = SVGConfig()
compact_svg_config = CompactSVGConfig()
