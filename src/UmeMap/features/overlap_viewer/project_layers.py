# -*- coding: utf-8 -*-
"""
Project Layers - Finds the WFS layers in the project by service and type name.
"""

from typing import Iterable, List, Optional, Tuple

from qgis.core import QgsProject, QgsVectorLayer

from ...core.wfs_utils import parse_wfs_data_source
from .overlap_model import matches_type_name, same_service


def project_wfs_layers() -> List[Tuple[Optional[str], Optional[str]]]:
    """(WFS service URL, WFS type name) of the vector layers in the project."""
    layers: List[Tuple[Optional[str], Optional[str]]] = []
    for layer in QgsProject.instance().mapLayers().values():
        if isinstance(layer, QgsVectorLayer):
            layers.append(parse_wfs_data_source(layer))
    return layers


def find_wfs_layer(wfs_url: str, type_name: str, exclude_layer_id: str = "",
                   type_names: Iterable[str] = ()) -> Optional[QgsVectorLayer]:
    """
    The valid project layer that shows the given WFS layer of the given service.

    :param wfs_url: WFS service URL
    :param type_name: WFS type name
    :param exclude_layer_id: Id of a layer that is not wanted, e.g. the edited layer
    :param type_names: Type names of every layer on the same table; any of them is a match
    """
    type_names = list(type_names)
    for candidate in QgsProject.instance().mapLayers().values():
        if not isinstance(candidate, QgsVectorLayer) or candidate.id() == exclude_layer_id or not candidate.isValid():
            continue
        url, name = parse_wfs_data_source(candidate)
        if matches_type_name(type_name, type_names, name) and same_service(url, wfs_url):
            return candidate
    return None


def find_writable_wfs_layer(wfs_url: str, writable_type_names: Iterable[str],
                            exclude_layer_id: str = "") -> Optional[QgsVectorLayer]:
    """
    The valid project layer of the given service that the user may change, i.e. one of the given type names.

    :param wfs_url: WFS service URL
    :param writable_type_names: Type names of the layers on the table that the user may change
    :param exclude_layer_id: Id of a layer that is not wanted, e.g. the edited layer
    """
    writable_type_names = list(writable_type_names)
    for candidate in QgsProject.instance().mapLayers().values():
        if not isinstance(candidate, QgsVectorLayer) or candidate.id() == exclude_layer_id or not candidate.isValid():
            continue
        url, name = parse_wfs_data_source(candidate)
        if same_service(url, wfs_url) and any(matches_type_name(wanted, [], name) for wanted in writable_type_names):
            return candidate
    return None
