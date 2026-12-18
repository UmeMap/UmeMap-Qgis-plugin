# -*- coding: utf-8 -*-
"""
Overlap Clip Neighbours - Cuts the edited area off the overlapped objects in a neighbour layer.

The new geometry of a neighbour object is its geometry minus the whole edited area it overlaps.
All neighbour objects of a layer are changed in one edit command, so one undo reverts the clip.
The layer is put in edit mode if it is not, and is never saved: the user saves it. Only the
neighbour layer is changed, never the edited layer. Until the neighbour layer is saved the server
still sees its old areas, so overlaps with objects that are already clipped are dropped from the
answer (see drop_clipped_overlaps).
"""

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Mapping, Optional

from qgis.core import (
    Qgis, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeatureRequest, QgsGeometry, QgsProject,
    QgsRectangle, QgsVectorLayer, QgsWkbTypes,
)

from ...core.wfs_utils import parse_wfs_data_source
from .overlap_defaults import geometry_default_fields, recalculate_changed_object
from .overlap_model import (
    MIN_EXTENT_SIZE, MIN_EXTENT_SIZE_DEGREES, TRIM_EMPTY, TRIM_OK, TRIM_SPLIT, TRIM_SPLIT_INTO, Overlap,
    drop_resolved_overlaps, geojson_to_wkt, neighbour_ids, object_can_have_parts, overlap_identity, padded_extent,
    pick_pk_field, polygonal_geometry, read_feature_id, shrink_distance, still_overlaps,
)
from .overlap_trim import add_part_features, area_meter_for, cut_geometry, valid_geometry
from .project_layers import find_wfs_layer
from .snapshot import is_saved_object

MAX_ERROR_LENGTH = 300


@dataclass
class NeighbourReport:
    """What happened to the objects of one neighbour layer."""
    title: str
    clipped: int = 0
    empty: int = 0
    split: int = 0
    divided: int = 0  # objects whose parts became separate objects
    part_sources: Dict[int, str] = field(default_factory=dict)  # new part feature id to the key of its source
    failed: int = 0
    not_found: int = 0
    no_overlap: int = 0
    fids: Dict[str, int] = field(default_factory=dict)  # primary key to feature id of the objects that were clipped
    unknown: int = 0
    problems: List[str] = field(default_factory=list)


def clip_neighbours(layer: Optional[QgsVectorLayer], title: str, overlaps: List[Overlap],
                    edited_geometry: Callable[[str], Optional[QgsGeometry]],
                    edited_crs: QgsCoordinateReferenceSystem, command_text: str,
                    allow_split: bool = False) -> NeighbourReport:
    """
    Cut the edited areas off the overlapped objects of a neighbour layer, without saving the layer.

    :param layer: The neighbour layer, None if it could not be found or added
    :param title: Title of the layer, for the report
    :param overlaps: The overlaps with this layer
    :param edited_geometry: Gives the current geometry of an edited object from its key
    :param edited_crs: CRS of the edited layer, which the overlap and edited geometries are in
    :param command_text: Name of the edit command, shown in the undo list
    :param allow_split: True to make the extra parts of an object new objects, instead of one object with several parts
    :return: What happened
    """
    report = NeighbourReport(title=title)
    by_id, report.unknown = neighbour_ids(overlaps)
    if layer is None:
        report.problems.append("layer not available")
        return report
    if not by_id:
        return report

    was_editable = layer.isEditable()
    pk_field = pick_pk_field(layer.fields().names())
    if pk_field is None:
        report.problems.append("the plugin cannot find the id column, so the areas here cannot be clipped")
        return report

    if not was_editable and not layer.startEditing():
        report.problems.append("could not start editing")
        return report

    try:
        changes = _changes(layer, pk_field, by_id, overlaps, edited_geometry, edited_crs, report, allow_split)
        if changes:
            _apply(layer, changes, was_editable, command_text, report)
        elif not was_editable:
            layer.rollBack()
    except Exception as error:
        report.problems.append(str(error)[:MAX_ERROR_LENGTH])
        if not was_editable and layer.isEditable():
            layer.rollBack()
    return report


def _changes(layer: QgsVectorLayer, pk_field: str, by_id: Dict[str, List[str]], overlaps: List[Overlap],
             edited_geometry: Callable[[str], Optional[QgsGeometry]], edited_crs: QgsCoordinateReferenceSystem,
             report: NeighbourReport, allow_split: bool = False) -> list:
    transform = _transform(edited_crs, layer.crs())
    found = _find_neighbours(layer, pk_field, set(by_id), overlaps, transform)

    multipart = QgsWkbTypes.isMultiType(layer.wkbType())
    meter = area_meter_for(layer)
    changes = []
    for pk, keys in by_id.items():
        feature = found.get(pk)
        cut = _edited_union(keys, edited_geometry, transform)
        geometry = feature.geometry() if feature is not None else None
        if feature is None or cut is None or geometry is None:
            report.not_found += 1
            continue
        if not geometry.intersects(cut):
            report.no_overlap += 1
            continue

        can_hold_parts = object_can_have_parts(multipart, is_saved_object(layer, feature.id()))
        outcome, new_geometry = cut_geometry(geometry, cut, meter, can_hold_parts, allow_split, multipart)
        if outcome == TRIM_OK:
            changes.append((feature, new_geometry, []))
            report.fids[pk] = feature.id()
        elif outcome == TRIM_SPLIT_INTO:
            changes.append((feature, new_geometry[0], new_geometry[1:]))
            report.fids[pk] = feature.id()
        elif outcome == TRIM_EMPTY:
            report.empty += 1
        elif outcome == TRIM_SPLIT:
            report.split += 1
        else:
            report.failed += 1
    return changes


def _find_neighbours(layer: QgsVectorLayer, pk_field: str, wanted: set, overlaps: List[Overlap],
                     transform: Optional[QgsCoordinateTransform]) -> dict:
    """The features with the wanted primary keys, found by the extent of the overlaps and matched here."""
    request = QgsFeatureRequest().setFilterRect(_search_rectangle(layer, overlaps, transform))
    found = {}
    for feature in layer.getFeatures(request):
        pk = read_feature_id({pk_field: feature[pk_field]})
        if pk in wanted:
            found[pk] = feature
    return found


def _search_rectangle(layer: QgsVectorLayer, overlaps: List[Overlap],
                      transform: Optional[QgsCoordinateTransform]) -> QgsRectangle:
    """The extent of the overlap areas in the CRS of the layer, with a small margin."""
    bounds = QgsRectangle()
    bounds.setMinimal()
    for overlap in overlaps:
        wkt = geojson_to_wkt(polygonal_geometry(overlap.geometry))
        geometry = QgsGeometry.fromWkt(wkt) if wkt else None
        if geometry is not None and not geometry.isNull() and not geometry.isEmpty():
            bounds.combineExtentWith(geometry.boundingBox())
    if transform is not None:
        bounds = transform.transformBoundingBox(bounds)

    min_size = MIN_EXTENT_SIZE_DEGREES if layer.crs().isGeographic() else MIN_EXTENT_SIZE
    min_x, min_y, max_x, max_y = padded_extent(
        bounds.xMinimum(), bounds.yMinimum(), bounds.xMaximum(), bounds.yMaximum(), margin=0.05, min_size=min_size)
    return QgsRectangle(min_x, min_y, max_x, max_y)


def _transform(source: QgsCoordinateReferenceSystem,
               destination: QgsCoordinateReferenceSystem) -> Optional[QgsCoordinateTransform]:
    if source.isValid() and destination.isValid() and source != destination:
        return QgsCoordinateTransform(source, destination, QgsProject.instance())
    return None


def _transformed(geometry: QgsGeometry, transform: QgsCoordinateTransform) -> bool:
    """Transform a geometry in place; False if it failed."""
    result = geometry.transform(transform)
    scoped = getattr(Qgis, "GeometryOperationResult", None)
    return result == (scoped.Success if scoped is not None and hasattr(scoped, "Success") else 0)


def _edited_union(keys: List[str], edited_geometry: Callable[[str], Optional[QgsGeometry]],
                  transform: Optional[QgsCoordinateTransform]) -> Optional[QgsGeometry]:
    """The union of the edited areas of the given objects, valid and in the CRS of the neighbour layer."""
    geometries: List[QgsGeometry] = []
    for key in keys:
        geometry = valid_geometry(edited_geometry(key))
        if geometry is None or geometry.isEmpty():
            continue
        geometry = QgsGeometry(geometry)
        if transform is not None and not _transformed(geometry, transform):
            continue
        geometries.append(geometry)
    if not geometries:
        return None
    union = QgsGeometry.unaryUnion(geometries)
    return None if union.isNull() else union


def _apply(layer: QgsVectorLayer, changes: list, was_editable: bool, command_text: str,
           report: NeighbourReport) -> None:
    """Change the geometries in one edit command; the layer is left in edit mode with unsaved changes."""
    layer.beginEditCommand(command_text)
    changed = 0
    recalculated = geometry_default_fields(layer)
    try:
        for feature, geometry, extra_parts in changes:
            if not layer.changeGeometry(feature.id(), geometry):
                report.failed += 1
                continue
            changed += 1
            recalculate_changed_object(layer, feature, geometry, recalculated)
            if extra_parts:
                if add_part_features(layer, feature, extra_parts, report.part_sources, recalculated) < len(extra_parts):
                    # A part is missing: revert everything in the layer rather than leave an area incomplete
                    layer.destroyEditCommand()
                    report.failed += len(changes)
                    report.divided = 0
                    report.part_sources.clear()
                    report.fids.clear()
                    if not was_editable:
                        layer.rollBack()
                    return
                report.divided += 1
    except Exception:
        layer.destroyEditCommand()
        raise
    if not changed:
        layer.destroyEditCommand()
        if not was_editable:
            layer.rollBack()
        return
    layer.endEditCommand()
    report.clipped = changed


def drop_clipped_overlaps(overlaps: List[Overlap], edited_layer: QgsVectorLayer,
                          edited_geometry: Callable[[str], Optional[QgsGeometry]],
                          clipped: Mapping[str, Mapping[str, int]]) -> List[Overlap]:
    """
    Drop the overlaps with neighbour objects whose unsaved geometry no longer overlaps the edited area.

    :param overlaps: Overlaps from the server, which still sees the saved neighbour geometries
    :param edited_layer: The edited layer
    :param edited_geometry: Gives the current geometry of an edited object from its key
    :param clipped: Per neighbour layer id, primary key to feature id of the objects the plugin clipped
    :return: The overlaps that remain
    """
    wfs_url = parse_wfs_data_source(edited_layer)[0] or ""
    groups: Dict[str, List[Overlap]] = {}
    for overlap in overlaps:
        groups.setdefault(overlap_identity(overlap), []).append(overlap)

    verdicts: Dict[int, Optional[bool]] = {}
    for group in groups.values():
        layer = find_wfs_layer(wfs_url, group[0].type_name, edited_layer.id())
        if layer is not None and layer.isEditable() and layer.isModified() and clipped.get(layer.id()):
            verdicts.update(_verdicts(layer, group, edited_layer, edited_geometry, clipped[layer.id()]))
    return drop_resolved_overlaps(overlaps, lambda overlap: verdicts.get(id(overlap)))


def _verdicts(layer: QgsVectorLayer, group: List[Overlap], edited_layer: QgsVectorLayer,
              edited_geometry: Callable[[str], Optional[QgsGeometry]],
              fids: Mapping[str, int]) -> Dict[int, Optional[bool]]:
    """
    For each overlap with a clipped object: does it still exist, judged on the geometry in the edit buffer.

    Only the edit buffer is read, so no request goes to the provider. An object whose changed geometry is
    gone from the buffer (the clipping was undone) is unknown, so its overlap is kept.
    """
    edit_buffer = layer.editBuffer()
    if edit_buffer is None:
        return {}
    changed = edit_buffer.changedGeometries()
    edited_crs = edited_layer.crs()
    to_edited = _transform(layer.crs(), edited_crs)
    area_meter = area_meter_for(edited_layer)
    shrink = shrink_distance(edited_crs.isGeographic())

    verdicts: Dict[int, Optional[bool]] = {}
    for overlap in group:
        fid = fids.get(overlap.overlapping_feature_id.strip())
        geometry = changed.get(fid) if fid is not None else None
        neighbour = QgsGeometry(geometry) if geometry is not None else None
        if neighbour is not None and to_edited is not None and not _transformed(neighbour, to_edited):
            neighbour = None
        verdicts[id(overlap)] = _still_overlaps(valid_geometry(edited_geometry(overlap.key)),
                                                valid_geometry(neighbour), area_meter, shrink)
    return verdicts


def _still_overlaps(own: Optional[QgsGeometry], neighbour: Optional[QgsGeometry], area_meter,
                    shrink: float) -> Optional[bool]:
    if own is None or neighbour is None or own.isEmpty() or neighbour.isEmpty():
        return None
    shared = own.intersection(neighbour)
    shared_area = 0.0 if shared.isNull() or shared.isEmpty() else area_meter.measureArea(shared)
    own_small, neighbour_small = own.buffer(-shrink, 5), neighbour.buffer(-shrink, 5)
    if any(part.isNull() or part.isEmpty() for part in (own_small, neighbour_small)):
        meet = None  # too thin to shrink: can't be judged
    else:
        meet = own_small.intersects(neighbour_small)
    return still_overlaps(shared_area, meet)
