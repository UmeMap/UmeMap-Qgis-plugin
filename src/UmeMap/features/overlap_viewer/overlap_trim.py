# -*- coding: utf-8 -*-
"""
Overlap Trim - Cuts the overlap areas off the areas the user has drawn or changed.

The new geometry of an object is its current geometry in the edit buffer minus the union of its
overlap areas from the server. All objects are changed in one edit command, so one undo reverts
the whole trim. Objects in other layers are never changed. If the layer holds single parts and the
result has several, the user may choose to make each extra part a new object with copied attributes.
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from qgis.core import (
    NULL, Qgis, QgsDistanceArea, QgsFeature, QgsGeometry, QgsProject, QgsVectorLayer, QgsWkbTypes,
)

from .overlap_model import (
    MIN_SLIVER_AREA, TRIM_EMPTY, TRIM_FAILED, TRIM_OK, TRIM_SPLIT, TRIM_SPLIT_INTO, Overlap, TrimTarget, decide_trim,
    fields_to_copy, geojson_to_wkt, polygonal_geometry, read_feature_id,
)


@dataclass
class TrimReport:
    """Keys of the objects, by what happened to them."""
    trimmed: List[str] = field(default_factory=list)
    empty: List[str] = field(default_factory=list)
    split: List[str] = field(default_factory=list)
    failed: List[str] = field(default_factory=list)
    divided: Dict[str, int] = field(default_factory=dict)  # key to the number of objects its parts became
    part_sources: Dict[int, str] = field(default_factory=dict)  # new part feature id to the key of its source

    @property
    def all_trimmed(self) -> bool:
        """True if every object was trimmed."""
        return not (self.empty or self.split or self.failed)


def trim_overlaps(layer: QgsVectorLayer, targets: List[TrimTarget], command_text: str,
                  skipped: Optional[List[str]] = None, allow_split: bool = False) -> TrimReport:
    """
    Cut the overlaps off the objects, in one edit command.

    An object is left as it is if nothing would be left of it, or if it would be split into
    several parts in a single-part layer and allow_split is false.

    :param layer: The edited layer
    :param targets: Objects with their overlaps
    :param command_text: Name of the edit command, shown in the undo list
    :param skipped: Keys of objects that could not be looked up, reported as failed
    :param allow_split: True to make the extra parts new objects in a single-part layer
    :return: What happened to each object
    """
    report = TrimReport(failed=list(skipped or []))
    multipart = QgsWkbTypes.isMultiType(layer.wkbType())
    area_meter = area_meter_for(layer)
    changes = []

    for target in targets:
        result = _trimmed_geometry(layer, target, area_meter, multipart, report, allow_split)
        if result is not None:
            changes.append((target,) + result)

    if not changes:
        return report

    layer.beginEditCommand(command_text)
    completed = False
    parts_lost = False
    try:
        for target, geometry, extra_parts in changes:
            if not layer.changeGeometry(target.fid, geometry):
                report.failed.append(target.key)
                continue
            report.trimmed.append(target.key)
            if extra_parts:
                added = add_part_features(layer, layer.getFeature(target.fid), extra_parts, report.part_sources)
                if added < len(extra_parts):
                    parts_lost = True
                    break
                report.divided[target.key] = 1 + added
        completed = not parts_lost
    finally:
        if completed and report.trimmed:
            layer.endEditCommand()
        else:
            # Nothing changed, a part could not be added, or an error occurred half way: revert and drop the command
            layer.destroyEditCommand()
            if parts_lost:
                report.failed.extend(target.key for target, _, _ in changes if target.key not in report.failed)
                report.trimmed.clear()
                report.divided.clear()
                report.part_sources.clear()
    return report


def _trimmed_geometry(layer: QgsVectorLayer, target: TrimTarget, area_meter: QgsDistanceArea, multipart: bool,
                      report: TrimReport, allow_split: bool) -> Optional[Tuple[QgsGeometry, List[QgsGeometry]]]:
    """The new geometry of an object and the extra parts that become new objects; None if it is left as it is."""
    feature = layer.getFeature(target.fid)
    geometry = feature.geometry() if feature.isValid() else None
    outcome, result = cut_geometry(geometry, overlap_union(target.overlaps), area_meter, multipart, allow_split)
    if outcome == TRIM_EMPTY:
        report.empty.append(target.key)
    elif outcome == TRIM_SPLIT:
        report.split.append(target.key)
    elif outcome == TRIM_SPLIT_INTO:
        return result[0], result[1:]
    elif outcome != TRIM_OK:
        report.failed.append(target.key)
    return (result, []) if outcome == TRIM_OK else None


def cut_geometry(geometry: Optional[QgsGeometry], cut: Optional[QgsGeometry], area_meter: QgsDistanceArea,
                 multipart: bool, allow_split: bool = False):
    """
    Take one geometry off another, throw away tiny slivers and decide if the result may be saved.

    A null geometry from any step means the operation failed; an empty valid geometry means nothing is left.

    :param geometry: The geometry to cut
    :param cut: The geometry to take off
    :param area_meter: Measures the areas of the parts
    :param multipart: True if the layer holds multipart geometries
    :param allow_split: True if several parts in a single-part layer may become separate objects
    :return: (TRIM_OK, new geometry), (TRIM_SPLIT_INTO, list of the parts), or
        (TRIM_EMPTY / TRIM_SPLIT / TRIM_FAILED, None)
    """
    parts = cut_parts(geometry, cut, area_meter)
    if parts is None:
        return TRIM_FAILED, None

    outcome = decide_trim(len(parts), multipart, allow_split)
    if outcome == TRIM_SPLIT_INTO:
        return outcome, parts
    if outcome != TRIM_OK:
        return outcome, None
    return TRIM_OK, QgsGeometry.collectGeometry(parts) if multipart else parts[0]


def cut_parts(geometry: Optional[QgsGeometry], cut: Optional[QgsGeometry],
              area_meter: QgsDistanceArea) -> Optional[List[QgsGeometry]]:
    """The polygon parts left of a geometry when another is taken off it, without slivers; None if it failed."""
    geometry = valid_geometry(geometry)
    if geometry is None or cut is None or cut.isNull():
        return None
    result = geometry.difference(cut)
    return polygon_parts(result, area_meter) if not result.isNull() else None


def generated_fields(layer: QgsVectorLayer) -> List[str]:
    """Names of the attributes that get their value from the data source or the layer, which a copy must not set."""
    fields = layer.fields()
    provider = layer.dataProvider()
    names = []
    for index in range(fields.count()):
        field_ = fields.at(index)
        read_only = getattr(field_, "isReadOnly", None)
        if (provider.defaultValueClause(index) or layer.defaultValueDefinition(index).isValid()
                or (read_only is not None and read_only())):
            names.append(field_.name())
    return names


def add_part_features(layer: QgsVectorLayer, source: QgsFeature, parts: List[QgsGeometry],
                      sources: Optional[Dict[int, str]] = None) -> int:
    """
    Add one new object per part, with the attributes of the source object; returns how many were added.

    The primary key and the attributes the data source fills in itself are left empty, so the server gives them
    new values. This relies on the QGIS edit buffer saving changed geometries before added objects: the source
    object is then already cut when its parts are inserted, so they do not overlap it for the server. If the
    parts were inserted first, the server would refuse them.

    :param sources: Receives the feature id of each new part with the primary key of the source object
    """
    fields = layer.fields()
    copied = set(fields_to_copy(fields.names(), generated_fields(layer)))
    source_key = read_feature_id({name: source[name] for name in fields.names()})
    added = 0
    for part in parts:
        feature = QgsFeature(fields)
        for index in range(fields.count()):
            name = fields.at(index).name()
            feature.setAttribute(index, source[name] if name in copied else NULL)
        feature.setGeometry(part)
        if layer.addFeature(feature):
            added += 1
            if sources is not None and source_key:
                sources[feature.id()] = source_key
    return added


def preview_parts(layer: QgsVectorLayer, targets: List[TrimTarget]) -> Tuple[int, int]:
    """For a single-part layer: how many of the objects become several parts when trimmed, and how many parts."""
    if QgsWkbTypes.isMultiType(layer.wkbType()):
        return 0, 0
    area_meter = area_meter_for(layer)
    objects = parts_in_all = 0
    for target in targets:
        feature = layer.getFeature(target.fid)
        parts = cut_parts(feature.geometry() if feature.isValid() else None, overlap_union(target.overlaps),
                          area_meter)
        if parts is not None and len(parts) > 1:
            objects += 1
            parts_in_all += len(parts)
    return objects, parts_in_all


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
