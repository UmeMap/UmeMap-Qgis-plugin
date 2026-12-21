# -*- coding: utf-8 -*-
"""Tests of the overlap layer marker and the cleanup of saved overlap layers; skipped where QGIS is not installed."""

import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir, os.pardir)))

try:
    from qgis.core import QgsApplication, QgsProject, QgsVectorLayer
except ImportError:  # pragma: no cover - QGIS is not installed
    QgsApplication = None

if QgsApplication is not None:
    from UmeMap.features.overlap_viewer.overlap_layer import (
        LAYER_MARKER, OverlapLayer, StaleLayerCleaner, remove_marked_layers,
    )

_APP = None


def setUpModule():
    global _APP
    if QgsApplication is not None and QgsApplication.instance() is None:
        _APP = QgsApplication([], False)
        _APP.initQgis()


def _memory_layer(name: str, marked: bool) -> "QgsVectorLayer":
    layer = QgsVectorLayer("Polygon?crs=EPSG:3006&field=id:string", name, "memory")
    if marked:
        layer.setCustomProperty(LAYER_MARKER, 1)
    return layer


def _names() -> list:
    return sorted(layer.name() for layer in QgsProject.instance().mapLayers().values())


@unittest.skipIf(QgsApplication is None, "QGIS is not installed")
class StaleOverlapLayerTests(unittest.TestCase):
    def setUp(self):
        QgsProject.instance().clear()

    def tearDown(self):
        QgsProject.instance().clear()

    def test_created_layer_is_marked(self):
        layer = OverlapLayer(None, "Overlaps")._create(QgsProject.instance().crs(), "no-such-layer")
        self.assertIsNotNone(layer.customProperty(LAYER_MARKER))
        self.assertIn(layer.id(), QgsProject.instance().mapLayers())

    def test_marked_layer_is_removed_and_unmarked_is_kept(self):
        QgsProject.instance().addMapLayers([_memory_layer("Overlaps", True), _memory_layer("Parks", False)])

        self.assertEqual(remove_marked_layers(), 1)
        self.assertEqual(_names(), ["Parks"])

    def test_cleaner_removes_layer_already_in_open_project(self):
        QgsProject.instance().addMapLayers([_memory_layer("Overlaps", True), _memory_layer("Parks", False)])
        cleaner = StaleLayerCleaner()
        try:
            cleaner.start()
            self.assertEqual(_names(), ["Parks"])
        finally:
            cleaner.stop()

    def test_cleaner_removes_layer_saved_with_project(self):
        path = os.path.join(tempfile.mkdtemp(), "saved.qgz")
        QgsProject.instance().addMapLayers([_memory_layer("Overlaps", True), _memory_layer("Parks", False)])
        self.assertTrue(QgsProject.instance().write(path))
        QgsProject.instance().clear()

        cleaner = StaleLayerCleaner()
        cleaner.start()
        try:
            self.assertTrue(QgsProject.instance().read(path))
            self.assertEqual(_names(), ["Parks"])
        finally:
            cleaner.stop()

    def test_stopped_cleaner_leaves_layers_alone(self):
        path = os.path.join(tempfile.mkdtemp(), "saved.qgz")
        QgsProject.instance().addMapLayers([_memory_layer("Overlaps", True)])
        self.assertTrue(QgsProject.instance().write(path))
        QgsProject.instance().clear()

        cleaner = StaleLayerCleaner()
        cleaner.start()
        cleaner.stop()
        self.assertTrue(QgsProject.instance().read(path))
        self.assertEqual(_names(), ["Overlaps"])


if __name__ == "__main__":
    unittest.main()
