# -*- coding: utf-8 -*-
"""
Icons - Material Symbols SVG files from icons/material, recoloured to the palette of the application.

The files have no colour of their own, so the fill is set when they are loaded. That keeps the icons
readable in both light and dark QGIS themes.
"""

import os
from functools import lru_cache
from typing import Optional

from qgis.PyQt.QtCore import QByteArray, Qt
from qgis.PyQt.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPalette, QPixmap
from qgis.PyQt.QtWidgets import QApplication

try:
    from qgis.PyQt.QtSvg import QSvgRenderer
except ImportError:  # no SVG support: the icons are loaded as they are, without the palette colour
    QSvgRenderer = None

ICON_DIR = os.path.join(os.path.dirname(__file__), os.pardir, os.pardir, "icons", "material")
ICON_SIZES = (16, 20, 24, 32, 48, 64)


@lru_cache(maxsize=None)
def _svg_source(name: str) -> str:
    with open(os.path.join(ICON_DIR, f"{name}.svg"), encoding="utf-8") as svg_file:
        return svg_file.read()


def _render(name: str, color: QColor, pixels: int) -> QPixmap:
    if QSvgRenderer is None:
        return QIcon(os.path.join(ICON_DIR, f"{name}.svg")).pixmap(pixels, pixels)
    # SVG has no #aarrggbb colours, so the alpha of the palette colour goes in fill-opacity
    fill = f'fill="{color.name()}" fill-opacity="{color.alphaF():.3f}"'
    source = _svg_source(name).replace("<svg ", f"<svg {fill} ", 1)
    renderer = QSvgRenderer(QByteArray(source.encode("utf-8")))
    pixmap = QPixmap(pixels, pixels)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    renderer.render(painter)
    painter.end()
    return pixmap


def _color(role: QPalette.ColorRole, group: QPalette.ColorGroup = QPalette.ColorGroup.Active) -> QColor:
    return QApplication.palette().color(group, role)


def material_pixmap(name: str, size: int = 16, role: QPalette.ColorRole = QPalette.ColorRole.WindowText,
                    color: Optional[QColor] = None) -> QPixmap:
    """
    A pixmap of an icon, sharp on high-DPI screens.

    :param name: File name of the icon without extension
    :param size: Size in device independent pixels
    :param role: Palette role that gives the colour
    :param color: Colour to use instead of the palette role
    """
    screen = QGuiApplication.primaryScreen()
    ratio = max(1.0, screen.devicePixelRatio()) if screen is not None else 1.0
    pixmap = _render(name, color if color is not None else _color(role), int(round(size * ratio)))
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def material_icon(name: str, role: QPalette.ColorRole = QPalette.ColorRole.WindowText,
                  color: Optional[QColor] = None, selected_color: Optional[QColor] = None) -> QIcon:
    """
    An icon in the colour of the palette, with a dimmed version for disabled widgets.

    :param name: File name of the icon without extension
    :param role: Palette role that gives the colour
    :param color: Colour to use instead of the palette role; the disabled version is half transparent
    :param selected_color: Colour for selected and hovered items, e.g. white on a green selection
    """
    icon = QIcon()
    normal = color if color is not None else _color(role)
    if color is not None:
        disabled = QColor(color)
        disabled.setAlphaF(color.alphaF() * 0.5)
    else:
        disabled = _color(role, QPalette.ColorGroup.Disabled)
    for size in ICON_SIZES:
        icon.addPixmap(_render(name, normal, size), QIcon.Mode.Normal)
        icon.addPixmap(_render(name, disabled, size), QIcon.Mode.Disabled)
        if selected_color is not None:
            for mode in (QIcon.Mode.Selected, QIcon.Mode.Active):
                icon.addPixmap(_render(name, selected_color, size), mode)
    return icon
