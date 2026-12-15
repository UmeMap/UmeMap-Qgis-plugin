# -*- coding: utf-8 -*-
"""
Overlap Defaults - Recalculates the attributes whose default value depends on the geometry.

Trimming and clipping change the geometry of an object, so a field like Area with the default value
round($area, 2) must follow it. The value is evaluated like QGIS does when a new object is drawn: with the
layer's expression context, so $area uses the ellipsoid and units of the project, and it is converted to the
type of the field. A field is left as it was if its expression fails or its value does not fit the field.
"""

from typing import Any, Dict, List, Optional

from qgis.core import NULL, QgsExpression, QgsExpressionContext, QgsFeature, QgsField, QgsGeometry, QgsVectorLayer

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
    :return: Field index to value of the type of the field; a field whose value failed is left out
    """
    if not indexes or not feature.hasGeometry():
        return {}
    context = layer.createExpressionContext()
    context.setFields(layer.fields())
    context.setFeature(feature)
    values: Dict[int, Any] = {}
    for index in indexes:
        value = _evaluate(layer.defaultValueDefinition(index).expression(), context)
        value = None if value is None else _converted(layer.fields().at(index), value)
        if value is not None:
            values[index] = value
    return values


def _evaluate(text: str, context: QgsExpressionContext) -> Optional[Any]:
    """The value of an expression; None if it could not be evaluated or is NULL."""
    expression = QgsExpression(text)
    expression.prepare(context)
    value = expression.evaluate(context)
    if expression.hasParserError() or expression.hasEvalError() or value is None or value == NULL:
        return None
    return value


def _converted(field: QgsField, value: Any) -> Optional[Any]:
    """
    The value converted to the type of the field; None if it does not fit.

    QgsField.convertCompatible changes its argument in place. PyQGIS returns it with the result as a tuple
    (ok, value) in some versions and only the result in others, where the value is then as it was.
    """
    result = field.convertCompatible(value)
    if isinstance(result, tuple):
        succeeded = bool(result[0])
        converted = result[1] if len(result) > 1 else value
    else:
        succeeded, converted = bool(result), value
    return converted if succeeded and converted is not None and converted != NULL else None


def recalculate_changed_object(layer: QgsVectorLayer, feature: QgsFeature, geometry: QgsGeometry,
                               indexes: List[int]) -> None:
    """
    Write the recalculated values to an existing object whose geometry was just changed, in the open edit command.

    :param layer: The layer in edit mode
    :param feature: The object, as it was before or after the geometry change
    :param geometry: The new geometry of the object
    :param indexes: Fields to recalculate, from geometry_default_fields
    """
    if not indexes:
        return
    changed = QgsFeature(feature)
    changed.setGeometry(geometry)
    old = {index: changed.attribute(index) for index in indexes}
    for index, value in values_to_write(old, evaluate_geometry_defaults(layer, changed, indexes)).items():
        layer.changeAttributeValue(feature.id(), index, value, old[index])
