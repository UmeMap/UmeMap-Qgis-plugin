# -*- coding: utf-8 -*-
"""Tests of sending a check in groups, with the single request mocked; skipped where QGIS is not installed."""

import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir, os.pardir)))

try:
    from qgis.core import QgsApplication
except ImportError:  # pragma: no cover - QGIS is not installed
    QgsApplication = None

if QgsApplication is not None:
    from UmeMap.features.overlap_viewer import overlap_client as module
    from UmeMap.features.overlap_viewer.overlap_model import Overlap, OverlapFailure

_APP = None


def setUpModule():
    global _APP
    if QgsApplication is not None and QgsApplication.instance() is None:
        _APP = QgsApplication([], False)
        _APP.initQgis()


class FakeRequest:
    """Stands in for OverlapRequest: remembers its body and callback, answers when the test says so."""
    created = []

    def __init__(self, url, body, headers, on_done, timeout_seconds=15):
        self.body = body
        self.on_done = on_done
        self.aborted = False
        FakeRequest.created.append(self)

    def abort(self):
        self.aborted = True


def _overlap(key):
    return Overlap(key, "FAST", "Fastigheter", "UmeMap:Fastigheter", "42", 1.0)


@unittest.skipIf(QgsApplication is None, "QGIS is not installed")
class OverlapRequestGroupTests(unittest.TestCase):
    def setUp(self):
        FakeRequest.created = []
        patcher = mock.patch.object(module, "OverlapRequest", FakeRequest)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.results = []

    def _start(self, bodies):
        return module.OverlapRequestGroup("https://host/wfs", bodies, {}, lambda *args: self.results.append(args))

    def test_groups_are_sent_one_after_the_other(self):
        self._start([b"1", b"2", b"3"])
        self.assertEqual([request.body for request in FakeRequest.created], [b"1"])
        FakeRequest.created[0].on_done([], None)
        self.assertEqual([request.body for request in FakeRequest.created], [b"1", b"2"])
        FakeRequest.created[1].on_done([], None)
        self.assertEqual([request.body for request in FakeRequest.created], [b"1", b"2", b"3"])

    def test_answers_are_collected_in_order_and_given_once(self):
        self._start([b"1", b"2"])
        FakeRequest.created[0].on_done([_overlap("a")], None)
        self.assertEqual(self.results, [])
        FakeRequest.created[1].on_done([_overlap("b"), _overlap("c")], None)
        self.assertEqual(len(self.results), 1)
        overlaps, failure = self.results[0]
        self.assertEqual([overlap.key for overlap in overlaps], ["a", "b", "c"])
        self.assertIsNone(failure)

    def test_first_failure_ends_the_check_and_sends_no_more(self):
        self._start([b"1", b"2", b"3"])
        FakeRequest.created[0].on_done([_overlap("a")], None)
        failure = OverlapFailure(500, "HTTP 500")
        FakeRequest.created[1].on_done([], failure)
        self.assertEqual(self.results, [([], failure)])
        self.assertEqual(len(FakeRequest.created), 2)

    def test_abort_cancels_the_request_in_flight_and_stops_the_callbacks(self):
        group = self._start([b"1", b"2"])
        request = FakeRequest.created[0]
        group.abort()
        self.assertTrue(request.aborted)
        request.on_done([_overlap("a")], None)
        self.assertEqual(self.results, [])
        self.assertEqual(len(FakeRequest.created), 1)


if __name__ == "__main__":
    unittest.main()
