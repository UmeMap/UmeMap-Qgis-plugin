# -*- coding: utf-8 -*-
"""
Overlap Model - Pure helpers for the GetOverlaps request and response.

Nothing here imports QGIS, so the logic can be tested without a QGIS installation.
"""

import json
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple
from urllib.parse import quote, urlsplit

# Attributes that carry the primary key of a feature loaded through the QGIS WFS provider, in the order
# they are tried. The UmeMap server declares its primary key column "OrgDataObjectGuid" in the schema, so
# the provider shows it as an attribute. "gml_id" and "wktid" are only there if a server declares them.
FEATURE_ID_FIELDS = ("OrgDataObjectGuid", "gml_id", "wktid")

# Smallest side of the zoom extent, in layer units, so a sliver still gets a usable view:
# about 5 m in a projected CRS (metres) and in a geographic CRS (degrees)
MIN_EXTENT_SIZE = 5.0
MIN_EXTENT_SIZE_DEGREES = 0.00005

# Polygon parts smaller than this (m2) are thrown away after the overlap has been trimmed off
MIN_SLIVER_AREA = 0.01

# A polygon part is small, and proposed for removal, if it is smaller than this (m2) or does not survive
# being shrunk by half the width (m), i.e. it is narrower than 10 cm
SMALL_PART_AREA = 1.0
SMALL_PART_HALF_WIDTH = 0.05

# What happens to a part of an area that was cut in several: it stays in the object (the first part always does),
# it joins the first part as another part of the same object, it becomes an object, or it goes
PART_KEEP = "keep"
PART_SAME = "same"
PART_OWN = "own"
PART_REMOVE = "remove"

# Scope of the split choice that belongs to the edited area; a neighbour layer's scope is its identity
SPLIT_OWN = "own"

# Two areas overlap only if they share more than this (m2) and still do after both are shrunk by the distance (m),
# like the server decides. A degree is about 111 km at the equator; used when the CRS is geographic.
OVERLAP_MIN_AREA = 0.0001
OVERLAP_SHRINK_DISTANCE = 0.005
METERS_PER_DEGREE = 111320.0

# What trimming the overlap off an area gives
TRIM_OK = "ok"
TRIM_EMPTY = "empty"
TRIM_SPLIT_INTO = "split_into"
TRIM_FAILED = "failed"

# What the user can choose to do about the overlap with a layer
ACTION_CLIP_MINE = "clip_mine"
ACTION_CLIP_THEIRS = "clip_theirs"
ACTION_NOTHING = "nothing"

# After a failed request no new request goes to the same host for this long
BACKOFF_SECONDS = 30.0
# A request that has not finished after this long is aborted
REQUEST_TIMEOUT_SECONDS = 15
# After this many paused checks in a row a layer is not checked again by itself, only at the next edit
MAX_FAILED_ROUNDS = 5
# The server refuses a request with more geometries than this, so larger checks are sent in groups
MAX_FEATURES_PER_REQUEST = 100

# What a failed request calls for: a pause of the requests to the host, a message that the user is not
# allowed, or only a note in the log because the server refused this particular request
FAILURE_PAUSE = "pause"
FAILURE_AUTH = "auth"
FAILURE_REJECTED = "rejected"


class OverlapResponseError(ValueError):
    """The server answered, but not with a GeoJSON FeatureCollection."""


@dataclass(frozen=True)
class OverlapFailure:
    """Why a GetOverlaps request gave no answer."""
    status: int  # HTTP status, 0 if no response was received
    reason: str  # Short description for the log
    server_message: str = ""  # The error text of the server, empty if it gave none

    @property
    def kind(self) -> str:
        """FAILURE_AUTH for 401 and 403, FAILURE_REJECTED for other 4xx, FAILURE_PAUSE for the rest."""
        if self.status in (401, 403):
            return FAILURE_AUTH
        if 400 <= self.status < 500:
            return FAILURE_REJECTED
        return FAILURE_PAUSE


def failure_from_response(status_code: int, content: bytes, reason: str) -> OverlapFailure:
    """
    Build the failure of a response that was not an answer.

    :param status_code: HTTP status, 0 if no response was received
    :param content: Response body, which may hold {"error": "..."}
    :param reason: Short description of the failure
    """
    return OverlapFailure(status_code, reason, read_server_error(content))


def read_server_error(content: bytes) -> str:
    """The text of {"error": "..."} in a response body, empty if there is none."""
    try:
        document = json.loads(content.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        return ""
    message = document.get("error") if isinstance(document, dict) else None
    return message.strip() if isinstance(message, str) else ""


@dataclass
class SnapshotEntry:
    """A geometry that was drawn or changed and should be checked."""
    key: str
    feature_id: Optional[str]
    geometry: Dict[str, Any]
    fid: Optional[int] = None  # QGIS feature id in the edit buffer, not sent to the server
    is_new: bool = False  # True if the object is added in the edit buffer, even if it has the id of its source


@dataclass
class Overlap:
    """One overlap between an edited geometry and an object in a related layer."""
    key: str
    layer_code: str
    layer_title: str
    type_name: str
    overlapping_feature_id: str
    area: float
    geometry: Optional[Dict[str, Any]] = None
    writable: bool = False  # the user may change the objects of the overlapped layer
    type_names: List[str] = field(default_factory=list)  # all layers on the table the user may read
    repository_layer_code: Optional[str] = None  # code of the table, None if the server does not say
    writable_type_names: Optional[List[str]] = None  # layers the user may change, None if the server does not say

    @property
    def clip_type_names(self) -> List[str]:
        """The type names of the layers in which the objects of this overlap can be clipped."""
        return clip_type_names(self.writable, self.writable_type_names, self.type_names, self.type_name)


@dataclass
class AffectedLayer:
    """A related layer that has at least one overlap."""
    title: str
    type_name: str
    overlap_count: int = 0
    area: float = 0.0
    in_map: bool = False
    writable: bool = False  # the user may change the objects of the layer
    type_names: List[str] = field(default_factory=list)  # every layer on the table the user may read
    writable_type_names: Optional[List[str]] = None  # layers the user may change, None if not known
    has_shape: bool = True  # False if the server sent no shape of the overlaps, i.e. the user may not read the layer
    unknown: bool = False  # True if the server named the layer neither by type name nor by title

    @property
    def identity(self) -> str:
        """Key of the layer among the affected layers."""
        return layer_identity(self.type_name, "" if self.unknown else self.title)

    @property
    def clip_type_names(self) -> List[str]:
        """The type names of the layers in which the areas can be clipped, empty if the user may change none."""
        return clip_type_names(self.writable, self.writable_type_names, self.type_names, self.type_name)

    @property
    def add_type_name(self) -> str:
        """The type name of the layer to add to the map: the first one the user may change, else the named one."""
        names = self.clip_type_names if self.writable else []
        return names[0] if names else self.type_name

    @property
    def addable(self) -> bool:
        """True if the layer can be added to the map: the server named it and it is not there yet."""
        return bool(self.add_type_name) and not self.in_map


@dataclass
class TrimTarget:
    """An edited object that has overlaps to trim off."""
    key: str
    fid: int
    overlaps: List[Overlap]


def object_can_have_parts(layer_is_multipart: bool, is_saved: bool) -> bool:
    """
    True if an object can hold several parts.

    A layer that QGIS reports as single-part still takes several parts for an object that is saved already: the
    changed geometry is written as it is. A new object is checked against the type of the layer when it is saved.

    :param layer_is_multipart: True if the layer holds multipart geometries according to its geometry type
    :param is_saved: True if the object exists in the data source, i.e. it is not added in the edit buffer
    """
    return layer_is_multipart or is_saved


def decide_trim(part_count: int, can_hold_parts: bool, allow_split: bool = False) -> str:
    """
    Decide what to do with the polygon parts left when the overlap has been taken off an area.

    :param part_count: Number of polygon parts left, after tiny slivers were thrown away
    :param can_hold_parts: True if the object can hold several parts, see object_can_have_parts
    :param allow_split: True if the user wants the parts as separate objects
    :return: TRIM_EMPTY (nothing left, leave the object as it is), TRIM_SPLIT_INTO (several parts that
        become one object each, because the user wants that or the object can't hold them) or TRIM_OK
    """
    if part_count <= 0:
        return TRIM_EMPTY
    if part_count > 1 and (allow_split or not can_hold_parts):
        return TRIM_SPLIT_INTO
    return TRIM_OK


def fields_to_copy(field_names: Iterable[str]) -> List[str]:
    """
    The attributes a new object made from a part of another object gets a copy of: all but the primary key.

    The server gives the primary key of a new object its own value.
    """
    skipped = {name.lower() for name in FEATURE_ID_FIELDS}
    return [name for name in field_names if name.lower() not in skipped]


def default_expression_fields(field_names: Sequence[str], expressions: Sequence[str]) -> List[int]:
    """
    Indexes of the fields that have a default value expression, but not the primary key.

    :param field_names: Names of the fields
    :param expressions: The default value expression of each field, empty if it has none
    """
    skipped = {name.lower() for name in FEATURE_ID_FIELDS}
    return [index for index, (name, expression) in enumerate(zip(field_names, expressions))
            if name.lower() not in skipped and expression and expression.strip()]


def values_to_write(old: Mapping[int, Any], new: Mapping[int, Any]) -> Dict[int, Any]:
    """The recalculated values that differ from the old ones, by field index; every field in new is also in old."""
    return {index: value for index, value in new.items() if old[index] != value}


def with_recalculated(values: Sequence[Any], recalculated: Mapping[int, Any]) -> List[Any]:
    """The attribute values of an object, with the recalculated ones in place of those at the same field index."""
    return [recalculated[index] if index in recalculated else value for index, value in enumerate(values)]


def small_part_shrink(crs_is_geographic: bool) -> float:
    """
    The distance to shrink a part by to see if it is narrower than 10 cm, in the units of the CRS.

    UmeMap layers are projected; the conversion for a geographic CRS is approximate.
    """
    return SMALL_PART_HALF_WIDTH / METERS_PER_DEGREE if crs_is_geographic else SMALL_PART_HALF_WIDTH


def part_survives_shrink(shrunk_is_null: bool, shrunk_is_empty: bool) -> bool:
    """True if a part is still there after being shrunk; a failed shrink (null) counts as surviving, so it is kept."""
    return shrunk_is_null or not shrunk_is_empty


def is_small_part(area: float, survives_shrink: bool) -> bool:
    """True if a part is smaller than 1 m2 or is gone when shrunk by half the least width (narrower than 10 cm)."""
    return area < SMALL_PART_AREA or not survives_shrink


def part_order(areas: Sequence[float]) -> List[int]:
    """Indexes of the parts with the largest first; parts of the same area keep their order."""
    return sorted(range(len(areas)), key=lambda index: -areas[index])


def kept_parts(small: Sequence[bool]) -> List[int]:
    """Indexes of the parts that are left when the small ones are removed; the first part if all are small."""
    kept = [index for index, is_small in enumerate(small) if not is_small]
    return kept or ([0] if small else [])


def default_part_choices(small: Sequence[bool], same_object: bool = False) -> List[str]:
    """
    The choice per part, with the largest part first: it stays in the object, small parts go, the others
    stay in the same object if it can hold them, otherwise they become objects of their own.
    """
    other = PART_SAME if same_object else PART_OWN
    return [PART_KEEP if index == 0 else PART_REMOVE if is_small else other
            for index, is_small in enumerate(small)]


@dataclass
class PartChoices:
    """The choice per part of one object, the largest part first, with the areas the choices were made for."""
    choices: List[str]
    signature: Tuple[int, ...]


def parts_signature(areas: Sequence[float]) -> Tuple[int, ...]:
    """The areas rounded to 0.1 m2, to tell if the parts are the same ones as when the choices were made."""
    return tuple(round(area * 10) for area in areas)


def resolve_part_choices(given: Optional[PartChoices], small: Sequence[bool], areas: Sequence[float],
                         same_object: bool = False) -> List[str]:
    """
    The choices the user made if they are for these parts, otherwise the default choices.

    The first part always stays. Choices made for other parts, with other areas, are not used: they would
    hit another part. PART_SAME is only a valid choice if same_object is true.
    """
    defaults = default_part_choices(small, same_object)
    allowed = (PART_SAME, PART_OWN, PART_REMOVE) if same_object else (PART_OWN, PART_REMOVE)
    valid = (given is not None and len(given.choices) == len(defaults)
             and given.signature == parts_signature(areas)
             and all(choice in allowed for choice in given.choices[1:]))
    if not valid:
        return defaults
    return [PART_KEEP] + list(given.choices[1:])


def count_part_choices(choices: Iterable[str]) -> Tuple[int, int, int]:
    """(parts that stay in their object, parts that become objects, parts that are removed)."""
    choices = list(choices)
    return choices.count(PART_KEEP) + choices.count(PART_SAME), choices.count(PART_OWN), choices.count(PART_REMOVE)


def parts_summary(choices: Sequence[str], tr: Callable[[str], str]) -> str:
    """The line above the table of parts, e.g. "Your area becomes 3 parts: 1 is kept, 2 are removed."."""
    keep, own, remove = count_part_choices(choices)
    if not own and not remove and PART_SAME in choices:
        return tr("Your area becomes {0} parts in the same object.").format(len(choices))
    pieces = []
    if PART_SAME in choices:
        pieces.append(tr("{0} stay in the same object").format(keep))
    elif keep:
        pieces.append(tr("1 is kept") if keep == 1 else tr("{0} are kept").format(keep))
    if own:
        pieces.append(tr("1 becomes a separate object") if own == 1
                      else tr("{0} become separate objects").format(own))
    if remove:
        pieces.append(tr("1 is removed") if remove == 1 else tr("{0} are removed").format(remove))
    return tr("Your area becomes {0} parts: {1}.").format(len(choices), ", ".join(pieces))


def small_parts_text(count: int, tr: Callable[[str], str]) -> str:
    """The note that small parts are removed."""
    if count == 1:
        return tr("1 small part (under 1 m\u00b2 or narrower than 10 cm) is removed.")
    return tr("{0} small parts (under 1 m\u00b2 or narrower than 10 cm) are removed.").format(count)


def small_parts_note(tr: Callable[[str], str]) -> str:
    """The note under the choice for a neighbour layer: its small parts are removed."""
    return tr("Small parts (under 1 m\u00b2 or narrower than 10 cm) are removed.")


def unsaved_area_note(tr: Callable[[str], str]) -> str:
    """The note under an area that is not saved yet: it can't get several parts, so each part is an object."""
    return tr("Your area is not saved yet, so it can't become one object with several parts. The parts become "
              "separate objects with the same data.")


def format_area(area: float, tr: Callable[[str], str], decimal_point: str = ".") -> str:
    """An area in square metres with one decimal, or "< 0.1" for a very small one."""
    if area < 0.05:
        return tr("< 0.1 m\u00b2").replace(".", decimal_point)
    return tr("{0} m\u00b2").format(f"{area:.1f}".replace(".", decimal_point))


def part_label(index: int, tr: Callable[[str], str]) -> str:
    """The name of a part in the table; the first part is the one that stays in the object."""
    if index == 0:
        return tr("Part {0} (stays in the object)").format(index + 1)
    return tr("Part {0}").format(index + 1)


def is_edited_layer(layer: "AffectedLayer", edited_type_name: str) -> bool:
    """True if an affected layer is the edited layer itself, i.e. the area overlaps other objects of its own layer."""
    return matches_type_name(layer.type_name, layer.type_names, edited_type_name)


@dataclass
class PartRow:
    """One part of an area that was cut in several."""
    area: float  # m2
    small: bool
    geometry: Any = None  # the part, in the CRS of the edited layer; shown in the map when the row is selected


@dataclass
class ObjectParts:
    """The parts of one edited object, the largest first."""
    key: str
    parts: List[PartRow]
    same_object: bool = False  # True if the object can hold all the parts, see object_can_have_parts


@dataclass
class SplitItem:
    """The edited area or a neighbour layer where clipping can leave an object in several parts."""
    scope: str  # SPLIT_OWN for the edited area, otherwise the identity of the neighbour layer
    title: str  # name of the layer
    objects: List[ObjectParts] = field(default_factory=list)  # the edited objects that become several parts


def split_note(item: SplitItem, tr: Callable[[str], str]) -> Tuple[str, str]:
    """The note and the text of the checkbox that offer to split the areas of a neighbour layer."""
    return (tr("Areas in {0} that become several parts become one object with several parts.").format(item.title),
            tr("Split areas that become several parts into several objects with the same data"))


def apply_part_sources(entries: Iterable[SnapshotEntry], sources: Mapping[int, str]) -> List[SnapshotEntry]:
    """
    Give the new objects that are parts of an existing object the primary key of that object.

    The server then leaves the stored version of the existing object out when it looks for overlaps,
    so a part does not overlap the object it was cut from. The key of an entry stays as it is.

    :param entries: Entries from the snapshot
    :param sources: Feature id of a new part to the primary key of the object it was cut from
    """
    result: List[SnapshotEntry] = []
    for entry in entries:
        source = sources.get(entry.fid) if entry.feature_id is None and entry.fid is not None else None
        result.append(replace(entry, feature_id=source) if source else entry)
    return result


def plan_trim(objects: Iterable[Tuple[str, Optional[int], List[Overlap]]],
              alive_fids: Iterable[int]) -> Tuple[List[TrimTarget], List[str]]:
    """
    Pick the objects to trim: those that have overlaps and still have an unsaved geometry.

    :param objects: (key, feature id, overlaps) of each object, from OverlapStore.objects
    :param alive_fids: Ids of the features with an unsaved geometry in the edit buffer
    :return: (objects to trim, keys of objects that can't be trimmed)
    """
    alive = set(alive_fids)
    targets: List[TrimTarget] = []
    skipped: List[str] = []
    for key, fid, overlaps in objects:
        if not overlaps:
            continue
        if fid is None or fid not in alive:
            skipped.append(key)
        else:
            targets.append(TrimTarget(key=key, fid=fid, overlaps=overlaps))
    return targets, skipped


def shrink_distance(crs_is_geographic: bool) -> float:
    """The distance to shrink areas by before testing if they overlap, in the units of the CRS."""
    return OVERLAP_SHRINK_DISTANCE / METERS_PER_DEGREE if crs_is_geographic else OVERLAP_SHRINK_DISTANCE


def still_overlaps(shared_area: Optional[float], shrunk_areas_meet: Optional[bool]) -> Optional[bool]:
    """
    Tell if two areas overlap in a way the server would refuse.

    :param shared_area: Area (m2) of what the two areas share, None if it could not be measured
    :param shrunk_areas_meet: True if the areas still meet after both are shrunk, None if it could not be tested
    :return: False if they do not overlap, True if they do, None if that can't be told
    """
    if shared_area is not None and shared_area < OVERLAP_MIN_AREA:
        return False
    if shrunk_areas_meet is False:
        return False
    if shared_area is None or shrunk_areas_meet is None:
        return None
    return True


def drop_resolved_overlaps(overlaps: Iterable[Overlap],
                           still_overlapping: Callable[[Overlap], Optional[bool]]) -> List[Overlap]:
    """
    Drop the overlaps that an unsaved edit has already resolved; those that can't be judged are kept.

    :param overlaps: Overlaps from the server
    :param still_overlapping: Tells for one overlap if it still exists (True), is resolved (False) or is unknown (None)
    """
    return [overlap for overlap in overlaps if still_overlapping(overlap) is not False]


class PendingEdits:
    """
    The geometries edited since the last check, collected so that one user action gives one request.

    New features have negative ids in the edit buffer. A feature that is new is always sent as
    new, even if its geometry is changed again before the check.
    """

    def __init__(self) -> None:
        self._added: Dict[int, None] = {}
        self._changed: Dict[int, None] = {}

    def feature_added(self, fid: int) -> None:
        """Note a feature that was added."""
        self._changed.pop(fid, None)
        self._added[fid] = None

    def geometry_changed(self, fid: int) -> None:
        """Note a feature whose geometry was changed."""
        if fid < 0 or fid in self._added:
            self._added[fid] = None
        else:
            self._changed[fid] = None

    def feature_deleted(self, fid: int) -> None:
        """Forget a feature that was deleted."""
        self._added.pop(fid, None)
        self._changed.pop(fid, None)

    def is_empty(self) -> bool:
        """True if nothing is waiting to be checked."""
        return not self._added and not self._changed

    def take(self) -> Tuple[List[int], List[int]]:
        """
        Hand over what is waiting and start over.

        :return: (ids of added features, ids of features with a changed geometry)
        """
        added, changed = list(self._added), list(self._changed)
        self._added.clear()
        self._changed.clear()
        return added, changed


def result_signature(overlaps: Iterable[Overlap]) -> Tuple[Tuple[str, str, str, str, float], ...]:
    """Identify an answer by what it says: which geometry overlaps which object, and by how much."""
    return tuple(sorted(
        (overlap.key, overlap.type_name, overlap.layer_title, overlap.overlapping_feature_id, round(overlap.area, 3))
        for overlap in overlaps))


class SeenResults:
    """Remembers the last answer shown per layer, so the same answer is not shown twice."""

    def __init__(self) -> None:
        self._signatures: Dict[str, Tuple] = {}

    def is_new(self, layer_id: str, overlaps: List[Overlap]) -> bool:
        """
        Tell whether an answer should be shown, and remember it.

        An empty answer is never shown, and it makes the next non-empty answer count as new.

        :param layer_id: Id of the edited layer
        :param overlaps: Overlaps from the server
        :return: True if the answer is non-empty and differs from the last one shown for the layer
        """
        if not overlaps:
            self._signatures.pop(layer_id, None)
            return False
        signature = result_signature(overlaps)
        if self._signatures.get(layer_id) == signature:
            return False
        self._signatures[layer_id] = signature
        return True

    def forget(self, layer_id: str) -> None:
        """Forget the last answer for a layer."""
        self._signatures.pop(layer_id, None)


def index_above(order: List[Optional[str]], layer_id: str) -> Optional[int]:
    """
    Where to insert a layer so it lands directly above another one.

    :param order: Layer ids of the children of a layer tree group, top first (None for a subgroup)
    :param layer_id: Id of the layer to go above
    :return: Insert index, None if the layer is not in the list
    """
    return order.index(layer_id) if layer_id in order else None


def index_below(order: List[Optional[str]], layer_id: str, offset: int = 0) -> Optional[int]:
    """
    Where to insert a layer so it lands below another one.

    :param order: Layer ids of the children of a layer tree group, top first (None for a subgroup)
    :param layer_id: Id of the layer to go below
    :param offset: Number of layers already inserted below it, which this one goes after
    :return: Insert index, None if the layer is not in the list
    """
    return order.index(layer_id) + 1 + offset if layer_id in order else None


def host_of(url: str) -> str:
    """The host part of a URL, used to pause requests to a server that fails."""
    return urlsplit(url).netloc.lower()


def merge_entries(earlier: Iterable[SnapshotEntry], later: Iterable[SnapshotEntry],
                  alive_fids: Iterable[int]) -> List[SnapshotEntry]:
    """
    Combine the entries of a request that was cancelled with those of the request that replaces it.

    :param earlier: Entries of the cancelled request
    :param later: Entries of the new request, which win when the key is the same
    :param alive_fids: Ids of the features that still have an unsaved geometry in the edit buffer
    :return: Earlier entries that are still alive and not replaced, then the later entries
    """
    alive = set(alive_fids)
    replaced = {entry.key for entry in later}
    kept = [entry for entry in earlier if entry.key not in replaced and entry.fid in alive]
    return kept + list(later)


def split_entries(entries: Iterable[SnapshotEntry], size: int = MAX_FEATURES_PER_REQUEST) -> List[List[SnapshotEntry]]:
    """Divide the geometries to check into groups of at most size, in order; at least one group."""
    entries = list(entries)
    return [entries[start:start + size] for start in range(0, len(entries), size)] or [[]]


class RequestSequence:
    """Numbers the requests per layer, so an answer to an outdated request can be recognised."""

    def __init__(self) -> None:
        self._current: Dict[str, int] = {}

    def next(self, layer_id: str) -> int:
        """Start a new request for the layer; every earlier request becomes outdated."""
        token = self._current.get(layer_id, 0) + 1
        self._current[layer_id] = token
        return token

    def invalidate(self, layer_id: str) -> None:
        """Make every request for the layer outdated, e.g. when the layer stops being edited."""
        self.next(layer_id)

    def is_current(self, layer_id: str, token: int) -> bool:
        """True if the token belongs to the latest request for the layer."""
        return self._current.get(layer_id) == token


class Backoff:
    """Pauses requests to a host for a while after one failed."""

    def __init__(self, seconds: float = BACKOFF_SECONDS) -> None:
        self._seconds = seconds
        self._until: Dict[str, float] = {}

    def blocked(self, host: str, now: float) -> bool:
        """True if no request should be sent to the host right now."""
        until = self._until.get(host)
        return until is not None and now < until

    def remaining(self, host: str, now: float) -> float:
        """Seconds until requests to the host are allowed again, 0 if they are allowed now."""
        until = self._until.get(host)
        return max(0.0, until - now) if until is not None else 0.0

    def record_failure(self, host: str, now: float) -> bool:
        """
        Note a failed request.

        :return: True if this starts a new pause, so the caller logs it once
        """
        if self.blocked(host, now):
            return False
        self._until[host] = now + self._seconds
        return True

    def record_success(self, host: str) -> None:
        """Note a request that worked."""
        self._until.pop(host, None)


class OverlapStore:
    """
    The overlaps found so far, kept per edited object so that one object's answer does not
    replace another's.

    Objects are identified by the key sent to the server. The QGIS feature id of each key is kept
    so overlaps can be dropped when the object is deleted or the edit is undone.
    """

    def __init__(self) -> None:
        self._overlaps: Dict[str, Dict[str, List[Overlap]]] = {}
        self._fids: Dict[str, Dict[int, str]] = {}

    def update(self, layer_id: str, checked: Iterable[Tuple[str, Optional[int]]],
               overlaps: Iterable[Overlap]) -> None:
        """
        Store the answer to a request.

        :param layer_id: Id of the edited layer
        :param checked: (key, feature id) of every geometry that was sent; their old overlaps are replaced
        :param overlaps: Overlaps in the answer
        """
        by_key = self._overlaps.setdefault(layer_id, {})
        fids = self._fids.setdefault(layer_id, {})
        for key, fid in checked:
            by_key.pop(key, None)
            if fid is not None:
                fids[fid] = key
        for overlap in overlaps:
            by_key.setdefault(overlap.key, []).append(overlap)

    def retain(self, layer_id: str, alive_fids: Iterable[int]) -> bool:
        """
        Drop the overlaps of objects that no longer have an unsaved geometry (deleted or undone).

        :param layer_id: Id of the edited layer
        :param alive_fids: Ids of the features with an unsaved geometry in the edit buffer
        :return: True if something was dropped
        """
        alive = set(alive_fids)
        by_key = self._overlaps.get(layer_id, {})
        fids = self._fids.get(layer_id, {})
        changed = False
        for fid in [fid for fid in fids if fid not in alive]:
            key = fids.pop(fid)
            if by_key.pop(key, None):
                changed = True
        return changed

    def remove_overlaps(self, layer_id: str, keys: Iterable[str], identities: Iterable[str]) -> None:
        """
        Drop the overlaps with the given layers from the given objects, and keep the overlaps with other layers.

        :param layer_id: Id of the edited layer
        :param keys: Keys of the objects that were changed
        :param identities: Identities of the layers whose overlaps are resolved
        """
        by_key = self._overlaps.get(layer_id, {})
        resolved = set(identities)
        for key in keys:
            kept = [overlap for overlap in by_key.get(key, []) if overlap_identity(overlap) not in resolved]
            if kept:
                by_key[key] = kept
            else:
                by_key.pop(key, None)

    def layer_ids_with_overlaps(self) -> List[str]:
        """Ids of the edited layers that have at least one overlap."""
        return [layer_id for layer_id, by_key in self._overlaps.items() if any(by_key.values())]

    def objects(self, layer_id: str) -> List[Tuple[str, Optional[int], List[Overlap]]]:
        """(key, feature id, overlaps) of every object that has overlaps; the id is None if not known."""
        key_fids = {key: fid for fid, key in self._fids.get(layer_id, {}).items()}
        return [(key, key_fids.get(key), list(group))
                for key, group in self._overlaps.get(layer_id, {}).items() if group]

    def fids(self, layer_id: str) -> List[int]:
        """Feature ids of every object of the layer that has been checked, with or without overlaps."""
        return list(self._fids.get(layer_id, {}))

    def overlaps(self, layer_id: str) -> List[Overlap]:
        """All overlaps of the layer, of every object."""
        return [overlap for group in self._overlaps.get(layer_id, {}).values() for overlap in group]

    def clear(self, layer_id: str) -> None:
        """Forget everything about a layer."""
        self._overlaps.pop(layer_id, None)
        self._fids.pop(layer_id, None)


def build_overlaps_url(wfs_url: str, type_name: str) -> str:
    """
    Build the URL of the GetOverlaps request.

    :param wfs_url: WFS service URL without query string
    :param type_name: WFS type name of the edited layer
    :return: Request URL
    """
    return f"{wfs_url.rstrip('/')}?service=WFS&request=GetOverlaps&typeName={quote(type_name, safe='')}"


def build_request_body(entries: Iterable[SnapshotEntry], deleted_feature_ids: Iterable[str] = ()) -> bytes:
    """
    Build the JSON body of the GetOverlaps request.

    :param entries: Geometries to check
    :param deleted_feature_ids: Primary keys of the objects deleted in the edit buffer, which the server leaves out
    :return: UTF-8 encoded JSON
    """
    features = [
        {"key": entry.key, "featureId": entry.feature_id, "geometry": entry.geometry, "isNew": entry.is_new}
        for entry in entries
    ]
    body: Dict[str, Any] = {"features": features}
    deleted = list(deleted_feature_ids)
    if deleted:
        body["deletedFeatureIds"] = deleted
    return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def parse_overlap_response(content: bytes) -> List[Overlap]:
    """
    Read the GeoJSON FeatureCollection returned by GetOverlaps.

    :param content: Response body
    :return: One Overlap per feature, empty if there are no overlaps
    :raises OverlapResponseError: If the body is not a FeatureCollection
    """
    try:
        document = json.loads(content.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as error:
        raise OverlapResponseError(f"invalid JSON: {error}") from error

    if not isinstance(document, dict) or document.get("type") != "FeatureCollection":
        raise OverlapResponseError("not a FeatureCollection")

    overlaps: List[Overlap] = []
    for feature in document.get("features") or []:
        if not isinstance(feature, dict):
            continue
        properties = feature.get("properties") or {}
        geometry = feature.get("geometry")
        overlaps.append(Overlap(
            key=_text(properties.get("key")),
            layer_code=_text(properties.get("layerCode")),
            layer_title=_text(properties.get("layerTitle")),
            type_name=_text(properties.get("typeName")),
            overlapping_feature_id=_text(properties.get("overlappingFeatureId")),
            area=_number(properties.get("area")),
            geometry=geometry if isinstance(geometry, dict) else None,
            writable=properties.get("writable") is True,
            type_names=_text_list(properties.get("typeNames")),
            repository_layer_code=_text(properties.get("repositoryLayerCode")) or None,
            writable_type_names=(
                _text_list(properties.get("writableTypeNames"))
                if isinstance(properties.get("writableTypeNames"), list) else None),
        ))
    return overlaps


def normalize_type_name(type_name: Optional[str]) -> str:
    """
    Reduce a WFS type name to a form that can be compared: no namespace prefix, lower case.

    :param type_name: Type name such as "UmeMap:Fastigheter" or "Fastigheter"
    :return: Comparable name, empty for None
    """
    if not type_name:
        return ""
    return type_name.strip().split(":")[-1].lower()


def type_name_keys(type_name: Optional[str], type_names: Iterable[str] = ()) -> Set[str]:
    """
    The comparable names that identify a layer on a table: all type names of the table, or the type name alone.

    :param type_name: The type name of the layer
    :param type_names: The type names of every layer on the table; empty from an older server
    """
    keys = {normalize_type_name(name) for name in type_names}
    keys.discard("")
    return keys or ({normalize_type_name(type_name)} - {""})


def matches_type_name(type_name: Optional[str], type_names: Iterable[str], project_type_name: Optional[str]) -> bool:
    """True if a layer in the project, given by its type name, is on the table of the layer given by the server."""
    wanted = normalize_type_name(project_type_name)
    return bool(wanted) and wanted in type_name_keys(type_name, type_names)


def clip_type_names(writable: bool, writable_type_names: Optional[List[str]], type_names: Iterable[str],
                    type_name: Optional[str]) -> List[str]:
    """
    The type names of the layers the user may change.

    :param writable: True if the server says the user may change the objects
    :param writable_type_names: The layers the user may change; None from an older server
    :param type_names: The type names of every layer on the table
    :param type_name: The type name of the layer; used if the server gave no list of type names
    :return: The writable type names; an older server gives the type names of the table if the user may write
    """
    if writable_type_names is not None:
        return list(writable_type_names)
    if not writable:
        return []
    return list(type_names) or ([type_name] if type_name else [])


def common_type_names(first: Iterable[str], second: Iterable[str]) -> List[str]:
    """The type names of the first list that are also in the second, in the order of the first."""
    wanted = {normalize_type_name(name) for name in second}
    return [name for name in first if normalize_type_name(name) in wanted]


def layer_identity(type_name: Optional[str], title: str) -> str:
    """Key of an affected layer: its type name, or its title when the server gave no type name."""
    return normalize_type_name(type_name) or "title:" + (title or "").strip().lower()


def overlap_identity(overlap: Overlap) -> str:
    """The identity of the layer an overlap belongs to."""
    return layer_identity(overlap.type_name, overlap.layer_title)


def allowed_actions(layer: AffectedLayer, edited_type_name: str = "") -> List[str]:
    """
    The choices offered for an affected layer.

    The areas of a layer can only be clipped if the user may read it (the server named it) and write
    to it, and never in the edited layer itself. A layer without a shape can not be clipped at all.

    :param layer: The affected layer
    :param edited_type_name: WFS type name of the edited layer
    :return: Actions, the default first
    """
    if not layer.has_shape:
        return [ACTION_NOTHING]
    actions = [ACTION_CLIP_MINE]
    if layer.writable and layer.type_name and layer.clip_type_names and not is_edited_layer(layer, edited_type_name):
        actions.append(ACTION_CLIP_THEIRS)
    actions.append(ACTION_NOTHING)
    return actions


def sanitize_choices(layers: Iterable[AffectedLayer], choices: Mapping[str, str],
                     edited_type_name: str = "") -> Dict[str, str]:
    """
    One valid choice per layer: the one given, or the default if there is none or it is not allowed.

    :param layers: Affected layers
    :param choices: Layer identity to action
    :param edited_type_name: WFS type name of the edited layer
    """
    result: Dict[str, str] = {}
    for layer in layers:
        allowed = allowed_actions(layer, edited_type_name)
        choice = choices.get(layer.identity)
        result[layer.identity] = choice if choice in allowed else allowed[0]
    return result


@dataclass
class NeighbourStep:
    """Clip the areas of a neighbour layer where they overlap the edited area."""
    identity: str
    title: str
    type_name: str
    overlaps: List[Overlap]
    type_names: List[str] = field(default_factory=list)
    writable_type_names: List[str] = field(default_factory=list)  # the layers the areas may be clipped in


@dataclass
class ExecutionPlan:
    """What to do when the user clicks Perform."""
    neighbours: List[NeighbourStep] = field(default_factory=list)
    own_identities: List[str] = field(default_factory=list)

    def steps(self) -> List[Tuple[str, Any]]:
        """The steps in the order they are done: neighbour layers first, then the edited area."""
        steps: List[Tuple[str, Any]] = [("neighbour", step) for step in self.neighbours]
        if self.own_identities:
            steps.append(("own", list(self.own_identities)))
        return steps


def build_plan(layers: Iterable[AffectedLayer], choices: Mapping[str, str], overlaps: Iterable[Overlap],
               edited_type_name: str = "") -> ExecutionPlan:
    """
    Turn the choice per layer into steps.

    :param layers: Affected layers
    :param choices: Layer identity to action
    :param overlaps: All overlaps of the edited layer
    :param edited_type_name: WFS type name of the edited layer
    """
    layers = list(layers)
    overlaps = list(overlaps)
    valid = sanitize_choices(layers, choices, edited_type_name)
    plan = ExecutionPlan()
    for layer in layers:
        action = valid[layer.identity]
        if action == ACTION_CLIP_MINE:
            plan.own_identities.append(layer.identity)
        elif action == ACTION_CLIP_THEIRS:
            plan.neighbours.append(NeighbourStep(
                identity=layer.identity, title=layer.title, type_name=layer.type_name,
                type_names=layer.type_names, writable_type_names=layer.clip_type_names,
                overlaps=[overlap for overlap in overlaps if overlap_identity(overlap) == layer.identity]))
    return plan


def filter_objects(objects: Iterable[Tuple[str, Optional[int], List[Overlap]]],
                   identities: Iterable[str]) -> List[Tuple[str, Optional[int], List[Overlap]]]:
    """Keep only the overlaps of the given layers; objects with none left are dropped."""
    wanted = set(identities)
    result = []
    for key, fid, overlaps in objects:
        kept = [overlap for overlap in overlaps if overlap_identity(overlap) in wanted]
        if kept:
            result.append((key, fid, kept))
    return result


def neighbour_ids(overlaps: Iterable[Overlap]) -> Tuple[Dict[str, List[str]], int]:
    """
    Group the overlapped neighbour objects.

    :param overlaps: Overlaps with one neighbour layer
    :return: (primary key of neighbour object -> keys of the edited objects that overlap it,
        number of overlaps whose neighbour object is not known)
    """
    by_id: Dict[str, List[str]] = {}
    unknown = 0
    for overlap in overlaps:
        if not overlap.overlapping_feature_id.strip():
            unknown += 1
            continue
        keys = by_id.setdefault(overlap.overlapping_feature_id.strip(), [])
        if overlap.key not in keys:
            keys.append(overlap.key)
    return by_id, unknown


def pick_pk_field(field_names: Iterable[str]) -> Optional[str]:
    """The attribute that holds the primary key of the features of a layer, None if there is none."""
    by_lower = {name.lower(): name for name in field_names}
    for candidate in FEATURE_ID_FIELDS:
        if candidate.lower() in by_lower:
            return by_lower[candidate.lower()]
    return None


def object_count_text(count: int, tr: Callable[[str], str]) -> str:
    """The number of overlapped objects in a layer as text, e.g. "2 objects"."""
    return tr("1 object") if count == 1 else tr("{0} objects").format(count)


def own_layer_count_text(count: int, tr: Callable[[str], str]) -> str:
    """The number of other objects in the edited layer that the area overlaps, e.g. "2 other objects in the layer"."""
    if count == 1:
        return tr("1 other object in the same layer")
    return tr("{0} other objects in the same layer").format(count)


def action_explanation(layer: AffectedLayer, action: str, tr: Callable[[str], str], edited_title: str,
                       edited_type_name: str = "") -> str:
    """What a choice means, in one sentence, shown under the choice in step 2."""
    if action == ACTION_CLIP_MINE:
        if is_edited_layer(layer, edited_type_name):
            return tr("Your area is reduced so that it ends at the other areas in {0}.").format(layer.title)
        return tr("Your area is reduced so that it ends at the border to {0}. {0} is not changed.").format(layer.title)
    if action == ACTION_CLIP_THEIRS:
        return tr("Your area is kept whole. The areas in {0} are reduced and must be saved before {1}.").format(
            layer.title, edited_title)
    return tr("The overlap remains, and the system will refuse to save.")


def action_description(layer: AffectedLayer, action: str, tr: Callable[[str], str]) -> str:
    """The text of the summary step for one layer: what will happen to it, without the name of the layer."""
    if action == ACTION_CLIP_MINE:
        return tr("Your area is clipped where it overlaps.")
    if action == ACTION_CLIP_THEIRS:
        text = tr("The areas in the layer are clipped where they overlap your area.")
        if not layer.in_map:
            text += " " + tr("The layer is added to the map.")
        return text
    return tr("Nothing is done.")


def clipped_neighbour_titles(layers: Iterable[AffectedLayer], choices: Mapping[str, str],
                             edited_type_name: str = "") -> List[str]:
    """The titles of the neighbour layers that are to be clipped, in the order the layers are shown."""
    layers = list(layers)
    valid = sanitize_choices(layers, choices, edited_type_name)
    return [layer.title for layer in layers if valid[layer.identity] == ACTION_CLIP_THEIRS]


def save_order(neighbour_titles: Iterable[str], edited_title: str) -> List[str]:
    """The order to save in: the neighbour layers first, each once, and the edited layer last, once."""
    order: List[str] = []
    for title in neighbour_titles:
        if title != edited_title and title not in order:
            order.append(title)
    if edited_title:
        order.append(edited_title)
    return order


def save_order_text(neighbour_titles: Iterable[str], edited_title: str, tr: Callable[[str], str],
                    done: bool = False, emphasis: Callable[[str], str] = lambda name: name) -> str:
    """
    The note that clipped neighbour layers are not saved, with the order to save in as a numbered list.

    :param neighbour_titles: Titles of the clipped neighbour layers
    :param edited_title: Title of the edited layer
    :param done: True if the layers have been clipped, False if they will be
    :param emphasis: Marks up a layer name in the text, e.g. to make it bold; the list is then HTML
    :return: The text, empty if no neighbour layer is clipped
    """
    titles = [title for title in neighbour_titles if title != edited_title]
    if not titles:
        return ""
    text = tr("The areas in {0} are clipped but not saved." if done
              else "The areas in {0} will be clipped but not saved.")
    names = ", ".join(emphasis(title) for title in dict.fromkeys(titles))
    items = "".join(f"<li>{emphasis(title)}</li>" for title in save_order(titles, edited_title))
    return f"{text.format(names)}<br>{tr('Save in this order:')}<ol style=\"margin: 2px 0 0 0;\">{items}</ol>"


def save_notice(layers: Iterable[AffectedLayer], choices: Mapping[str, str], tr: Callable[[str], str],
                edited_title: str, edited_type_name: str = "",
                emphasis: Callable[[str], str] = lambda name: name) -> str:
    """
    The note that clipped neighbour layers are not saved, with the order to save the layers in.

    :param emphasis: Marks up a layer name in the text, e.g. to make it bold
    :return: The text, empty if no neighbour layer is clipped
    """
    titles = clipped_neighbour_titles(layers, choices, edited_type_name)
    return save_order_text(titles, edited_title, tr, emphasis=emphasis)


def same_service(url_a: Optional[str], url_b: Optional[str]) -> bool:
    """True if two WFS service URLs point at the same service (query string, case and a final slash ignored)."""
    def key(url: Optional[str]) -> tuple:
        parts = urlsplit((url or "").strip())
        return parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/").lower()
    return bool(url_a) and bool(url_b) and key(url_a) == key(url_b)


def affected_layers(overlaps: Iterable[Overlap], existing_layers: Iterable[Tuple[Optional[str], Optional[str]]],
                    service_url: str, unknown_title: str = "") -> List[AffectedLayer]:
    """
    List the layers the overlaps touch, once each, and tell which are already in the map.

    :param overlaps: Overlaps from the server
    :param existing_layers: (WFS service URL, WFS type name) of the layers in the project
    :param service_url: WFS service URL of the edited layer, which the affected layers belong to
    :param unknown_title: Title of a layer that the server named neither by type name nor by title
    :return: Unique layers in order of first appearance, sorted by title
    """
    existing = {normalize_type_name(name) for url, name in existing_layers if same_service(url, service_url)}
    accumulators: Dict[str, AffectedLayer] = {}
    seen_objects: Dict[str, set] = {}

    for overlap in overlaps:
        identity = overlap_identity(overlap)
        layer = accumulators.get(identity)
        if layer is None:
            known_title = overlap.layer_title or overlap.type_name
            layer = AffectedLayer(
                title=known_title or unknown_title,
                type_name=overlap.type_name,
                in_map=bool(type_name_keys(overlap.type_name, overlap.type_names) & existing),
                writable=overlap.writable,
                type_names=overlap.type_names,
                writable_type_names=overlap.clip_type_names,
                unknown=not known_title,
            )
            accumulators[identity] = layer
        layer.writable = layer.writable and overlap.writable
        layer.writable_type_names = common_type_names(layer.writable_type_names, overlap.clip_type_names)
        layer.has_shape = layer.has_shape and overlap.geometry is not None
        object_id = overlap.overlapping_feature_id.strip()
        if not object_id or object_id not in seen_objects.setdefault(identity, set()):
            layer.overlap_count += 1  # the number of objects: one object can be hit by several edited areas
        if object_id:
            seen_objects[identity].add(object_id)
        layer.area += overlap.area

    for layer in accumulators.values():
        layer.writable = layer.writable and bool(layer.writable_type_names)
        if layer.writable:
            # The areas are clipped in a layer the user may change, so that is the layer that has to be in the map
            layer.in_map = bool(type_name_keys(layer.type_name, layer.writable_type_names) & existing)
    return sorted(accumulators.values(), key=lambda item: item.title.lower())


def read_feature_id(values: Mapping[str, Any]) -> Optional[str]:
    """
    Find the primary key of a feature from its attribute values.

    :param values: Attribute name to value
    :return: The key as text, None if no key attribute has a value
    """
    by_name = {str(name).lower(): value for name, value in values.items()}

    for candidate in FEATURE_ID_FIELDS:
        value = by_name.get(candidate.lower())
        if _is_blank(value):
            continue
        return str(value).strip()
    return None


def geojson_to_wkt(geometry: Optional[Mapping[str, Any]]) -> Optional[str]:
    """
    Convert a GeoJSON geometry to WKT (x and y only).

    :param geometry: GeoJSON geometry object
    :return: WKT, None if the geometry is missing or of an unknown type
    """
    if not isinstance(geometry, Mapping):
        return None

    kind = geometry.get("type")
    try:
        if kind == "GeometryCollection":
            parts = [geojson_to_wkt(part) for part in geometry.get("geometries") or []]
            if any(part is None for part in parts):
                return None
            return "GEOMETRYCOLLECTION EMPTY" if not parts else f"GEOMETRYCOLLECTION ({', '.join(parts)})"

        coordinates = geometry.get("coordinates")
        if kind == "Point":
            return "POINT EMPTY" if not coordinates else f"POINT ({_position(coordinates)})"
        if kind == "MultiPoint":
            return _wkt("MULTIPOINT", coordinates, lambda c: "(" + ", ".join(f"({_position(p)})" for p in c) + ")")
        if kind == "LineString":
            return _wkt("LINESTRING", coordinates, _ring)
        if kind == "MultiLineString":
            return _wkt("MULTILINESTRING", coordinates, lambda c: _join(c, _ring))
        if kind == "Polygon":
            return _wkt("POLYGON", coordinates, lambda c: _join(c, _ring))
        if kind == "MultiPolygon":
            return _wkt("MULTIPOLYGON", coordinates, lambda c: _join(c, lambda p: _join(p, _ring)))
    except (TypeError, ValueError, IndexError):
        return None
    return None


def polygonal_geometry(geometry: Optional[Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
    """
    Keep only the polygon parts of a GeoJSON geometry, for a layer that holds polygons.

    :param geometry: GeoJSON geometry object, possibly a GeometryCollection
    :return: A Polygon or MultiPolygon, None if there is no polygon part
    """
    polygons: List[Any] = []
    _collect_polygons(geometry, polygons)
    if not polygons:
        return None
    if len(polygons) == 1:
        return {"type": "Polygon", "coordinates": polygons[0]}
    return {"type": "MultiPolygon", "coordinates": polygons}


def _collect_polygons(geometry: Optional[Mapping[str, Any]], polygons: List[Any]) -> None:
    if not isinstance(geometry, Mapping):
        return
    kind = geometry.get("type")
    coordinates = geometry.get("coordinates")
    if kind == "Polygon" and coordinates:
        polygons.append(coordinates)
    elif kind == "MultiPolygon" and coordinates:
        polygons.extend(polygon for polygon in coordinates if polygon)
    elif kind == "GeometryCollection":
        for part in geometry.get("geometries") or []:
            _collect_polygons(part, polygons)


def padded_extent(min_x: float, min_y: float, max_x: float, max_y: float, margin: float = 0.25,
                  min_size: float = MIN_EXTENT_SIZE) -> tuple:
    """
    Grow an extent by a margin, and to a minimum size, so a thin overlap is still visible.

    :param min_x: West edge
    :param min_y: South edge
    :param max_x: East edge
    :param max_y: North edge
    :param margin: Fraction of the larger side added on each side
    :param min_size: Smallest side before the margin, in layer units
    :return: (min_x, min_y, max_x, max_y)
    """
    width = max(max_x - min_x, min_size)
    height = max(max_y - min_y, min_size)
    pad = max(width, height) * margin
    center_x = (min_x + max_x) / 2.0
    center_y = (min_y + max_y) / 2.0
    return (center_x - width / 2.0 - pad, center_y - height / 2.0 - pad,
            center_x + width / 2.0 + pad, center_y + height / 2.0 + pad)


def _wkt(name: str, coordinates: Any, render) -> Optional[str]:
    if not coordinates:
        return f"{name} EMPTY"
    return f"{name} {render(coordinates)}"


def _position(position: Any) -> str:
    return f"{float(position[0])!r} {float(position[1])!r}"


def _ring(positions: Any) -> str:
    return "(" + ", ".join(_position(position) for position in positions) + ")"


def _join(items: Any, render) -> str:
    return "(" + ", ".join(render(item) for item in items) + ")"


def _is_blank(value: Any) -> bool:
    if value is None:
        return True
    is_null = getattr(value, "isNull", None)
    if callable(is_null) and type(value).__name__ == "QVariant":
        return bool(is_null())
    return isinstance(value, str) and not value.strip()


def _text_list(value: Any) -> List[str]:
    if not isinstance(value, list):
        return []
    return [_text(item) for item in value if _text(item)]


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _number(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0
