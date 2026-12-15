# -*- coding: utf-8 -*-
"""
Parts Widget - A small table of the parts an area is cut into, and a highlight of a part in the map.

Each row is one part with its area and what to do with it. The largest part stays in the object; the
others become objects of their own or are removed. Pointing at a row or selecting it shows the part in the map.
"""

from typing import Callable, List, Optional

from qgis.core import (
    Qgis, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsGeometry, QgsProject, QgsWkbTypes,
)
from qgis.gui import QgsRubberBand
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import QAbstractItemView, QComboBox, QHeaderView, QTableWidget, QTableWidgetItem

from .overlap_model import PART_KEEP, PART_OWN, PART_REMOVE, PartRow, format_area, part_label

def _polygon_type():
    """The polygon geometry type; Qgis.GeometryType only exists from QGIS 3.30."""
    geometry_type = getattr(Qgis, "GeometryType", None)
    if geometry_type is not None and hasattr(geometry_type, "Polygon"):
        return geometry_type.Polygon
    return QgsWkbTypes.PolygonGeometry


ROW_HEIGHT = 34
HIGHLIGHT_FILL = QColor(0, 160, 30, 90)
HIGHLIGHT_LINE = QColor(0, 110, 30)
HIGHLIGHT_WIDTH = 3


class PartsTable(QTableWidget):
    """A compact table with one row per part: its name, its area and the choice for it."""

    changed = pyqtSignal()
    highlighted = pyqtSignal(object)  # the geometry of the part to show, or None

    def __init__(self, parts: List[PartRow], choices: List[str], tr: Callable[[str], str],
                 decimal_point: str = ".", parent=None):
        """
        :param parts: The parts, the largest first
        :param choices: The choice per part, the same order; the first one is PART_KEEP
        :param tr: Translation function
        :param decimal_point: The decimal separator of the area
        :param parent: Parent widget
        """
        super().__init__(len(parts), 3, parent)
        self._parts = parts
        self._combos: List[Optional[QComboBox]] = []
        self.setObjectName("partsTable")
        self.horizontalHeader().hide()
        self.verticalHeader().hide()
        self.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.setColumnWidth(2, 150)
        self.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setShowGrid(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)
        self.setFixedHeight(ROW_HEIGHT * len(parts) + 2 * self.frameWidth())

        for row, (part, choice) in enumerate(zip(parts, choices)):
            self.setItem(row, 0, QTableWidgetItem(part_label(row, tr)))
            area = QTableWidgetItem(format_area(part.area, tr, decimal_point))
            area.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.setItem(row, 1, area)
            if row == 0:
                self._combos.append(None)
                continue
            combo = QComboBox()
            combo.addItem(tr("Own object"), PART_OWN)
            combo.addItem(tr("Remove"), PART_REMOVE)
            combo.setCurrentIndex(max(0, combo.findData(choice)))
            combo.setFocusPolicy(Qt.FocusPolicy.ClickFocus)  # focus on show would select this row
            combo.currentIndexChanged.connect(lambda _index, number=row: self._on_choice(number))
            self.setCellWidget(row, 2, combo)
            self._combos.append(combo)

        self.cellEntered.connect(lambda row, _column: self.highlighted.emit(self._parts[row].geometry))
        self.clearSelection()
        self.itemSelectionChanged.connect(self._show_selected)

    def choices(self) -> List[str]:
        """The choice per part, with the part that stays first."""
        return [PART_KEEP] + [combo.currentData() for combo in self._combos[1:]]

    def leaveEvent(self, event) -> None:  # noqa: N802 - Qt override
        """Show the selected part again, or none, when the pointer leaves the table."""
        self._show_selected()
        super().leaveEvent(event)

    def _show_selected(self) -> None:
        rows = self.selectionModel().selectedRows() if self.selectionModel() is not None else []
        self.highlighted.emit(self._parts[rows[0].row()].geometry if rows else None)

    def _on_choice(self, row: int) -> None:
        self.selectRow(row)
        self.changed.emit()


class PartHighlighter:
    """Shows a part in the map canvas with a rubber band, and removes it again."""

    def __init__(self, canvas, geometry_crs: Callable[[], Optional[QgsCoordinateReferenceSystem]]):
        """
        :param canvas: The map canvas
        :param geometry_crs: Gives the CRS the geometries to show are in
        """
        self._canvas = canvas
        self._geometry_crs = geometry_crs
        self._band: Optional[QgsRubberBand] = None

    def show(self, geometry: Optional[QgsGeometry]) -> None:
        """Show a geometry; None removes what is shown."""
        if geometry is None or self._canvas is None:
            self.clear()
            return
        source_crs = self._geometry_crs()
        shown = QgsGeometry(geometry)
        if source_crs is not None:
            shown.transform(QgsCoordinateTransform(
                source_crs, self._canvas.mapSettings().destinationCrs(), QgsProject.instance()))
        if self._band is None:
            self._band = QgsRubberBand(self._canvas, _polygon_type())
            self._band.setFillColor(HIGHLIGHT_FILL)
            self._band.setStrokeColor(HIGHLIGHT_LINE)
            self._band.setWidth(HIGHLIGHT_WIDTH)
        self._band.setToGeometry(shown, None)

    def clear(self) -> None:
        """Remove the highlight from the map."""
        if self._band is None:
            return
        self._band.reset(_polygon_type())
        if self._canvas is not None and self._canvas.scene() is not None:
            self._canvas.scene().removeItem(self._band)
        self._band = None
