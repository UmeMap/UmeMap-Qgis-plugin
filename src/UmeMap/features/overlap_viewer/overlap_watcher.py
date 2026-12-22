# -*- coding: utf-8 -*-
"""
Overlap Watcher - Shows where an edited area overlaps objects in related layers, before saving.

The server refuses to save a geometry that overlaps objects in related layers. When the user has
drawn an area or changed a geometry in a UmeMap layer, the watcher asks the server (GetOverlaps)
for the overlaps. If there are any, the overlap areas are drawn in a temporary layer directly above
the edited layer and a dialog steps through what to do: which layers are involved (and adding the
missing ones directly below the edited layer), what to do per layer (clip the edited area, clip the
areas in the neighbour layer, or nothing) and a summary. The dialog can be opened again from a
toolbar action and from the context menu of the overlap layer.

Clipping a neighbour layer leaves it in edit mode with unsaved changes. The server still sees its
saved areas, so overlaps with objects that are already clipped there are left out of the answers.

Edits are collected per user action: editCommandEnded makes the check run at once, and a short
debounce covers edits made outside an edit command. A user action is one request, with only the
geometries that action added or changed. The request does not block QGIS: the answer is handled
when it arrives, and is dropped if the layer has been edited, saved or removed in the meantime.

The overlaps are kept per edited object, so an answer for one object does not replace another's.
They are dropped when the object is deleted or the edit is undone, and the overlap layer and the
dialog go away when no object overlaps anything or the layer stops being edited. Saving itself is
not watched: the edit signals a commit gives rise to are ignored.
"""

import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Set

from qgis.core import Qgis, QgsDataSourceUri, QgsMapLayer, QgsProject, QgsVectorLayer
from qgis.PyQt.QtCore import QEventLoop, QTimer
from qgis.PyQt.QtWidgets import QAction, QApplication

from ...core.wfs_utils import parse_wfs_data_source
from ...ui.utils import log
from .affected_layers_dialog import AffectedLayersDialog
from .overlap_client import OverlapRequestGroup, start_overlap_request
from .overlap_clip_neighbours import NeighbourReport, clip_neighbours, drop_clipped_overlaps
from .overlap_layer import OverlapLayer
from .overlap_model import (
    FAILURE_AUTH, FAILURE_PAUSE, MAX_FAILED_ROUNDS, SPLIT_OWN, Backoff, NeighbourStep, Overlap, OverlapFailure,
    OverlapStore, PendingEdits, RequestSequence, SeenResults, SnapshotEntry, SplitItem, affected_layers,
    apply_part_sources, build_plan, filter_objects, host_of, merge_entries, plan_trim,
)
from .overlap_trim import TrimReport, preview_parts, trim_overlaps
from .project_layers import find_writable_wfs_layer, project_wfs_layers
from .snapshot import build_entries, deleted_fids, deleted_object_ids, unsaved_fids

DEBOUNCE_MILLISECONDS = 400


@dataclass
class _WatchedLayer:
    """Connections, collected edits and the request in flight of one layer."""
    connections: List[tuple] = field(default_factory=list)
    pending: PendingEdits = field(default_factory=PendingEdits)
    timer: Optional[QTimer] = None
    committing: bool = False
    request: Optional[OverlapRequestGroup] = None
    in_flight: List[SnapshotEntry] = field(default_factory=list)
    deleted_known: Dict[int, str] = field(default_factory=dict)  # deleted feature id to primary key
    deleted_sent: Set[int] = field(default_factory=set)  # deleted feature ids the latest request was built with
    failed_rounds: int = 0  # checks in a row that were paused, until one gets an answer


class OverlapWatcher:
    """Looks up and shows overlaps when a geometry in a UmeMap layer is drawn or changed."""

    def __init__(self, iface, is_umemap_layer: Callable[[QgsMapLayer], bool], tr: Callable[[str], str]):
        """
        :param iface: QGIS interface
        :param is_umemap_layer: Tells whether a layer comes from a UmeMap server
        :param tr: Translation function
        """
        self._iface = iface
        self._is_umemap_layer = is_umemap_layer
        self._tr = tr
        self._watched: Dict[str, _WatchedLayer] = {}
        self._store = OverlapStore()
        self._seen = SeenResults()
        self._sequence = RequestSequence()
        self._backoff = Backoff()
        self._overlap_layer = OverlapLayer(iface, tr("Overlaps"), on_created=self._register_layer_action)
        self._suppressed: Set[str] = set()
        self._availability_callback: Optional[Callable[[bool], None]] = None
        self._layer_action: Optional[QAction] = None
        self._dialog: Optional[AffectedLayersDialog] = None
        self._view_layer_id: Optional[str] = None
        # Neighbour layer id to (primary key to feature id) of the objects clipped in its edit buffer
        self._clipped: Dict[str, Dict[str, int]] = {}
        # Layer id to (feature id of a new part to the primary key of the object it was cut from)
        self._part_sources: Dict[str, Dict[int, str]] = {}
        # Edited layers whose answers had overlaps left out because a neighbour layer was clipped
        self._filtered: Set[str] = set()
        # Reasons (HTTP status) the user was told about, until the next answer that works
        self._notified: Set[int] = set()

    def register_existing_layers(self) -> None:
        """Watch the layers that are already in the project."""
        for layer in QgsProject.instance().mapLayers().values():
            self.register_layer(layer)

    def register_layer(self, layer: QgsMapLayer) -> None:
        """Watch a layer for drawn and changed geometries if it is a WFS layer."""
        if not isinstance(layer, QgsVectorLayer) or layer.id() in self._watched:
            return

        wfs_url, type_name = parse_wfs_data_source(layer)
        if not wfs_url or not type_name or type_name.startswith("CodeList_"):
            return

        layer_id = layer.id()
        watched = _WatchedLayer()
        watched.timer = QTimer()
        watched.timer.setSingleShot(True)
        watched.timer.timeout.connect(lambda: self._check(layer_id))

        connections = [
            (layer.featureAdded, lambda fid: self._on_edit(layer_id, "added", fid)),
            (layer.geometryChanged, lambda fid, _geometry: self._on_edit(layer_id, "changed", fid)),
            (layer.featureDeleted, lambda fid: self._on_edit(layer_id, "deleted", fid)),
            (layer.editCommandStarted, lambda *_: self._on_command_started(layer_id)),
            (layer.editCommandEnded, lambda: self._on_command_ended(layer_id)),
            (layer.undoStack().indexChanged, lambda *_: self._on_undo_stack_changed(layer_id)),
            (layer.beforeCommitChanges, lambda *_: self._on_commit_starting(layer_id)),
            (layer.afterCommitChanges, lambda *_: self._on_commit_succeeded(layer_id)),
            (layer.editingStopped, lambda: self._on_editing_stopped(layer_id)),
            (layer.willBeDeleted, lambda: self.unregister_layer(layer_id)),
        ]
        for signal, slot in connections:
            signal.connect(slot)
        watched.connections = connections
        self._watched[layer_id] = watched

    def unregister_layer(self, layer_id: str) -> None:
        """Stop watching a layer."""
        watched = self._watched.pop(layer_id, None)
        if watched is None:
            return
        watched.timer.stop()
        self._cancel_request(layer_id, watched)
        self._sequence.invalidate(layer_id)
        for signal, slot in watched.connections:
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):  # nosec B110
                pass
        self._clipped.pop(layer_id, None)
        self._part_sources.pop(layer_id, None)
        self._forget_layer(layer_id, switch_view=False)

    def unregister_all(self) -> None:
        """Stop watching all layers and remove the overlap layer and the dialog."""
        for layer_id in list(self._watched):
            self.unregister_layer(layer_id)
        dialog, self._dialog = self._dialog, None
        if dialog is not None:
            dialog.close()
            dialog.deleteLater()
        self._overlap_layer.remove()
        self._availability_callback = None
        if self._layer_action is not None:
            self._layer_action.deleteLater()
            self._layer_action = None

    def set_availability_callback(self, callback: Optional[Callable[[bool], None]]) -> None:
        """Set a function that is told whether there are current overlaps, so a toolbar action can follow."""
        self._availability_callback = callback
        self._notify_availability()

    def open_dialog(self, *_) -> None:
        """Open the dialog again, on step 1, with the current overlaps."""
        layer_id = self._view_layer_id
        layer = QgsProject.instance().mapLayer(layer_id) if layer_id else None
        overlaps = self._store.overlaps(layer_id) if layer_id else []
        if isinstance(layer, QgsVectorLayer) and overlaps:
            self._show_dialog(layer, overlaps, activate=True)

    def _notify_availability(self) -> None:
        if self._availability_callback is None:
            return
        layer_id = self._view_layer_id
        self._availability_callback(bool(layer_id and self._store.overlaps(layer_id)))

    def _register_layer_action(self, overlap_layer: QgsVectorLayer) -> None:
        """Add "Show the overlap dialog" to the context menu of the overlap layer."""
        if self._layer_action is None:
            self._layer_action = QAction(self._tr("Show the overlap dialog"), self._iface.mainWindow())
            self._layer_action.triggered.connect(self.open_dialog)
        self._iface.addCustomActionForLayer(self._layer_action, overlap_layer)

    def _on_edit(self, layer_id: str, kind: str, fid: int) -> None:
        watched = self._watched.get(layer_id)
        if watched is None or watched.committing or layer_id in self._suppressed:
            return
        if kind == "added":
            if fid >= 0:
                # Unsaved features have temporary negative ids; this is one being saved
                return
            watched.pending.feature_added(fid)
        elif kind == "changed":
            watched.pending.geometry_changed(fid)
        else:
            watched.pending.feature_deleted(fid)
        watched.timer.start(DEBOUNCE_MILLISECONDS)

    def _on_command_started(self, layer_id: str) -> None:
        watched = self._watched.get(layer_id)
        if watched is not None:
            watched.committing = False

    def _on_command_ended(self, layer_id: str) -> None:
        watched = self._watched.get(layer_id)
        if watched is None:
            return
        self._drop_removed(layer_id)
        self._recheck_after_deletion(layer_id)
        if not watched.pending.is_empty():
            # Leave the call stack of endEditCommand before the check starts
            watched.timer.start(0)

    def _on_undo_stack_changed(self, layer_id: str) -> None:
        watched = self._watched.get(layer_id)
        if watched is None:
            return
        # After a refused save the flag would otherwise stay set; the user is editing again
        watched.committing = False
        self._drop_removed(layer_id)
        self._recheck_after_deletion(layer_id)
        self._recheck_filtered(layer_id)

    def _on_commit_starting(self, layer_id: str) -> None:
        watched = self._watched.get(layer_id)
        if watched is None:
            return
        watched.committing = True
        watched.timer.stop()
        watched.pending.take()
        self._cancel_request(layer_id, watched)
        self._sequence.invalidate(layer_id)

    def _on_commit_succeeded(self, layer_id: str) -> None:
        watched = self._watched.get(layer_id)
        if watched is not None:
            watched.committing = False
            watched.deleted_known.clear()
            watched.deleted_sent.clear()
        self._forget_layer(layer_id, switch_view=True)

    def _on_editing_stopped(self, layer_id: str) -> None:
        watched = self._watched.get(layer_id)
        if watched is not None:
            watched.committing = False
            watched.timer.stop()
            watched.pending.take()
            watched.deleted_known.clear()
            watched.deleted_sent.clear()
            self._cancel_request(layer_id, watched)
        self._sequence.invalidate(layer_id)
        self._clipped.pop(layer_id, None)
        self._part_sources.pop(layer_id, None)
        self._forget_layer(layer_id, switch_view=True)
        self._recheck_filtered(layer_id)

    def _recheck_after_deletion(self, layer_id: str) -> None:
        """
        Check the edited objects again when objects were deleted or a deletion was undone.

        The server leaves deleted objects out of the check, so earlier answers are out of date then.
        """
        watched = self._watched.get(layer_id)
        layer = QgsProject.instance().mapLayer(layer_id)
        if (watched is None or watched.committing or layer_id in self._suppressed
                or not isinstance(layer, QgsVectorLayer)):
            return
        deleted = deleted_fids(layer)
        if deleted == watched.deleted_sent:
            return
        in_flight = [entry.fid for entry in watched.in_flight if entry.fid is not None]
        self._recheck(layer_id, self._store.fids(layer_id) + in_flight)

    def _recheck_filtered(self, changed_layer_id: str) -> None:
        """
        Check again the edited layers that had overlaps left out, after another layer was undone or stopped.

        Left out overlaps may be real again then. Nothing is done while the layer is being clipped.
        """
        if changed_layer_id in self._suppressed:
            return
        for edited_id in list(self._filtered):
            if edited_id != changed_layer_id:
                self._recheck(edited_id, self._store.fids(edited_id))

    def _forget_layer(self, layer_id: str, switch_view: bool) -> None:
        """
        Forget the overlaps of a layer and take down the marking and dialog if they show them.

        :param switch_view: Show another layer that has overlaps instead; False when the layer or the project goes away
        """
        self._filtered.discard(layer_id)
        self._store.clear(layer_id)
        self._seen.forget(layer_id)
        if self._view_layer_id == layer_id:
            if switch_view:
                self._show_other_or_close()
            else:
                self._close_view()

    def _cancel_request(self, layer_id: str, watched: _WatchedLayer) -> None:
        if watched.request is not None:
            watched.request.abort()
            watched.request = None
        watched.in_flight = []

    def _drop_removed(self, layer_id: str) -> None:
        """Drop the overlaps of objects that were deleted or whose edit was undone."""
        layer = QgsProject.instance().mapLayer(layer_id)
        if not isinstance(layer, QgsVectorLayer):
            return
        if self._store.retain(layer_id, unsaved_fids(layer)):
            self._update_view(layer)

    def _check(self, layer_id: str) -> None:
        watched = self._watched.get(layer_id)
        layer = QgsProject.instance().mapLayer(layer_id)
        if watched is None or not isinstance(layer, QgsVectorLayer) or not layer.isEditable():
            return

        wfs_url, type_name = parse_wfs_data_source(layer)
        if not wfs_url or not type_name or not self._is_polygon_umemap_layer(layer):
            watched.pending.take()
            return

        # While requests are paused the edits stay collected; the timer runs the check again when the pause ends
        host = host_of(wfs_url)
        paused_for = self._backoff.remaining(host, time.monotonic())
        if paused_for > 0 and not watched.pending.is_empty():
            watched.timer.start(int(paused_for * 1000) + 50)
            return

        added, changed = watched.pending.take()
        alive = unsaved_fids(layer)
        sources = self._part_sources.get(layer_id)
        if sources:
            self._part_sources[layer_id] = {fid: key for fid, key in sources.items() if fid in alive}
        added = [fid for fid in added if fid in alive]
        changed = [fid for fid in changed if fid in alive]
        if not (added or changed):
            return

        entries = apply_part_sources(build_entries(layer, added, changed), self._part_sources.get(layer_id, {}))
        if not entries:
            return

        # A request still in flight is replaced; what it was checking is checked again with the new one
        entries = merge_entries(watched.in_flight, entries, alive)
        self._cancel_request(layer_id, watched)

        token = self._sequence.next(layer_id)
        watched.in_flight = entries
        watched.deleted_sent = deleted_fids(layer)
        watched.request = start_overlap_request(
            layer, wfs_url, type_name, entries,
            lambda overlaps, failure: self._on_response(layer_id, token, host, entries, overlaps, failure),
            deleted_object_ids(layer, watched.deleted_known))

    def _on_response(self, layer_id: str, token: int, host: str, entries: List[SnapshotEntry],
                     overlaps: List[Overlap], failure: Optional[OverlapFailure]) -> None:
        if not self._sequence.is_current(layer_id, token):
            return

        watched = self._watched.get(layer_id)
        layer = QgsProject.instance().mapLayer(layer_id)
        if watched is None or not isinstance(layer, QgsVectorLayer) or not layer.isEditable():
            return
        watched.request = None
        watched.in_flight = []

        if failure is not None:
            self._on_failure(layer, host, entries, failure)
            return
        self._backoff.record_success(host)
        self._notified.clear()
        watched.failed_rounds = 0

        # The server still sees the saved neighbour areas; leave out the overlaps that clipping has resolved
        fids = {entry.key: entry.fid for entry in entries}
        kept = drop_clipped_overlaps(overlaps, layer, lambda key: self._edited_geometry(layer, fids.get(key)),
                                     self._clipped)
        if len(kept) < len(overlaps):
            self._filtered.add(layer_id)
        else:
            self._filtered.discard(layer_id)
        overlaps = kept

        self._store.update(layer_id, [(entry.key, entry.fid) for entry in entries], overlaps)
        self._store.retain(layer_id, unsaved_fids(layer))
        self._update_view(layer)

    def _on_failure(self, layer: QgsVectorLayer, host: str, entries: List[SnapshotEntry],
                    failure: OverlapFailure) -> None:
        """
        Handle a request that gave no answer.

        A network error, a timeout or a server error pauses the requests to the host, and the objects are checked
        again when the pause ends, up to MAX_FAILED_ROUNDS times in a row. A refusal is not repeated by itself:
        the objects are checked at the next edit.
        """
        layer_id = layer.id()
        watched = self._watched.get(layer_id)
        if watched is not None:
            watched.deleted_sent = set()
        kind = failure.kind
        if kind == FAILURE_PAUSE:
            if self._backoff.record_failure(host, time.monotonic()):
                log(f"Overlaps for '{layer.name()}' could not be fetched: {failure.reason}. "
                    f"No new requests to {host} for a while.", Qgis.MessageLevel.Info)
            if watched is not None:
                watched.failed_rounds += 1
                if watched.failed_rounds == MAX_FAILED_ROUNDS:
                    log(f"Overlaps for '{layer.name()}' could not be fetched {MAX_FAILED_ROUNDS} times in a row. "
                        "They are checked again at the next edit.", Qgis.MessageLevel.Warning)
            if watched is None or watched.failed_rounds < MAX_FAILED_ROUNDS:
                self._recheck(layer_id, [entry.fid for entry in entries if entry.fid is not None])
        elif kind == FAILURE_AUTH:
            self._notify_not_allowed(failure)
        else:
            detail = f": {failure.server_message}" if failure.server_message else ""
            log(f"GetOverlaps for '{layer.name()}' was refused ({failure.reason}){detail}", Qgis.MessageLevel.Warning)

    def _notify_not_allowed(self, failure: OverlapFailure) -> None:
        """Tell the user once per reason that the server did not allow the check."""
        if failure.status in self._notified:
            return
        self._notified.add(failure.status)
        if failure.status == 401:
            text = self._tr("The server did not accept your login, so overlaps can't be checked.")
        else:
            text = self._tr("You do not have permission to check overlaps, so they can't be shown.")
        if failure.server_message:
            text = f"{text} ({failure.server_message})"
        self._iface.messageBar().pushMessage(self._tr("Overlaps"), text, level=Qgis.MessageLevel.Warning, duration=10)

    @staticmethod
    def _edited_geometry(layer: QgsVectorLayer, fid: Optional[int]):
        """The current geometry of an edited feature, None if it is not known."""
        feature = layer.getFeature(fid) if fid is not None else None
        return feature.geometry() if feature is not None and feature.isValid() else None

    def _update_view(self, layer: QgsVectorLayer) -> None:
        """Show the overlaps of all the edited objects of the layer."""
        layer_id = layer.id()
        overlaps = self._store.overlaps(layer_id)
        if not overlaps:
            self._seen.forget(layer_id)
            if self._view_layer_id == layer_id:
                self._show_other_or_close(keep_warning=True)
            return
        switched = self._view_layer_id != layer_id
        self._view_layer_id = layer_id
        self._notify_availability()

        # The layer follows every check; the dialog only opens again when the set of overlaps changed
        self._overlap_layer.update(overlaps, layer.crs(), layer_id)
        if self._seen.is_new(layer_id, overlaps) or switched:
            self._overlap_layer.zoom_if_out_of_view()
            self._show_dialog(layer, overlaps)

    def _show_other_or_close(self, keep_warning: bool = False) -> None:
        """Show another edited layer that has overlaps, or take the view down if there is none."""
        for other_id in self._store.layer_ids_with_overlaps():
            other = QgsProject.instance().mapLayer(other_id)
            if other_id != self._view_layer_id and isinstance(other, QgsVectorLayer):
                self._update_view(other)
                return
        self._close_view(keep_warning)

    def _is_polygon_umemap_layer(self, layer: QgsVectorLayer) -> bool:
        polygon = getattr(Qgis, "GeometryType", None)
        polygon = polygon.Polygon if polygon is not None and hasattr(polygon, "Polygon") else 2
        if layer.geometryType() != polygon:
            return False
        try:
            return bool(self._is_umemap_layer(layer))
        except Exception as error:
            log(f"Could not tell if '{layer.name()}' is a UmeMap layer: {error}", Qgis.MessageLevel.Warning)
            return False

    def _show_dialog(self, layer: QgsVectorLayer, overlaps: List[Overlap], activate: bool = False) -> None:
        wfs_url, type_name = parse_wfs_data_source(layer)
        authcfg = ""
        try:
            authcfg = QgsDataSourceUri(layer.dataProvider().dataSourceUri()).authConfigId() or ""
        except Exception as error:  # nosec B110
            log(f"Could not read the authentication configuration of '{layer.name()}': {error}",
                Qgis.MessageLevel.Warning)

        if self._dialog is None:
            self._dialog = AffectedLayersDialog(self._tr, parent=self._iface.mainWindow(),
                                                canvas=self._iface.mapCanvas())
            self._dialog.execute_requested.connect(self._execute)
            self._dialog.set_split_preview(self._split_items)

        self._view_layer_id = layer.id()
        self._dialog.set_overlaps(overlaps, wfs_url or "", authcfg, layer.id(), type_name or "")
        self._dialog.show()
        if activate:
            self._dialog.raise_()
            self._dialog.activateWindow()

    def _close_view(self, keep_warning: bool = False) -> None:
        """Take down the marking and the dialog; with keep_warning the dialog stays if it shows a warning."""
        self._view_layer_id = None
        self._overlap_layer.remove()
        if self._dialog is not None:
            if keep_warning and self._dialog.has_problems():
                self._dialog.finish()
            else:
                self._dialog.hide()
        self._notify_availability()

    def _split_items(self, choices: dict) -> List[SplitItem]:
        """
        Where clipping can leave an object in several parts.

        The edited area is worked out here. A neighbour layer is not read, which would block QGIS while the
        server answers, so every neighbour layer gets the offer.
        """
        layer_id = self._view_layer_id
        layer = QgsProject.instance().mapLayer(layer_id) if layer_id else None
        if not isinstance(layer, QgsVectorLayer) or not layer.isEditable():
            return []
        wfs_url, type_name = parse_wfs_data_source(layer)
        overlaps = self._store.overlaps(layer_id)
        objects = self._store.objects(layer_id)
        layers = affected_layers(overlaps, project_wfs_layers(), wfs_url or "", self._tr("Unknown layer"))
        plan = build_plan(layers, choices, overlaps, type_name or "")

        items: List[SplitItem] = []
        for kind, payload in plan.steps():
            if kind == "neighbour":
                items.append(SplitItem(scope=payload.identity, title=payload.title))
            else:
                targets, _ = plan_trim(filter_objects(objects, payload), unsaved_fids(layer))
                parts = preview_parts(layer, targets)
                if parts:
                    items.append(SplitItem(scope=SPLIT_OWN, title=layer.name(), objects=parts))
        return items

    def _execute(self, choices: dict, splits: dict, parts: dict) -> None:
        """Carry out the choice per layer: neighbour layers first, then the edited area, then check again."""
        layer_id = self._view_layer_id
        layer = QgsProject.instance().mapLayer(layer_id) if layer_id else None
        if not isinstance(layer, QgsVectorLayer) or not layer.isEditable():
            return

        dialog = self._dialog
        if dialog is None:
            return
        if self._check_in_progress(layer_id):
            dialog.show_problems([self._tr("The overlap is being updated. Try again in a moment.")])
            return

        # The dialog stays open, so it keeps the focus; its buttons are locked while the choices are carried out
        dialog.set_busy(True)
        QApplication.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)  # paint the locked buttons
        try:
            clipped_titles: List[str] = []
            problems = self._carry_out(layer, choices, splits, parts, clipped_titles)
        finally:
            dialog.set_busy(False)

        # Problems are shown in the dialog, and only if it is still there: it closes when nothing overlaps
        if dialog.isVisible():
            if problems:
                dialog.show_problems(problems)
            dialog.raise_()
            dialog.activateWindow()
        if clipped_titles:
            dialog.show_clipped_layers(clipped_titles, layer.name())

    def _carry_out(self, layer: QgsVectorLayer, choices: dict, splits: dict, parts: dict,
                   clipped_titles: Optional[List[str]] = None) -> List[str]:
        """
        Clip the neighbour layers, then the edited area, and check again. Returns what could not be done.

        :param splits: Neighbour layer identity to whether parts of its areas become separate objects
        :param parts: Key of an edited object to its PartChoices
        :param clipped_titles: Filled with the titles of the neighbour layers where an object was clipped
        """
        layer_id = layer.id()
        wfs_url, type_name = parse_wfs_data_source(layer)
        overlaps = self._store.overlaps(layer_id)
        objects = self._store.objects(layer_id)
        layers = affected_layers(overlaps, project_wfs_layers(), wfs_url or "", self._tr("Unknown layer"))
        plan = build_plan(layers, choices, overlaps, type_name or "")
        key_fids = {key: fid for key, fid, _ in objects}

        problems: List[str] = []
        for kind, payload in plan.steps():
            if kind == "neighbour":
                allow = splits.get(payload.identity, False)
                problems.extend(self._clip_neighbour_layer(layer, payload, key_fids, allow, clipped_titles))
            else:
                problems.extend(self._clip_own_area(layer, payload, objects, parts))

        self._recheck(layer_id, [fid for fid in key_fids.values() if fid is not None])
        if problems and self._dialog is not None:
            # Shown before the view is updated, which keeps the dialog open to show them if nothing overlaps any more
            self._dialog.show_problems(problems)
        self._update_view(layer)
        return problems

    def _clip_own_area(self, layer: QgsVectorLayer, identities: List[str], objects: list,
                       part_choices: Optional[dict] = None) -> List[str]:
        """Cut the overlaps with the chosen layers off the edited areas, as one edit command."""
        layer_id = layer.id()
        targets, skipped = plan_trim(filter_objects(objects, identities), unsaved_fids(layer))
        report = trim_overlaps(layer, targets, self._tr("Clip my area"), skipped, part_choices)
        if report.part_sources:
            self._part_sources.setdefault(layer_id, {}).update(report.part_sources)
        self._store.remove_overlaps(layer_id, [target.key for target in targets if target.key in report.trimmed],
                                    identities)
        return self._own_problems(report)

    def _own_problems(self, report: TrimReport) -> List[str]:
        lines: List[str] = []
        if report.empty:
            lines.append(self._tr("Your area: entirely within the overlap, not changed: {0}").format(len(report.empty)))
        if report.failed:
            lines.append(self._tr("Your area: could not be changed: {0}").format(len(report.failed)))
        return lines

    def _clip_neighbour_layer(self, layer: QgsVectorLayer, step: NeighbourStep, key_fids: Dict[str, Optional[int]],
                              allow_split: bool = False, clipped_titles: Optional[List[str]] = None) -> List[str]:
        """Cut the edited areas off the overlapped objects in a neighbour layer; the layer is not saved."""
        neighbour = find_writable_wfs_layer(parse_wfs_data_source(layer)[0] or "", step.writable_type_names, layer.id())

        def edited_geometry(key: str):
            return self._edited_geometry(layer, key_fids.get(key))

        if neighbour is not None:
            self._suppressed.add(neighbour.id())
        try:
            report = clip_neighbours(neighbour, step.title, step.overlaps, edited_geometry, layer.crs(),
                                     self._tr("Clip the areas in {0}").format(step.title), allow_split)
            if neighbour is not None and report.fids:
                if clipped_titles is not None:
                    clipped_titles.append(step.title)
                self._clipped.setdefault(neighbour.id(), {}).update(report.fids)
            if neighbour is not None and report.part_sources:
                self._part_sources.setdefault(neighbour.id(), {}).update(report.part_sources)
        finally:
            if neighbour is not None:
                self._suppressed.discard(neighbour.id())
        return self._neighbour_problems(report)

    def _neighbour_problems(self, report: NeighbourReport) -> List[str]:
        title = report.title
        lines: List[str] = []
        if report.empty:
            lines.append(self._tr("{0}: entirely within your area, not changed: {1}").format(title, report.empty))
        if report.failed:
            lines.append(self._tr("{0}: could not be changed: {1}").format(title, report.failed))
        if report.not_found:
            lines.append(self._tr("{0}: objects not found: {1}").format(title, report.not_found))
        if report.no_overlap:
            lines.append(self._tr("{0}: objects that no longer overlap your area, not changed: {1}").format(
                title, report.no_overlap))
        if report.unknown:
            lines.append(self._tr("{0}: objects the server did not identify, not changed: {1}").format(
                title, report.unknown))
        for problem in report.problems:
            lines.append(f"{title}: {self._tr(problem)}")
        return lines

    def _recheck(self, layer_id: str, fids: List[int]) -> None:
        """Check the edited objects again, so the overlap layer follows what the server now says."""
        watched = self._watched.get(layer_id)
        if watched is None or not fids:
            return
        for fid in fids:
            watched.pending.geometry_changed(fid)
        watched.timer.start(0)

    def _check_in_progress(self, layer_id: str) -> bool:
        """True if edits wait for a check or a check is running, so the stored overlaps may be out of date."""
        watched = self._watched.get(layer_id)
        return watched is not None and (
            watched.request is not None or watched.timer.isActive() or not watched.pending.is_empty())
