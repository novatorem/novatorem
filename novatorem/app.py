"""Flask application factory, routes, micro-caching, and diagnostics."""

from __future__ import annotations

import os
import threading
from typing import Any, Optional
from urllib.parse import quote

import httpx
from flask import Flask, Response, jsonify, redirect, request
from werkzeug.wrappers import Response as WerkzeugResponse

from .cache import ExpiringTokenStore, FlagRegistry, ThreadSafeTTLCache
from .config import (
    AppConfig,
    ListenBrainzConfig,
    svg_config,
    validate_background_type,
    validate_hex_color,
    validate_http_url,
)
from .exceptions import (
    APIError,
    MusicWidgetError,
    NoTracksError,
    ServiceNotConfiguredError,
)
from .models import ImagePayload, NowPlayingTrack
from .providers.base import build_http_client
from .providers.registry import ProviderRegistry
from .rendering.images import ImageLoader
from .rendering.svg import render_card_svg, render_offline_svg

FALLBACK_REDIRECT_URL = "https://github.com/novatorem/novatorem"
LIVE_CACHE_CONTROL = "public, max-age=0, s-maxage=10, stale-while-revalidate=30"

UPSTREAM_HEALTH_URLS: dict[str, str] = {
    "spotify": "https://accounts.spotify.com",
    "lastfm": "https://ws.audioscrobbler.com/2.0/",
}


def _truthy(value: Optional[str]) -> bool:
    return (value or "").strip().lower() in ("true", "1", "yes")


def _probe_upstream(
    client: httpx.Client,
    provider_name: Optional[str],
    listenbrainz_config: ListenBrainzConfig,
) -> tuple[bool, Optional[int], Optional[str]]:
    if not provider_name:
        return False, None, None

    try:
        if provider_name == "listenbrainz":
            if not listenbrainz_config.username:
                return False, None, None
            listenbrainz_url = (
                f"{listenbrainz_config.api_url.rstrip('/')}/user/"
                f"{quote(listenbrainz_config.username, safe='')}/listens"
            )
            headers = {
                "User-Agent": listenbrainz_config.user_agent,
                "Accept": "application/json",
            }
            if listenbrainz_config.user_token:
                headers["Authorization"] = f"Token {listenbrainz_config.user_token}"
            resp = client.get(listenbrainz_url, headers=headers, params={"count": 1}, timeout=1.5)
            return resp.is_success, resp.status_code, None

        upstream_url = UPSTREAM_HEALTH_URLS.get(provider_name)
        if not upstream_url:
            return False, None, None
        resp = client.head(upstream_url, timeout=1.5)
        return resp.status_code < 500, resp.status_code, None
    except httpx.RequestError as exc:
        return False, None, type(exc).__name__


def create_app(
    config: Optional[AppConfig] = None,
    http_client: Optional[httpx.Client] = None,
    registry: Optional[ProviderRegistry] = None,
) -> Flask:
    """Create and configure the Novatorem Flask application."""
    flask_app = Flask(__name__)

    app_config = config if config is not None else AppConfig.from_env()
    client = http_client if http_client is not None else build_http_client()
    token_store = ExpiringTokenStore()
    unsupported_flags = FlagRegistry()

    provider_registry = (
        registry
        if registry is not None
        else ProviderRegistry(app_config, client, token_store, unsupported_flags)
    )
    image_cache: ThreadSafeTTLCache[str, ImagePayload] = ThreadSafeTTLCache(
        maxsize=64, ttl=app_config.image_cache_ttl_seconds
    )
    image_loader = ImageLoader(client, cache=image_cache)
    track_cache: ThreadSafeTTLCache[str, tuple[NowPlayingTrack, ImagePayload]] = ThreadSafeTTLCache(
        maxsize=16, ttl=app_config.track_cache_ttl_seconds
    )
    track_fetch_locks: dict[str, Any] = {}
    track_fetch_locks_guard = threading.Lock()

    def _fetch_track_and_image(
        preferred_service: Optional[str],
    ) -> tuple[NowPlayingTrack, ImagePayload]:
        provider = provider_registry.resolve(preferred=preferred_service)
        cache_key = f"track:{provider.name}"
        cached = track_cache.get(cache_key)
        if cached is not None:
            return cached

        with track_fetch_locks_guard:
            fetch_lock = track_fetch_locks.get(cache_key)
            if fetch_lock is None:
                fetch_lock = threading.Lock()
                track_fetch_locks[cache_key] = fetch_lock

        with fetch_lock:
            cached = track_cache.get(cache_key)
            if cached is not None:
                return cached

            fetch_parallel = getattr(provider, "fetch_with_image", None)
            if callable(fetch_parallel):
                track, image = fetch_parallel(image_loader.load)
            else:
                track = provider.fetch_now_playing()
                image = image_loader.load(track.cover_url)

            result = (track, image)
            track_cache.set(cache_key, result)
            return result

    def _log_fetch_failure(exc: Exception) -> None:
        if isinstance(exc, APIError):
            flask_app.logger.warning(
                "%s playback API request failed with HTTP %s",
                exc.service,
                exc.upstream_status,
            )
        else:
            flask_app.logger.warning("Playback fetch failed (%s)", type(exc).__name__)

    def _render_widget(forced_service: Optional[str] = None) -> WerkzeugResponse:
        requested_service = request.args.get("service") or forced_service

        if _truthy(request.args.get("redirect")):
            return _handle_redirect(preferred_service=requested_service)

        theme_name = (request.args.get("theme") or app_config.default_theme or "dark").strip()
        raw_bg = request.args.get("background_color", "")
        raw_border = request.args.get("border_color", "")
        raw_bg_type = request.args.get("background_type", "")

        bg_color = validate_hex_color(raw_bg, "") or None
        border_color = validate_hex_color(raw_border, "") or None
        bg_type = validate_background_type(raw_bg_type, svg_config.default_background_type)
        show_status = _truthy(request.args.get("show_status"))
        is_compact = _truthy(request.args.get("compact"))

        try:
            track, image = _fetch_track_and_image(requested_service)
        except ServiceNotConfiguredError:
            svg = render_offline_svg(
                message="Service not configured",
                subtitle="Set Spotify, Last.fm, or ListenBrainz env vars",
                placeholder_image=image_loader.placeholder(),
                theme_name=theme_name,
                background_color=bg_color,
                border_color=border_color,
                background_type=bg_type,
                is_compact=is_compact,
            )
            resp = Response(svg, mimetype="image/svg+xml", status=500)
            resp.headers["Cache-Control"] = "no-store"
            return resp
        except NoTracksError:
            svg = render_offline_svg(
                message="Nothing played yet",
                subtitle="Play a track to populate this card",
                placeholder_image=image_loader.placeholder(),
                theme_name=theme_name,
                background_color=bg_color,
                border_color=border_color,
                background_type=bg_type,
                is_compact=is_compact,
            )
            resp = Response(svg, mimetype="image/svg+xml", status=200)
            resp.headers["Cache-Control"] = "no-store"
            return resp
        except (MusicWidgetError, httpx.RequestError) as exc:
            _log_fetch_failure(exc)
            svg = render_offline_svg(
                message="Offline — Playback unavailable",
                subtitle="Upstream music service temporarily unreachable",
                placeholder_image=image_loader.placeholder(),
                theme_name=theme_name,
                background_color=bg_color,
                border_color=border_color,
                background_type=bg_type,
                is_compact=is_compact,
            )
            resp = Response(svg, mimetype="image/svg+xml", status=200)
            resp.headers["Cache-Control"] = "no-store"
            return resp

        svg = render_card_svg(
            track=track,
            image=image,
            theme_name=theme_name,
            background_color=bg_color,
            border_color=border_color,
            background_type=bg_type,
            show_status=show_status,
            is_compact=is_compact,
        )
        resp = Response(svg, mimetype="image/svg+xml", status=200)
        resp.headers["Cache-Control"] = LIVE_CACHE_CONTROL
        return resp

    def _handle_redirect(preferred_service: Optional[str] = None) -> WerkzeugResponse:
        try:
            track, _ = _fetch_track_and_image(preferred_service)
            safe_url = validate_http_url(track.track_url)
            if safe_url:
                resp = redirect(safe_url, code=302)
                resp.headers["Cache-Control"] = "no-store"
                return resp
        except (NoTracksError, ServiceNotConfiguredError):
            pass
        except (MusicWidgetError, httpx.RequestError) as exc:
            _log_fetch_failure(exc)
        resp = redirect(FALLBACK_REDIRECT_URL, code=302)
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @flask_app.route("/", defaults={"path": ""})
    @flask_app.route("/with_parameters")
    @flask_app.route("/api/orchestrator")
    @flask_app.route("/<path:path>")
    def catch_all(path: str = "") -> WerkzeugResponse:
        """Main route handler — serves the SVG widget."""
        return _render_widget()

    @flask_app.route("/api/listenbrainz")
    def listenbrainz_route() -> WerkzeugResponse:
        """Dedicated ListenBrainz widget route."""
        return _render_widget(forced_service="listenbrainz")

    @flask_app.route("/redirect")
    def redirect_to_song() -> WerkzeugResponse:
        """Redirect to the currently playing or most recent track URL."""
        return _handle_redirect(preferred_service=request.args.get("service"))

    @flask_app.route("/preview")
    def preview_page() -> Response:
        """Serve the preview page for local development."""
        candidates = [
            os.path.join(os.getcwd(), "preview.html"),
            os.path.join(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                "preview.html",
            ),
        ]
        for candidate in candidates:
            if os.path.isfile(candidate):
                with open(candidate, "r", encoding="utf-8") as handle:
                    return Response(handle.read(), mimetype="text/html")
        return Response("preview.html not found", status=404, mimetype="text/plain")

    @flask_app.route("/health")
    def health_check() -> Response:
        """Lightweight liveness check for Docker and load balancers."""
        configured = provider_registry.configured_names()
        active: Optional[str] = None
        try:
            active = provider_registry.resolve().name
        except ServiceNotConfiguredError:
            active = None

        payload: dict[str, Any] = {
            "status": "ok",
            "active_provider": active,
            "configured": configured,
        }
        return jsonify(payload)

    @flask_app.route("/api/health")
    def diagnostic_health() -> Response:
        """Secret-safe self-service diagnostic endpoint including upstream reachability."""
        configured = provider_registry.configured_names()
        active: Optional[str] = None
        try:
            active = provider_registry.resolve(preferred=request.args.get("service")).name
        except ServiceNotConfiguredError:
            active = None

        probe = request.args.get("probe", "true").lower() != "false"
        upstream_ok, upstream_status_code, upstream_error_type = (
            _probe_upstream(client, active, app_config.listenbrainz)
            if probe and active
            else (False, None, None)
        )

        payload: dict[str, Any] = {
            "status": "ok" if active else "unconfigured",
            "active_provider": active,
            "configured": configured,
            "upstream_reachable": upstream_ok,
            "upstream_status_code": upstream_status_code,
            "upstream_error_type": upstream_error_type,
        }
        status_code = 200 if active else 503
        resp = jsonify(payload)
        resp.status_code = status_code
        resp.headers["Cache-Control"] = "no-store"
        return resp

    return flask_app


app = create_app()
