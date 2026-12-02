"""Read-only built-in color themes driven by CSS custom properties."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ..models import RGBColor


@dataclass(frozen=True)
class Theme:
    """Immutable theme definition injected as CSS custom properties."""

    name: str
    card_bg: str
    card_border: str
    border_width: int = 1
    title_fg: Optional[str] = None
    sub_fg: Optional[str] = None
    bar_palette: Optional[tuple[RGBColor, ...]] = None


THEMES: dict[str, Theme] = {
    "dark": Theme(
        name="dark",
        card_bg="#181414",
        card_border="#181414",
        border_width=1,
    ),
    "light": Theme(
        name="light",
        card_bg="transparent",
        card_border="transparent",
        border_width=0,
    ),
    "transparent": Theme(
        name="transparent",
        card_bg="transparent",
        card_border="transparent",
        border_width=0,
    ),
    "dracula": Theme(
        name="dracula",
        card_bg="#282a36",
        card_border="#44475a",
        border_width=1,
        title_fg="#f8f8f2",
        sub_fg="#bd93f9",
        bar_palette=(
            (255, 121, 198),
            (189, 147, 249),
            (139, 233, 253),
            (80, 250, 123),
        ),
    ),
    "nord": Theme(
        name="nord",
        card_bg="#2e3440",
        card_border="#4c566a",
        border_width=1,
        title_fg="#eceff4",
        sub_fg="#88c0d0",
        bar_palette=(
            (136, 192, 208),
            (129, 161, 193),
            (163, 190, 140),
            (180, 142, 173),
        ),
    ),
    "catppuccin": Theme(
        name="catppuccin",
        card_bg="#1e1e2e",
        card_border="#313244",
        border_width=1,
        title_fg="#cdd6f4",
        sub_fg="#cba6f7",
        bar_palette=(
            (203, 166, 247),
            (137, 180, 250),
            (166, 227, 161),
            (243, 139, 168),
        ),
    ),
}


def get_theme(name: str) -> Theme:
    """Resolve a built-in theme by name, defaulting to `dark`."""
    return THEMES.get(name.strip().lower(), THEMES["dark"])
