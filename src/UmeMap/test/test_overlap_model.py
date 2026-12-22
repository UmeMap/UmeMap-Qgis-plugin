# -*- coding: utf-8 -*-
"""Tests of the pure overlap helpers. They run without QGIS."""

import importlib.util
import json
import os
import sys
import unittest

_MODEL_PATH = os.path.join(
    os.path.dirname(__file__), os.pardir, "features", "overlap_viewer", "overlap_model.py")
_SPEC = importlib.util.spec_from_file_location("overlap_model", os.path.abspath(_MODEL_PATH))
model = importlib.util.module_from_spec(_SPEC)
sys.modules["overlap_model"] = model
_SPEC.loader.exec_module(model)

SQUARE = {"type": "Polygon", "coordinates": [[[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]]]}


SERVICE = "https://host/umemap.api/wfs"


def _existing(*type_names):
    return [(SERVICE, name) for name in type_names]


def _response(*features) -> bytes:
    return json.dumps({"type": "FeatureCollection", "features": list(features)}).encode("utf-8")


def _feature(type_name="UmeMap:Fastigheter", title="Fastigheter", key="new:-1", area=2.5, geometry=SQUARE,
             **extra):
    return {
        "type": "Feature",
        "geometry": geometry,
        "properties": {
            "key": key, "layerCode": "FAST", "layerTitle": title, "typeName": type_name,
            "overlappingFeatureId": "42", "area": area, **extra,
        },
    }


class BuildRequestTests(unittest.TestCase):
    def test_url_has_service_request_and_encoded_type_name(self):
        url = model.build_overlaps_url("https://host/umemap.api/wfs/", "UmeMap:Park & Lek")
        self.assertEqual(
            url, "https://host/umemap.api/wfs?service=WFS&request=GetOverlaps&typeName=UmeMap%3APark%20%26%20Lek")

    def test_body_has_key_feature_id_and_geometry(self):
        entries = [
            model.SnapshotEntry(key="new:-1", feature_id=None, geometry=SQUARE, is_new=True),
            model.SnapshotEntry(key="1001", feature_id="1001", geometry=SQUARE),
        ]
        body = json.loads(model.build_request_body(entries).decode("utf-8"))
        self.assertEqual(len(body["features"]), 2)
        self.assertEqual(body["features"][0], {"key": "new:-1", "featureId": None, "geometry": SQUARE, "isNew": True})
        self.assertEqual(body["features"][1]["featureId"], "1001")
        self.assertIs(body["features"][1]["isNew"], False)
        self.assertNotIn("fid", body["features"][1])

    def test_a_new_part_keeps_is_new_when_it_gets_the_id_of_its_source(self):
        entries = [
            model.SnapshotEntry(key="new:-1", feature_id=None, geometry=SQUARE, fid=-1, is_new=True),
            model.SnapshotEntry(key="1001", feature_id="1001", geometry=SQUARE, fid=7),
        ]
        parted = model.apply_part_sources(entries, {-1: "1001"})
        self.assertEqual(parted[0].feature_id, "1001")
        features = json.loads(model.build_request_body(parted).decode("utf-8"))["features"]
        self.assertEqual([(f["featureId"], f["isNew"]) for f in features], [("1001", True), ("1001", False)])
        self.assertEqual(model.merge_entries([], parted, [-1, 7])[0].is_new, True)

    def test_body_keeps_non_ascii_as_utf8(self):
        entries = [model.SnapshotEntry(key="Ö", feature_id="Ö", geometry=SQUARE)]
        self.assertIn("Ö".encode("utf-8"), model.build_request_body(entries))

    def test_empty_body(self):
        self.assertEqual(json.loads(model.build_request_body([])), {"features": []})

    def test_body_has_the_deleted_feature_ids_when_there_are_any(self):
        entries = [model.SnapshotEntry(key="new:-1", feature_id=None, geometry=SQUARE)]
        body = json.loads(model.build_request_body(entries, ["7", "9"]).decode("utf-8"))
        self.assertEqual(body["deletedFeatureIds"], ["7", "9"])
        self.assertEqual(len(body["features"]), 1)

    def test_body_leaves_out_deleted_feature_ids_when_there_are_none(self):
        entries = [model.SnapshotEntry(key="new:-1", feature_id=None, geometry=SQUARE)]
        self.assertNotIn("deletedFeatureIds", json.loads(model.build_request_body(entries)))
        self.assertNotIn("deletedFeatureIds", json.loads(model.build_request_body(entries, [])))


class ParseResponseTests(unittest.TestCase):
    def test_empty_collection_means_no_overlaps(self):
        self.assertEqual(model.parse_overlap_response(_response()), [])

    def test_reads_properties_and_geometry(self):
        overlaps = model.parse_overlap_response(_response(_feature()))
        self.assertEqual(len(overlaps), 1)
        overlap = overlaps[0]
        self.assertEqual(overlap.key, "new:-1")
        self.assertEqual(overlap.layer_code, "FAST")
        self.assertEqual(overlap.layer_title, "Fastigheter")
        self.assertEqual(overlap.type_name, "UmeMap:Fastigheter")
        self.assertEqual(overlap.overlapping_feature_id, "42")
        self.assertEqual(overlap.area, 2.5)
        self.assertEqual(overlap.geometry, SQUARE)

    def test_writable_is_read_and_fails_closed(self):
        def writable(**extra):
            return model.parse_overlap_response(_response(_feature(**extra)))[0].writable
        self.assertTrue(writable(writable=True))
        self.assertFalse(writable(writable=False))
        self.assertFalse(writable())
        for value in ("true", 1, None, "yes", [True]):
            self.assertFalse(writable(writable=value), value)

    def test_type_names_and_repository_layer_code_are_read(self):
        overlap = model.parse_overlap_response(_response(
            _feature(typeNames=["UmeMap:Fastigheter", "UmeMap:FastigheterVariant"], repositoryLayerCode="FAST")))[0]
        self.assertEqual(overlap.type_names, ["UmeMap:Fastigheter", "UmeMap:FastigheterVariant"])
        self.assertEqual(overlap.repository_layer_code, "FAST")

    def test_type_names_are_empty_from_an_older_server(self):
        overlap = model.parse_overlap_response(_response(_feature()))[0]
        self.assertEqual(overlap.type_names, [])
        self.assertIsNone(overlap.repository_layer_code)

    def test_type_names_that_are_not_a_list_of_names_are_ignored(self):
        for value in (None, "UmeMap:Fastigheter", 5, {}):
            overlap = model.parse_overlap_response(_response(_feature(typeNames=value, repositoryLayerCode=None)))[0]
            self.assertEqual(overlap.type_names, [], value)
            self.assertIsNone(overlap.repository_layer_code)
        overlap = model.parse_overlap_response(_response(_feature(typeNames=["A", "", None, "B"])))[0]
        self.assertEqual(overlap.type_names, ["A", "B"])

    def test_missing_geometry_and_properties_are_tolerated(self):
        overlaps = model.parse_overlap_response(_response({"type": "Feature", "geometry": None}))
        self.assertEqual(len(overlaps), 1)
        self.assertIsNone(overlaps[0].geometry)
        self.assertEqual(overlaps[0].area, 0.0)

    def test_an_overlap_in_a_layer_the_user_may_not_read_has_no_shape_and_no_names(self):
        overlap = model.parse_overlap_response(_response(_feature(
            type_name="", title="Hemligt", geometry=None, area=None, layerCode="", typeNames=[],
            repositoryLayerCode=None, overlappingFeatureId=None)))[0]
        self.assertIsNone(overlap.geometry)
        self.assertEqual(overlap.area, 0.0)
        self.assertEqual(overlap.type_name, "")
        self.assertEqual(overlap.type_names, [])
        self.assertEqual(overlap.overlapping_feature_id, "")
        self.assertIsNone(overlap.repository_layer_code)
        self.assertEqual(overlap.layer_title, "Hemligt")

    def test_a_null_title_is_read_as_an_empty_title(self):
        overlap = model.parse_overlap_response(_response(_feature(type_name="", title=None, geometry=None)))[0]
        self.assertEqual(overlap.layer_title, "")

    def test_byte_order_mark_is_accepted(self):
        self.assertEqual(model.parse_overlap_response(b"\xef\xbb\xbf" + _response()), [])

    def test_not_a_feature_collection_is_rejected(self):
        for content in (b"<html/>", b"[]", b'{"type":"Feature"}', b"\xff\xfe"):
            with self.assertRaises(model.OverlapResponseError):
                model.parse_overlap_response(content)


class AffectedLayersTests(unittest.TestCase):
    def _overlaps(self):
        return model.parse_overlap_response(_response(
            _feature(type_name="UmeMap:Fastigheter", title="Fastigheter", area=1.0, overlappingFeatureId="1"),
            _feature(type_name="UmeMap:Fastigheter", title="Fastigheter", area=2.0, overlappingFeatureId="2"),
            _feature(type_name="UmeMap:Bryggor", title="Bryggor", area=4.0, overlappingFeatureId="3"),
        ))

    def test_layers_are_unique_with_count_and_area(self):
        layers = model.affected_layers(self._overlaps(), [], SERVICE)
        self.assertEqual([layer.title for layer in layers], ["Bryggor", "Fastigheter"])
        fastigheter = layers[1]
        self.assertEqual(fastigheter.overlap_count, 2)
        self.assertEqual(fastigheter.area, 3.0)

    def test_count_is_of_distinct_objects_not_of_hits(self):
        overlaps = [model.Overlap("a", "P", "Park", "UmeMap:Park", "7", 1.0),
                    model.Overlap("b", "P", "Park", "UmeMap:Park", " 7 ", 1.0),
                    model.Overlap("a", "P", "Park", "UmeMap:Park", "8", 1.0)]
        layers = model.affected_layers(overlaps, [], SERVICE)
        self.assertEqual(layers[0].overlap_count, 2)
        self.assertEqual(layers[0].area, 3.0)

    def test_hits_without_an_object_id_count_one_each(self):
        overlaps = [model.Overlap("a", "P", "Park", "UmeMap:Park", "", 1.0),
                    model.Overlap("b", "P", "Park", "UmeMap:Park", "  ", 1.0),
                    model.Overlap("a", "P", "Park", "UmeMap:Park", "7", 1.0)]
        self.assertEqual(model.affected_layers(overlaps, [], SERVICE)[0].overlap_count, 3)

    def test_layer_in_project_is_marked_regardless_of_prefix_and_case(self):
        layers = model.affected_layers(self._overlaps(), _existing("fastigheter", None, "Other"), SERVICE)
        by_title = {layer.title: layer for layer in layers}
        self.assertTrue(by_title["Fastigheter"].in_map)
        self.assertFalse(by_title["Bryggor"].in_map)

    def test_prefixed_project_type_name_matches(self):
        layers = model.affected_layers(self._overlaps(), _existing("UmeMap:BRYGGOR"), SERVICE)
        self.assertTrue({layer.title: layer for layer in layers}["Bryggor"].in_map)

    def test_empty_type_name_is_never_in_map(self):
        overlap = model.Overlap("k", "C", "Titel", "", "1", 1.0)
        layers = model.affected_layers([overlap], _existing("", None), SERVICE)
        self.assertFalse(layers[0].in_map)

    def test_layer_without_type_name_is_not_addable(self):
        overlap = model.Overlap("k", "C", "Titel", "", "", 1.0)
        layers = model.affected_layers([overlap], [], SERVICE)
        self.assertFalse(layers[0].addable)
        self.assertFalse(layers[0].in_map)

    def test_addable_only_when_named_and_not_in_map(self):
        layers = model.affected_layers(self._overlaps(), _existing("Fastigheter"), SERVICE)
        by_title = {layer.title: layer for layer in layers}
        self.assertFalse(by_title["Fastigheter"].addable)
        self.assertTrue(by_title["Bryggor"].addable)

    def test_layers_without_type_name_are_kept_apart_by_title(self):
        overlaps = [model.Overlap("k", "A", "Lager A", "", "", 1.0),
                    model.Overlap("k", "B", "Lager B", "", "", 1.0),
                    model.Overlap("k", "A", "Lager A", "", "", 2.0)]
        layers = model.affected_layers(overlaps, [], SERVICE)
        self.assertEqual([(layer.title, layer.overlap_count) for layer in layers], [("Lager A", 2), ("Lager B", 1)])

    def test_variant_of_the_table_in_the_project_marks_the_layer_in_map(self):
        overlap = model.Overlap("k", "C", "Fastigheter", "UmeMap:Fastigheter", "1", 1.0,
                                type_names=["UmeMap:Fastigheter", "UmeMap:FastigheterVariant"])
        layers = model.affected_layers([overlap], _existing("umemap:fastighetervariant"), SERVICE)
        self.assertTrue(layers[0].in_map)
        self.assertFalse(layers[0].addable)
        self.assertEqual(layers[0].type_name, "UmeMap:Fastigheter")

    def test_type_name_is_the_reserve_when_type_names_is_missing_or_empty(self):
        for type_names in ([], None):
            overlap = model.Overlap("k", "C", "Fastigheter", "UmeMap:Fastigheter", "1", 1.0)
            if type_names is not None:
                overlap.type_names = type_names
            self.assertTrue(model.affected_layers([overlap], _existing("Fastigheter"), SERVICE)[0].in_map)
            self.assertFalse(model.affected_layers([overlap], _existing("Variant"), SERVICE)[0].in_map)

    def test_type_names_decide_when_they_are_given(self):
        overlap = model.Overlap("k", "C", "Fastigheter", "UmeMap:Fastigheter", "1", 1.0, type_names=["UmeMap:Other"])
        self.assertFalse(model.affected_layers([overlap], _existing("Fastigheter"), SERVICE)[0].in_map)

    def test_matches_type_name(self):
        self.assertTrue(model.matches_type_name("UmeMap:A", ["UmeMap:A", "UmeMap:B"], "b"))
        self.assertTrue(model.matches_type_name("UmeMap:A", [], "a"))
        self.assertFalse(model.matches_type_name("UmeMap:A", ["UmeMap:B"], "a"))
        self.assertFalse(model.matches_type_name("UmeMap:A", [], ""))
        self.assertFalse(model.matches_type_name("", [], "a"))
        self.assertFalse(model.matches_type_name("UmeMap:A", ["", None], None))

    def test_layer_with_the_same_type_name_from_another_service_is_not_in_the_map(self):
        other = [("https://other/umemap.api/wfs", "UmeMap:Fastigheter"), (None, "UmeMap:Bryggor")]
        layers = model.affected_layers(self._overlaps(), other, SERVICE)
        self.assertFalse(any(layer.in_map for layer in layers))

    def test_service_url_ignores_case_query_and_final_slash(self):
        self.assertTrue(model.same_service("https://Host/umemap.api/wfs/", "https://host/umemap.api/wfs?x=1"))
        self.assertFalse(model.same_service("https://host/a/wfs", "https://host/b/wfs"))
        self.assertFalse(model.same_service("http://host/wfs", "https://host/wfs"))
        self.assertFalse(model.same_service("", ""))
        self.assertFalse(model.same_service(None, "https://host/wfs"))

    @staticmethod
    def _hidden(title, key="new:-1"):
        """An overlap as the server sends it for a layer the user may not read."""
        return model.parse_overlap_response(_response(_feature(
            type_name="", title=title, key=key, geometry=None, area=None, layerCode="", typeNames=[],
            overlappingFeatureId=None)))[0]

    def test_a_layer_without_a_title_gets_the_title_given_for_unknown_layers(self):
        layers = model.affected_layers([self._hidden(None)], [], SERVICE, "Unknown layer")
        self.assertEqual([layer.title for layer in layers], ["Unknown layer"])
        self.assertFalse(layers[0].addable)
        self.assertFalse(layers[0].writable)
        self.assertEqual(layers[0].area, 0.0)

    def test_layers_without_a_title_are_grouped_as_one_unknown_layer(self):
        overlaps = [self._hidden(None, "a"), self._hidden("", "b"), self._hidden(None, "c")]
        layers = model.affected_layers(overlaps, [], SERVICE, "Unknown layer")
        self.assertEqual([(layer.title, layer.overlap_count) for layer in layers], [("Unknown layer", 3)])

    def test_the_identity_of_an_unknown_layer_matches_its_overlaps(self):
        overlaps = [self._hidden(None), self._hidden(None, "b")]
        layers = model.affected_layers(overlaps, [], SERVICE, "Unknown layer")
        self.assertEqual({model.overlap_identity(overlap) for overlap in overlaps}, {layers[0].identity})
        plan = model.build_plan(layers, {layers[0].identity: model.ACTION_CLIP_MINE}, overlaps, "UmeMap:Bostad")
        self.assertEqual(plan.neighbours, [])
        self.assertEqual(plan.own_identities, [])

    def test_unknown_layers_stay_apart_from_layers_with_a_title(self):
        overlaps = [self._hidden(None), self._hidden("Hemligt", "b")]
        layers = model.affected_layers(overlaps, [], SERVICE, "Unknown layer")
        self.assertEqual(sorted(layer.title for layer in layers), ["Hemligt", "Unknown layer"])
        self.assertEqual(len({layer.identity for layer in layers}), 2)

    def test_a_layer_without_a_shape_can_only_be_left_alone(self):
        layers = model.affected_layers([self._hidden("Hemligt")], [], SERVICE, "Unknown layer")
        self.assertFalse(layers[0].has_shape)
        self.assertEqual(model.allowed_actions(layers[0], "UmeMap:Bostad"), [model.ACTION_NOTHING])
        chosen = model.sanitize_choices(layers, {layers[0].identity: model.ACTION_CLIP_MINE}, "UmeMap:Bostad")
        self.assertEqual(chosen, {layers[0].identity: model.ACTION_NOTHING})

    def test_a_layer_with_shapes_keeps_its_choices(self):
        layers = model.affected_layers(self._overlaps(), [], SERVICE, "Unknown layer")
        self.assertTrue(all(layer.has_shape for layer in layers))
        self.assertEqual(model.allowed_actions(layers[0], "UmeMap:Bostad")[0], model.ACTION_CLIP_MINE)

    def test_no_overlaps_gives_no_layers(self):
        self.assertEqual(model.affected_layers([], _existing("A"), SERVICE), [])


class FeatureIdTests(unittest.TestCase):
    def test_the_primary_key_column_of_umemap_layers_is_used(self):
        # The attributes the QGIS WFS provider shows for a UmeMap layer
        values = {"OrgDataObjectGuid": "32b56e0e-9e56-4956-9cb7-017eda0d1b9f", "Parknr": "7", "Benamning": "Parken"}
        self.assertEqual(model.read_feature_id(values), "32b56e0e-9e56-4956-9cb7-017eda0d1b9f")

    def test_the_primary_key_column_wins_over_other_id_attributes(self):
        self.assertEqual(model.read_feature_id({"gml_id": "1", "wktid": "2", "OrgDataObjectGuid": "3"}), "3")
        self.assertEqual(model.read_feature_id({"ORGDATAOBJECTGUID": "3"}), "3")

    def test_gml_id_is_used(self):
        self.assertEqual(model.read_feature_id({"gml_id": "1001", "wktid": "9"}), "1001")

    def test_name_is_case_insensitive(self):
        self.assertEqual(model.read_feature_id({"GML_ID": 1001}), "1001")

    def test_falls_back_to_wktid(self):
        self.assertEqual(model.read_feature_id({"gml_id": None, "wktid": "55"}), "55")
        self.assertEqual(model.read_feature_id({"gml_id": "  ", "wktid": "55"}), "55")

    def test_key_is_returned_as_it_is(self):
        self.assertEqual(model.read_feature_id({"gml_id": "FAST.1.5"}), "FAST.1.5")

    def test_no_key_attribute_gives_none(self):
        self.assertIsNone(model.read_feature_id({"namn": "x"}))
        self.assertIsNone(model.read_feature_id({}))


class GeoJsonToWktTests(unittest.TestCase):
    def test_polygon_with_hole(self):
        geometry = {"type": "Polygon", "coordinates": [
            [[0, 0], [10, 0], [10, 10], [0, 0]], [[1, 1], [2, 1], [2, 2], [1, 1]]]}
        self.assertEqual(
            model.geojson_to_wkt(geometry),
            "POLYGON ((0.0 0.0, 10.0 0.0, 10.0 10.0, 0.0 0.0), (1.0 1.0, 2.0 1.0, 2.0 2.0, 1.0 1.0))")

    def test_multipolygon(self):
        geometry = {"type": "MultiPolygon", "coordinates": [
            [[[0, 0], [1, 0], [1, 1], [0, 0]]], [[[5, 5], [6, 5], [6, 6], [5, 5]]]]}
        self.assertEqual(
            model.geojson_to_wkt(geometry),
            "MULTIPOLYGON (((0.0 0.0, 1.0 0.0, 1.0 1.0, 0.0 0.0)), ((5.0 5.0, 6.0 5.0, 6.0 6.0, 5.0 5.0)))")

    def test_z_value_is_dropped_and_decimals_kept(self):
        geometry = {"type": "LineString", "coordinates": [[753000.123456, 7088000.5, 12.0], [753001, 7088001, 12.0]]}
        self.assertEqual(model.geojson_to_wkt(geometry), "LINESTRING (753000.123456 7088000.5, 753001.0 7088001.0)")

    def test_point_and_multipoint(self):
        self.assertEqual(model.geojson_to_wkt({"type": "Point", "coordinates": [1, 2]}), "POINT (1.0 2.0)")
        self.assertEqual(
            model.geojson_to_wkt({"type": "MultiPoint", "coordinates": [[1, 2], [3, 4]]}),
            "MULTIPOINT ((1.0 2.0), (3.0 4.0))")

    def test_geometry_collection(self):
        geometry = {"type": "GeometryCollection", "geometries": [
            {"type": "Point", "coordinates": [1, 2]},
            {"type": "LineString", "coordinates": [[0, 0], [1, 1]]}]}
        self.assertEqual(
            model.geojson_to_wkt(geometry), "GEOMETRYCOLLECTION (POINT (1.0 2.0), LINESTRING (0.0 0.0, 1.0 1.0))")

    def test_empty_and_invalid_input(self):
        self.assertEqual(model.geojson_to_wkt({"type": "Polygon", "coordinates": []}), "POLYGON EMPTY")
        self.assertIsNone(model.geojson_to_wkt(None))
        self.assertIsNone(model.geojson_to_wkt({"type": "Circle"}))
        self.assertIsNone(model.geojson_to_wkt({"type": "Point", "coordinates": ["a", "b"]}))
        self.assertIsNone(model.geojson_to_wkt({"type": "Polygon", "coordinates": [[[0]]]}))


class TrimDecisionTests(unittest.TestCase):
    def test_nothing_left_leaves_the_object_alone(self):
        self.assertEqual(model.decide_trim(0, True), model.TRIM_EMPTY)
        self.assertEqual(model.decide_trim(0, False), model.TRIM_EMPTY)

    def test_one_part_is_fine_in_any_layer(self):
        self.assertEqual(model.decide_trim(1, False), model.TRIM_OK)
        self.assertEqual(model.decide_trim(1, True), model.TRIM_OK)

    def test_several_parts_in_an_object_that_can_not_hold_them_become_objects(self):
        self.assertEqual(model.decide_trim(2, False), model.TRIM_SPLIT_INTO)
        self.assertEqual(model.decide_trim(2, True), model.TRIM_OK)
        self.assertEqual(model.decide_trim(5, True), model.TRIM_OK)

    def test_sliver_threshold_is_one_hundredth_of_a_square_metre(self):
        self.assertEqual(model.MIN_SLIVER_AREA, 0.01)


class PlanTrimTests(unittest.TestCase):
    def test_objects_with_overlaps_and_an_unsaved_geometry_are_trimmed(self):
        objects = [("new:-1", -1, [_overlap(key="new:-1")]), ("100", 7, [_overlap(key="100", area=1.0)])]
        targets, skipped = model.plan_trim(objects, [-1, 7])
        self.assertEqual([(target.key, target.fid) for target in targets], [("new:-1", -1), ("100", 7)])
        self.assertEqual(skipped, [])

    def test_object_without_feature_id_or_unsaved_geometry_is_skipped(self):
        objects = [("a", None, [_overlap(key="a")]), ("b", 7, [_overlap(key="b")]), ("c", 8, [_overlap(key="c")])]
        targets, skipped = model.plan_trim(objects, [8])
        self.assertEqual([target.key for target in targets], ["c"])
        self.assertEqual(skipped, ["a", "b"])

    def test_object_without_overlaps_is_ignored(self):
        self.assertEqual(model.plan_trim([("a", -1, [])], [-1]), ([], []))

    def test_store_lists_objects_with_their_feature_id_and_overlaps(self):
        store = model.OverlapStore()
        store.update("L", [("a", -1), ("b", 7)], [_overlap(key="a"), _overlap(key="a", feature_id="2")])
        objects = store.objects("L")
        self.assertEqual([(key, fid, len(overlaps)) for key, fid, overlaps in objects], [("a", -1, 2)])


def _layer(title, type_name, in_map=False, writable=True):
    return model.AffectedLayer(title=title, type_name=type_name, overlap_count=1, in_map=in_map, writable=writable)


def _ov(title, type_name, key="new:-1", feature_id="42", area=1.0):
    return model.Overlap(key, "C", title, type_name, feature_id, area)


class ChoiceTests(unittest.TestCase):
    EDITED = "UmeMap:Bostad"

    def test_default_is_to_clip_my_area(self):
        actions = model.allowed_actions(_layer("Park", "UmeMap:Park"), self.EDITED)
        self.assertEqual(actions[0], model.ACTION_CLIP_MINE)
        self.assertEqual(actions, [model.ACTION_CLIP_MINE, model.ACTION_CLIP_THEIRS, model.ACTION_NOTHING])

    def test_layer_the_user_cannot_write_to_cannot_be_clipped(self):
        actions = model.allowed_actions(_layer("Park", "UmeMap:Park", writable=False), self.EDITED)
        self.assertEqual(actions, [model.ACTION_CLIP_MINE, model.ACTION_NOTHING])

    def test_a_choice_to_clip_a_layer_that_is_not_writable_becomes_the_default(self):
        park = _layer("Park", "UmeMap:Park", writable=False)
        chosen = model.sanitize_choices([park], {park.identity: model.ACTION_CLIP_THEIRS}, self.EDITED)
        self.assertEqual(chosen, {park.identity: model.ACTION_CLIP_MINE})

    def test_layer_without_permission_cannot_be_clipped(self):
        actions = model.allowed_actions(_layer("Dolt", ""), self.EDITED)
        self.assertEqual(actions, [model.ACTION_CLIP_MINE, model.ACTION_NOTHING])

    def test_the_edited_layer_itself_cannot_be_clipped(self):
        actions = model.allowed_actions(_layer("Bostad", "bostad"), self.EDITED)
        self.assertNotIn(model.ACTION_CLIP_THEIRS, actions)

    def test_invalid_or_missing_choices_become_the_default(self):
        layers = [_layer("Park", "UmeMap:Park"), _layer("Dolt", ""), _layer("Torg", "UmeMap:Torg")]
        chosen = model.sanitize_choices(layers, {
            layers[0].identity: model.ACTION_CLIP_THEIRS,
            layers[1].identity: model.ACTION_CLIP_THEIRS,
            layers[2].identity: "nonsense",
        }, self.EDITED)
        self.assertEqual(chosen, {
            layers[0].identity: model.ACTION_CLIP_THEIRS,
            layers[1].identity: model.ACTION_CLIP_MINE,
            layers[2].identity: model.ACTION_CLIP_MINE,
        })

    def test_identity_ignores_prefix_and_case_and_falls_back_to_title(self):
        self.assertEqual(model.layer_identity("UmeMap:Park", "x"), model.layer_identity("park", "y"))
        self.assertEqual(model.layer_identity("", " Dolt "), "title:dolt")


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.park = _layer("Park", "UmeMap:Park")
        self.torg = _layer("Torg", "UmeMap:Torg", True)
        self.dolt = _layer("Dolt", "")
        self.layers = [self.park, self.torg, self.dolt]
        self.overlaps = [_ov("Park", "UmeMap:Park"), _ov("Torg", "UmeMap:Torg", feature_id="7"),
                         _ov("Park", "UmeMap:Park", feature_id="43"), _ov("Dolt", "", feature_id="")]

    def test_layers_are_split_by_direction(self):
        choices = {self.park.identity: model.ACTION_CLIP_THEIRS, self.torg.identity: model.ACTION_CLIP_MINE,
                   self.dolt.identity: model.ACTION_NOTHING}
        plan = model.build_plan(self.layers, choices, self.overlaps, "UmeMap:Bostad")
        self.assertEqual([step.title for step in plan.neighbours], ["Park"])
        self.assertEqual([overlap.overlapping_feature_id for overlap in plan.neighbours[0].overlaps], ["42", "43"])
        self.assertEqual(plan.own_identities, [self.torg.identity])

    def test_neighbours_come_before_the_own_area(self):
        choices = {self.park.identity: model.ACTION_CLIP_THEIRS, self.torg.identity: model.ACTION_CLIP_MINE}
        steps = model.build_plan(self.layers, choices, self.overlaps, "UmeMap:Bostad").steps()
        self.assertEqual([kind for kind, _ in steps], ["neighbour", "own"])

    def test_nothing_chosen_gives_no_steps(self):
        choices = {layer.identity: model.ACTION_NOTHING for layer in self.layers}
        self.assertEqual(model.build_plan(self.layers, choices, self.overlaps).steps(), [])

    def test_default_choices_clip_my_area_for_every_layer(self):
        plan = model.build_plan(self.layers, {}, self.overlaps, "UmeMap:Bostad")
        self.assertEqual(plan.neighbours, [])
        self.assertEqual(len(plan.own_identities), 3)

    def test_clipping_a_layer_without_permission_falls_back_to_my_area(self):
        plan = model.build_plan(self.layers, {self.dolt.identity: model.ACTION_CLIP_THEIRS}, self.overlaps)
        self.assertEqual(plan.neighbours, [])
        self.assertIn(self.dolt.identity, plan.own_identities)

    def test_own_objects_are_filtered_by_the_layers_to_clip(self):
        objects = [("a", -1, [_ov("Park", "UmeMap:Park", "a"), _ov("Torg", "UmeMap:Torg", "a")]),
                   ("b", 7, [_ov("Torg", "UmeMap:Torg", "b")])]
        filtered = model.filter_objects(objects, [self.park.identity])
        self.assertEqual([(key, len(overlaps)) for key, _, overlaps in filtered], [("a", 1)])


class NeighbourTests(unittest.TestCase):
    def test_neighbour_objects_are_grouped_with_the_edited_objects_that_overlap_them(self):
        overlaps = [_ov("P", "P", "a", "1"), _ov("P", "P", "b", "1"), _ov("P", "P", "a", "1"), _ov("P", "P", "a", "2")]
        by_id, unknown = model.neighbour_ids(overlaps)
        self.assertEqual(by_id, {"1": ["a", "b"], "2": ["a"]})
        self.assertEqual(unknown, 0)

    def test_overlaps_without_neighbour_id_are_counted(self):
        by_id, unknown = model.neighbour_ids([_ov("P", "P", feature_id=""), _ov("P", "P", feature_id="  ")])
        self.assertEqual((by_id, unknown), ({}, 2))

    def test_primary_key_column_is_found_among_the_fields_of_a_umemap_layer(self):
        fields = ["OrgDataObjectGuid", "Parknr", "Benamning", "DistriktPark", "OrgDataObjectCategory"]
        self.assertEqual(model.pick_pk_field(fields), "OrgDataObjectGuid")
        self.assertEqual(model.pick_pk_field(["orgdataobjectguid", "gml_id"]), "orgdataobjectguid")

    def test_key_attribute_is_found_like_read_feature_id_does(self):
        self.assertEqual(model.pick_pk_field(["namn", "GML_ID", "wktid"]), "GML_ID")
        self.assertEqual(model.pick_pk_field(["namn", "WktId"]), "WktId")
        self.assertIsNone(model.pick_pk_field(["namn"]))


class WritableLayerTests(unittest.TestCase):
    @staticmethod
    def _overlap(feature_id, writable):
        overlap = _ov("Park", "UmeMap:Park", feature_id=feature_id)
        overlap.writable = writable
        return overlap

    def test_layer_is_writable_when_every_hit_says_so(self):
        layers = model.affected_layers([self._overlap("1", True), self._overlap("2", True)], [], SERVICE)
        self.assertTrue(layers[0].writable)

    def test_layer_is_not_writable_if_any_hit_does_not_say_so(self):
        layers = model.affected_layers([self._overlap("1", True), self._overlap("2", False)], [], SERVICE)
        self.assertFalse(layers[0].writable)
        layers = model.affected_layers([self._overlap("1", False), self._overlap("2", True)], [], SERVICE)
        self.assertFalse(layers[0].writable)


class WritableTypeNamesTests(unittest.TestCase):
    ALL = ["UmeMap:Fast", "UmeMap:FastVariant"]

    @staticmethod
    def _overlap(feature_id="1", writable=True, type_names=None, writable_type_names=None):
        overlap = _ov("Fast", "UmeMap:Fast", feature_id=feature_id)
        overlap.geometry = SQUARE
        overlap.writable = writable
        overlap.type_names = list(type_names or [])
        overlap.writable_type_names = writable_type_names
        return overlap

    def test_writable_type_names_are_read(self):
        overlap = model.parse_overlap_response(_response(
            _feature(typeNames=self.ALL, writableTypeNames=["UmeMap:FastVariant"], writable=True)))[0]
        self.assertEqual(overlap.writable_type_names, ["UmeMap:FastVariant"])
        self.assertEqual(overlap.clip_type_names, ["UmeMap:FastVariant"])

    def test_an_empty_list_means_that_nothing_may_be_changed(self):
        overlap = model.parse_overlap_response(_response(
            _feature(typeNames=self.ALL, writableTypeNames=[], writable=False)))[0]
        self.assertEqual(overlap.writable_type_names, [])
        self.assertEqual(overlap.clip_type_names, [])

    def test_a_missing_or_invalid_field_is_unknown_and_falls_back_to_writable_and_type_names(self):
        for extra in ({}, {"writableTypeNames": None}, {"writableTypeNames": "UmeMap:Fast"}):
            overlap = model.parse_overlap_response(_response(_feature(typeNames=self.ALL, writable=True, **extra)))[0]
            self.assertIsNone(overlap.writable_type_names, extra)
            self.assertEqual(overlap.clip_type_names, self.ALL, extra)
            overlap = model.parse_overlap_response(_response(_feature(typeNames=self.ALL, writable=False, **extra)))[0]
            self.assertEqual(overlap.clip_type_names, [], extra)

    def test_the_type_name_is_the_reserve_when_an_older_server_gives_no_type_names(self):
        overlap = model.parse_overlap_response(_response(_feature(writable=True)))[0]
        self.assertEqual(overlap.clip_type_names, ["UmeMap:Fastigheter"])

    def test_the_layer_gets_the_writable_type_names_of_its_overlaps(self):
        layers = model.affected_layers(
            [self._overlap(type_names=self.ALL, writable_type_names=["UmeMap:FastVariant"])], [], SERVICE)
        self.assertTrue(layers[0].writable)
        self.assertEqual(layers[0].writable_type_names, ["UmeMap:FastVariant"])

    def test_merged_overlaps_keep_only_the_type_names_all_of_them_allow(self):
        layers = model.affected_layers([
            self._overlap("1", type_names=self.ALL, writable_type_names=self.ALL),
            self._overlap("2", type_names=self.ALL, writable_type_names=["umemap:fastvariant"]),
        ], [], SERVICE)
        self.assertEqual(layers[0].writable_type_names, self.ALL[1:])
        self.assertTrue(layers[0].writable)

    def test_the_layer_is_not_writable_when_the_overlaps_share_no_writable_type_name(self):
        layers = model.affected_layers([
            self._overlap("1", type_names=self.ALL, writable_type_names=["UmeMap:Fast"]),
            self._overlap("2", type_names=self.ALL, writable_type_names=["UmeMap:FastVariant"]),
        ], [], SERVICE)
        self.assertEqual(layers[0].writable_type_names, [])
        self.assertFalse(layers[0].writable)
        self.assertEqual(model.allowed_actions(layers[0], "UmeMap:Bostad"),
                         [model.ACTION_CLIP_MINE, model.ACTION_NOTHING])

    def test_an_overlap_from_an_older_server_counts_with_its_type_names(self):
        layers = model.affected_layers([
            self._overlap("1", type_names=self.ALL, writable_type_names=None),
            self._overlap("2", type_names=self.ALL, writable_type_names=["UmeMap:Fast"]),
        ], [], SERVICE)
        self.assertEqual(layers[0].writable_type_names, ["UmeMap:Fast"])

    def test_no_clipping_is_offered_when_the_user_may_change_no_variant(self):
        overlap = self._overlap(writable=False, type_names=self.ALL, writable_type_names=[])
        layers = model.affected_layers([overlap], _existing("UmeMap:Fast"), SERVICE)
        self.assertFalse(layers[0].writable)
        self.assertNotIn(model.ACTION_CLIP_THEIRS, model.allowed_actions(layers[0], "UmeMap:Bostad"))
        plan = model.build_plan(layers, {layers[0].identity: model.ACTION_CLIP_THEIRS}, [overlap], "UmeMap:Bostad")
        self.assertEqual(plan.neighbours, [])

    def test_a_writable_layer_is_in_the_map_only_if_a_writable_variant_is(self):
        overlap = self._overlap(type_names=self.ALL, writable_type_names=["UmeMap:FastVariant"])
        readable_only = model.affected_layers([overlap], _existing("UmeMap:Fast"), SERVICE)[0]
        self.assertFalse(readable_only.in_map)
        self.assertTrue(readable_only.addable)
        self.assertEqual(readable_only.add_type_name, "UmeMap:FastVariant")
        writable = model.affected_layers([overlap], _existing("umemap:fastvariant"), SERVICE)[0]
        self.assertTrue(writable.in_map)
        self.assertFalse(writable.addable)

    def test_a_layer_the_user_may_not_change_is_in_the_map_through_any_variant(self):
        overlap = self._overlap(writable=False, type_names=self.ALL, writable_type_names=[])
        layer = model.affected_layers([overlap], _existing("UmeMap:FastVariant"), SERVICE)[0]
        self.assertTrue(layer.in_map)
        self.assertEqual(layer.add_type_name, "UmeMap:Fast")

    def test_the_first_writable_type_name_is_added_to_the_map(self):
        overlap = self._overlap(type_names=self.ALL, writable_type_names=["UmeMap:FastVariant", "UmeMap:Fast"])
        self.assertEqual(model.affected_layers([overlap], [], SERVICE)[0].add_type_name, "UmeMap:FastVariant")

    def test_the_plan_carries_the_writable_type_names(self):
        overlap = self._overlap(type_names=self.ALL, writable_type_names=["UmeMap:FastVariant"])
        layers = model.affected_layers([overlap], [], SERVICE)
        plan = model.build_plan(layers, {layers[0].identity: model.ACTION_CLIP_THEIRS}, [overlap], "UmeMap:Bostad")
        self.assertEqual(plan.neighbours[0].writable_type_names, ["UmeMap:FastVariant"])
        self.assertEqual(plan.neighbours[0].type_names, self.ALL)


class SplitTests(unittest.TestCase):
    def test_several_parts_become_objects_when_allowed(self):
        self.assertEqual(model.decide_trim(3, False, allow_split=True), model.TRIM_SPLIT_INTO)

    def test_allow_split_changes_nothing_else(self):
        self.assertEqual(model.decide_trim(0, False, allow_split=True), model.TRIM_EMPTY)
        self.assertEqual(model.decide_trim(1, False, allow_split=True), model.TRIM_OK)
        self.assertEqual(model.decide_trim(1, True, allow_split=True), model.TRIM_OK)

    def test_several_parts_become_objects_when_allowed_also_if_the_object_can_hold_them(self):
        self.assertEqual(model.decide_trim(2, True, allow_split=True), model.TRIM_SPLIT_INTO)

    def test_several_parts_stay_in_one_object_that_can_hold_them(self):
        self.assertEqual(model.decide_trim(2, True), model.TRIM_OK)

    def test_an_object_can_have_parts_if_the_layer_is_multipart_or_the_object_is_saved(self):
        self.assertTrue(model.object_can_have_parts(True, False))
        self.assertTrue(model.object_can_have_parts(True, True))
        self.assertTrue(model.object_can_have_parts(False, True))
        self.assertFalse(model.object_can_have_parts(False, False))

    def test_copy_leaves_out_the_primary_key_in_any_case(self):
        names = ["OrgDataObjectGuid", "gml_id", "Namn", "WKTID", "Kommentar"]
        self.assertEqual(model.fields_to_copy(names), ["Namn", "Kommentar"])

    def test_copy_keeps_every_other_field_whatever_defaults_it_has(self):
        names = ["OrgDataObjectGuid", "Namn", "Skapad", "Area", "Datafangstkalla", "Kategori"]
        self.assertEqual(model.fields_to_copy(names), ["Namn", "Skapad", "Area", "Datafangstkalla", "Kategori"])

    def test_copy_keeps_the_order_and_all_fields_without_a_key(self):
        self.assertEqual(model.fields_to_copy(["b", "a", "c"]), ["b", "a", "c"])

    def test_default_expression_fields_skip_the_primary_key_and_fields_without_expression(self):
        names = ["OrgDataObjectGuid", "Namn", "AreaM2", "Skapad", "Omkrets"]
        expressions = ["uuid()", "", "round($area,2)", "  ", "$perimeter"]
        self.assertEqual(model.default_expression_fields(names, expressions), [2, 4])

    def test_default_expression_fields_are_empty_without_expressions(self):
        self.assertEqual(model.default_expression_fields(["a", "b"], ["", ""]), [])
        self.assertEqual(model.default_expression_fields([], []), [])

    def test_values_to_write_leaves_out_values_that_did_not_change(self):
        self.assertEqual(model.values_to_write({2: 10.0, 4: 5.0}, {2: 10.0, 4: 6.5}), {4: 6.5})

    def test_values_to_write_gives_nothing_for_a_field_whose_expression_failed(self):
        self.assertEqual(model.values_to_write({2: 10.0}, {}), {})

    def test_recalculated_values_replace_the_copied_ones_by_field_index(self):
        self.assertEqual(model.with_recalculated(["a", 2204.59, "c"], {1: 1102.3}), ["a", 1102.3, "c"])

    def test_copied_value_stays_for_a_field_that_could_not_be_recalculated(self):
        self.assertEqual(model.with_recalculated(["a", 2204.59, "c"], {}), ["a", 2204.59, "c"])

    def test_neighbour_note_names_the_layer_and_needs_no_count(self):
        item = model.SplitItem(scope="umemap:fast", title="Fastigheter")
        note, check = model.split_note(item, lambda text: text)
        self.assertEqual(note, "Areas in Fastigheter that become several parts become one object with several parts.")
        self.assertEqual(check, "Split areas that become several parts into several objects with the same data")


class PartSourceTests(unittest.TestCase):
    @staticmethod
    def _entry(key, fid, feature_id=None):
        return model.SnapshotEntry(key=key, feature_id=feature_id, geometry=SQUARE, fid=fid)

    def test_new_part_gets_the_key_of_its_source(self):
        result = model.apply_part_sources([self._entry("new:-5", -5)], {-5: "guid-1"})
        self.assertEqual(result[0].feature_id, "guid-1")
        self.assertEqual(result[0].key, "new:-5")
        self.assertEqual(result[0].fid, -5)

    def test_other_entries_are_left_alone(self):
        entries = [self._entry("new:-6", -6), self._entry("guid-2", 7, "guid-2")]
        result = model.apply_part_sources(entries, {-5: "guid-1", 7: "guid-9"})
        self.assertIsNone(result[0].feature_id)
        self.assertEqual(result[1].feature_id, "guid-2")

    def test_entries_are_not_changed_in_place(self):
        entry = self._entry("new:-5", -5)
        model.apply_part_sources([entry], {-5: "guid-1"})
        self.assertIsNone(entry.feature_id)

    def test_entry_without_feature_id_number_is_left_alone(self):
        result = model.apply_part_sources([self._entry("new:x", None)], {-5: "guid-1"})
        self.assertIsNone(result[0].feature_id)


class SmallPartTests(unittest.TestCase):
    def test_thresholds(self):
        self.assertEqual(model.SMALL_PART_AREA, 1.0)
        self.assertEqual(model.SMALL_PART_HALF_WIDTH, 0.05)

    def test_a_part_under_one_square_metre_is_small(self):
        self.assertTrue(model.is_small_part(0.99, True))
        self.assertFalse(model.is_small_part(1.0, True))

    def test_a_part_that_does_not_survive_shrinking_is_small(self):
        self.assertTrue(model.is_small_part(500.0, False))

    def test_shrink_is_half_the_width_in_the_units_of_the_crs(self):
        self.assertEqual(model.small_part_shrink(False), 0.05)
        self.assertAlmostEqual(model.small_part_shrink(True), 0.05 / model.METERS_PER_DEGREE)

    def test_parts_are_ordered_largest_first_and_ties_keep_their_order(self):
        self.assertEqual(model.part_order([5.0, 30.0, 5.0, 12.0]), [1, 3, 0, 2])

    def test_default_choices_keep_the_largest_remove_small_and_split_the_rest(self):
        self.assertEqual(model.default_part_choices([False, False, True]),
                         [model.PART_KEEP, model.PART_OWN, model.PART_REMOVE])

    def test_default_choices_keep_all_parts_in_the_same_object_if_it_can_hold_them(self):
        self.assertEqual(model.default_part_choices([False, False, True], same_object=True),
                         [model.PART_KEEP, model.PART_SAME, model.PART_REMOVE])

    def test_same_object_is_only_a_valid_choice_for_an_object_that_can_hold_the_parts(self):
        areas = [50.0, 20.0]
        given = self._made_for([model.PART_KEEP, model.PART_SAME], areas)
        self.assertEqual(model.resolve_part_choices(given, [False, False], areas, same_object=True),
                         [model.PART_KEEP, model.PART_SAME])
        self.assertEqual(model.resolve_part_choices(given, [False, False], areas),
                         [model.PART_KEEP, model.PART_OWN])

    def test_the_largest_part_stays_even_if_it_is_small(self):
        self.assertEqual(model.default_part_choices([True, True]), [model.PART_KEEP, model.PART_REMOVE])

    def test_kept_parts_leave_out_the_small_ones(self):
        self.assertEqual(model.kept_parts([False, True, False]), [0, 2])

    def test_if_all_parts_are_small_the_first_is_kept(self):
        self.assertEqual(model.kept_parts([True, True]), [0])
        self.assertEqual(model.kept_parts([]), [])

    @staticmethod
    def _made_for(choices, areas):
        return model.PartChoices(choices, model.parts_signature(areas))

    def test_choices_that_fit_are_used_and_the_first_part_always_stays(self):
        areas = [50.0, 20.0]
        given = self._made_for([model.PART_REMOVE, model.PART_OWN], areas)
        self.assertEqual(model.resolve_part_choices(given, [False, False], areas), [model.PART_KEEP, model.PART_OWN])

    def test_choices_that_do_not_fit_give_the_defaults(self):
        small, areas = [False, True], [50.0, 0.5]
        defaults = model.default_part_choices(small)
        self.assertEqual(model.resolve_part_choices(None, small, areas), defaults)
        self.assertEqual(model.resolve_part_choices(self._made_for([model.PART_KEEP], areas[:1]), small, areas),
                         defaults)
        other = self._made_for([model.PART_KEEP, "other"], areas)
        self.assertEqual(model.resolve_part_choices(other, small, areas), defaults)

    def test_choices_made_for_other_areas_give_the_defaults(self):
        small = [False, False]
        given = self._made_for([model.PART_KEEP, model.PART_REMOVE], [50.0, 20.0])
        self.assertEqual(model.resolve_part_choices(given, small, [50.0, 31.0]), model.default_part_choices(small))

    def test_signature_ignores_differences_below_a_twentieth_of_a_square_metre(self):
        self.assertEqual(model.parts_signature([12.341, 3.0]), model.parts_signature([12.343, 3.0]))
        self.assertNotEqual(model.parts_signature([12.3]), model.parts_signature([12.5]))

    def test_a_failed_shrink_does_not_make_a_part_small(self):
        self.assertTrue(model.part_survives_shrink(True, False))
        self.assertTrue(model.part_survives_shrink(True, True))
        self.assertTrue(model.part_survives_shrink(False, False))
        self.assertFalse(model.part_survives_shrink(False, True))

    def test_counts(self):
        self.assertEqual(model.count_part_choices([model.PART_KEEP, model.PART_OWN, model.PART_REMOVE,
                                                   model.PART_REMOVE]), (1, 1, 2))

    def test_summary_names_every_kind_that_is_there(self):
        keep, own, remove = model.PART_KEEP, model.PART_OWN, model.PART_REMOVE
        tr = lambda text: text  # noqa: E731
        self.assertEqual(model.parts_summary([keep, own, remove, remove], tr),
                         "Your area becomes 4 parts: 1 is kept, 1 becomes a separate object, 2 are removed.")
        self.assertEqual(model.parts_summary([keep, own, own], tr),
                         "Your area becomes 3 parts: 1 is kept, 2 become separate objects.")

    def test_parts_that_stay_in_the_same_object_count_as_kept(self):
        keep, same = model.PART_KEEP, model.PART_SAME
        self.assertEqual(model.count_part_choices([keep, same, model.PART_OWN, model.PART_REMOVE]), (2, 1, 1))

    def test_summary_says_same_object_if_every_part_stays(self):
        keep, same = model.PART_KEEP, model.PART_SAME
        tr = lambda text: text  # noqa: E731
        self.assertEqual(model.parts_summary([keep, same], tr), "Your area becomes 2 parts in the same object.")

    def test_summary_names_the_parts_that_stay_in_the_same_object_if_others_go_elsewhere(self):
        keep, same = model.PART_KEEP, model.PART_SAME
        tr = lambda text: text  # noqa: E731
        self.assertEqual(model.parts_summary([keep, same, model.PART_REMOVE], tr),
                         "Your area becomes 3 parts: 2 stay in the same object, 1 is removed.")
        self.assertEqual(model.parts_summary([keep, same, model.PART_OWN], tr),
                         "Your area becomes 3 parts: 2 stay in the same object, 1 becomes a separate object.")

    def test_unsaved_area_note_goes_through_the_translation_function(self):
        self.assertEqual(model.unsaved_area_note(lambda text: "[" + text + "]"),
                         "[Your area is not saved yet, so it can't become one object with several parts. The "
                         "parts become separate objects with the same data.]")

    def test_small_parts_text(self):
        tr = lambda text: text  # noqa: E731
        self.assertEqual(model.small_parts_text(1, tr),
                         "1 small part (under 1 m\u00b2 or narrower than 10 cm) is removed.")
        self.assertEqual(model.small_parts_text(3, tr),
                         "3 small parts (under 1 m\u00b2 or narrower than 10 cm) are removed.")

    def test_area_text(self):
        tr = lambda text: text  # noqa: E731
        self.assertEqual(model.format_area(12.345, tr), "12.3 m\u00b2")
        self.assertEqual(model.format_area(12.345, tr, ","), "12,3 m\u00b2")
        self.assertEqual(model.format_area(0.04, tr, ","), "< 0,1 m\u00b2")

    def test_the_first_part_is_the_one_that_stays(self):
        tr = lambda text: text  # noqa: E731
        self.assertEqual(model.part_label(0, tr), "Part 1 (stays in the object)")
        self.assertEqual(model.part_label(2, tr), "Part 3")


class ExplanationTests(unittest.TestCase):
    EDITED = "UmeMap:Bostad"

    def _text(self, layer, action):
        return model.action_explanation(layer, action, lambda text: text, "Bostad", self.EDITED)

    def test_clip_mine_in_another_layer(self):
        layer = _layer("Fastigheter", "UmeMap:Fast")
        self.assertEqual(self._text(layer, model.ACTION_CLIP_MINE),
                         "Your area is reduced so that it ends at the border to Fastigheter. Fastigheter is not "
                         "changed.")

    def test_clip_mine_in_the_edited_layer(self):
        layer = _layer("Bostad", self.EDITED)
        self.assertEqual(self._text(layer, model.ACTION_CLIP_MINE),
                         "Your area is reduced so that it ends at the other areas in Bostad.")

    def test_clip_theirs_names_both_layers(self):
        layer = _layer("Fastigheter", "UmeMap:Fast")
        self.assertEqual(self._text(layer, model.ACTION_CLIP_THEIRS),
                         "Your area is kept whole. The areas in Fastigheter are reduced and must be saved before "
                         "Bostad.")

    def test_nothing_says_the_system_refuses(self):
        layer = _layer("Fastigheter", "UmeMap:Fast")
        self.assertEqual(self._text(layer, model.ACTION_NOTHING),
                         "The overlap remains, and the system will refuse to save.")

    def test_edited_layer_is_found_by_normalised_type_name(self):
        self.assertTrue(model.is_edited_layer(_layer("Bostad", "umemap:bostad"), self.EDITED))
        self.assertFalse(model.is_edited_layer(_layer("Fast", "UmeMap:Fast"), self.EDITED))
        self.assertFalse(model.is_edited_layer(_layer("Fast", ""), ""))

    def test_neighbour_step_carries_the_type_names_of_the_layer(self):
        overlap = model.Overlap("k", "C", "Fast", "UmeMap:Fast", "1", 1.0, SQUARE, writable=True,
                                type_names=["UmeMap:Fast", "UmeMap:FastVariant"])
        layers = model.affected_layers([overlap], [], SERVICE)
        plan = model.build_plan(layers, {layers[0].identity: model.ACTION_CLIP_THEIRS}, [overlap], "UmeMap:Bostad")
        self.assertEqual(plan.neighbours[0].type_names, ["UmeMap:Fast", "UmeMap:FastVariant"])

    def test_edited_layer_is_found_through_the_type_names_of_its_table(self):
        layer = model.AffectedLayer(title="Bostad", type_name="UmeMap:Bostad",
                                    type_names=["UmeMap:Bostad", "UmeMap:BostadVariant"])
        self.assertTrue(model.is_edited_layer(layer, "UmeMap:BostadVariant"))
        self.assertFalse(model.is_edited_layer(layer, "UmeMap:Annat"))
        self.assertNotIn(model.ACTION_CLIP_THEIRS, model.allowed_actions(
            model.AffectedLayer(title="Bostad", type_name="UmeMap:Bostad", writable=True,
                                type_names=["UmeMap:Bostad", "UmeMap:BostadVariant"]), "UmeMap:BostadVariant"))

    def test_own_layer_count_text(self):
        self.assertEqual(model.own_layer_count_text(1, lambda text: text), "1 other object in the same layer")
        self.assertEqual(model.own_layer_count_text(2, lambda text: text), "2 other objects in the same layer")


class ObjectCountTextTests(unittest.TestCase):
    def test_one_object_and_several(self):
        tr = lambda text: text
        self.assertEqual(model.object_count_text(1, tr), "1 object")
        self.assertEqual(model.object_count_text(2, tr), "2 objects")
        self.assertEqual(model.object_count_text(0, tr), "0 objects")

    def test_goes_through_the_translation_function(self):
        self.assertEqual(model.object_count_text(3, lambda text: {"{0} objects": "{0} objekt"}.get(text, text)),
                         "3 objekt")


class SummaryTests(unittest.TestCase):
    def test_description_says_what_happens_to_the_layer(self):
        park, torg = _layer("Park", "UmeMap:Park"), _layer("Torg", "UmeMap:Torg", True)
        tr = lambda text: text
        self.assertEqual(model.action_description(park, model.ACTION_CLIP_MINE, tr),
                         "Your area is clipped where it overlaps.")
        self.assertEqual(model.action_description(park, model.ACTION_CLIP_THEIRS, tr),
                         "The areas in the layer are clipped where they overlap your area. "
                         "The layer is added to the map.")
        self.assertEqual(model.action_description(torg, model.ACTION_CLIP_THEIRS, tr),
                         "The areas in the layer are clipped where they overlap your area.")
        self.assertEqual(model.action_description(torg, model.ACTION_NOTHING, tr), "Nothing is done.")

    def test_descriptions_go_through_the_translation_function(self):
        text = model.action_description(_layer("Park", "UmeMap:Park"), model.ACTION_CLIP_MINE, lambda t: "SV " + t)
        self.assertTrue(text.startswith("SV "))

    def test_note_names_the_clipped_layers_and_lists_the_save_order(self):
        park, torg, dolt = _layer("Park", "UmeMap:Park"), _layer("Torg", "UmeMap:Torg"), _layer("Dolt", "UmeMap:Dolt")
        choices = {park.identity: model.ACTION_CLIP_THEIRS, torg.identity: model.ACTION_CLIP_THEIRS,
                   dolt.identity: model.ACTION_NOTHING}
        note = model.save_notice([park, torg, dolt], choices, lambda text: text, "Bostad", "UmeMap:Bostad")
        self.assertEqual(note, 'The areas in Park, Torg will be clipped but not saved.<br>Save in this order:'
                               '<ol style="margin: 2px 0 0 0;"><li>Park</li><li>Torg</li><li>Bostad</li></ol>')

    def test_names_in_the_note_can_be_marked_up(self):
        park = _layer("Park", "UmeMap:Park")
        note = model.save_notice([park], {park.identity: model.ACTION_CLIP_THEIRS}, lambda text: text, "Bostad",
                                 "UmeMap:Bostad", emphasis=lambda name: f"<b>{name}</b>")
        self.assertEqual(note, 'The areas in <b>Park</b> will be clipped but not saved.<br>Save in this order:'
                               '<ol style="margin: 2px 0 0 0;"><li><b>Park</b></li><li><b>Bostad</b></li></ol>')

    def test_the_text_after_clipping_is_in_the_past_tense(self):
        note = model.save_order_text(["Park"], "Bostad", lambda text: text, done=True)
        self.assertTrue(note.startswith("The areas in Park are clipped but not saved.<br>"))

    def test_save_order_has_the_neighbours_first_and_the_edited_layer_last(self):
        self.assertEqual(model.save_order(["Park", "Torg"], "Bostad"), ["Park", "Torg", "Bostad"])

    def test_save_order_lists_the_edited_layer_once(self):
        self.assertEqual(model.save_order(["Park", "Bostad", "Park"], "Bostad"), ["Park", "Bostad"])

    def test_no_note_when_the_only_clipped_layer_is_the_edited_layer(self):
        self.assertEqual(model.save_order_text(["Bostad"], "Bostad", lambda text: text), "")

    def test_clipped_neighbour_titles_follow_the_order_of_the_layers(self):
        park, torg = _layer("Park", "UmeMap:Park"), _layer("Torg", "UmeMap:Torg")
        choices = {park.identity: model.ACTION_CLIP_THEIRS, torg.identity: model.ACTION_CLIP_THEIRS}
        self.assertEqual(model.clipped_neighbour_titles([torg, park], choices, "UmeMap:Bostad"), ["Torg", "Park"])

    def test_no_note_when_only_my_area_is_clipped(self):
        self.assertEqual(model.save_notice([_layer("Park", "UmeMap:Park")], {}, lambda text: text, "Bostad",
                                           "UmeMap:Bostad"), "")

    def test_a_choice_that_is_not_allowed_gives_no_note(self):
        edited = _layer("Bostad", "UmeMap:Bostad")
        choices = {edited.identity: model.ACTION_CLIP_THEIRS}
        self.assertEqual(model.save_notice([edited], choices, lambda text: text, "Bostad", "UmeMap:Bostad"), "")


class StillOverlapsTests(unittest.TestCase):
    def test_a_real_overlap_remains(self):
        self.assertTrue(model.still_overlaps(2.5, True))

    def test_a_tiny_shared_area_is_no_overlap(self):
        self.assertFalse(model.still_overlaps(model.OVERLAP_MIN_AREA / 2, True))

    def test_areas_that_only_touch_when_shrunk_are_no_overlap(self):
        self.assertFalse(model.still_overlaps(0.5, False))

    def test_the_area_limit_itself_still_counts(self):
        self.assertTrue(model.still_overlaps(model.OVERLAP_MIN_AREA, True))

    def test_what_could_not_be_measured_is_unknown_unless_the_other_part_rules_it_out(self):
        self.assertIsNone(model.still_overlaps(None, True))
        self.assertIsNone(model.still_overlaps(2.5, None))
        self.assertIsNone(model.still_overlaps(None, None))
        self.assertFalse(model.still_overlaps(None, False))
        self.assertFalse(model.still_overlaps(0.0, None))

    def test_thin_areas_that_vanish_when_shrunk_are_kept_if_they_share_area(self):
        # The caller passes None when a shrunk area is empty
        self.assertIsNone(model.still_overlaps(3.0, None))
        self.assertFalse(model.still_overlaps(model.OVERLAP_MIN_AREA / 2, None))

    def test_shrink_distance_follows_the_unit_of_the_crs(self):
        self.assertEqual(model.shrink_distance(False), model.OVERLAP_SHRINK_DISTANCE)
        self.assertAlmostEqual(model.shrink_distance(True) * model.METERS_PER_DEGREE, model.OVERLAP_SHRINK_DISTANCE)


class DropResolvedOverlapsTests(unittest.TestCase):
    def test_resolved_overlaps_are_dropped_and_unknown_ones_kept(self):
        resolved, remaining, unknown = _ov("Park", "UmeMap:Park", feature_id="1"), \
            _ov("Park", "UmeMap:Park", feature_id="2"), _ov("Park", "UmeMap:Park", feature_id="3")
        verdicts = {"1": False, "2": True, "3": None}
        kept = model.drop_resolved_overlaps([resolved, remaining, unknown],
                                            lambda overlap: verdicts[overlap.overlapping_feature_id])
        self.assertEqual(kept, [remaining, unknown])

    def test_nothing_is_dropped_when_nothing_can_be_judged(self):
        overlaps = [_ov("Park", "UmeMap:Park")]
        self.assertEqual(model.drop_resolved_overlaps(overlaps, lambda overlap: None), overlaps)


class PolygonalGeometryTests(unittest.TestCase):
    def test_polygon_and_multipolygon_are_kept(self):
        self.assertEqual(model.polygonal_geometry(SQUARE), SQUARE)
        multi = {"type": "MultiPolygon", "coordinates": [SQUARE["coordinates"], SQUARE["coordinates"]]}
        self.assertEqual(model.polygonal_geometry(multi), multi)

    def test_lines_and_points_are_skipped(self):
        self.assertIsNone(model.polygonal_geometry({"type": "LineString", "coordinates": [[0, 0], [1, 1]]}))
        self.assertIsNone(model.polygonal_geometry({"type": "Point", "coordinates": [0, 0]}))
        self.assertIsNone(model.polygonal_geometry({"type": "MultiPoint", "coordinates": [[0, 0]]}))

    def test_geometry_collection_gives_its_polygon_parts_only(self):
        collection = {"type": "GeometryCollection", "geometries": [
            {"type": "LineString", "coordinates": [[0, 0], [1, 1]]}, SQUARE]}
        self.assertEqual(model.polygonal_geometry(collection), SQUARE)

    def test_several_polygon_parts_become_one_multipolygon(self):
        collection = {"type": "GeometryCollection", "geometries": [
            SQUARE, {"type": "MultiPolygon", "coordinates": [SQUARE["coordinates"]]}]}
        result = model.polygonal_geometry(collection)
        self.assertEqual(result["type"], "MultiPolygon")
        self.assertEqual(len(result["coordinates"]), 2)

    def test_nothing_or_empty_gives_none(self):
        self.assertIsNone(model.polygonal_geometry(None))
        self.assertIsNone(model.polygonal_geometry({"type": "Polygon", "coordinates": []}))
        self.assertIsNone(model.polygonal_geometry({"type": "GeometryCollection", "geometries": []}))


class PaddedExtentTests(unittest.TestCase):
    def test_margin_is_added_on_each_side(self):
        self.assertEqual(model.padded_extent(0, 0, 100, 40, margin=0.25), (-25.0, -25.0, 125.0, 65.0))

    def test_point_like_extent_gets_a_minimum_size(self):
        min_x, min_y, max_x, max_y = model.padded_extent(10, 10, 10, 10)
        self.assertGreaterEqual(max_x - min_x, model.MIN_EXTENT_SIZE)
        self.assertGreaterEqual(max_y - min_y, model.MIN_EXTENT_SIZE)
        self.assertEqual((min_x + max_x) / 2, 10)

    def test_minimum_size_can_be_set_for_degrees(self):
        min_x, _, max_x, _ = model.padded_extent(17.3, 63.8, 17.3, 63.8, min_size=model.MIN_EXTENT_SIZE_DEGREES)
        self.assertLess(max_x - min_x, 0.001)
        self.assertGreaterEqual(max_x - min_x, model.MIN_EXTENT_SIZE_DEGREES)


def _overlap(key="new:-1", type_name="UmeMap:Fastigheter", feature_id="42", area=2.5):
    return model.Overlap(key, "FAST", "Fastigheter", type_name, feature_id, area)


class PendingEditsTests(unittest.TestCase):
    def test_one_action_gives_one_batch_with_added_and_changed_apart(self):
        pending = model.PendingEdits()
        pending.feature_added(-1)
        pending.geometry_changed(7)
        pending.geometry_changed(9)
        self.assertEqual(pending.take(), ([-1], [7, 9]))

    def test_take_starts_over(self):
        pending = model.PendingEdits()
        pending.geometry_changed(7)
        pending.take()
        self.assertTrue(pending.is_empty())
        self.assertEqual(pending.take(), ([], []))

    def test_same_feature_changed_twice_is_sent_once(self):
        pending = model.PendingEdits()
        pending.geometry_changed(7)
        pending.geometry_changed(7)
        self.assertEqual(pending.take(), ([], [7]))

    def test_new_feature_stays_new_when_its_geometry_changes(self):
        pending = model.PendingEdits()
        pending.feature_added(-2)
        pending.geometry_changed(-2)
        self.assertEqual(pending.take(), ([-2], []))

    def test_negative_id_is_new_even_if_never_added_in_this_batch(self):
        pending = model.PendingEdits()
        pending.geometry_changed(-3)
        self.assertEqual(pending.take(), ([-3], []))

    def test_deleted_feature_is_not_sent(self):
        pending = model.PendingEdits()
        pending.feature_added(-1)
        pending.geometry_changed(7)
        pending.feature_deleted(-1)
        pending.feature_deleted(7)
        self.assertTrue(pending.is_empty())


class SeenResultsTests(unittest.TestCase):
    def test_first_answer_is_new_and_same_answer_is_not(self):
        seen = model.SeenResults()
        self.assertTrue(seen.is_new("L", [_overlap()]))
        self.assertFalse(seen.is_new("L", [_overlap()]))

    def test_order_does_not_matter(self):
        seen = model.SeenResults()
        first, second = _overlap(feature_id="1"), _overlap(feature_id="2")
        self.assertTrue(seen.is_new("L", [first, second]))
        self.assertFalse(seen.is_new("L", [second, first]))

    def test_changed_answer_is_new(self):
        seen = model.SeenResults()
        seen.is_new("L", [_overlap(area=2.5)])
        self.assertTrue(seen.is_new("L", [_overlap(area=3.5)]))
        self.assertTrue(seen.is_new("L", [_overlap(feature_id="43", area=3.5)]))

    def test_another_hidden_layer_is_a_new_answer(self):
        seen = model.SeenResults()
        hidden = model.Overlap("k", "", "Hemligt A", "", "", 0.0)
        other = model.Overlap("k", "", "Hemligt B", "", "", 0.0)
        self.assertTrue(seen.is_new("L", [hidden]))
        self.assertTrue(seen.is_new("L", [other]))

    def test_tiny_area_difference_is_the_same_answer(self):
        seen = model.SeenResults()
        seen.is_new("L", [_overlap(area=2.5)])
        self.assertFalse(seen.is_new("L", [_overlap(area=2.5000001)]))

    def test_empty_answer_is_never_shown_and_resets_the_memory(self):
        seen = model.SeenResults()
        self.assertFalse(seen.is_new("L", []))
        seen.is_new("L", [_overlap()])
        self.assertFalse(seen.is_new("L", []))
        self.assertTrue(seen.is_new("L", [_overlap()]))

    def test_layers_are_remembered_apart_and_can_be_forgotten(self):
        seen = model.SeenResults()
        seen.is_new("A", [_overlap()])
        self.assertTrue(seen.is_new("B", [_overlap()]))
        seen.forget("A")
        self.assertTrue(seen.is_new("A", [_overlap()]))


def _entry(key, fid, feature_id=None):
    return model.SnapshotEntry(key=key, feature_id=feature_id, geometry=SQUARE, fid=fid)


class MergeEntriesTests(unittest.TestCase):
    def test_earlier_entries_that_are_alive_are_kept_before_the_new_ones(self):
        merged = model.merge_entries([_entry("new:-1", -1)], [_entry("100", 7, "100")], alive_fids=[-1, 7])
        self.assertEqual([entry.key for entry in merged], ["new:-1", "100"])

    def test_same_key_is_replaced_by_the_later_entry(self):
        later = _entry("100", 7, "100")
        merged = model.merge_entries([_entry("100", 7, "100")], [later], alive_fids=[7])
        self.assertEqual(merged, [later])

    def test_deleted_or_undone_features_are_dropped(self):
        merged = model.merge_entries([_entry("new:-1", -1), _entry("100", 7, "100")], [], alive_fids=[7])
        self.assertEqual([entry.key for entry in merged], ["100"])


class RequestSequenceTests(unittest.TestCase):
    def test_only_the_latest_request_is_current(self):
        sequence = model.RequestSequence()
        first = sequence.next("L")
        second = sequence.next("L")
        self.assertFalse(sequence.is_current("L", first))
        self.assertTrue(sequence.is_current("L", second))

    def test_layers_are_numbered_apart(self):
        sequence = model.RequestSequence()
        token = sequence.next("A")
        sequence.next("B")
        self.assertTrue(sequence.is_current("A", token))

    def test_invalidate_makes_every_request_outdated(self):
        sequence = model.RequestSequence()
        token = sequence.next("L")
        sequence.invalidate("L")
        self.assertFalse(sequence.is_current("L", token))

    def test_unknown_layer_has_no_current_request(self):
        self.assertFalse(model.RequestSequence().is_current("L", 1))


class BackoffTests(unittest.TestCase):
    def test_nothing_is_blocked_at_first(self):
        self.assertFalse(model.Backoff(30).blocked("host", 0.0))

    def test_failure_blocks_the_host_for_the_given_time(self):
        backoff = model.Backoff(30)
        self.assertTrue(backoff.record_failure("host", 100.0))
        self.assertTrue(backoff.blocked("host", 129.9))
        self.assertFalse(backoff.blocked("host", 130.0))
        self.assertFalse(backoff.blocked("other", 110.0))

    def test_failure_during_a_pause_is_not_reported_again(self):
        backoff = model.Backoff(30)
        self.assertTrue(backoff.record_failure("host", 0.0))
        self.assertFalse(backoff.record_failure("host", 10.0))
        self.assertTrue(backoff.record_failure("host", 31.0))

    def test_success_lifts_the_pause(self):
        backoff = model.Backoff(30)
        backoff.record_failure("host", 0.0)
        backoff.record_success("host")
        self.assertFalse(backoff.blocked("host", 1.0))

    def test_remaining_time_of_a_pause(self):
        backoff = model.Backoff(30)
        self.assertEqual(backoff.remaining("host", 0.0), 0.0)
        backoff.record_failure("host", 100.0)
        self.assertEqual(backoff.remaining("host", 110.0), 20.0)
        self.assertEqual(backoff.remaining("host", 140.0), 0.0)
        self.assertEqual(backoff.remaining("other", 110.0), 0.0)

    def test_host_of_url(self):
        self.assertEqual(model.host_of("https://Host.Example:8443/umemap.api/wfs"), "host.example:8443")


class RequestGroupTests(unittest.TestCase):
    @staticmethod
    def _entries(count):
        return [model.SnapshotEntry(key=str(index), feature_id=str(index), geometry=SQUARE) for index in range(count)]

    def test_up_to_the_limit_is_one_group(self):
        self.assertEqual([len(group) for group in model.split_entries(self._entries(100))], [100])
        self.assertEqual(model.MAX_FEATURES_PER_REQUEST, 100)

    def test_more_than_the_limit_is_split_in_order(self):
        groups = model.split_entries(self._entries(250))
        self.assertEqual([len(group) for group in groups], [100, 100, 50])
        self.assertEqual([entry.key for group in groups for entry in group], [str(index) for index in range(250)])

    def test_no_entries_is_one_empty_group(self):
        self.assertEqual(model.split_entries([]), [[]])

    def test_every_group_carries_all_deleted_ids(self):
        deleted = ["7", "9"]
        for group in model.split_entries(self._entries(150)):
            body = json.loads(model.build_request_body(group, deleted).decode("utf-8"))
            self.assertEqual(body["deletedFeatureIds"], deleted)


class FailureTests(unittest.TestCase):
    def test_network_error_timeout_and_server_errors_pause(self):
        for status in (0, 500, 502, 503, 504):
            self.assertEqual(model.OverlapFailure(status, "x").kind, model.FAILURE_PAUSE, status)

    def test_unusable_answer_pauses(self):
        self.assertEqual(model.OverlapFailure(200, "not a FeatureCollection").kind, model.FAILURE_PAUSE)

    def test_not_logged_in_and_not_allowed_do_not_pause(self):
        self.assertEqual(model.OverlapFailure(401, "x").kind, model.FAILURE_AUTH)
        self.assertEqual(model.OverlapFailure(403, "x").kind, model.FAILURE_AUTH)

    def test_other_client_errors_do_not_pause(self):
        for status in (400, 404, 413, 422):
            self.assertEqual(model.OverlapFailure(status, "x").kind, model.FAILURE_REJECTED, status)

    def test_server_error_text_is_read(self):
        failure = model.failure_from_response(400, '{"error": "Too many features"}'.encode("utf-8"), "HTTP 400")
        self.assertEqual((failure.status, failure.reason, failure.server_message),
                         (400, "HTTP 400", "Too many features"))

    def test_missing_or_unreadable_error_text_is_empty(self):
        for content in (b"", b"<html>Bad request</html>", b"[]", b'{"error": 5}', b'{"other": "x"}', b"\xff\xfe"):
            self.assertEqual(model.failure_from_response(400, content, "HTTP 400").server_message, "", content)


class OverlapStoreTests(unittest.TestCase):
    def test_answer_for_one_object_does_not_replace_another(self):
        store = model.OverlapStore()
        store.update("L", [("new:-1", -1)], [_overlap(key="new:-1")])
        store.update("L", [("new:-2", -2)], [])
        self.assertEqual([overlap.key for overlap in store.overlaps("L")], ["new:-1"])

    def test_checked_objects_are_listed_also_when_they_have_no_overlaps(self):
        store = model.OverlapStore()
        store.update("L", [("new:-1", -1), ("100", 7)], [_overlap(key="100")])
        self.assertEqual(sorted(store.fids("L")), [-1, 7])
        self.assertEqual(store.fids("other"), [])

    def test_new_answer_for_the_same_object_replaces_its_old_one(self):
        store = model.OverlapStore()
        store.update("L", [("100", 7)], [_overlap(key="100", feature_id="1"), _overlap(key="100", feature_id="2")])
        store.update("L", [("100", 7)], [_overlap(key="100", feature_id="3")])
        self.assertEqual([overlap.overlapping_feature_id for overlap in store.overlaps("L")], ["3"])

    def test_union_of_objects(self):
        store = model.OverlapStore()
        store.update("L", [("a", -1), ("b", -2)], [_overlap(key="a"), _overlap(key="b")])
        self.assertEqual(len(store.overlaps("L")), 2)

    def test_clipping_against_one_layer_leaves_the_overlaps_with_the_others(self):
        store = model.OverlapStore()
        neighbour_b = "UmeMap:B"
        neighbour_c = "UmeMap:C"
        store.update("L", [("a", 7)],
                     [_overlap(key="a", type_name=neighbour_b), _overlap(key="a", type_name=neighbour_c)])
        store.remove_overlaps("L", ["a"], [model.layer_identity(neighbour_c, "Fastigheter")])
        self.assertEqual([overlap.type_name for overlap in store.overlaps("L")], [neighbour_b])
        self.assertEqual(store.fids("L"), [7])

    def test_clipping_only_changes_the_given_objects(self):
        store = model.OverlapStore()
        store.update("L", [("a", 7), ("b", 8)], [_overlap(key="a"), _overlap(key="b")])
        store.remove_overlaps("L", ["a"], [model.layer_identity("UmeMap:Fastigheter", "Fastigheter")])
        self.assertEqual([overlap.key for overlap in store.overlaps("L")], ["b"])
        self.assertEqual([key for key, _, _ in store.objects("L")], ["b"])

    def test_clipping_an_unknown_object_or_layer_changes_nothing(self):
        store = model.OverlapStore()
        store.update("L", [("a", 7)], [_overlap(key="a")])
        store.remove_overlaps("L", ["zzz"], ["title:x"])
        store.remove_overlaps("other", ["a"], ["title:x"])
        self.assertEqual(len(store.overlaps("L")), 1)

    def test_layers_with_overlaps(self):
        store = model.OverlapStore()
        store.update("L1", [("a", 7)], [_overlap(key="a")])
        store.update("L2", [("b", 8)], [])
        store.update("L3", [("c", 9)], [_overlap(key="c")])
        self.assertEqual(store.layer_ids_with_overlaps(), ["L1", "L3"])
        store.clear("L1")
        self.assertEqual(store.layer_ids_with_overlaps(), ["L3"])
        store.retain("L3", [])
        self.assertEqual(store.layer_ids_with_overlaps(), [])

    def test_deleted_or_undone_object_is_dropped(self):
        store = model.OverlapStore()
        store.update("L", [("a", -1), ("b", 7)], [_overlap(key="a"), _overlap(key="b")])
        self.assertTrue(store.retain("L", [7]))
        self.assertEqual([overlap.key for overlap in store.overlaps("L")], ["b"])
        self.assertFalse(store.retain("L", [7]))
        self.assertTrue(store.retain("L", []))
        self.assertEqual(store.overlaps("L"), [])

    def test_retain_reports_no_change_for_objects_without_overlaps(self):
        store = model.OverlapStore()
        store.update("L", [("a", -1)], [])
        self.assertFalse(store.retain("L", []))

    def test_layers_are_kept_apart_and_can_be_cleared(self):
        store = model.OverlapStore()
        store.update("A", [("a", -1)], [_overlap(key="a")])
        store.update("B", [("b", -1)], [_overlap(key="b")])
        store.clear("A")
        self.assertEqual(store.overlaps("A"), [])
        self.assertEqual(len(store.overlaps("B")), 1)

    def test_same_total_set_is_not_shown_again(self):
        store, seen = model.OverlapStore(), model.SeenResults()
        store.update("L", [("a", -1)], [_overlap(key="a")])
        self.assertTrue(seen.is_new("L", store.overlaps("L")))
        store.update("L", [("b", -2)], [])
        self.assertFalse(seen.is_new("L", store.overlaps("L")))
        store.update("L", [("b", -2)], [_overlap(key="b")])
        self.assertTrue(seen.is_new("L", store.overlaps("L")))


class LayerPlacementTests(unittest.TestCase):
    ORDER = ["top", "edited", "other", None, "last"]

    def test_overlap_layer_goes_directly_above_the_edited_layer(self):
        self.assertEqual(model.index_above(self.ORDER, "edited"), 1)
        self.assertEqual(model.index_above(self.ORDER, "top"), 0)

    def test_added_layers_go_directly_below_the_edited_layer(self):
        self.assertEqual(model.index_below(self.ORDER, "edited"), 2)
        self.assertEqual(model.index_below(self.ORDER, "last"), 5)

    def test_offset_keeps_the_order_of_several_added_layers(self):
        self.assertEqual([model.index_below(self.ORDER, "edited", offset) for offset in range(3)], [2, 3, 4])

    def test_inserting_in_order_leaves_the_layers_in_the_dialog_order_below_the_edited_layer(self):
        order = list(self.ORDER)
        for offset, name in enumerate(["a", "b", "c"]):
            order.insert(model.index_below(order, "edited", offset), name)
        self.assertEqual(order[:6], ["top", "edited", "a", "b", "c", "other"])

    def test_overlap_layer_above_does_not_move_the_insert_point_below(self):
        order = list(self.ORDER)
        order.insert(model.index_above(order, "edited"), "overlaps")
        self.assertEqual(order[order.index("edited") + 1], "other")
        order.insert(model.index_below(order, "edited"), "added")
        self.assertEqual(order[order.index("overlaps") + 1:order.index("overlaps") + 3], ["edited", "added"])

    def test_edited_layer_not_in_the_group_gives_no_index(self):
        self.assertIsNone(model.index_above(self.ORDER, "missing"))
        self.assertIsNone(model.index_below(self.ORDER, "missing", 2))
        self.assertIsNone(model.index_below([], "edited"))


if __name__ == "__main__":
    unittest.main()
