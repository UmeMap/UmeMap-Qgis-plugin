# -*- coding: utf-8 -*-
"""Tests of judging overlaps against the unsaved edits of neighbour layers; skipped where QGIS is not installed."""

import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir, os.pardir)))

try:
    from qgis.core import QgsApplication, QgsFeature, QgsGeometry, QgsProject, QgsVectorLayer
except ImportError:  # pragma: no cover - QGIS is not installed
    QgsApplication = None

if QgsApplication is not None:
    from UmeMap.features.overlap_viewer import overlap_clip_neighbours as module
    from UmeMap.features.overlap_viewer import project_layers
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

    def drop(self, clipped=None, overlaps=None, writable=None):
        overlaps = overlaps if overlaps is not None else [overlap()]

        def find(url, type_name, exclude_layer_id="", type_names=()):
            for layer in self.found.values():
                if layer.id() != exclude_layer_id:
                    return layer
            return None

        def find_writable(url, type_names, exclude_layer_id=""):
            return writable if writable is not None and list(type_names) else None

        with mock.patch.object(module, "parse_wfs_data_source", return_value=("http://x", "x")), \
                mock.patch.object(module, "find_wfs_layer", side_effect=find), \
                mock.patch.object(module, "find_writable_wfs_layer", side_effect=find_writable):
            return module.drop_clipped_overlaps(
                overlaps, self.edited, lambda key: QgsGeometry.fromWkt(EDITED), clipped or {})

    def watch(self, *layers):
        self.found = {layer.id(): layer for layer in layers}

    def test_deleted_neighbour_object_resolves_the_overlap(self):
        self.neighbour.deleteFeature(self.fid)
        self.watch(self.neighbour)
        self.assertEqual([], self.drop())

    def test_the_writable_variant_is_judged_when_the_base_layer_is_read_only(self):
        base = make_layer("base", NEIGHBOUR)
        self.neighbour.deleteFeature(self.fid)
        self.watch(base)
        variant_overlap = overlap()
        variant_overlap.type_names = ["x", "xvariant"]
        variant_overlap.writable_type_names = ["xvariant"]
        self.assertEqual(1, len(self.drop(overlaps=[variant_overlap])))
        self.assertEqual([], self.drop(overlaps=[variant_overlap], writable=self.neighbour))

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


@unittest.skipIf(QgsApplication is None, "QGIS is not installed")
class FindWritableLayerTests(unittest.TestCase):
    SERVICE = "https://host/umemap.api/wfs"

    def setUp(self):
        self.readable = make_layer("readable", NEIGHBOUR)
        self.writable = make_layer("writable", NEIGHBOUR)
        self.ids = [self.readable.id(), self.writable.id()]
        QgsProject.instance().addMapLayers([self.readable, self.writable], False)
        self.sources = {self.readable.id(): (self.SERVICE, "UmeMap:Fast"),
                        self.writable.id(): (self.SERVICE, "UmeMap:FastVariant")}

    def tearDown(self):
        QgsProject.instance().removeMapLayers(self.ids)

    def find(self, names, url=None, exclude=""):
        source = lambda layer: self.sources.get(layer.id(), (None, None))  # noqa: E731
        with mock.patch.object(project_layers, "parse_wfs_data_source", side_effect=source):
            return project_layers.find_writable_wfs_layer(url or self.SERVICE, names, exclude)

    def test_only_a_layer_with_a_writable_type_name_is_found(self):
        self.assertEqual(self.writable, self.find(["umemap:fastvariant"]))

    def test_a_layer_that_the_user_may_only_read_is_not_found(self):
        self.sources[self.writable.id()] = (self.SERVICE, "UmeMap:Other")
        self.assertIsNone(self.find(["UmeMap:FastVariant"]))

    def test_no_writable_type_name_finds_nothing(self):
        self.assertIsNone(self.find([]))

    def test_the_excluded_layer_and_other_services_are_not_found(self):
        self.assertIsNone(self.find(["UmeMap:FastVariant"], exclude=self.writable.id()))
        self.assertIsNone(self.find(["UmeMap:FastVariant"], url="https://other/wfs"))


if __name__ == "__main__":
    unittest.main()
