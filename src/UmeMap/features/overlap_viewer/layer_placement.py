# -*- coding: utf-8 -*-
"""
Layer Placement - Puts layers next to the edited layer in the layer tree.
"""

from typing import Callable, List, Optional

from qgis.core import QgsLayerTree, QgsMapLayer, QgsProject

from .overlap_model import index_above, index_below


def add_above(layer: QgsMapLayer, edited_layer_id: str) -> None:
    """
    Add a layer to the project directly above the edited layer, in the same group.

    The layer goes first in the layer tree if the edited layer is not in the tree.

    :param layer: Layer to add
    :param edited_layer_id: Id of the edited layer
    """
    _insert(layer, edited_layer_id, lambda order: index_above(order, edited_layer_id))


def add_below(layer: QgsMapLayer, edited_layer_id: str, offset: int = 0) -> None:
    """
    Add a layer to the project below the edited layer, in the same group.

    :param layer: Layer to add
    :param edited_layer_id: Id of the edited layer
    :param offset: Number of layers already added below the edited layer, so they keep their order
    """
    _insert(layer, edited_layer_id, lambda order: index_below(order, edited_layer_id, offset))


def _insert(layer: QgsMapLayer, edited_layer_id: str,
            index_in: Callable[[List[Optional[str]]], Optional[int]]) -> None:
    project = QgsProject.instance()
    root = project.layerTreeRoot()
    project.addMapLayer(layer, False)

    node = root.findLayer(edited_layer_id)
    parent = node.parent() if node is not None else None
    if parent is None:
        root.insertLayer(0, layer)
        return

    order: List[Optional[str]] = [
        child.layerId() if QgsLayerTree.isLayer(child) else None for child in parent.children()]
    index = index_in(order)
    parent.insertLayer(0 if index is None else index, layer)
