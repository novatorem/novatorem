"""Bounded cover-art downloader, content-type validator, and palette extractor."""

from __future__ import annotations

import logging
from base64 import b64encode
from io import BytesIO
from typing import Optional

import httpx
from colorthief import ColorThief
from PIL import Image

from ..cache import ThreadSafeTTLCache
from ..config import PLACEHOLDER_IMAGE_B64, svg_config, validate_http_url
from ..models import ImagePayload, RGBColor

MAX_IMAGE_BYTES = 512 * 1024  # 512 KB cap per cover art payload
MAX_ART_DIMENSION = 256

_LOGGER = logging.getLogger(__name__)


class ImageLoader:
    """Fetches, validates, caches, and extracts palettes from cover art images."""

    def __init__(
        self,
        client: httpx.Client,
        cache: Optional[ThreadSafeTTLCache[str, ImagePayload]] = None,
    ) -> None:
        self._client = client
        self._cache = cache if cache is not None else ThreadSafeTTLCache(maxsize=64, ttl=300.0)

    @staticmethod
    def placeholder() -> ImagePayload:
        """Return the built-in placeholder image and default palettes."""
        return ImagePayload(
            base64_data=PLACEHOLDER_IMAGE_B64,
            mime_type="image/png",
            bar_palette=svg_config.default_bar_palette,
            song_palette=svg_config.default_song_palette,
        )

    def _download_bounded(self, url: str) -> tuple[bytes, str]:
        with self._client.stream("GET", url) as resp:
            if not resp.is_success:
                raise ValueError(f"HTTP {resp.status_code}")

            content_type = resp.headers.get("content-type", "").split(";")[0].strip().lower()
            if not content_type.startswith("image/"):
                raise ValueError(f"Unexpected Content-Type: {content_type or 'missing'}")

            content_length = resp.headers.get("content-length")
            if content_length:
                try:
                    if int(content_length) > MAX_IMAGE_BYTES:
                        raise ValueError("Image exceeds MAX_IMAGE_BYTES")
                except ValueError as exc:
                    if "MAX_IMAGE_BYTES" in str(exc):
                        raise

            chunks: list[bytes] = []
            total = 0
            for chunk in resp.iter_bytes(chunk_size=16384):
                total += len(chunk)
                if total > MAX_IMAGE_BYTES:
                    raise ValueError("Image stream exceeds MAX_IMAGE_BYTES")
                chunks.append(chunk)

            raw = b"".join(chunks)
            if not raw:
                raise ValueError("Empty image body")
            return raw, content_type

    @staticmethod
    def _optimize_cover(raw: bytes, mime_type: str) -> tuple[bytes, str]:
        if mime_type not in {"image/jpeg", "image/png", "image/webp"}:
            return raw, mime_type

        with Image.open(BytesIO(raw)) as source:
            has_alpha = "A" in source.getbands() or "transparency" in source.info
            image = source.convert("RGBA" if has_alpha else "RGB")
            image.thumbnail((MAX_ART_DIMENSION, MAX_ART_DIMENSION), Image.Resampling.LANCZOS)

            output = BytesIO()
            if has_alpha or mime_type == "image/png":
                image.save(output, format="PNG", optimize=True)
                return output.getvalue(), "image/png"
            if mime_type == "image/webp":
                image.save(output, format="WEBP", quality=82, method=4)
                return output.getvalue(), "image/webp"
            image.save(output, format="JPEG", quality=82, optimize=True, progressive=True)
            return output.getvalue(), "image/jpeg"

    @staticmethod
    def _extract_palettes(raw: bytes) -> tuple[tuple[RGBColor, ...], tuple[RGBColor, ...]]:
        try:
            thief = ColorThief(BytesIO(raw))
            bar_raw = thief.get_palette(color_count=4)
            song_raw = thief.get_palette(color_count=2)
            bar_palette = tuple((int(r), int(g), int(b)) for r, g, b in bar_raw[:4])
            song_palette = tuple((int(r), int(g), int(b)) for r, g, b in song_raw[:2])
        except Exception as exc:
            _LOGGER.debug("Could not extract album-art palette (%s)", type(exc).__name__)
            return svg_config.default_bar_palette, svg_config.default_song_palette

        if len(bar_palette) < 2:
            bar_palette = svg_config.default_bar_palette
        if len(song_palette) < 2:
            song_palette = svg_config.default_song_palette
        return bar_palette, song_palette

    def load(self, cover_url: Optional[str]) -> ImagePayload:
        """Load cover art from URL with caching and safe fallback."""
        valid_url = validate_http_url(cover_url)
        if not valid_url:
            return self.placeholder()

        cached = self._cache.get(valid_url)
        if cached is not None:
            return cached

        try:
            raw, mime_type = self._download_bounded(valid_url)
            raw, mime_type = self._optimize_cover(raw, mime_type)
            bar_palette, song_palette = self._extract_palettes(raw)
            payload = ImagePayload(
                base64_data=b64encode(raw).decode("ascii"),
                mime_type=mime_type,
                bar_palette=bar_palette,
                song_palette=song_palette,
            )
            self._cache.set(valid_url, payload)
            return payload
        except Exception as exc:
            _LOGGER.warning("Could not load album art (%s)", type(exc).__name__)
            return self.placeholder()
