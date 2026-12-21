# -*- coding: utf-8 -*-
"""
Overlap Client - Sends the GetOverlaps request to the UmeMap server without blocking QGIS.

The request goes through QgsNetworkAccessManager like the plugin's other requests, with the
headers of the layer's authentication configuration. Redirects are followed here so the method,
body and headers are kept, as in core.http_client. Unlike http_client the request is not waited
for: the callback runs from the event loop when the answer arrives, or when the request was
aborted after a timeout.
"""

from typing import Callable, Dict, List, Optional, Sequence

from qgis.core import Qgis, QgsNetworkAccessManager, QgsVectorLayer
from qgis.PyQt.QtCore import QTimer, QUrl
from qgis.PyQt.QtNetwork import QNetworkReply, QNetworkRequest

from ...core.auth_manager import AuthManager
from ...core.http_client import MAX_REDIRECTS, REDIRECT_STATUS_CODES, HttpResponse
from ...ui.utils import log
from .overlap_model import (
    REQUEST_TIMEOUT_SECONDS, Overlap, OverlapFailure, OverlapResponseError, SnapshotEntry, build_overlaps_url,
    build_request_body, failure_from_response, parse_overlap_response, split_entries,
)

DoneCallback = Callable[[List[Overlap], Optional[OverlapFailure]], None]


class OverlapRequest:
    """One GetOverlaps request in flight."""

    def __init__(self, url: str, body: bytes, headers: Dict[str, str], on_done: DoneCallback,
                 timeout_seconds: int = REQUEST_TIMEOUT_SECONDS):
        """
        :param url: Request URL
        :param body: JSON body
        :param headers: HTTP headers, e.g. from AuthManager.get_headers_from_layer
        :param on_done: Called once with (overlaps, None) or ([], failure), unless the request is aborted
        :param timeout_seconds: The request is aborted if it has not finished by then
        """
        self._body = body
        self._headers = dict(headers, **{"Content-Type": "application/json"})
        self._on_done = on_done
        self._reply: Optional[QNetworkReply] = None
        self._redirects = 0
        self._finished = False
        self._timed_out = False

        self._timer = QTimer()
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_timeout)
        self._timer.start(timeout_seconds * 1000)

        self._send("POST", QUrl(url), body)

    def abort(self) -> None:
        """Cancel the request; the callback is not called."""
        self._finished = True
        self._timer.stop()
        if self._reply is not None:
            reply, self._reply = self._reply, None
            reply.abort()
            reply.deleteLater()

    def _send(self, method: str, url: QUrl, data: Optional[bytes]) -> None:
        request = QNetworkRequest(url)
        for name, value in self._headers.items():
            request.setRawHeader(str(name).encode("utf-8"), str(value).encode("utf-8"))
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
        request.setAttribute(QNetworkRequest.Attribute.CacheLoadControlAttribute,
                             QNetworkRequest.CacheLoadControl.AlwaysNetwork)

        nam = QgsNetworkAccessManager.instance()
        reply = nam.post(request, data or b"") if method == "POST" else nam.get(request)
        self._reply = reply
        reply.finished.connect(lambda: self._on_reply_finished(reply))

    def _on_timeout(self) -> None:
        if self._reply is not None and not self._finished:
            self._timed_out = True
            self._reply.abort()

    def _on_reply_finished(self, reply: QNetworkReply) -> None:
        if self._finished or reply is not self._reply:
            reply.deleteLater()
            return

        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        status_code = int(status) if status else 0
        location = reply.rawHeader(b"Location").data().decode("utf-8", errors="ignore")

        if status_code in REDIRECT_STATUS_CODES and location and self._redirects < MAX_REDIRECTS:
            self._redirects += 1
            target = reply.url().resolved(QUrl(location))
            reply.deleteLater()
            if status_code == 303:
                self._send("GET", target, None)
            else:
                self._send("POST", target, self._body)
            return

        response = HttpResponse(
            status_code=status_code,
            content=bytes(reply.readAll()),
            error="" if status_code else reply.errorString(),
            timed_out=self._timed_out and not status_code,
        )
        reply.deleteLater()
        self._reply = None
        self._finished = True
        self._timer.stop()
        self._on_done(*_read_response(response))


class OverlapRequestGroup:
    """
    The requests that check one set of geometries, in groups the server accepts.

    The groups are sent one after the other, so each has its own time to answer. The callback runs once, when
    every group has been answered, with all the overlaps; or as soon as one group fails, with that failure.
    """

    def __init__(self, url: str, groups: List[bytes], headers: Dict[str, str], on_done: DoneCallback):
        """
        :param url: Request URL
        :param groups: JSON body of each group
        :param headers: HTTP headers, e.g. from AuthManager.get_headers_from_layer
        :param on_done: Called once with (all overlaps, None) or ([], failure), unless the requests are aborted
        """
        self._url = url
        self._bodies = list(groups)
        self._headers = headers
        self._on_done = on_done
        self._answers: List[List[Overlap]] = []
        self._finished = False
        self._request: Optional[OverlapRequest] = None
        self._send_next()

    def abort(self) -> None:
        """Cancel the request in flight and the groups not sent; the callback is not called."""
        self._finished = True
        request, self._request = self._request, None
        if request is not None:
            request.abort()

    def _send_next(self) -> None:
        self._request = OverlapRequest(self._url, self._bodies[len(self._answers)], self._headers, self._on_group_done)

    def _on_group_done(self, overlaps: List[Overlap], failure: Optional[OverlapFailure]) -> None:
        if self._finished:
            return
        self._request = None
        if failure is not None:
            self._finished = True
            self._on_done([], failure)
            return
        self._answers.append(overlaps)
        if len(self._answers) < len(self._bodies):
            self._send_next()
            return
        self._finished = True
        self._on_done([overlap for answer in self._answers for overlap in answer], None)


def start_overlap_request(layer: QgsVectorLayer, wfs_url: str, type_name: str, entries: List[SnapshotEntry],
                          on_done: DoneCallback, deleted_feature_ids: Sequence[str] = ()) -> OverlapRequestGroup:
    """
    Ask the server where the geometries overlap objects in related layers.

    :param layer: The edited layer, whose authentication configuration is used
    :param wfs_url: WFS service URL of the layer
    :param type_name: WFS type name of the layer
    :param entries: Geometries to check
    :param on_done: Called with (overlaps, None) on success, ([], failure) if a request failed
    :param deleted_feature_ids: Primary keys of all objects deleted in the edit buffer, which the server leaves out;
        every group of at most MAX_FEATURES_PER_REQUEST geometries carries all of them
    :return: The requests, which can be aborted
    """
    bodies = [build_request_body(group, deleted_feature_ids) for group in split_entries(entries)]
    return OverlapRequestGroup(
        build_overlaps_url(wfs_url, type_name), bodies, AuthManager.get_headers_from_layer(layer), on_done)


def _read_response(response: HttpResponse):
    if response.status_code != 200:
        return [], failure_from_response(response.status_code, response.content, response.describe_error())
    try:
        return parse_overlap_response(response.content), None
    except OverlapResponseError as error:
        log(f"GetOverlaps returned an unusable answer: {error}", Qgis.MessageLevel.Warning)
        return [], OverlapFailure(response.status_code, str(error))
