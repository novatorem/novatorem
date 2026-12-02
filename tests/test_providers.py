"""Edge-case unit tests for Spotify, Last.fm, ListenBrainz, config, and ImageLoader."""

from __future__ import annotations

import base64
from io import BytesIO

import httpx
import pytest
from PIL import Image

from novatorem.cache import ExpiringTokenStore, FlagRegistry
from novatorem.config import (
    LastFmConfig,
    ListenBrainzConfig,
    SpotifyConfig,
    clean_env,
    validate_http_url,
)
from novatorem.exceptions import APIError, AuthenticationError, NoTracksError
from novatorem.providers.lastfm import LastFmProvider
from novatorem.providers.listenbrainz import ListenBrainzProvider
from novatorem.providers.spotify import SpotifyProvider
from novatorem.rendering.images import MAX_IMAGE_BYTES, ImageLoader
from tests.conftest import SAMPLE_PNG_BYTES, make_mock_client


class TestConfigSanitization:
    def test_spotify_secret_aliases_and_placeholder_stripping(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("SPOTIFY_CLIENT_ID", ' "my-id" ')
        monkeypatch.setenv("SPOTIFY_SECRET_ID", "legacy-secret")
        monkeypatch.delenv("SPOTIFY_CLIENT_SECRET", raising=False)
        monkeypatch.setenv("SPOTIFY_REFRESH_TOKEN", "your_spotify_refresh_token_here")

        cfg = SpotifyConfig.from_env()
        assert cfg.client_id == "my-id"
        assert cfg.client_secret == "legacy-secret"
        assert cfg.refresh_token == ""
        assert not cfg.is_configured()

    def test_listenbrainz_aliases_and_clean_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("LISTENBRAINZ_USERNAME", raising=False)
        monkeypatch.setenv("LISTENBRAINZ_USER", "alice")
        monkeypatch.setenv("LISTENBRAINZ_USER_TOKEN", "tok-123")
        monkeypatch.delenv("LISTENBRAINZ_TOKEN", raising=False)

        cfg = ListenBrainzConfig.from_env()
        assert cfg.username == "alice"
        assert cfg.user_token == "tok-123"
        assert cfg.is_configured()
        assert clean_env("NONEXISTENT", default="fallback") == "fallback"

    def test_validate_http_url_blocks_xss_schemes(self) -> None:
        assert validate_http_url("https://open.spotify.com/track/123") != ""
        assert validate_http_url("http://example.com/song") != ""
        assert validate_http_url("javascript:alert(1)") == ""
        assert validate_http_url("data:text/html,<script>") == ""
        assert validate_http_url("/relative/path") == ""


class TestSpotifyProvider:
    def test_token_cached_across_calls_and_403_audio_features_memoized(
        self, spotify_cfg: SpotifyConfig
    ) -> None:
        token_calls = 0
        audio_calls = 0

        def handler(req: httpx.Request) -> httpx.Response:
            nonlocal token_calls, audio_calls
            if req.url.host == "accounts.spotify.com":
                token_calls += 1
                return httpx.Response(200, json={"access_token": "tok-1", "expires_in": 3600})
            if "/me/player/currently-playing" in str(req.url):
                return httpx.Response(
                    200,
                    json={
                        "is_playing": True,
                        "currently_playing_type": "track",
                        "item": {
                            "id": "trk1",
                            "name": "Track One",
                            "artists": [
                                {
                                    "name": "Artist A",
                                    "external_urls": {
                                        "spotify": "https://open.spotify.com/artist/a"
                                    },
                                }
                            ],
                            "album": {
                                "name": "Album A",
                                "images": [
                                    {"url": "https://img/640.jpg"},
                                    {"url": "https://img/300.jpg"},
                                ],
                            },
                            "external_urls": {"spotify": "https://open.spotify.com/track/trk1"},
                            "duration_ms": 180000,
                        },
                    },
                )
            if "/v1/audio-features/" in str(req.url):
                audio_calls += 1
                return httpx.Response(403, json={"error": {"status": 403}})
            raise AssertionError(f"Unexpected URL: {req.url}")

        provider = SpotifyProvider(
            spotify_cfg, make_mock_client(handler), ExpiringTokenStore(), FlagRegistry()
        )
        first = provider.fetch_now_playing()
        second = provider.fetch_now_playing()

        assert token_calls == 1
        assert audio_calls == 1  # 2nd request skipped /v1/audio-features after 403
        assert first.cover_url == "https://img/300.jpg"
        assert first.audio == second.audio  # deterministic synthesized profile

    def test_podcast_episode_payload(self, spotify_cfg: SpotifyConfig) -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.host == "accounts.spotify.com":
                return httpx.Response(200, json={"access_token": "tok-1", "expires_in": 3600})
            if "/me/player/currently-playing" in str(req.url):
                return httpx.Response(
                    200,
                    json={
                        "is_playing": True,
                        "currently_playing_type": "episode",
                        "item": {
                            "id": "ep1",
                            "type": "episode",
                            "name": "Episode 42",
                            "duration_ms": 2400000,
                            "images": [
                                {"url": "https://img/ep-640.jpg"},
                                {"url": "https://img/ep-300.jpg"},
                            ],
                            "external_urls": {"spotify": "https://open.spotify.com/episode/ep1"},
                            "show": {
                                "name": "Tech Pod",
                                "publisher": "Pod Network",
                                "external_urls": {"spotify": "https://open.spotify.com/show/s1"},
                            },
                        },
                    },
                )
            raise AssertionError(f"Unexpected URL: {req.url}")

        provider = SpotifyProvider(
            spotify_cfg, make_mock_client(handler), ExpiringTokenStore(), FlagRegistry()
        )
        track = provider.fetch_now_playing()
        assert track.title == "Episode 42"
        assert track.artist == "Pod Network"
        assert track.album == "Tech Pod"
        assert track.cover_url == "https://img/ep-300.jpg"

    def test_local_file_with_null_id_and_empty_images(self, spotify_cfg: SpotifyConfig) -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.host == "accounts.spotify.com":
                return httpx.Response(200, json={"access_token": "tok-1", "expires_in": 3600})
            if "/me/player/currently-playing" in str(req.url):
                return httpx.Response(
                    200,
                    json={
                        "is_playing": True,
                        "currently_playing_type": "track",
                        "item": {
                            "id": None,
                            "is_local": True,
                            "name": "Local Demo.mp3",
                            "artists": [{"name": "Local Band"}],
                            "album": {"name": "Demos", "images": []},
                            "external_urls": {},
                        },
                    },
                )
            raise AssertionError(f"Unexpected URL: {req.url}")

        provider = SpotifyProvider(
            spotify_cfg, make_mock_client(handler), ExpiringTokenStore(), FlagRegistry()
        )
        track = provider.fetch_now_playing()
        assert track.title == "Local Demo.mp3"
        assert track.cover_url is None
        assert track.track_url == ""

    def test_brand_new_account_204_and_empty_recent_raises_no_tracks(
        self, spotify_cfg: SpotifyConfig
    ) -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.host == "accounts.spotify.com":
                return httpx.Response(200, json={"access_token": "tok-1", "expires_in": 3600})
            if "/me/player/currently-playing" in str(req.url):
                return httpx.Response(204)
            if "/me/player/recently-played" in str(req.url):
                return httpx.Response(200, json={"items": []})
            raise AssertionError(f"Unexpected URL: {req.url}")

        provider = SpotifyProvider(
            spotify_cfg, make_mock_client(handler), ExpiringTokenStore(), FlagRegistry()
        )
        with pytest.raises(NoTracksError):
            provider.fetch_now_playing()

    def test_upstream_429_and_502_raise_api_error(self, spotify_cfg: SpotifyConfig) -> None:
        for status_code in (429, 502):

            def handler(req: httpx.Request, code: int = status_code) -> httpx.Response:
                if req.url.host == "accounts.spotify.com":
                    return httpx.Response(200, json={"access_token": "tok-1", "expires_in": 3600})
                return httpx.Response(code, text="upstream error")

            provider = SpotifyProvider(
                spotify_cfg, make_mock_client(handler), ExpiringTokenStore(), FlagRegistry()
            )
            with pytest.raises(APIError) as exc_info:
                provider.fetch_now_playing()
            assert exc_info.value.upstream_status == status_code


class TestLastFmAndListenBrainzProviders:
    def test_lastfm_prefers_large_cover_and_handles_empty(self, lastfm_cfg: LastFmConfig) -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "recenttracks": {
                        "track": [
                            {
                                "@attr": {"nowplaying": "true"},
                                "name": "Teardrop",
                                "artist": {
                                    "name": "Massive Attack",
                                    "url": "https://www.last.fm/music/Massive+Attack",
                                },
                                "album": {"#text": "Mezzanine"},
                                "url": "https://www.last.fm/music/Massive+Attack/_/Teardrop",
                                "image": [
                                    {"size": "extralarge", "#text": "https://img/300.jpg"},
                                    {"size": "large", "#text": "https://img/174s.jpg"},
                                ],
                            }
                        ]
                    }
                },
            )

        provider = LastFmProvider(lastfm_cfg, make_mock_client(handler))
        track = provider.fetch_now_playing()
        assert track.cover_url == "https://img/174s.jpg"
        assert track.is_playing

        empty_provider = LastFmProvider(
            lastfm_cfg,
            make_mock_client(lambda _: httpx.Response(200, json={"recenttracks": {"track": []}})),
        )
        with pytest.raises(NoTracksError):
            empty_provider.fetch_now_playing()

    def test_listenbrainz_playing_now_with_caa_and_xss_origin_rejected(
        self, listenbrainz_cfg: ListenBrainzConfig
    ) -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.host == "itunes.apple.com":
                return httpx.Response(200, json={"results": []})
            assert "User-Agent" in req.headers
            assert req.headers["Authorization"] == "Token lb-token"
            return httpx.Response(
                200,
                json={
                    "payload": {
                        "listens": [
                            {
                                "track_metadata": {
                                    "artist_name": "Boards of Canada",
                                    "track_name": "Roygbiv",
                                    "release_name": "MHTRTC",
                                    "additional_info": {"origin_url": "javascript:alert(1)"},
                                    "mbid_mapping": {
                                        "caa_id": 12345,
                                        "caa_release_mbid": "rel-uuid",
                                        "artist_mbids": ["art-uuid"],
                                    },
                                }
                            }
                        ]
                    }
                },
            )

        provider = ListenBrainzProvider(listenbrainz_cfg, make_mock_client(handler))
        track = provider.fetch_now_playing()
        assert track.is_playing
        assert track.cover_url == "https://coverartarchive.org/release/rel-uuid/12345-250.jpg"
        assert track.track_url == (
            "https://music.apple.com/search?term=Boards%20of%20Canada%20Roygbiv"
        )
        assert track.artist_url == "https://listenbrainz.org/artist/art-uuid/"

    def test_listenbrainz_metadata_lookup_and_503_fallback(
        self, listenbrainz_cfg: ListenBrainzConfig
    ) -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            if str(req.url).endswith("/playing-now"):
                return httpx.Response(503, json={"error": "Redis unavailable"})
            if "/listens" in str(req.url):
                return httpx.Response(
                    200,
                    json={
                        "payload": {
                            "listens": [
                                {
                                    "track_metadata": {
                                        "artist_name": "Radiohead",
                                        "track_name": "Everything In Its Right Place",
                                        "release_name": "Kid A",
                                    }
                                }
                            ]
                        }
                    },
                )
            if "/metadata/lookup/" in str(req.url):
                return httpx.Response(
                    200,
                    json={
                        "recording_mbid": "rec-kida",
                        "release_mbid": "rel-kida",
                        "artist_mbids": ["art-rh"],
                        "caa_id": 999,
                        "caa_release_mbid": "rel-kida",
                    },
                )
            raise AssertionError(f"Unexpected URL: {req.url}")

        provider = ListenBrainzProvider(listenbrainz_cfg, make_mock_client(handler))
        track = provider.fetch_now_playing()
        assert not track.is_playing
        assert track.cover_url == "https://coverartarchive.org/release/rel-kida/999-250.jpg"
        assert track.track_url == "https://listenbrainz.org/track/rec-kida/"

    def test_listenbrainz_falls_back_to_matching_apple_music_track(self) -> None:
        apple_calls = 0

        def handler(req: httpx.Request) -> httpx.Response:
            nonlocal apple_calls
            if req.url.host == "api.listenbrainz.org" and req.url.path.endswith("/playing-now"):
                return httpx.Response(200, json={"payload": {"listens": []}})
            if req.url.host == "api.listenbrainz.org" and req.url.path.endswith("/listens"):
                return httpx.Response(
                    200,
                    json={
                        "payload": {
                            "listens": [
                                {
                                    "track_metadata": {
                                        "artist_name": "Last Heroes, Star Seed & Wicks",
                                        "track_name": "Evergreen",
                                    }
                                }
                            ]
                        }
                    },
                )
            if req.url.host == "api.deezer.com":
                return httpx.Response(200, json={"data": []})
            if req.url.host == "itunes.apple.com":
                apple_calls += 1
                assert req.url.params["term"] == "Last Heroes, Star Seed & Wicks Evergreen"
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                "artistName": "Last Heroes, Star Seed & Wicks",
                                "trackName": "Evergreen",
                                "trackViewUrl": (
                                    "https://music.apple.com/us/album/evergreen/123?i=456"
                                ),
                            }
                        ]
                    },
                )
            raise AssertionError(f"Unexpected URL: {req.url}")

        provider = ListenBrainzProvider(
            ListenBrainzConfig(username="novatorem"),
            make_mock_client(handler),
        )

        track = provider.fetch_now_playing()
        repeated_track = provider.fetch_now_playing()

        assert track.track_url == "https://music.apple.com/us/album/evergreen/123?i=456"
        assert repeated_track.track_url == track.track_url
        assert apple_calls == 1

    def test_listenbrainz_401_and_empty_account(self, listenbrainz_cfg: ListenBrainzConfig) -> None:
        auth_provider = ListenBrainzProvider(
            listenbrainz_cfg,
            make_mock_client(lambda _: httpx.Response(401, json={"error": "Bad token"})),
        )
        with pytest.raises(AuthenticationError):
            auth_provider.fetch_now_playing()

        empty_provider = ListenBrainzProvider(
            listenbrainz_cfg,
            make_mock_client(lambda _: httpx.Response(200, json={"payload": {"listens": []}})),
        )
        with pytest.raises(NoTracksError):
            empty_provider.fetch_now_playing()


class TestImageLoader:
    def test_downsamples_embedded_album_art(self) -> None:
        source = Image.new("RGB", (1024, 512), color=(40, 100, 160))
        source_buffer = BytesIO()
        source.save(source_buffer, format="JPEG", quality=95)
        source_bytes = source_buffer.getvalue()
        loader = ImageLoader(
            make_mock_client(
                lambda _: httpx.Response(
                    200,
                    headers={"content-type": "image/jpeg"},
                    content=source_bytes,
                )
            )
        )

        payload = loader.load("https://example.com/large-cover.jpg")
        optimized = Image.open(BytesIO(base64.b64decode(payload.base64_data)))

        assert optimized.size == (256, 128)
        assert payload.mime_type == "image/jpeg"
        assert len(payload.base64_data) < len(base64.b64encode(source_bytes))

    def test_downsampling_preserves_transparency(self) -> None:
        source = Image.new("RGBA", (512, 512), color=(40, 100, 160, 0))
        source_buffer = BytesIO()
        source.save(source_buffer, format="PNG")

        optimized_bytes, mime_type = ImageLoader._optimize_cover(
            source_buffer.getvalue(), "image/png"
        )
        optimized = Image.open(BytesIO(optimized_bytes))

        assert optimized.size == (256, 256)
        assert optimized.mode == "RGBA"
        assert optimized.getpixel((0, 0))[3] == 0
        assert mime_type == "image/png"

    def test_rejects_non_image_content_type_and_oversized_body(self) -> None:
        html_loader = ImageLoader(
            make_mock_client(
                lambda _: httpx.Response(
                    200, headers={"content-type": "text/html"}, content=b"<html>"
                )
            )
        )
        assert (
            html_loader.load("https://example.com/bad").base64_data
            == ImageLoader.placeholder().base64_data
        )

        big_loader = ImageLoader(
            make_mock_client(
                lambda _: httpx.Response(
                    200,
                    headers={"content-type": "image/png"},
                    content=b"x" * (MAX_IMAGE_BYTES + 1024),
                )
            )
        )
        assert (
            big_loader.load("https://example.com/huge.png").base64_data
            == ImageLoader.placeholder().base64_data
        )

    def test_loads_valid_png_and_caches(self) -> None:
        calls = 0

        def handler(_: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(
                200, headers={"content-type": "image/png"}, content=SAMPLE_PNG_BYTES
            )

        loader = ImageLoader(make_mock_client(handler))
        first = loader.load("https://example.com/cover.png")
        second = loader.load("https://example.com/cover.png")
        assert calls == 1
        assert first.mime_type == "image/png"
        assert first == second
