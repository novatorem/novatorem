"""Property tests ensuring rendered SVGs are always well-formed XML."""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from novatorem.config import PLACEHOLDER_IMAGE_B64, svg_config
from novatorem.models import AudioProfile, ImagePayload, NowPlayingTrack
from novatorem.rendering.svg import generate_bar_css, render_card_svg, render_offline_svg
from novatorem.rendering.themes import THEMES

ADVERSARIAL_STRINGS = [
    'A & B "Live" \'99 <Remix>',
    "Florence & The Machine — Dog Days Are Over (2024 Remaster)",
    "東京事変 / 群青日和 & 遭難",
    "أغنية عربية طويلة جداً للاختبار مع رموز خاصة & <tag>",
    "🎵 Synthwave Dreams 🚀✨ " + ("VeryLongTitle" * 24),
    "Simple Track",
]


@pytest.mark.parametrize("theme_name", list(THEMES.keys()))
@pytest.mark.parametrize("is_compact", [False, True])
@pytest.mark.parametrize("is_playing", [True, False])
@pytest.mark.parametrize("background_type", ["color", "blur_dark", "blur_light"])
@pytest.mark.parametrize("text", ADVERSARIAL_STRINGS)
def test_rendered_svg_is_valid_xml(
    theme_name: str,
    is_compact: bool,
    is_playing: bool,
    background_type: str,
    text: str,
) -> None:
    track = NowPlayingTrack(
        provider="listenbrainz",
        title=text,
        artist=text,
        album="Album & Friends",
        is_playing=is_playing,
        track_url='https://example.com/track?a=1&b=2&quote="test"',
        artist_url="https://example.com/artist?x=1&y=2",
        audio=AudioProfile(bpm=128.0, energy=0.8, danceability=0.75),
    )
    image = ImagePayload(
        base64_data=PLACEHOLDER_IMAGE_B64,
        mime_type="image/png",
        bar_palette=svg_config.default_bar_palette,
        song_palette=svg_config.default_song_palette,
    )

    svg = render_card_svg(
        track=track,
        image=image,
        theme_name=theme_name,
        background_type=background_type,
        show_status=True,
        is_compact=is_compact,
    )

    root = ET.fromstring(svg)
    assert root.tag.endswith("svg")


def test_equalizer_animation_is_stable_and_track_specific() -> None:
    css = generate_bar_css(
        16,
        beat_duration_ms=480,
        energy=0.78,
        danceability=0.72,
        seed_key="listenbrainz\0track-a",
    )
    repeated_css = generate_bar_css(
        16,
        beat_duration_ms=480,
        energy=0.78,
        danceability=0.72,
        seed_key="listenbrainz\0track-a",
    )
    different_track_css = generate_bar_css(
        16,
        beat_duration_ms=480,
        energy=0.78,
        danceability=0.72,
        seed_key="listenbrainz\0track-b",
    )
    different_profile_css = generate_bar_css(
        16,
        beat_duration_ms=480,
        energy=0.35,
        danceability=0.3,
        seed_key="listenbrainz\0track-a",
    )

    bar_rules = [line for line in css.splitlines() if ".bar:nth-child(" in line]
    assert css == repeated_css
    assert css != different_track_css
    assert css != different_profile_css
    assert len(bar_rules) == 16
    assert len(set(bar_rules)) == 16


def test_offline_svg_is_valid_xml() -> None:
    placeholder = ImagePayload(
        base64_data=PLACEHOLDER_IMAGE_B64,
        mime_type="image/png",
        bar_palette=svg_config.default_bar_palette,
        song_palette=svg_config.default_song_palette,
    )
    svg = render_offline_svg(
        message="Offline — Playback unavailable & <retry>",
        subtitle="Upstream service 'timeout'",
        placeholder_image=placeholder,
        theme_name="dracula",
    )
    root = ET.fromstring(svg)
    assert root.tag.endswith("svg")
