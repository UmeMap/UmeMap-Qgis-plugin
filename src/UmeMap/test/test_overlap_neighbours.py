# -*- coding: utf-8 -*-
"""Tests of judging overlaps against the unsaved edits of neighbour layers; skipped where QGIS is not installed."""

import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir, os.pardir)))

try:
    from qgis.core import QgsApplication, QgsFeature, QgsGeometry, QgsVectorLayer
except ImportError:  # pragma: no cover - QGIS is not installed
    QgsApplication = None

if QgsApplication is not None:
    from UmeMap.features.overlap_viewer import overlap_clip_neighbours as module
    from UmeMap.features.overlap_viewer.overlap_model import Overlap

_APP = None
EDITED = "POLYGON((40 0, 60 0, 60 10, 40 10, 40 0))"
NEIGHBOUR = "POLYGON((0 0, 100 0, 100 10, 0 10, 0 0))"
MOVED_AWAY = "POLYGON((0 50, 100 50, 100 60, 0 60, 0 50))"
MOVED_NEAR = "POLYGON((30 0, 100 0, 100 10, 30 10, 30 0))"


def setUpModule():
    global _APP
    if QgsApplication is not None and QgsApplication.instance() is None:
        _APP = QgsApplication([], False)
        _APP.initQgis()


def make_layer(name: str, wkt: str) -> "QgsVectorLayer":
    """A saved layer with one object, id "guid-n"."""
    layer = QgsVectorLayer("Polygon?crs=EPSG:3006&field=OrgDataObjectGuid:string&field=Namn:string", name, "memory")
    feature = QgsFeature(layer.fields())
    feature.setAttributes(["guid-n", "Grannen"])
    feature.setGeometry(QgsGeometry.fromWkt(wkt))
    layer.dataProvider().addFeatures([feature])
    return layer


def overlap() -> "Overlap":
    return Overlap(key="guid-1", layer_code="x", layer_title="X", type_name="x", overlapping_feature_id="guid-n",
                   area=200.0)


@unittest.skipIf(QgsApplication is None, "QGIS is not installed")
class DropOverlapsTests(unittest.TestCase):
    def setUp(self):
        self.edited = make_layer("edited", EDITED)
        self.neighbour = make_layer("neighbour", NEIGHBOUR)
        self.neighbour.startEditing()
        self.fid = next(self.neighbour.getFeatures()).id()
        self.found = {}  # layer id to layer, what find_wfs_layer gives

    def drop(self, clipped=None, overlaps=None):
        overlaps = overlaps if overlaps is not None else [overlap()]

        def find(url, type_name, exclude_layer_id="", type_names=()):
            for layer in self.found.values():
                if layer.id() != exclude_layer_id:
                    return layer
            return None

        with mock.patch.object(module, "parse_wfs_data_source", return_value=("http://x", "x")), \
                mock.patch.object(module, "find_wfs_layer", side_effect=find):
            return module.drop_clipped_overlaps(
                overlaps, self.edited, lambda key: QgsGeometry.fromWkt(EDITED), clipped or {})

    def watch(self, *layers):
        self.found = {layer.id(): layer for layer in layers}

    def test_deleted_neighbour_object_resolves_the_overlap(self):
        self.neighbour.deleteFeature(self.fid)
        self.watch(self.neighbour)
        self.assertEqual([], self.drop())

    def test_changed_neighbour_that_no_longer_overlaps_resolves_it(self):
        self.neighbour.changeGeometry(self.fid, QgsGeometry.fromWkt(MOVED_AWAY))
        self.watch(self.neighbour)
        self.assertEqual([], self.drop())

    def test_changed_neighbour_that_still_overlaps_keeps_it(self):
        self.neighbour.changeGeometry(self.fid, QgsGeometry.fromWkt(MOVED_NEAR))
        self.watch(self.neighbour)
        self.assertEqual(1, len(self.drop()))

    def test_unchanged_neighbour_keeps_the_overlap(self):
        self.neighbour.changeAttributeValue(self.fid, 1, "Nytt namn")
        self.watch(self.neighbour)
        self.assertEqual(1, len(self.drop()))

    def test_other_deleted_object_keeps_the_overlap(self):
        other = QgsFeature(self.neighbour.fields())
        other.setAttributes(["guid-other", "Annan"])
        other.setGeometry(QgsGeometry.fromWkt(MOVED_AWAY))
        self.neighbour.dataProvider().addFeatures([other])
        self.neighbour.rollBack()
        self.neighbour.startEditing()
        other_fid = [f.id() for f in self.neighbour.getFeatures() if f["OrgDataObjectGuid"] == "guid-other"][0]
        self.neighbour.deleteFeature(other_fid)
        self.watch(self.neighbour)
        self.assertEqual(1, len(self.drop()))

    def test_clipped_object_is_still_judged(self):
        self.neighbour.changeGeometry(self.fid, QgsGeometry.fromWkt(MOVED_AWAY))
        self.watch(self.neighbour)
        self.assertEqual([], self.drop(clipped={self.neighbour.id(): {"guid-n": self.fid}}))

    def test_undone_clip_keeps_the_overlap(self):
        self.watch(self.neighbour)
        self.neighbour.changeAttributeValue(self.fid, 1, "x")
        self.assertEqual(1, len(self.drop(clipped={self.neighbour.id(): {"guid-n": self.fid}})))

    def test_neighbour_not_in_edit_mode_is_not_judged(self):
        self.neighbour.deleteFeature(self.fid)
        self.neighbour.commitChanges()
        self.neighbour.startEditing()
        self.watch(self.neighbour)
        self.assertEqual(1, len(self.drop()))

    def test_failed_read_keeps_the_overlap_and_logs_a_warning(self):
        self.neighbour.deleteFeature(self.fid)
        self.watch(self.neighbour)
        with mock.patch.object(module, "log") as log, \
                mock.patch.object(module.QgsFeatureRequest, "setFilterFids", side_effect=RuntimeError("boom")):
            self.assertEqual(1, len(self.drop()))
        log.assert_called_once()

    def test_edited_layer_is_not_judged(self):
        self.edited.startEditing()
        self.edited.deleteFeature(next(self.edited.getFeatures()).id())
        self.watch(self.edited)
        self.assertEqual(1, len(self.drop()))


if __name__ == "__main__":
    unittest.main()
