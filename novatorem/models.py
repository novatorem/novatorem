"""Domain models for normalized playback state and rendering."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

RGBColor = tuple[int, int, int]
ColorPalette = list[RGBColor]


@dataclass(frozen=True)
class AudioProfile:
    """Audio characteristics driving equalizer bar animation."""

    bpm: float = 120.0
    energy: float = 0.6
    danceability: float = 0.6

    @property
    def beat_duration_ms(self) -> int:
        """Duration of one beat in milliseconds."""
        if self.bpm <= 0:
            return 500
        return int(60000 / self.bpm)


@dataclass(frozen=True)
class NowPlayingTrack:
    """Normalized playback metadata returned by all music providers."""

    provider: str
    title: str
    artist: str
    album: str = ""
    is_playing: bool = False
    track_url: str = ""
    artist_url: str = ""
    cover_url: Optional[str] = None
    duration_ms: int = 0
    progress_ms: int = 0
    audio: AudioProfile = field(default_factory=AudioProfile)


@dataclass(frozen=True)
class ImagePayload:
    """Encoded album art and extracted color palettes."""

    base64_data: str
    mime_type: str
    bar_palette: tuple[RGBColor, ...]
    song_palette: tuple[RGBColor, ...]
