# -*- coding: utf-8 -*-
"""
Overlap Trim - Cuts the overlap areas off the areas the user has drawn or changed.

The new geometry of an object is its current geometry in the edit buffer minus the union of its
overlap areas from the server. All objects are changed in one edit command, so one undo reverts
the whole trim. Objects in other layers are never changed.
"""

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from qgis.core import Qgis, QgsDistanceArea, QgsGeometry, QgsProject, QgsVectorLayer, QgsWkbTypes

from .overlap_model import (
    MIN_SLIVER_AREA, TRIM_EMPTY, TRIM_FAILED, TRIM_OK, TRIM_SPLIT, Overlap, TrimTarget, decide_trim, geojson_to_wkt,
    polygonal_geometry,
)


@dataclass
class TrimReport:
    """Keys of the objects, by what happened to them."""
    trimmed: List[str] = field(default_factory=list)
    empty: List[str] = field(default_factory=list)
    split: List[str] = field(default_factory=list)
    failed: List[str] = field(default_factory=list)

    @property
    def all_trimmed(self) -> bool:
        """True if every object was trimmed."""
        return not (self.empty or self.split or self.failed)


def trim_overlaps(layer: QgsVectorLayer, targets: List[TrimTarget], command_text: str,
                  skipped: Optional[List[str]] = None) -> TrimReport:
    """
    Cut the overlaps off the objects, in one edit command.

    An object is left as it is if nothing would be left of it, or if it would be split into
    several parts in a single-part layer.

    :param layer: The edited layer
    :param targets: Objects with their overlaps
    :param command_text: Name of the edit command, shown in the undo list
    :param skipped: Keys of objects that could not be looked up, reported as failed
    :return: What happened to each object
    """
    report = TrimReport(failed=list(skipped or []))
    multipart = QgsWkbTypes.isMultiType(layer.wkbType())
    area_meter = area_meter_for(layer)
    changes = []

    for target in targets:
        geometry = _trimmed_geometry(layer, target, area_meter, multipart, report)
        if geometry is not None:
            changes.append((target, geometry))

    if not changes:
        return report

    layer.beginEditCommand(command_text)
    completed = False
    try:
        for target, geometry in changes:
            if layer.changeGeometry(target.fid, geometry):
                report.trimmed.append(target.key)
            else:
                report.failed.append(target.key)
        completed = True
    finally:
        if completed and report.trimmed:
            layer.endEditCommand()
        else:
            # Nothing changed, or an error occurred half way: revert and drop the command
            layer.destroyEditCommand()
    return report


def _trimmed_geometry(layer: QgsVectorLayer, target: TrimTarget, area_meter: QgsDistanceArea, multipart: bool,
                      report: TrimReport) -> Optional[QgsGeometry]:
    feature = layer.getFeature(target.fid)
    geometry = feature.geometry() if feature.isValid() else None
    outcome, result = cut_geometry(geometry, overlap_union(target.overlaps), area_meter, multipart)
    if outcome == TRIM_EMPTY:
        report.empty.append(target.key)
    elif outcome == TRIM_SPLIT:
        report.split.append(target.key)
    elif outcome != TRIM_OK:
        report.failed.append(target.key)
    return result if outcome == TRIM_OK else None


def cut_geometry(geometry: Optional[QgsGeometry], cut: Optional[QgsGeometry], area_meter: QgsDistanceArea,
                 multipart: bool) -> Tuple[str, Optional[QgsGeometry]]:
    """
    Take one geometry off another, throw away tiny slivers and decide if the result may be saved.

    A null geometry from any step means the operation failed; an empty valid geometry means nothing is left.

    :param geometry: The geometry to cut
    :param cut: The geometry to take off
    :param area_meter: Measures the areas of the parts
    :param multipart: True if the layer holds multipart geometries
    :return: (TRIM_OK, new geometry), or (TRIM_EMPTY / TRIM_SPLIT / TRIM_FAILED, None)
    """
    geometry = valid_geometry(geometry)
    if geometry is None or cut is None or cut.isNull():
        return TRIM_FAILED, None

    result = geometry.difference(cut)
    parts = polygon_parts(result, area_meter) if not result.isNull() else None
    if parts is None:
        return TRIM_FAILED, None

    outcome = decide_trim(len(parts), multipart)
    if outcome != TRIM_OK:
        return outcome, None
    return TRIM_OK, QgsGeometry.collectGeometry(parts) if multipart else parts[0]


def overlap_union(overlaps: List[Overlap]) -> Optional[QgsGeometry]:
    geometries: List[QgsGeometry] = []
    for overlap in overlaps:
        wkt = geojson_to_wkt(polygonal_geometry(overlap.geometry))
        geometry = valid_geometry(QgsGeometry.fromWkt(wkt)) if wkt else None
        if geometry is not None and not geometry.isEmpty():
            geometries.append(geometry)
    if not geometries:
        return None
    union = QgsGeometry.unaryUnion(geometries)
    return None if union.isNull() else union


def valid_geometry(geometry: Optional[QgsGeometry]) -> Optional[QgsGeometry]:
    """The geometry, repaired if it is invalid; None if it is missing, null or can't be repaired."""
    if geometry is None or geometry.isNull():
        return None
    if geometry.isEmpty() or geometry.isGeosValid():
        return geometry
    repaired = geometry.makeValid()
    return None if repaired.isNull() else repaired


def polygon_parts(geometry: QgsGeometry, area_meter: QgsDistanceArea) -> Optional[List[QgsGeometry]]:
    """
    The valid polygon parts of a geometry that are not tiny slivers.

    :return: The parts, empty if nothing is left; None if the geometry can't be repaired
    """
    geometry = valid_geometry(geometry)
    if geometry is None:
        return None
    if geometry.isEmpty():
        return []

    polygon_type = getattr(Qgis, "GeometryType", None)
    polygon_type = polygon_type.Polygon if polygon_type is not None and hasattr(polygon_type, "Polygon") else 2
    parts = [part for part in geometry.asGeometryCollection() if part.type() == polygon_type]
    return [part for part in parts if area_meter.measureArea(part) >= MIN_SLIVER_AREA]


def area_meter_for(layer: QgsVectorLayer) -> QgsDistanceArea:
    """Measures areas in square metres, also when the layer's CRS is geographic."""
    meter = QgsDistanceArea()
    project = QgsProject.instance()
    meter.setSourceCrs(layer.crs(), project.transformContext())
    ellipsoid = project.ellipsoid()
    meter.setEllipsoid("EPSG:7030" if not ellipsoid or ellipsoid == "NONE" else ellipsoid)
    return meter
