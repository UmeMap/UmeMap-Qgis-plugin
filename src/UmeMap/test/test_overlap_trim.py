# -*- coding: utf-8 -*-
"""Tests of trimming and clipping on memory layers; skipped where QGIS is not installed."""

import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir, os.pardir)))

try:
    from qgis.core import QgsApplication, QgsDefaultValue, QgsFeature, QgsGeometry, QgsVectorLayer, QgsWkbTypes
except ImportError:  # pragma: no cover - QGIS is not installed
    QgsApplication = None

if QgsApplication is not None:
    from UmeMap.features.overlap_viewer import overlap_model as model
    from UmeMap.features.overlap_viewer.overlap_clip_neighbours import _still_overlaps, clip_neighbours
    from UmeMap.features.overlap_viewer.overlap_trim import area_meter_for, cut_geometry, preview_parts, trim_overlaps

_APP = None
WHOLE = "POLYGON((0 0, 100 0, 100 10, 0 10, 0 0))"
CUT = "POLYGON((40 -5, 60 -5, 60 15, 40 15, 40 -5))"
CUT_GEOJSON = {"type": "Polygon", "coordinates": [[[40, -5], [60, -5], [60, 15], [40, 15], [40, -5]]]}


def setUpModule():
    global _APP
    if QgsApplication is not None and QgsApplication.instance() is None:
        _APP = QgsApplication([], False)
        _APP.initQgis()


def make_layer(name: str, geometry_type: str = "Polygon", wkt: str = WHOLE) -> "QgsVectorLayer":
    """A saved layer with one object that spans 0-100 m; Polygon is how QGIS sees a UmeMap layer."""
    layer = QgsVectorLayer(f"{geometry_type}?crs=EPSG:3006&field=OrgDataObjectGuid:string&field=Namn:string"
                           "&field=Area:double", name, "memory")
    layer.setDefaultValueDefinition(2, QgsDefaultValue("round($area,2)"))
    feature = QgsFeature(layer.fields())
    feature.setAttributes(["guid-1", "Parken", 1000.0])
    feature.setGeometry(QgsGeometry.fromWkt(wkt))
    layer.dataProvider().addFeatures([feature])
    return layer


def overlap(key: str = "guid-1") -> "model.Overlap":
    return model.Overlap(key=key, layer_code="x", layer_title="X", type_name="x", overlapping_feature_id="guid-n",
                         area=200.0, geometry=CUT_GEOJSON)


def part_count(geometry: "QgsGeometry") -> int:
    return len(geometry.asGeometryCollection())


@unittest.skipIf(QgsApplication is None, "QGIS is not installed")
class OwnAreaTests(unittest.TestCase):
    def setUp(self):
        self.layer = make_layer("own")
        self.assertFalse(QgsWkbTypes.isMultiType(self.layer.wkbType()))
        self.layer.startEditing()

    def tearDown(self):
        self.layer.rollBack()

    def _saved_target(self) -> "model.TrimTarget":
        fid = next(self.layer.getFeatures()).id()
        self.layer.changeGeometry(fid, QgsGeometry.fromWkt(WHOLE))  # an edit that makes it an unsaved geometry
        return model.TrimTarget(key="guid-1", fid=fid, overlaps=[overlap()])

    def _choices(self, target: "model.TrimTarget", second: str) -> dict:
        """The choice for the second part of a saved object, made for the areas the preview shows."""
        areas = [part.area for part in preview_parts(self.layer, [target])[0].parts]
        return {target.key: model.PartChoices([model.PART_KEEP, second], model.parts_signature(areas))}

    def _new_target(self) -> "model.TrimTarget":
        feature = QgsFeature(self.layer.fields())
        feature.setAttributes([None, "Ny", None])
        feature.setGeometry(QgsGeometry.fromWkt(WHOLE))
        self.assertTrue(self.layer.addFeature(feature))
        return model.TrimTarget(key="new", fid=feature.id(), overlaps=[overlap("new")])

    def test_a_saved_object_keeps_all_parts_as_one_multipart_object(self):
        target = self._saved_target()
        report = trim_overlaps(self.layer, [target], "cut")
        self.assertEqual(report.trimmed, ["guid-1"])
        self.assertEqual(self.layer.featureCount(), 1)
        feature = self.layer.getFeature(target.fid)
        self.assertEqual(feature.geometry().wkbType(), QgsWkbTypes.MultiPolygon)
        self.assertEqual(part_count(feature.geometry()), 2)
        self.assertAlmostEqual(feature["Area"], 800.0)  # the area is that of the whole multipart geometry

    def test_a_saved_object_with_a_part_chosen_as_own_object_gives_two_objects(self):
        target = self._saved_target()
        report = trim_overlaps(self.layer, [target], "cut", part_choices=self._choices(target, model.PART_OWN))
        self.assertEqual(report.divided, {"guid-1": 2})
        self.assertEqual(self.layer.featureCount(), 2)
        for feature in self.layer.getFeatures():
            self.assertEqual(part_count(feature.geometry()), 1)
            self.assertAlmostEqual(feature["Area"], 400.0)

    def test_a_saved_object_with_a_removed_part_keeps_one_part(self):
        target = self._saved_target()
        trim_overlaps(self.layer, [target], "cut", part_choices=self._choices(target, model.PART_REMOVE))
        self.assertEqual(self.layer.featureCount(), 1)
        self.assertEqual(part_count(self.layer.getFeature(target.fid).geometry()), 1)

    def test_a_new_object_becomes_two_single_part_objects(self):
        target = self._new_target()
        report = trim_overlaps(self.layer, [target], "cut")
        self.assertEqual(report.divided, {"new": 2})
        self.assertEqual(self.layer.featureCount(), 3)  # the saved object, the new one and its part
        for fid in (target.fid, *report.part_sources):
            self.assertEqual(part_count(self.layer.getFeature(fid).geometry()), 1)

    def test_preview_tells_which_objects_can_hold_their_parts(self):
        saved, new = self._saved_target(), self._new_target()
        shown = {item.key: item.same_object for item in preview_parts(self.layer, [saved, new])}
        self.assertEqual(shown, {"guid-1": True, "new": False})

    def test_a_saved_object_in_a_multipart_layer_is_still_a_multipart(self):
        layer = QgsVectorLayer("MultiPolygon?crs=EPSG:3006&field=OrgDataObjectGuid:string", "multi", "memory")
        feature = QgsFeature(layer.fields())
        feature.setAttributes(["guid-1"])
        feature.setGeometry(QgsGeometry.fromWkt(WHOLE))
        layer.dataProvider().addFeatures([feature])
        layer.startEditing()
        fid = next(layer.getFeatures()).id()
        report = trim_overlaps(layer, [model.TrimTarget("guid-1", fid, [overlap()])], "cut")
        self.assertEqual(report.trimmed, ["guid-1"])
        self.assertEqual(part_count(layer.getFeature(fid).geometry()), 2)
        layer.rollBack()


@unittest.skipIf(QgsApplication is None, "QGIS is not installed")
class MultipartLayerTests(unittest.TestCase):
    def setUp(self):
        self.layer = make_layer("multi", "MultiPolygon")
        self.assertTrue(QgsWkbTypes.isMultiType(self.layer.wkbType()))

    def tearDown(self):
        if self.layer.isEditable():
            self.layer.rollBack()

    def _assert_all_multipart(self, expected_count: int):
        self.assertEqual(self.layer.featureCount(), expected_count)
        for feature in self.layer.getFeatures():
            self.assertEqual(feature.geometry().wkbType(), QgsWkbTypes.MultiPolygon)

    def test_parts_that_become_objects_in_a_neighbour_layer_are_saved_as_multipart(self):
        overlaps = [overlap("mine")]
        overlaps[0].overlapping_feature_id = "guid-1"
        report = clip_neighbours(self.layer, "Grannen", overlaps, lambda key: QgsGeometry.fromWkt(CUT),
                                 self.layer.crs(), "clip", True)
        self.assertEqual(report.divided, 1)
        self._assert_all_multipart(2)
        self.assertTrue(self.layer.commitChanges())
        self._assert_all_multipart(2)

    def test_parts_that_become_objects_in_the_edited_layer_are_saved_as_multipart(self):
        self.layer.startEditing()
        fid = next(self.layer.getFeatures()).id()
        target = model.TrimTarget("guid-1", fid, [overlap()])
        areas = [part.area for part in preview_parts(self.layer, [target])[0].parts]
        choices = {"guid-1": model.PartChoices([model.PART_KEEP, model.PART_OWN], model.parts_signature(areas))}
        report = trim_overlaps(self.layer, [target], "cut", part_choices=choices)
        self.assertEqual(report.divided, {"guid-1": 2})
        self._assert_all_multipart(2)


@unittest.skipIf(QgsApplication is None, "QGIS is not installed")
class SmallPartTests(unittest.TestCase):
    ISLAND = "MULTIPOLYGON(((0 0, 100 0, 100 10, 0 10, 0 0)), ((200 200, 200.5 200, 200.5 200.5, 200 200.5, 200 200)))"
    LOW = "POLYGON((0 0, 100 0, 100 1.5, 0 1.5, 0 0))"
    CUT_LEAVING_BIT = "POLYGON((40 -5, 99.5 -5, 99.5 15, 40 15, 40 -5))"  # leaves a bit of 0.5 m x 1.5 m: 0.75 m2

    @staticmethod
    def _parts(wkt: str, cut: str, can_hold_parts: bool = True):
        layer = make_layer("x", "Polygon", wkt)
        outcome, result = cut_geometry(QgsGeometry.fromWkt(wkt), QgsGeometry.fromWkt(cut), area_meter_for(layer),
                                       can_hold_parts, False)
        return outcome, result

    # A drawn area whose lower corner lies inside the neighbour; the cut from the server differs by 4e-10 m there
    INSIDE = (
        "POLYGON(("
        "150901.90444583687349223 7080325.05007214564830065, "
        "150905.71837376698385924 7080334.24836891796439886, "
        "150913.79492703074356541 7080328.41530267149209976, "
        "150910.58536009269300848 7080323.92190895788371563, "
        "150903.87871441245079041 7080324.27232997957617044, "
        "150901.90444583687349223 7080325.05007214564830065"
        "))")
    INSIDE_CUT = (
        "POLYGON(("
        "150901.90444583698990755 7080325.05007214564830065, "
        "150903.87871441201423295 7080324.27232997957617044, "
        "150910.58536009301315062 7080323.92190895788371563, "
        "150912.19014356241677888 7080326.1686058146879077, "
        "150905.52496450001490302 7080328.80738799925893545, "
        "150903.72165566001785919 7080329.43275466002523899, "
        "150901.90444583698990755 7080325.05007214564830065"
        "))")

    def test_a_hairline_along_an_edge_inside_the_neighbour_is_removed(self):
        outcome, result = self._parts(self.INSIDE, self.INSIDE_CUT)
        self.assertEqual(outcome, model.TRIM_OK)
        # The left and the lower edge of the drawn area lay inside the neighbour; only the corner above is left
        self.assertEqual(result.constGet().vertexCount(), 6)
        self.assertGreater(result.distance(QgsGeometry.fromWkt("POINT(150901.9044 7080325.0501)")), 1)
        self.assertAlmostEqual(result.area(), 37.107, places=3)

    def test_a_small_island_far_from_the_cut_stays(self):
        outcome, result = self._parts(self.ISLAND, CUT)
        self.assertEqual(outcome, model.TRIM_OK)
        self.assertEqual(part_count(result), 3)

    def test_a_small_island_far_from_the_cut_stays_in_the_edited_area(self):
        layer = make_layer("own", "Polygon", self.ISLAND)
        layer.startEditing()
        fid = next(layer.getFeatures()).id()
        layer.changeGeometry(fid, QgsGeometry.fromWkt(self.ISLAND))
        target = model.TrimTarget("guid-1", fid, [overlap()])
        rows = preview_parts(layer, [target])[0].parts
        self.assertEqual([row.small for row in rows], [False, False, False])
        trim_overlaps(layer, [target], "cut")
        self.assertEqual(part_count(layer.getFeature(fid).geometry()), 3)
        layer.rollBack()

    def test_a_small_part_that_the_cut_made_is_removed(self):
        outcome, result = self._parts(self.LOW, self.CUT_LEAVING_BIT)
        self.assertEqual(outcome, model.TRIM_OK)
        self.assertEqual(part_count(result), 1)
        self.assertAlmostEqual(result.area(), 40 * 1.5, places=3)  # only the left part is left

    def test_a_small_part_that_the_cut_made_is_marked_small_in_the_edited_area(self):
        layer = make_layer("own", "Polygon", self.LOW)
        layer.startEditing()
        fid = next(layer.getFeatures()).id()
        layer.changeGeometry(fid, QgsGeometry.fromWkt(self.LOW))
        target = model.TrimTarget("guid-1", fid, [model.Overlap(
            "guid-1", "x", "X", "x", "n", 1.0, {"type": "Polygon", "coordinates": [[[40, -5], [99.5, -5], [99.5, 15],
                                                                                    [40, 15], [40, -5]]]})])
        rows = preview_parts(layer, [target])[0].parts
        self.assertEqual([row.small for row in rows], [False, True])
        layer.rollBack()


@unittest.skipIf(QgsApplication is None, "QGIS is not installed")
class NeighbourTests(unittest.TestCase):
    def setUp(self):
        self.layer = make_layer("neighbour")
        self.crs = self.layer.crs()
        self.overlaps = [overlap("mine")]
        self.overlaps[0].overlapping_feature_id = "guid-1"

    def tearDown(self):
        if self.layer.isEditable():
            self.layer.rollBack()

    def _clip(self, allow_split: bool):
        return clip_neighbours(self.layer, "Grannen", self.overlaps, lambda key: QgsGeometry.fromWkt(CUT), self.crs,
                               "clip", allow_split)

    def test_several_parts_become_one_object_by_default(self):
        report = self._clip(False)
        self.assertEqual(report.clipped, 1)
        self.assertEqual(report.divided, 0)
        self.assertEqual(self.layer.featureCount(), 1)
        feature = next(self.layer.getFeatures())
        self.assertEqual(feature.geometry().wkbType(), QgsWkbTypes.MultiPolygon)
        self.assertEqual(part_count(feature.geometry()), 2)
        self.assertAlmostEqual(feature["Area"], 800.0)

    def test_the_parts_become_objects_if_the_user_chooses_that(self):
        report = self._clip(True)
        self.assertEqual(report.divided, 1)
        self.assertEqual(self.layer.featureCount(), 2)

    def test_an_object_that_is_not_saved_becomes_objects_of_its_own(self):
        layer = QgsVectorLayer("Polygon?crs=EPSG:3006&field=OrgDataObjectGuid:string&field=Namn:string"
                               "&field=Area:double", "unsaved", "memory")
        layer.startEditing()
        feature = QgsFeature(layer.fields())
        feature.setAttributes(["guid-1", "Parken", 1000.0])
        feature.setGeometry(QgsGeometry.fromWkt(WHOLE))
        self.assertTrue(layer.addFeature(feature))
        report = clip_neighbours(layer, "Grannen", self.overlaps, lambda key: QgsGeometry.fromWkt(CUT), self.crs,
                                 "clip", False)
        self.assertEqual(report.divided, 1)
        self.assertEqual(layer.featureCount(), 2)
        for part in layer.getFeatures():
            self.assertEqual(part_count(part.geometry()), 1)
        layer.rollBack()

    def test_the_multipart_object_can_be_saved_in_the_layer(self):
        self._clip(False)
        self.assertTrue(self.layer.commitChanges())
        feature = next(self.layer.getFeatures())
        self.assertEqual(part_count(feature.geometry()), 2)


def _box(min_x: float, min_y: float, max_x: float, max_y: float) -> str:
    return f"POLYGON(({min_x} {min_y}, {max_x} {min_y}, {max_x} {max_y}, {min_x} {max_y}, {min_x} {min_y}))"


def _geojson_box(min_x: float, min_y: float, max_x: float, max_y: float) -> dict:
    return {"type": "Polygon",
            "coordinates": [[[min_x, min_y], [max_x, min_y], [max_x, max_y], [min_x, max_y], [min_x, min_y]]]}


@unittest.skipIf(QgsApplication is None, "QGIS is not installed")
class StillOverlapsTests(unittest.TestCase):
    """The local check agrees with the server: the inside of the areas meets, after both are shrunk by 5 mm."""

    def setUp(self):
        self.meter = area_meter_for(make_layer("meter"))
        self.shrink = model.shrink_distance(False)
        self.own = QgsGeometry.fromWkt(_box(0, 0, 10, 10))

    def _judge(self, other: str):
        return _still_overlaps(self.own, QgsGeometry.fromWkt(other), self.meter, self.shrink)

    def test_an_area_that_crosses_the_other_overlaps(self):
        self.assertTrue(self._judge(_box(5, 5, 15, 15)))

    def test_an_area_inside_the_other_overlaps(self):
        self.assertTrue(self._judge(_box(-5, -5, 15, 15)))

    def test_an_area_that_covers_the_other_overlaps(self):
        self.assertTrue(self._judge(_box(2, 2, 4, 4)))

    def test_a_copy_overlaps(self):
        self.assertTrue(self._judge(_box(0, 0, 10, 10)))

    def test_a_shared_edge_is_not_an_overlap(self):
        self.assertFalse(self._judge(_box(10, 0, 20, 10)))

    def test_an_area_apart_is_not_an_overlap(self):
        self.assertFalse(self._judge(_box(20, 20, 30, 30)))

    def test_an_overlap_under_one_centimetre_is_not_an_overlap(self):
        self.assertFalse(self._judge(_box(9.995, 0, 20, 10)))


@unittest.skipIf(QgsApplication is None, "QGIS is not installed")
class InsideAndCopyTests(unittest.TestCase):
    """What clipping does when the overlap is the whole of one of the areas."""

    def setUp(self):
        self.layer = make_layer("own")
        self.layer.startEditing()

    def tearDown(self):
        self.layer.rollBack()

    @staticmethod
    def _cover(geometry: dict) -> "model.Overlap":
        return model.Overlap(key="guid-1", layer_code="x", layer_title="X", type_name="x",
                             overlapping_feature_id="guid-n", area=1000.0, geometry=geometry)

    def _trim(self):
        fid = next(self.layer.getFeatures()).id()
        self.layer.changeGeometry(fid, QgsGeometry.fromWkt(WHOLE))
        return fid, trim_overlaps(self.layer, [model.TrimTarget("guid-1", fid, [self._overlap])], "cut")

    def test_an_area_inside_the_other_becomes_empty_and_is_left_as_it_is(self):
        self._overlap = self._cover(_geojson_box(-10, -10, 110, 20))
        fid, report = self._trim()
        self.assertEqual(report.empty, ["guid-1"])
        self.assertEqual(report.trimmed, [])
        self.assertTrue(self.layer.getFeature(fid).geometry().equals(QgsGeometry.fromWkt(WHOLE)))

    def test_a_copy_becomes_empty_and_is_left_as_it_is(self):
        self._overlap = self._cover(_geojson_box(0, 0, 100, 10))
        fid, report = self._trim()
        self.assertEqual(report.empty, ["guid-1"])
        self.assertTrue(self.layer.getFeature(fid).geometry().equals(QgsGeometry.fromWkt(WHOLE)))

    def test_an_area_that_covers_the_other_gets_a_hole(self):
        self._overlap = self._cover(_geojson_box(40, 2, 60, 8))
        fid, report = self._trim()
        self.assertEqual(report.trimmed, ["guid-1"])
        geometry = self.layer.getFeature(fid).geometry()
        self.assertAlmostEqual(geometry.area(), 1000.0 - 120.0)

    def test_a_neighbour_inside_the_edited_area_becomes_empty_and_is_left_as_it_is(self):
        self.layer.rollBack()
        neighbour = make_layer("neighbour", wkt=_box(40, 2, 60, 8))
        overlaps = [overlap("mine")]
        overlaps[0].overlapping_feature_id = "guid-1"
        report = clip_neighbours(neighbour, "Grannen", overlaps, lambda key: QgsGeometry.fromWkt(WHOLE),
                                 neighbour.crs(), "clip", False)
        self.assertEqual((report.clipped, report.empty, report.failed), (0, 1, 0))
        self.assertTrue(next(neighbour.getFeatures()).geometry().equals(QgsGeometry.fromWkt(_box(40, 2, 60, 8))))
        self.layer.startEditing()


if __name__ == "__main__":
    unittest.main()
