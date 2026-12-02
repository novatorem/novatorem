"""Flask route, caching, redirect validation, and diagnostic endpoint tests."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from time import sleep
from typing import Callable

import httpx
import pytest

from api.orchestrator import app as shim_app
from novatorem.app import create_app
from novatorem.config import AppConfig, ListenBrainzConfig, SpotifyConfig
from novatorem.providers.registry import ProviderRegistry
from tests.conftest import SAMPLE_PNG_BYTES, make_mock_client


def test_shim_exports_flask_app() -> None:
    assert shim_app is not None
    assert shim_app.url_map is not None


def test_svg_route_caches_for_10s_and_renders_listenbrainz(
    listenbrainz_cfg: ListenBrainzConfig,
    make_registry: Callable[[AppConfig, httpx.Client], ProviderRegistry],
) -> None:
    lb_calls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal lb_calls
        if "playing-now" in str(req.url):
            lb_calls += 1
            return httpx.Response(
                200,
                json={
                    "payload": {
                        "listens": [
                            {
                                "track_metadata": {
                                    "artist_name": "Boards of Canada",
                                    "track_name": "Dayvan Cowboy & Friends",
                                    "mbid_mapping": {
                                        "recording_mbid": "rec-1",
                                        "caa_id": 111,
                                        "caa_release_mbid": "rel-1",
                                    },
                                }
                            }
                        ]
                    }
                },
            )
        if "coverartarchive.org" in str(req.url):
            return httpx.Response(
                200, headers={"content-type": "image/png"}, content=SAMPLE_PNG_BYTES
            )
        raise AssertionError(f"Unexpected URL: {req.url}")

    client = make_mock_client(handler)
    cfg = AppConfig(listenbrainz=listenbrainz_cfg)
    app = create_app(config=cfg, http_client=client, registry=make_registry(cfg, client))
    test_client = app.test_client()

    r1 = test_client.get("/api/listenbrainz?theme=dracula&show_status=true")
    r2 = test_client.get("/api/listenbrainz?theme=nord")

    assert r1.status_code == 200
    assert r1.mimetype == "image/svg+xml"
    assert "s-maxage=10" in r1.headers["Cache-Control"]
    assert lb_calls == 1  # Second call served from 10s track micro-cache
    ET.fromstring(r1.data)
    ET.fromstring(r2.data)
    assert b"Open in ListenBrainz" in r1.data
    assert b'href="https://listenbrainz.org/track/rec-1/"' in r1.data
    assert b"@media (prefers-reduced-motion: reduce)" in r1.data
    assert b"aria-label=" in r1.data
    assert b'rel="noopener noreferrer"' in r1.data


def test_concurrent_track_cache_misses_share_one_provider_fetch(
    listenbrainz_cfg: ListenBrainzConfig,
    make_registry: Callable[[AppConfig, httpx.Client], ProviderRegistry],
) -> None:
    lock = Lock()
    playing_now_calls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal playing_now_calls
        if "playing-now" in str(req.url):
            with lock:
                playing_now_calls += 1
            sleep(0.05)
            return httpx.Response(
                200,
                json={
                    "payload": {
                        "listens": [
                            {
                                "track_metadata": {
                                    "artist_name": "Boards of Canada",
                                    "track_name": "Roygbiv",
                                    "mbid_mapping": {
                                        "recording_mbid": "rec-1",
                                        "caa_id": 111,
                                        "caa_release_mbid": "rel-1",
                                    },
                                }
                            }
                        ]
                    }
                },
            )
        if "coverartarchive.org" in str(req.url):
            return httpx.Response(
                200,
                headers={"content-type": "image/png"},
                content=SAMPLE_PNG_BYTES,
            )
        raise AssertionError(f"Unexpected URL: {req.url}")

    client = make_mock_client(handler)
    cfg = AppConfig(listenbrainz=listenbrainz_cfg)
    app = create_app(config=cfg, http_client=client, registry=make_registry(cfg, client))

    def fetch_widget() -> httpx.Response:
        with app.test_client() as test_client:
            return test_client.get("/api/listenbrainz")

    with ThreadPoolExecutor(max_workers=8) as executor:
        responses = list(executor.map(lambda _: fetch_widget(), range(8)))

    assert all(response.status_code == 200 for response in responses)
    assert playing_now_calls == 1


def test_redirect_query_and_route_validate_urls(
    listenbrainz_cfg: ListenBrainzConfig,
    make_registry: Callable[[AppConfig, httpx.Client], ProviderRegistry],
) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "payload": {
                    "listens": [
                        {
                            "track_metadata": {
                                "artist_name": "Artist",
                                "track_name": "Track",
                                "additional_info": {"origin_url": "javascript:alert(1)"},
                            }
                        }
                    ]
                }
            },
        )

    client = make_mock_client(handler)
    cfg = AppConfig(listenbrainz=listenbrainz_cfg)
    app = create_app(config=cfg, http_client=client, registry=make_registry(cfg, client))
    test_client = app.test_client()

    r1 = test_client.get("/redirect")
    r2 = test_client.get("/api/listenbrainz?redirect=true")
    assert r1.status_code == 302
    assert r2.status_code == 302
    assert r1.location == "https://music.apple.com/search?term=Artist%20Track"
    assert r2.location == "https://music.apple.com/search?term=Artist%20Track"


def test_upstream_outage_returns_graceful_offline_svg_with_no_store(
    caplog: pytest.LogCaptureFixture,
    listenbrainz_cfg: ListenBrainzConfig,
    make_registry: Callable[[AppConfig, httpx.Client], ProviderRegistry],
) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out")

    client = make_mock_client(handler)
    cfg = AppConfig(listenbrainz=listenbrainz_cfg)
    app = create_app(config=cfg, http_client=client, registry=make_registry(cfg, client))
    resp = app.test_client().get("/")

    assert resp.status_code == 200
    assert resp.mimetype == "image/svg+xml"
    assert resp.headers["Cache-Control"] == "no-store"
    assert b"Offline" in resp.data
    assert "ListenBrainz playback API request failed with HTTP 0" in caplog.text
    ET.fromstring(resp.data)


@pytest.mark.parametrize(
    ("upstream_status", "reachable"),
    [(200, True), (401, False), (404, False), (429, False)],
)
def test_listenbrainz_diagnostic_checks_user_endpoint(
    upstream_status: int,
    reachable: bool,
    listenbrainz_cfg: ListenBrainzConfig,
    make_registry: Callable[[AppConfig, httpx.Client], ProviderRegistry],
) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/1/user/lb-user/listens"
        assert req.url.params["count"] == "1"
        return httpx.Response(upstream_status)

    client = make_mock_client(handler)
    cfg = AppConfig(listenbrainz=listenbrainz_cfg)
    app = create_app(config=cfg, http_client=client, registry=make_registry(cfg, client))
    response = app.test_client().get("/api/health?service=listenbrainz")

    assert response.status_code == 200
    assert response.get_json()["upstream_reachable"] is reachable
    assert response.get_json()["upstream_status_code"] == upstream_status
    assert response.get_json()["upstream_error_type"] is None


def test_listenbrainz_diagnostic_reports_connection_error_type(
    listenbrainz_cfg: ListenBrainzConfig,
    make_registry: Callable[[AppConfig, httpx.Client], ProviderRegistry],
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out")

    client = make_mock_client(handler)
    cfg = AppConfig(listenbrainz=listenbrainz_cfg)
    app = create_app(config=cfg, http_client=client, registry=make_registry(cfg, client))
    response = app.test_client().get("/api/health?service=listenbrainz")
    payload = response.get_json()

    assert response.status_code == 200
    assert payload["upstream_reachable"] is False
    assert payload["upstream_status_code"] is None
    assert payload["upstream_error_type"] == "ConnectTimeout"


def test_health_and_diagnostic_endpoints_hide_secrets(
    spotify_cfg: SpotifyConfig,
    listenbrainz_cfg: ListenBrainzConfig,
    make_registry: Callable[[AppConfig, httpx.Client], ProviderRegistry],
) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200)

    client = make_mock_client(handler)
    cfg = AppConfig(spotify=spotify_cfg, listenbrainz=listenbrainz_cfg)
    app = create_app(config=cfg, http_client=client, registry=make_registry(cfg, client))
    tc = app.test_client()

    health = tc.get("/health")
    diag = tc.get("/api/health")

    assert health.status_code == 200
    assert health.get_json() == {
        "status": "ok",
        "active_provider": "spotify",
        "configured": ["spotify", "listenbrainz"],
    }
    assert diag.status_code == 200
    assert diag.get_json() == {
        "status": "ok",
        "active_provider": "spotify",
        "configured": ["spotify", "listenbrainz"],
        "upstream_reachable": True,
        "upstream_status_code": 200,
        "upstream_error_type": None,
    }
    assert b"csec-456" not in diag.data
    assert b"rtok-789" not in diag.data
    assert b"lb-token" not in diag.data
