# -*- coding: utf-8 -*-
"""
Snapshot - Reads the geometries edited in a user action, in the form the server wants them.

The primary key of an existing feature is read from the attribute that holds it, which the QGIS
WFS provider exposes as a field. See overlap_model.FEATURE_ID_FIELDS.
"""

import json
from typing import Dict, Iterable, List, Optional, Set

from qgis.core import Qgis, QgsFeature, QgsFeatureRequest, QgsGeometry, QgsVectorLayer

from ...ui.utils import log
from .overlap_model import SnapshotEntry, read_feature_id

GEOJSON_PRECISION = 9


def build_entries(layer: QgsVectorLayer, added: Iterable[int], changed: Iterable[int]) -> List[SnapshotEntry]:
    """
    Read the geometries of features that were added or changed.

    A changed geometry whose primary key can't be read is left out: sent without a key it
    would be compared against the stored version of the same object and look like an overlap.

    :param layer: The edited layer
    :param added: Ids of added features
    :param changed: Ids of features with a changed geometry
    :return: One entry per geometry
    """
    entries: List[SnapshotEntry] = []

    for fid in added:
        geometry = _geometry_json(layer, fid)
        if geometry is not None:
            entries.append(SnapshotEntry(
                key=f"new:{fid}", feature_id=None, geometry=geometry, fid=fid, is_new=True))

    for fid in changed:
        geometry = _geometry_json(layer, fid)
        if geometry is None:
            continue
        feature_id = _feature_id(layer, fid)
        if feature_id is None:
            log(f"No primary key attribute found for feature {fid} in '{layer.name()}', "
                "its changed geometry is not checked for overlaps.", Qgis.MessageLevel.Warning)
            continue
        entries.append(SnapshotEntry(key=feature_id, feature_id=feature_id, geometry=geometry, fid=fid))

    return entries


def unsaved_fids(layer: QgsVectorLayer) -> Set[int]:
    """Ids of the features with an unsaved geometry: added features and features with a changed geometry."""
    buffer = layer.editBuffer()
    if buffer is None:
        return set()
    return set(buffer.addedFeatures()) | set(buffer.changedGeometries())


def deleted_fids(layer: QgsVectorLayer) -> Set[int]:
    """Ids of the saved features that are deleted in the edit buffer."""
    buffer = layer.editBuffer()
    return set(buffer.deletedFeatureIds()) if buffer is not None else set()


def deleted_object_ids(layer: QgsVectorLayer, known: Dict[int, str]) -> List[str]:
    """
    The primary keys of the objects deleted in the edit buffer.

    The attributes of a deleted feature are read from the data provider, once per feature: the ids
    read are kept in known, which the caller empties when the edit buffer is. A feature that can't be
    read is not kept, so it is read again at the next check.

    :param layer: The edited layer
    :param known: Feature id to primary key of the deleted features read so far
    :return: Primary keys, sorted
    """
    fids = deleted_fids(layer)
    missing = fids - set(known)
    if missing:
        for feature in layer.dataProvider().getFeatures(QgsFeatureRequest().setFilterFids(list(missing))):
            object_id = read_feature_id({field.name(): feature[field.name()] for field in feature.fields()})
            if object_id is not None:
                known[feature.id()] = object_id
    return sorted({known[fid] for fid in fids if fid in known})


def is_saved_object(layer: QgsVectorLayer, fid: int) -> bool:
    """True if the object exists in the data source, i.e. it has a stored id and was not added in the edit buffer."""
    buffer = layer.editBuffer()
    added = buffer.addedFeatures() if buffer is not None else {}
    return fid >= 0 and fid not in added


def _feature_id(layer: QgsVectorLayer, fid: int) -> Optional[str]:
    feature: QgsFeature = layer.getFeature(fid)
    if not feature.isValid():
        return None
    values: Dict[str, object] = {field.name(): feature[field.name()] for field in layer.fields()}
    return read_feature_id(values)


def _geometry_json(layer: QgsVectorLayer, fid: int) -> Optional[dict]:
    feature: QgsFeature = layer.getFeature(fid)
    geometry: QgsGeometry = feature.geometry() if feature.isValid() else None
    if geometry is None or geometry.isNull() or geometry.isEmpty():
        return None
    try:
        return json.loads(geometry.asJson(GEOJSON_PRECISION))
    except (ValueError, TypeError):
        return None
