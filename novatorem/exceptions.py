"""Custom exceptions for the Novatorem widget application."""

from __future__ import annotations


class MusicWidgetError(Exception):
    """Base exception for all music widget errors."""

    def __init__(self, message: str, status_code: int = 500) -> None:
        self.message = message
        self.status_code = status_code
        super().__init__(self.message)


class ConfigurationError(MusicWidgetError):
    """Raised when required configuration is missing or invalid."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=500)


class ServiceNotConfiguredError(ConfigurationError):
    """Raised when no music service is configured."""

    def __init__(self) -> None:
        super().__init__(
            "No music service configured. "
            "Set SPOTIFY_*, LAST_FM_*, or LISTENBRAINZ_* environment variables."
        )


class AuthenticationError(MusicWidgetError):
    """Raised when authentication with a music service fails."""

    def __init__(self, service: str, details: str = "") -> None:
        message = f"Authentication failed with {service}"
        if details:
            message += f": {details}"
        super().__init__(message, status_code=401)


class APIError(MusicWidgetError):
    """Raised when an upstream API request fails."""

    def __init__(self, service: str, upstream_status: int, details: str = "") -> None:
        self.service = service
        self.upstream_status = upstream_status
        message = f"{service} API error (HTTP {upstream_status})"
        if details:
            message += f": {details}"
        super().__init__(message, status_code=502)


class NoTracksError(MusicWidgetError):
    """Raised when no tracks are available from the service."""

    def __init__(self, service: str) -> None:
        super().__init__(f"No tracks available from {service}", status_code=204)


class ImageProcessingError(MusicWidgetError):
    """Raised when image loading or processing fails."""

    def __init__(self, details: str = "") -> None:
        message = "Failed to process album art"
        if details:
            message += f": {details}"
        super().__init__(message, status_code=500)


class InvalidParameterError(MusicWidgetError):
    """Raised when a request parameter is invalid."""

    def __init__(self, param_name: str, details: str = "") -> None:
        message = f"Invalid parameter: {param_name}"
        if details:
            message += f" - {details}"
        super().__init__(message, status_code=400)
