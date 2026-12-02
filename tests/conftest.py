"""Shared pytest fixtures for Novatorem tests."""

from __future__ import annotations

from io import BytesIO
from typing import Callable

import httpx
import pytest
from PIL import Image

from novatorem.cache import ExpiringTokenStore, FlagRegistry
from novatorem.config import (
    AppConfig,
    LastFmConfig,
    ListenBrainzConfig,
    SpotifyConfig,
)
from novatorem.providers.registry import ProviderRegistry


def _make_sample_png() -> bytes:
    img = Image.new("RGB", (32, 32))
    for x in range(32):
        for y in range(32):
            if x < 16 and y < 16:
                img.putpixel((x, y), (220, 60, 60))
            elif x >= 16 and y < 16:
                img.putpixel((x, y), (60, 180, 90))
            elif x < 16 and y >= 16:
                img.putpixel((x, y), (60, 100, 220))
            else:
                img.putpixel((x, y), (230, 190, 50))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


SAMPLE_PNG_BYTES = _make_sample_png()


def make_mock_client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.Client:
    """Create an httpx.Client backed by an in-memory MockTransport."""
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def spotify_cfg() -> SpotifyConfig:
    return SpotifyConfig(
        client_id="cid-123",
        client_secret="csec-456",
        refresh_token="rtok-789",
    )


@pytest.fixture
def lastfm_cfg() -> LastFmConfig:
    return LastFmConfig(api_key="lfm-key", username="lfm-user")


@pytest.fixture
def listenbrainz_cfg() -> ListenBrainzConfig:
    return ListenBrainzConfig(username="lb-user", user_token="lb-token")


@pytest.fixture
def make_registry() -> Callable[[AppConfig, httpx.Client], ProviderRegistry]:
    def _factory(cfg: AppConfig, client: httpx.Client) -> ProviderRegistry:
        return ProviderRegistry(
            config=cfg,
            client=client,
            token_store=ExpiringTokenStore(),
            unsupported_flags=FlagRegistry(),
        )

    return _factory
