# -*- coding: utf-8 -*-
"""
Overlap Trim - Cuts the overlap areas off the areas the user has drawn or changed.

The new geometry of an object is its current geometry in the edit buffer minus the union of its
overlap areas from the server. All objects are changed in one edit command, so one undo reverts
the whole trim. Objects in other layers are never changed. If the layer holds single parts and the
result has several parts, an object that is saved already keeps them all as one object unless the user chooses
otherwise. For every part but the first the user chooses: it stays in the same object (if the object can hold
several parts), it becomes an object with copied attributes, or it is removed. Small parts are removed unless
the user chooses otherwise.
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from qgis.core import (
    NULL, Qgis, QgsDistanceArea, QgsFeature, QgsGeometry, QgsProject, QgsVectorLayer, QgsWkbTypes,
)

from .overlap_defaults import evaluate_geometry_defaults, geometry_default_fields, recalculate_changed_object
from .overlap_model import (
    MIN_SLIVER_AREA, PART_OWN, SMALL_PART_HALF_WIDTH, TRIM_FAILED, TRIM_OK, TRIM_SPLIT_INTO, ObjectParts, Overlap,
    PART_SAME, PartChoices, PartRow, TrimTarget, decide_trim, fields_to_copy, geojson_to_wkt, is_small_part,
    kept_parts, object_can_have_parts, part_order, part_survives_shrink, polygonal_geometry, read_feature_id,
    resolve_part_choices, small_part_shrink, with_recalculated,
)
from .snapshot import is_saved_object

# Longest sharp corner, as a multiple of the buffer distance, before a buffer cuts it off; so high that no corner is cut
MITRE_LIMIT = 1000.0

# Distances (m) used when narrow strips are taken off: noise between the opening and the object, how close to the
# cut a strip must be, the smallest strip area (m2), the shortest outline (m) of a hairline strip without area, and the
# distance within which two nodes count as one
NOISE_DISTANCE = 1e-8
NEAR_CUT_DISTANCE = 0.02
MIN_STRIP_AREA = 1e-7
MIN_HAIRLINE_LENGTH = 0.002
DUPLICATE_NODE_DISTANCE = 5e-6


@dataclass
class TrimReport:
    """Keys of the objects, by what happened to them."""
    trimmed: List[str] = field(default_factory=list)
    empty: List[str] = field(default_factory=list)
    failed: List[str] = field(default_factory=list)
    divided: Dict[str, int] = field(default_factory=dict)  # key to the number of objects its parts became
    part_sources: Dict[int, str] = field(default_factory=dict)  # new part feature id to the key of its source

    @property
    def all_trimmed(self) -> bool:
        """True if every object was trimmed."""
        return not (self.empty or self.failed)


def trim_overlaps(layer: QgsVectorLayer, targets: List[TrimTarget], command_text: str,
                  skipped: Optional[List[str]] = None,
                  part_choices: Optional[Dict[str, PartChoices]] = None) -> TrimReport:
    """
    Cut the overlaps off the objects, in one edit command.

    An object is left as it is if nothing would be left of it. If it would be cut in several parts, the
    largest part stays in it and the others stay with it, become objects or are removed, as chosen.

    :param layer: The edited layer
    :param targets: Objects with their overlaps
    :param command_text: Name of the edit command, shown in the undo list
    :param skipped: Keys of objects that could not be looked up, reported as failed
    :param part_choices: Object key to the choice per part, the largest part first; the default choices are
        used for an object that is missing or whose number of parts has changed
    :return: What happened to each object
    """
    report = TrimReport(failed=list(skipped or []))
    multipart = QgsWkbTypes.isMultiType(layer.wkbType())
    area_meter = area_meter_for(layer)
    changes = []

    for target in targets:
        same_object = object_can_have_parts(multipart, is_saved_object(layer, target.fid))
        result = _trimmed_geometry(layer, target, area_meter, multipart, same_object, report,
                                   (part_choices or {}).get(target.key))
        if result is not None:
            changes.append((target,) + result)

    if not changes:
        return report

    recalculated = geometry_default_fields(layer)
    layer.beginEditCommand(command_text)
    completed = False
    parts_lost = False
    try:
        for target, geometry, extra_parts in changes:
            if not layer.changeGeometry(target.fid, geometry):
                report.failed.append(target.key)
                continue
            report.trimmed.append(target.key)
            source = layer.getFeature(target.fid)
            recalculate_changed_object(layer, source, geometry, recalculated)
            if extra_parts:
                added = add_part_features(layer, source, extra_parts, report.part_sources, recalculated)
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
                      same_object: bool, report: TrimReport, choices: Optional[PartChoices]
                      ) -> Optional[Tuple[QgsGeometry, List[QgsGeometry]]]:
    """The new geometry of an object and the extra parts that become new objects; None if it is left as it is."""
    feature = layer.getFeature(target.fid)
    geometry = feature.geometry() if feature.isValid() else None
    cut = overlap_union(target.overlaps)
    parts = cut_parts(geometry, cut, area_meter)
    if parts is None:
        report.failed.append(target.key)
        return None
    if not parts:
        report.empty.append(target.key)
        return None
    if len(parts) == 1:
        return (QgsGeometry.collectGeometry(parts) if multipart else parts[0]), []

    ranked = rank_parts(parts, area_meter, cut)
    resolved = resolve_part_choices(choices, [part.small for part in ranked], [part.area for part in ranked],
                                    same_object)
    stay = [ranked[0].geometry] + [part.geometry for part, choice in zip(ranked[1:], resolved[1:])
                                   if choice == PART_SAME]
    extra = [part.geometry for part, choice in zip(ranked[1:], resolved[1:]) if choice == PART_OWN]
    return (QgsGeometry.collectGeometry(stay) if multipart or len(stay) > 1 else stay[0]), extra


@dataclass
class RankedPart:
    """A polygon part with its area (m2) and whether it is small."""
    geometry: QgsGeometry
    area: float
    small: bool


def rank_parts(parts: List[QgsGeometry], area_meter: QgsDistanceArea,
               cut: Optional[QgsGeometry] = None) -> List[RankedPart]:
    """
    The parts with the largest first, each with its area and whether it is small.

    If the geometry that was cut off is given, only a part that touches it can be small: a small part that was
    there before the cut is left as it is.
    """
    shrink = small_part_shrink(area_meter.sourceCrs().isGeographic())
    near = None if cut is None else cut.buffer(NEAR_CUT_DISTANCE * shrink / SMALL_PART_HALF_WIDTH, 4)
    areas = [area_meter.measureArea(part) for part in parts]
    ranked = []
    for index in part_order(areas):
        shrunk = parts[index].buffer(-shrink, 4)
        survives = part_survives_shrink(shrunk.isNull(), shrunk.isEmpty())
        small = is_small_part(areas[index], survives) and (near is None or parts[index].intersects(near))
        ranked.append(RankedPart(parts[index], areas[index], small))
    return ranked


def cut_geometry(geometry: Optional[QgsGeometry], cut: Optional[QgsGeometry], area_meter: QgsDistanceArea,
                 can_hold_parts: bool, multipart: bool, allow_split: bool = False):
    """
    Take one geometry off another, throw away tiny slivers and small parts, and decide if the result may be saved.

    A null geometry from any step means the operation failed; an empty valid geometry means nothing is left.
    Small parts that the cut made are removed if several parts are left, as long as one part is left.

    :param geometry: The geometry to cut
    :param cut: The geometry to take off
    :param area_meter: Measures the areas of the parts
    :param can_hold_parts: True if the object can hold several parts, see object_can_have_parts; if not, several
        parts become separate objects
    :param multipart: True if the layer holds multipart geometries, so one part is saved as a multipart too
    :param allow_split: True if several parts become separate objects also if the object can hold them
    :return: (TRIM_OK, new geometry), (TRIM_SPLIT_INTO, list of the parts, the largest first),
        or (TRIM_EMPTY / TRIM_FAILED, None)
    """
    parts = cut_parts(geometry, cut, area_meter)
    if parts is None:
        return TRIM_FAILED, None

    if len(parts) > 1:
        ranked = rank_parts(parts, area_meter, cut)
        parts = [ranked[index].geometry for index in kept_parts([part.small for part in ranked])]

    outcome = decide_trim(len(parts), can_hold_parts, allow_split)
    if outcome == TRIM_SPLIT_INTO:
        return outcome, parts
    if outcome != TRIM_OK:
        return outcome, None
    return TRIM_OK, QgsGeometry.collectGeometry(parts) if multipart or len(parts) > 1 else parts[0]


def cut_parts(geometry: Optional[QgsGeometry], cut: Optional[QgsGeometry],
              area_meter: QgsDistanceArea) -> Optional[List[QgsGeometry]]:
    """The polygon parts left of a geometry when another is taken off it, without slivers; None if it failed."""
    geometry = valid_geometry(geometry)
    if geometry is None or cut is None or cut.isNull():
        return None
    result = geometry.difference(cut)
    if result.isNull():
        return None
    return polygon_parts(without_thin_arms(result, cut, area_meter), area_meter)


def without_thin_arms(geometry: QgsGeometry, cut: QgsGeometry, area_meter: QgsDistanceArea) -> QgsGeometry:
    """
    The geometry without the narrow strips next to the cut, also those that hold two parts together.

    A cut leaves hairlines where the cut edge and the object edge are the same line but differ by a fraction of a
    millimetre (the server rounds its coordinates). An opening, shrinking and then growing by the small-part
    distance, finds the strips narrower than twice that distance. Only the strips that touch the cut are taken off,
    so narrow parts of the object far from the cut stay as they are. The geometry is returned as it is if nothing
    is left after the opening, so that the rules for small parts decide. The work is done close to the origin, where
    the coordinates are precise enough to tell a hairline from rounding noise; the shift is by whole units, so the
    corners that are not touched keep their exact coordinates.

    :param geometry: The geometry after the cut
    :param cut: The geometry that was taken off
    :param area_meter: Gives the units of the CRS
    :return: The geometry, without the narrow strips next to the cut
    """
    if geometry.isNull() or geometry.isEmpty() or not geometry.isGeosValid():
        return geometry
    centre = geometry.boundingBox().center()
    shift_x, shift_y = -float(round(centre.x())), -float(round(centre.y()))
    local, local_cut = QgsGeometry(geometry), QgsGeometry(cut)
    local.translate(shift_x, shift_y)
    local_cut.translate(shift_x, shift_y)
    result = _without_thin_arms_near_origin(local, local_cut, small_part_shrink(area_meter.sourceCrs().isGeographic()))
    if result is None:
        return geometry
    result.translate(-shift_x, -shift_y)
    return result


def _without_thin_arms_near_origin(geometry: QgsGeometry, cut: QgsGeometry, distance: float) -> Optional[QgsGeometry]:
    """The geometry without the narrow strips that touch the cut; None if it is to be left as it is."""
    scale = distance / SMALL_PART_HALF_WIDTH
    opened = _mitre_buffer(_mitre_buffer(geometry, -distance), distance)
    if opened.isNull() or opened.isEmpty() or not opened.isGeosValid():
        return None
    opened = opened.intersection(geometry)
    if opened.isNull() or opened.isEmpty():
        return None

    # The noise margin keeps hairlines from hanging together with narrow parts far away
    noise = NOISE_DISTANCE * scale
    removed = geometry.difference(opened.buffer(noise, 4))
    if removed.isNull() or removed.isEmpty():
        return None
    near = cut.buffer(NEAR_CUT_DISTANCE * scale, 4)
    # A cut along an edge of the object can leave a hairline with almost no area but a long outline
    strips = [strip for strip in removed.asGeometryCollection()
              if (strip.area() > MIN_STRIP_AREA * scale * scale or strip.length() > MIN_HAIRLINE_LENGTH * scale)
              and strip.intersects(near)]
    if not strips:
        return None
    result = geometry.difference(QgsGeometry.unaryUnion(strips).buffer(10 * noise, 4))
    if result.isNull():
        return None
    # The cut leaves clusters of nodes within a micrometre of each other at the ends of the strips
    result.removeDuplicateNodes(DUPLICATE_NODE_DISTANCE * scale)
    return result


def _mitre_buffer(geometry: QgsGeometry, distance: float) -> QgsGeometry:
    """The geometry grown (or shrunk, if the distance is negative) with flat ends and sharp corners."""
    end_cap, join = getattr(Qgis, "EndCapStyle", None), getattr(Qgis, "JoinStyle", None)
    if end_cap is not None and hasattr(end_cap, "Flat") and join is not None and hasattr(join, "Miter"):
        return geometry.buffer(distance, 4, end_cap.Flat, join.Miter, MITRE_LIMIT)
    return geometry.buffer(distance, 4, QgsGeometry.CapFlat, QgsGeometry.JoinStyleMiter, MITRE_LIMIT)


def geometry_for_layer(layer: QgsVectorLayer, geometry: QgsGeometry) -> QgsGeometry:
    """The geometry as a multipart if the layer holds multipart geometries, so it is not saved as a single part."""
    result = QgsGeometry(geometry)
    if QgsWkbTypes.isMultiType(layer.wkbType()) and not result.isMultipart():
        result.convertToMultiType()
    return result


def add_part_features(layer: QgsVectorLayer, source: QgsFeature, parts: List[QgsGeometry],
                      sources: Optional[Dict[int, str]] = None, recalculated: Optional[List[int]] = None) -> int:
    """
    Add one new object per part, with a copy of every attribute of the source object but the primary key.

    The primary key is left empty, so the server gives it a new value. This relies on the QGIS edit buffer
    saving changed geometries before added objects: the source object is then already cut when its parts are
    inserted, so they do not overlap it for the server. If the parts were inserted first, the server would
    refuse them. A field whose default value expression uses the geometry gets the value for the part
    instead of the copied one.

    :param sources: Receives the feature id of each new part with the primary key of the source object
    :param recalculated: The fields to recalculate, from geometry_default_fields; found here if not given
    :return: How many objects were added
    """
    fields = layer.fields()
    copied = set(fields_to_copy(fields.names()))
    source_key = read_feature_id({name: source[name] for name in fields.names()})
    if recalculated is None:
        recalculated = geometry_default_fields(layer)
    added = 0
    for part in parts:
        feature = QgsFeature(fields)
        for index in range(fields.count()):
            name = fields.at(index).name()
            feature.setAttribute(index, source[name] if name in copied else NULL)
        feature.setGeometry(geometry_for_layer(layer, part))
        values = with_recalculated(feature.attributes(), evaluate_geometry_defaults(layer, feature, recalculated))
        feature.setAttributes(values)
        if layer.addFeature(feature):
            added += 1
            if sources is not None and source_key:
                sources[feature.id()] = source_key
    return added


def preview_parts(layer: QgsVectorLayer, targets: List[TrimTarget]) -> List[ObjectParts]:
    """The objects that become several parts when trimmed, with their parts."""
    multipart = QgsWkbTypes.isMultiType(layer.wkbType())
    area_meter = area_meter_for(layer)
    result = []
    for target in targets:
        feature = layer.getFeature(target.fid)
        cut = overlap_union(target.overlaps)
        parts = cut_parts(feature.geometry() if feature.isValid() else None, cut, area_meter)
        if parts is not None and len(parts) > 1:
            rows = [PartRow(part.area, part.small, part.geometry) for part in rank_parts(parts, area_meter, cut)]
            same_object = object_can_have_parts(multipart, is_saved_object(layer, target.fid))
            result.append(ObjectParts(key=target.key, parts=rows, same_object=same_object))
    return result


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
