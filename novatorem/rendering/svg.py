"""Autoescaped Jinja2 SVG card renderer and equalizer bar geometry."""

from __future__ import annotations

import colorsys
import hashlib
from typing import Optional

from jinja2 import Environment, PackageLoader, select_autoescape
from markupsafe import Markup

from ..config import SVGConfig, compact_svg_config, svg_config
from ..models import ImagePayload, NowPlayingTrack, RGBColor
from .themes import Theme, get_theme

_JINJA_ENV = Environment(
    loader=PackageLoader("novatorem.rendering", "templates"),
    autoescape=select_autoescape(
        enabled_extensions=("svg", "j2", "xml", "html"),
        default_for_string=True,
        default=True,
    ),
)

PROVIDER_LABELS: dict[str, str] = {
    "spotify": "Spotify",
    "lastfm": "Last.fm",
    "listenbrainz": "ListenBrainz",
}


def normalize_text_palette(
    palette: tuple[RGBColor, ...] | list[RGBColor],
    min_l: float = 0.35,
    max_l: float = 0.75,
) -> list[RGBColor]:
    """Clamp HSL lightness of palette entries so text and bars stay legible."""
    result: list[RGBColor] = []
    for r, g, b in palette:
        h, l_val, s = colorsys.rgb_to_hls(r / 255.0, g / 255.0, b / 255.0)
        clamped = max(min_l, min(max_l, l_val))
        rn, gn, bn = colorsys.hls_to_rgb(h, clamped, s)
        result.append((int(rn * 255), int(gn * 255), int(bn * 255)))
    return result


def hex_to_rgb(hex_color: str, fallback: RGBColor = (200, 200, 200)) -> RGBColor:
    """Convert a #rrggbb string to an RGB tuple."""
    cleaned = hex_color.strip().lstrip("#")
    if len(cleaned) != 6:
        return fallback
    try:
        return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))
    except ValueError:
        return fallback


def generate_bar_css(
    bar_count: int,
    beat_duration_ms: int = 500,
    energy: float = 0.5,
    danceability: float = 0.5,
    bar_palette: Optional[list[RGBColor]] = None,
    seed_key: str = "",
) -> str:
    """Generate a deterministic, track-specific equalizer animation."""
    palette = bar_palette or list(svg_config.default_bar_palette)
    css_rules: list[str] = []

    looped = list(palette) + [palette[0]]
    stops: list[str] = []
    for idx, (r, g, b) in enumerate(looped):
        pct = idx / (len(looped) - 1) * 100
        stops.append(f"  {pct:.0f}% {{ fill: rgb({r},{g},{b}); }}")
    css_rules.append("@keyframes barcolor {\n" + "\n".join(stops) + "\n}")

    energy_factor = max(0.0, min(1.0, energy))
    danceability_factor = max(0.0, min(1.0, danceability))
    wave_duration_ms = 45000

    for i in range(1, bar_count + 1):
        digest = hashlib.sha256(f"{seed_key}\0{i}".encode("utf-8")).digest()
        timing_variation = digest[0] / 255.0
        phase = int.from_bytes(digest[1:3], "big") / 65535
        bar_variation = digest[3] / 255.0

        variation_width = 0.18 + (1 - danceability_factor) * 0.42
        beat_variance = 1 - variation_width / 2 + timing_variation * variation_width
        energy_tempo = 1.15 - energy_factor * 0.2
        pulse_dur = int(beat_duration_ms * beat_variance * energy_tempo)
        pulse_dur = max(260, min(pulse_dur, 1800))
        pulse_delay = int(phase * pulse_dur)
        wave_delay = int((i - 1) / bar_count * wave_duration_ms)

        pulse_low = 0.14 + bar_variation * 0.16
        pulse_high = min(
            1.0,
            pulse_low + 0.38 + energy_factor * 0.4 + danceability_factor * 0.08,
        )
        css_rules.append(
            f".bar:nth-child({i}) {{ "
            f"--pulse-low: {pulse_low:.3f}; "
            f"--pulse-high: {pulse_high:.3f}; "
            f"animation-duration: {pulse_dur}ms, {wave_duration_ms}ms; "
            f"animation-delay: -{pulse_delay}ms, -{wave_delay}ms; "
            f"}}"
        )

    return "\n".join(css_rules)


def generate_bar_svg(
    bar_count: int,
    x_start: float,
    y_bottom: float,
    area_width: float,
    bar_height: int,
    gap: int = 1,
    bar_palette: Optional[list[RGBColor]] = None,
) -> str:
    """Generate native SVG `<path>` elements for the equalizer bars."""
    palette = bar_palette or list(svg_config.default_bar_palette)
    bar_width = (area_width - (bar_count - 1) * gap) / bar_count
    stride = bar_width + gap
    y = y_bottom - bar_height
    r = 2.0

    paths: list[str] = []
    for i in range(bar_count):
        x = x_start + i * stride
        actual_r = min(r, bar_width / 2)
        d = (
            f"M {x:.2f},{y + bar_height:.2f} "
            f"L {x:.2f},{y + actual_r:.2f} "
            f"Q {x:.2f},{y:.2f} {x + actual_r:.2f},{y:.2f} "
            f"L {x + bar_width - actual_r:.2f},{y:.2f} "
            f"Q {x + bar_width:.2f},{y:.2f} {x + bar_width:.2f},{y + actual_r:.2f} "
            f"L {x + bar_width:.2f},{y + bar_height:.2f} "
            f"Z"
        )
        color = palette[i % len(palette)]
        fill = f"rgb({color[0]},{color[1]},{color[2]})"
        paths.append(
            f'<path class="bar" d="{d}" fill="{fill}" shape-rendering="geometricPrecision" />'
        )

    return "\n".join(paths)


def calculate_marquee(text: str, font_size: int, container_width: float = 330) -> dict[str, object]:
    """Compute marquee animation metadata when text overflows its container."""
    char_width = font_size * 0.6
    text_width = len(text) * char_width
    spacer_width = 50

    if text_width + (spacer_width / 2) <= container_width:
        return {"enabled": False, "duration": 0.0}

    speed_px_per_sec = 25
    duration = round((text_width + spacer_width) / speed_px_per_sec, 1)
    return {"enabled": True, "duration": max(5.0, duration)}


def render_card_svg(
    track: NowPlayingTrack,
    image: ImagePayload,
    theme_name: str = "dark",
    background_color: Optional[str] = None,
    border_color: Optional[str] = None,
    background_type: str = "color",
    show_status: bool = False,
    is_compact: bool = False,
    is_offline: bool = False,
) -> str:
    """Render a normalized track into a well-formed, XML-escaped SVG widget."""
    cfg: SVGConfig = compact_svg_config if is_compact else svg_config
    theme: Theme = get_theme(theme_name)

    card_bg = f"#{background_color}" if background_color else theme.card_bg
    card_border = f"#{border_color}" if border_color else theme.card_border

    raw_bar_palette = theme.bar_palette if theme.bar_palette else image.bar_palette
    bar_palette = normalize_text_palette(raw_bar_palette, min_l=0.3, max_l=0.7)

    if theme.title_fg and theme.sub_fg:
        song_palette = [hex_to_rgb(theme.title_fg), hex_to_rgb(theme.sub_fg)]
        title_fg = theme.title_fg
        sub_fg = theme.sub_fg
    else:
        song_palette = normalize_text_palette(image.song_palette)
        title_fg = f"rgb({song_palette[0][0]}, {song_palette[0][1]}, {song_palette[0][2]})"
        sub_fg = f"rgb({song_palette[1][0]}, {song_palette[1][1]}, {song_palette[1][2]})"

    beat_duration_ms = track.audio.beat_duration_ms
    energy = track.audio.energy

    bar_css = generate_bar_css(
        cfg.eq_bar_count,
        beat_duration_ms=beat_duration_ms,
        energy=energy,
        danceability=track.audio.danceability,
        bar_palette=bar_palette,
        seed_key=f"{track.provider}\0{track.track_url}\0{track.artist}\0{track.title}",
    )

    bar_x_start = (
        cfg.widget_padding_left + cfg.widget_border_width + cfg.album_art_size + cfg.art_content_gap
    )
    bar_x_end = cfg.width - cfg.widget_padding_right - cfg.widget_border_width
    bar_area_width = bar_x_end - bar_x_start

    inner_h = (
        cfg.height
        - (cfg.widget_padding_top + cfg.widget_border_width)
        - (cfg.widget_padding_bottom + cfg.widget_border_width)
    )
    center_y = cfg.widget_padding_top + cfg.widget_border_width + inner_h / 2
    bars_y_bottom = center_y + (cfg.album_art_size / 2)
    bar_max_height = int(cfg.eq_bar_max_height + energy * 8)

    bar_svg = generate_bar_svg(
        cfg.eq_bar_count,
        bar_x_start,
        bars_y_bottom,
        bar_area_width,
        bar_max_height,
        gap=cfg.eq_bar_gap,
        bar_palette=bar_palette,
    )

    song_marquee = calculate_marquee(track.title, cfg.song_font_size, bar_area_width)
    artist_marquee = calculate_marquee(track.artist, cfg.artist_font_size, bar_area_width)

    use_blur_background = background_type in ("blur_dark", "blur_light")
    blur_is_dark = background_type == "blur_dark"
    status = (
        "Offline:" if is_offline else ("Vibing to:" if track.is_playing else "Recently played:")
    )
    provider_label = (
        "Apple Music"
        if track.track_url.startswith("https://music.apple.com/")
        else PROVIDER_LABELS.get(track.provider, "music app")
    )

    template = _JINJA_ENV.get_template("card.svg.j2")
    return template.render(
        bar_svg=Markup(bar_svg),
        bar_css=Markup(bar_css),
        beat_duration_ms=beat_duration_ms,
        energy=energy,
        artist_name=track.artist,
        song_name=track.title,
        song_uri=track.track_url or "#",
        artist_uri=track.artist_url or track.track_url or "#",
        service_name=provider_label,
        image=image.base64_data,
        image_mime=image.mime_type,
        bar_palette=bar_palette,
        song_palette=song_palette,
        card_bg=card_bg,
        card_border=card_border,
        card_border_width=theme.border_width if not border_color else 1,
        title_fg=title_fg,
        sub_fg=sub_fg,
        bar_color=f"rgb({bar_palette[0][0]}, {bar_palette[0][1]}, {bar_palette[0][2]})",
        use_blur_background=use_blur_background,
        blur_is_dark=blur_is_dark,
        blur_amount=cfg.blur_amount,
        blur_overlay_opacity=(cfg.blur_dark_opacity if blur_is_dark else cfg.blur_light_opacity),
        status=status,
        show_status=show_status,
        is_offline=is_offline,
        width=cfg.width,
        height=cfg.height,
        album_size=cfg.album_art_size,
        border_radius=cfg.border_radius,
        widget_padding_top=cfg.widget_padding_top,
        widget_padding_right=cfg.widget_padding_right,
        widget_padding_bottom=cfg.widget_padding_bottom,
        widget_padding_left=cfg.widget_padding_left,
        widget_border_width=cfg.widget_border_width,
        art_content_gap=cfg.art_content_gap,
        eq_spacer_height=cfg.eq_spacer_height,
        eq_spacer_margin_top=cfg.eq_spacer_margin_top,
        artist_margin_top=cfg.artist_margin_top,
        song_font_size=cfg.song_font_size,
        artist_font_size=cfg.artist_font_size,
        song_marquee=song_marquee,
        artist_marquee=artist_marquee,
    )


def render_offline_svg(
    message: str,
    subtitle: str,
    placeholder_image: ImagePayload,
    theme_name: str = "dark",
    background_color: Optional[str] = None,
    border_color: Optional[str] = None,
    background_type: str = "color",
    is_compact: bool = False,
) -> str:
    """Render a graceful, valid-XML fallback SVG card during upstream outages."""
    offline_track = NowPlayingTrack(
        provider="offline",
        title=message,
        artist=subtitle,
        is_playing=False,
        track_url="https://github.com/novatorem/novatorem",
        artist_url="https://github.com/novatorem/novatorem",
    )
    return render_card_svg(
        track=offline_track,
        image=placeholder_image,
        theme_name=theme_name,
        background_color=background_color,
        border_color=border_color,
        background_type=background_type,
        show_status=False,
        is_compact=is_compact,
        is_offline=True,
    )
