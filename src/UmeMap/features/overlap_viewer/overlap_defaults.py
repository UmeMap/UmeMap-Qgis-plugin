# -*- coding: utf-8 -*-
"""
Overlap Defaults - Recalculates the attributes whose default value depends on the geometry.

Trimming and clipping change the geometry of an object, so a field like Area with the default value
round($area, 2) must follow it. The value is evaluated like QGIS does when a new object is drawn: with the
layer's expression context, so $area uses the ellipsoid and units of the project. A field is not touched if
its expression fails; it keeps the value it had.
"""

from typing import Any, Dict, List, Optional

from qgis.core import (
    QgsExpression, QgsExpressionContext, QgsExpressionContextUtils, QgsFeature, QgsGeometry, QgsVectorLayer,
)

from .overlap_model import default_expression_fields, values_to_write


def geometry_default_fields(layer: QgsVectorLayer) -> List[int]:
    """Indexes of the fields whose default value is an expression that uses the geometry of the object."""
    fields = layer.fields()
    expressions = [layer.defaultValueDefinition(index).expression() for index in range(fields.count())]
    result = []
    for index in default_expression_fields(fields.names(), expressions):
        expression = QgsExpression(expressions[index])
        if not expression.hasParserError() and expression.needsGeometry():
            result.append(index)
    return result


def evaluate_geometry_defaults(layer: QgsVectorLayer, feature: QgsFeature, indexes: List[int]) -> Dict[int, Any]:
    """
    The default values of the given fields for an object, evaluated with its current geometry and attributes.

    :param layer: The layer the object belongs to
    :param feature: The object, with the geometry the values are for
    :param indexes: Fields to evaluate, from geometry_default_fields
    :return: Field index to value; a field whose expression failed is left out
    """
    if not indexes or not feature.hasGeometry():
        return {}
    context = QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(layer))
    context.setFields(layer.fields())
    context.setFeature(feature)
    values: Dict[int, Any] = {}
    for index in indexes:
        value = _evaluate(layer.defaultValueDefinition(index).expression(), context)
        if value is not None:
            values[index] = value
    return values


def _evaluate(text: str, context: QgsExpressionContext) -> Optional[Any]:
    """The value of an expression; None if it could not be evaluated."""
    expression = QgsExpression(text)
    expression.prepare(context)
    value = expression.evaluate(context)
    if expression.hasParserError() or expression.hasEvalError():
        return None
    return value


def recalculate_changed_object(layer: QgsVectorLayer, fid: int, geometry: QgsGeometry, indexes: List[int]) -> int:
    """
    Write the recalculated values to an existing object whose geometry was just changed, in the open edit command.

    :param layer: The layer in edit mode
    :param fid: Feature id of the object
    :param geometry: The new geometry of the object
    :param indexes: Fields to recalculate, from geometry_default_fields
    :return: How many attributes were changed
    """
    if not indexes:
        return 0
    feature = layer.getFeature(fid)
    if not feature.isValid():
        return 0
    feature.setGeometry(geometry)
    old = {index: feature.attribute(index) for index in indexes}
    written = 0
    for index, value in values_to_write(old, evaluate_geometry_defaults(layer, feature, indexes)).items():
        if layer.changeAttributeValue(fid, index, value, old[index]):
            written += 1
    return written
