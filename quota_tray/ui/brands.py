"""Offline provider marks from Lobe Icons (see assets/brands/LICENSE)."""
from functools import lru_cache
from pathlib import Path
from PyQt5.QtCore import Qt, QRect
from PyQt5.QtGui import QIcon


FILES = {"codex":"openai", "gemini":"gemini-color",
         "deepseek":"deepseek-color", "claude":"claude-color"}


def brand(row):
    return row.provider or {"Codex":"codex", "Antigravity":"gemini", "Gemini":"gemini",
                            "Claude Code":"claude", "DeepSeek":"deepseek"}.get(row.name, "")


def compact(row):
    return {"gemini":"Gemini", "claude":"Claude"}.get(brand(row), row.name)


@lru_cache(maxsize=12)
def logo(key, light):
    if key not in FILES:
        return QIcon()
    # Qt 5 misreads compact SVG arc flags. Use resvg renders of the original paths.
    name = FILES[key]
    if key == "codex":
        name += "-light" if light else "-dark"
    return QIcon(str(Path(__file__).resolve().parents[2] / "assets" / "brands" / (name + ".png")))


def paint_logo(painter, row, light, x, y, size):
    icon = logo(brand(row), light)
    if icon.isNull():
        return 0
    icon.paint(painter, QRect(x,y,size,size))
    return size + (4 if size < 15 else 5)
