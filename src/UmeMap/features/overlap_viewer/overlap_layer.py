# -*- coding: utf-8 -*-
"""
Overlap Layer - Draws the overlap areas in a temporary layer directly above the edited layer.
"""

from typing import Callable, List, Optional

from qgis.core import (
    Qgis, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeature, QgsFillSymbol, QgsGeometry,
    QgsMarkerLineSymbolLayer, QgsMarkerSymbol, QgsProject, QgsRectangle, QgsSingleSymbolRenderer, QgsVectorLayer,
)

from ...ui.utils import log
from .layer_placement import add_above
from .overlap_model import (
    MIN_EXTENT_SIZE, MIN_EXTENT_SIZE_DEGREES, Overlap, geojson_to_wkt, padded_extent, polygonal_geometry,
)

FILL_COLOR = "255,0,0,90"
LINE_COLOR = "255,0,0,255"
# Custom property that marks the layer as the plugin's overlap layer, also after the project has been saved
LAYER_MARKER = "umemap_overlap_layer"
FIELDS = "field=layerTitle:string&field=overlappingFeatureId:string&field=area:double&field=typeName:string"


class OverlapLayer:
    """The temporary layer with the overlap areas; there is at most one."""

    def __init__(self, iface, name: str, on_created: Optional[Callable[[QgsVectorLayer], None]] = None):
        """
        :param iface: QGIS interface
        :param name: Name of the layer in the layer tree
        :param on_created: Called with the layer each time it has been created and added to the project
        """
        self._iface = iface
        self._name = name
        self._on_created = on_created
        self._layer_id: Optional[str] = None
        self._edited_layer_id: Optional[str] = None

    def update(self, overlaps: List[Overlap], crs: QgsCoordinateReferenceSystem, edited_layer_id: str) -> None:
        """
        Fill the layer with the overlap areas, creating it above the edited layer if needed.

        The layer is removed if none of the overlaps has an area to draw.

        :param overlaps: All overlaps of the edited layer
        :param crs: CRS of the geometries, the CRS of the edited layer
        :param edited_layer_id: Id of the edited layer
        """
        features = self._features(overlaps)
        if not features:
            self.remove()
            return

        layer = self._existing()
        if layer is None or layer.crs() != crs or self._edited_layer_id != edited_layer_id:
            self.remove()
            layer = self._create(crs, edited_layer_id)
        else:
            provider = layer.dataProvider()
            provider.deleteFeatures(layer.allFeatureIds())

        added, _ = layer.dataProvider().addFeatures(features)
        if not added:
            log(f"Could not add the overlap areas to the layer '{self._name}'.", Qgis.MessageLevel.Warning)
        layer.updateExtents()
        layer.triggerRepaint()

    def remove(self) -> None:
        """Remove the layer from the project."""
        layer = self._existing()
        self._layer_id = None
        self._edited_layer_id = None
        if layer is not None:
            QgsProject.instance().removeMapLayer(layer.id())

    def zoom_if_out_of_view(self) -> None:
        """Zoom to the overlaps unless they are already in the visible map."""
        layer = self._existing()
        if layer is None:
            return

        canvas = self._iface.mapCanvas()
        bounds = layer.extent()
        destination = canvas.mapSettings().destinationCrs()
        if destination.isValid() and layer.crs().isValid() and destination != layer.crs():
            transform = QgsCoordinateTransform(layer.crs(), destination, QgsProject.instance())
            bounds = transform.transformBoundingBox(bounds)

        if canvas.extent().contains(bounds):
            return

        min_size = MIN_EXTENT_SIZE_DEGREES if destination.isGeographic() else MIN_EXTENT_SIZE
        min_x, min_y, max_x, max_y = padded_extent(
            bounds.xMinimum(), bounds.yMinimum(), bounds.xMaximum(), bounds.yMaximum(), min_size=min_size)
        canvas.setExtent(QgsRectangle(min_x, min_y, max_x, max_y))
        canvas.refresh()

    def _existing(self) -> Optional[QgsVectorLayer]:
        if self._layer_id is None:
            return None
        layer = QgsProject.instance().mapLayer(self._layer_id)
        return layer if isinstance(layer, QgsVectorLayer) else None

    def _create(self, crs: QgsCoordinateReferenceSystem, edited_layer_id: str) -> QgsVectorLayer:
        layer = QgsVectorLayer(f"Polygon?{FIELDS}", self._name, "memory")
        layer.setCrs(crs)
        # Stops QGIS from asking about unsaved temporary layers when the project is closed
        layer.setCustomProperty("skipMemoryLayersCheck", 1)
        layer.setCustomProperty(LAYER_MARKER, 1)
        try:
            layer.setReadOnly(True)
        except Exception as error:  # nosec B110 - an older QGIS; the layer is only edited by the plugin
            log(f"Could not make the overlap layer read-only: {error}", Qgis.MessageLevel.Info)
        layer.setRenderer(QgsSingleSymbolRenderer(_build_symbol()))

        add_above(layer, edited_layer_id)
        self._layer_id = layer.id()
        self._edited_layer_id = edited_layer_id
        if self._on_created is not None:
            self._on_created(layer)
        return layer

    @staticmethod
    def _features(overlaps: List[Overlap]) -> List[QgsFeature]:
        fields_layer = QgsVectorLayer(f"Polygon?{FIELDS}", "fields", "memory")
        features: List[QgsFeature] = []
        for overlap in overlaps:
            wkt = geojson_to_wkt(polygonal_geometry(overlap.geometry))
            geometry = QgsGeometry.fromWkt(wkt) if wkt else None
            if geometry is None or geometry.isNull() or geometry.isEmpty():
                continue
            feature = QgsFeature(fields_layer.fields())
            feature.setGeometry(geometry)
            feature.setAttributes(
                [overlap.layer_title, overlap.overlapping_feature_id, overlap.area, overlap.type_name])
            features.append(feature)
        return features


def remove_marked_layers() -> int:
    """
    Remove every overlap layer from the project, for instance one that was saved with the project.

    :return: Number of layers removed
    """
    project = QgsProject.instance()
    stale = [layer.id() for layer in project.mapLayers().values() if layer.customProperty(LAYER_MARKER) is not None]
    for layer_id in stale:
        project.removeMapLayer(layer_id)
    return len(stale)


class StaleLayerCleaner:
    """Removes overlap layers that were saved with a project, now and each time a project has been read."""

    def __init__(self):
        self._connected = False

    def start(self) -> None:
        """Remove stale layers from the open project and from every project read from now on."""
        remove_marked_layers()
        if not self._connected:
            QgsProject.instance().readProject.connect(self._on_project_read)
            self._connected = True

    def stop(self) -> None:
        """Stop listening for projects being read."""
        if not self._connected:
            return
        self._connected = False
        try:
            QgsProject.instance().readProject.disconnect(self._on_project_read)
        except (TypeError, RuntimeError):  # nosec B110 - the project is already gone
            pass

    def _on_project_read(self, _document) -> None:
        remove_marked_layers()


def _build_symbol() -> QgsFillSymbol:
    """Red translucent fill, red outline and a marker on every vertex."""
    symbol = QgsFillSymbol.createSimple({
        "color": FILL_COLOR,
        "outline_color": LINE_COLOR,
        "outline_width": "0.7",
    })
    try:
        marker = QgsMarkerSymbol.createSimple({
            "name": "circle",
            "color": "255,255,255,255",
            "outline_color": LINE_COLOR,
            "outline_width": "0.5",
            "size": "2.6",
        })
        marker_line = QgsMarkerLineSymbolLayer(False)
        marker_line.setSubSymbol(marker)
        placement = getattr(getattr(Qgis, "MarkerLinePlacement", None), "Vertex", None)
        if placement is None:
            placement = QgsMarkerLineSymbolLayer.Vertex
        marker_line.setPlacement(placement)
        symbol.appendSymbolLayer(marker_line)
    except Exception as error:  # nosec B110 - the fill and outline are enough without vertex markers
        log(f"Could not add vertex markers to the overlap layer: {error}", Qgis.MessageLevel.Info)
    return symbol
