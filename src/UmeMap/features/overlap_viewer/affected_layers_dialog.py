# -*- coding: utf-8 -*-
"""
Affected Layers Dialog - Steps through what to do about overlaps with other layers.

Step 1 lists the layers the overlaps touch and offers to add the missing ones to the map. Step 2
asks what to do per layer: clip the edited area, clip the areas in that layer, or nothing. Step 3
summarises, offers to split an area that becomes several parts, and carries the choices out when
the user clicks Perform. The edited layer is shown apart from the other layers in every step. A step
indicator at the top shows where the user is.
"""

from dataclasses import dataclass
from html import escape
from typing import Callable, Dict, List, Optional

from qgis.core import Qgis, QgsProject, QgsVectorLayer
from qgis.PyQt.QtCore import QLocale, QSize, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QColor, QFont, QPalette
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
)

from ...core.wfs_utils import build_wfs_layer_uri
from ...ui.utils import log
from .icons import material_icon, material_pixmap
from .layer_placement import add_below
from .overlap_model import (
    ACTION_CLIP_MINE, ACTION_CLIP_THEIRS, PART_REMOVE, SPLIT_OWN, AffectedLayer, Overlap, SplitItem, action_description,
    action_explanation, affected_layers, allowed_actions, is_edited_layer, object_count_text, own_layer_count_text,
    PartChoices, parts_signature, parts_summary, resolve_part_choices, sanitize_choices, save_notice,
    save_order_text, small_parts_note, small_parts_text, split_note, unsaved_area_note,
)
from .parts_widget import PartHighlighter, PartsTable, use_plain_list_view
from .project_layers import project_wfs_layers

STEP_COUNT = 3
MARGIN = 12
MAX_SUMMARY_HEIGHT = 520
SPACING = 8
ICON_SIZE = 18
BADGE_SIZE = 24
STATE_SLOT_WIDTH = 175
COMBO_MIN_WIDTH = 230
ACTION_ICONS = {ACTION_CLIP_MINE: "content_cut", ACTION_CLIP_THEIRS: "vertical_split"}
NO_ACTION_ICON = "block"

# Colours of the UmeMap web client; everything else follows the palette of QGIS
ACCENT = "#006e1e"
ACCENT_HOVER = "#00a01e"
ACCENT_TEXT_LIGHT = "#006e1e"
ACCENT_TEXT_DARK = "#3dbb57"
WARNING = "#f59e0b"
DIALOG_NAME = "overlapDialog"


@dataclass(frozen=True)
class _Theme:
    """The colours the dialog needs, worked out from the palette; Qt style sheets have no variables."""
    accent_text: QColor
    muted: QColor
    border: str
    soft_border: str
    tint_color: QColor
    hover: str
    muted_css: str
    caution_bg: str
    caution_border: str

    @property
    def tint(self) -> str:
        """The tint as a style sheet colour."""
        return _rgba(self.tint_color)


def _rgba(color: QColor, alpha: Optional[float] = None) -> str:
    alpha = color.alphaF() if alpha is None else alpha
    return f"rgba({color.red()},{color.green()},{color.blue()},{alpha:.2f})"


def _theme() -> _Theme:
    palette = QApplication.palette()
    dark = palette.color(QPalette.ColorRole.Window).lightness() < 128
    text = palette.color(QPalette.ColorRole.WindowText)
    muted = QColor(text)
    muted.setAlphaF(0.65)
    return _Theme(
        accent_text=QColor(ACCENT_TEXT_DARK if dark else ACCENT_TEXT_LIGHT), muted=muted,
        border="rgba(128,128,128,0.45)", soft_border="rgba(128,128,128,0.28)",
        tint_color=QColor(0, 160, 30, 36), hover="rgba(0,160,30,0.10)",
        muted_css=_rgba(muted), caution_bg="rgba(245,158,11,0.22)", caution_border="rgba(245,158,11,0.85)")


def _stylesheet(theme: _Theme) -> str:
    """The style of the dialog; every rule starts with the object name of the dialog, so nothing else is styled."""
    d = f"#{DIALOG_NAME}"
    return f"""
{d} QPushButton {{ background: transparent; border: 1px solid {theme.border}; border-radius: 8px;
    padding: 5px 14px; font-weight: 600; min-height: 20px; }}
{d} QPushButton#small {{ padding: 2px 10px; min-height: 16px; font-weight: 500; }}
{d} QPushButton:hover {{ background: {theme.hover}; }}
{d} QPushButton:focus {{ border: 1px solid {ACCENT_HOVER}; }}
{d} QPushButton:disabled {{ color: {theme.muted_css}; border-color: {theme.soft_border}; }}
{d} QPushButton#primary {{ background: {ACCENT}; color: #ffffff; border: 1px solid {ACCENT}; }}
{d} QPushButton#primary:hover {{ background: {ACCENT_HOVER}; border-color: {ACCENT_HOVER}; }}
{d} QPushButton#primary:disabled {{ background: rgba(0,110,30,0.45); color: rgba(255,255,255,0.7);
    border-color: transparent; }}
{d} QComboBox {{ background: palette(base); border: 1px solid {theme.border}; border-radius: 8px;
    padding: 5px 8px; min-height: 20px; }}
{d} QComboBox:focus, {d} QComboBox:on {{ border: 1px solid {ACCENT_HOVER}; }}
{d} QComboBox QAbstractItemView {{ background: palette(base); color: palette(text);
    border: 1px solid {theme.border}; selection-background-color: {ACCENT}; selection-color: #ffffff;
    outline: 0; padding: 2px; }}
{d} QComboBox QAbstractItemView::item {{ background: transparent; color: palette(text); padding: 4px 8px;
    min-height: 22px; border-radius: 6px; }}
{d} QComboBox QAbstractItemView::item:hover, {d} QComboBox QAbstractItemView::item:selected {{
    background: {ACCENT}; color: #ffffff; }}
{d} QListWidget#layerList::item, {d} QListWidget#layerList::item:hover, {d} QListWidget#layerList::item:selected {{
    background: transparent; }}
{d} QListWidget#layerList {{ background: palette(base); border: 1px solid {theme.soft_border};
    border-radius: 8px; outline: 0; }}
{d} QTableWidget#partsTable {{ background: transparent; border: 0; outline: 0; }}
{d} QTableWidget#partsTable QComboBox {{ padding: 2px 8px; min-height: 18px; }}
{d} QTableWidget#partsTable::item {{ padding: 0 6px; border: 0; }}
{d} QFrame#card {{ background: palette(base); border: 1px solid {theme.soft_border}; border-radius: 8px; }}
{d} QFrame#info {{ background: {theme.tint}; border: 1px solid rgba(0,160,30,0.35); border-radius: 8px; }}
{d} QFrame#warning {{ background: rgba(245,158,11,0.14); border: 1px solid rgba(245,158,11,0.55);
    border-radius: 8px; }}
{d} QFrame#caution {{ background: {theme.caution_bg}; border: 2px solid {theme.caution_border};
    border-radius: 8px; }}
{d} QFrame#iconChip {{ background: {theme.tint}; border: 0; border-radius: 6px; }}
{d} QLabel#name {{ font-weight: 700; background: transparent; }}
{d} QLabel#muted {{ color: {theme.muted_css}; background: transparent; }}
{d} QLabel#caption {{ color: {theme.muted_css}; font-size: 8pt; font-weight: 600; }}
"""


def _action_icon_name(action: str) -> str:
    return ACTION_ICONS.get(action, NO_ACTION_ICON)


def _icon_label(name: str, role: QPalette.ColorRole = QPalette.ColorRole.WindowText, tip: str = "",
                color: Optional[QColor] = None) -> QLabel:
    """A label that shows an icon, in the colour of a palette role or the given colour."""
    label = QLabel()
    label.setPixmap(material_pixmap(name, ICON_SIZE, role, color))
    label.setFixedSize(ICON_SIZE, ICON_SIZE)
    if tip:
        label.setToolTip(tip)
        label.setAccessibleName(tip)
    return label


def _wrapped_label(text: str = "", name: str = "", rich: bool = False) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.RichText if rich else Qt.TextFormat.PlainText)
    if name:
        label.setObjectName(name)
    return label


def _caption(text: str) -> QLabel:
    """A small muted label in capitals above a group of rows."""
    label = QLabel(text.upper())
    label.setObjectName("caption")
    font = label.font()
    font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.6)
    label.setFont(font)
    return label


def _muted_label(text: str, tip: str = "") -> QLabel:
    """A label in the muted text colour, with an optional tooltip."""
    label = QLabel(text)
    label.setObjectName("muted")
    if tip:
        label.setToolTip(tip)
    return label


def _layer_name(layer: AffectedLayer, tr: Callable[[str], str], own: bool = False, stacked: bool = False) -> QWidget:
    """The name of a layer with the number of overlapped objects, in muted text, after it or below it."""
    widget = QWidget()
    layout = QVBoxLayout(widget) if stacked else QHBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0 if stacked else SPACING)
    title = QLabel(layer.title)
    title.setTextFormat(Qt.TextFormat.PlainText)
    layout.addWidget(title)
    count = own_layer_count_text(layer.overlap_count, tr) if own else object_count_text(layer.overlap_count, tr)
    muted = _muted_label(count, tr("Number of objects in the layer that your area overlaps"))
    layout.addWidget(muted)
    if not stacked:
        layout.addStretch(1)
    return widget


def _clear(layout) -> None:
    """Remove and delete everything in a layout."""
    while layout.count():
        widget = layout.takeAt(0).widget()
        if widget is not None:
            widget.deleteLater()


class _StepIndicator(QWidget):
    """Numbered steps with labels in a row; the current step is green, finished steps show a check."""

    def __init__(self, titles: List[str], theme: _Theme, parent=None):
        super().__init__(parent)
        self._theme = theme
        self._current = 0
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING)
        self._badges: List[QLabel] = []
        self._labels: List[QLabel] = []
        self._lines: List[QFrame] = []
        for index, title in enumerate(titles):
            if index:
                line = QFrame()
                line.setFixedHeight(2)
                layout.addWidget(line, 1)
                self._lines.append(line)
            badge = QLabel()
            badge.setFixedSize(BADGE_SIZE, BADGE_SIZE)
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label = QLabel(title)
            layout.addWidget(badge)
            layout.addWidget(label)
            self._badges.append(badge)
            self._labels.append(label)

    def set_theme(self, theme: _Theme) -> None:
        """Use new colours and draw the current step again."""
        self._theme = theme
        self.set_current(self._current)

    def set_current(self, current: int) -> None:
        """Highlight a step; the steps before it are shown as done."""
        self._current = current
        radius = BADGE_SIZE // 2
        theme = self._theme
        current_style = f"background: {ACCENT}; color: #ffffff; border-radius: {radius}px; font-weight: 700;"
        done_style = f"background: {theme.tint}; border-radius: {radius}px;"
        pending_style = f"border: 1px solid {theme.border}; color: {theme.muted_css}; border-radius: {radius}px;"
        for index, (badge, label) in enumerate(zip(self._badges, self._labels)):
            badge.clear()
            if index < current:
                badge.setPixmap(material_pixmap("check", ICON_SIZE - 2, color=theme.accent_text))
                badge.setStyleSheet(done_style)
            else:
                badge.setText(str(index + 1))
                badge.setStyleSheet(current_style if index == current else pending_style)
            label.setStyleSheet(
                f"font-weight: 700; color: {theme.accent_text.name()};" if index == current
                else f"color: {theme.muted_css};" if index > current else "")
        for index, line in enumerate(self._lines):
            colour = ACCENT_HOVER if index < current else theme.soft_border
            line.setStyleSheet(f"background: {colour}; border: 0; border-radius: 1px;")


class _PageScrollArea(QScrollArea):
    """A scroll area that is as tall as its content, up to a limit."""

    def __init__(self, max_height: int, parent=None):
        super().__init__(parent)
        self._max_height = max_height

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt override
        """The size of the content, at most the limit in height."""
        content = self.widget().sizeHint() if self.widget() is not None else QSize(0, 0)
        return QSize(content.width(), min(content.height() + 2 * self.frameWidth(), self._max_height))


class AffectedLayersDialog(QDialog):
    """
    Steps through what to do about the overlaps; layers missing from the map can be added.

    The dialog does not take focus from the map, and is reused: set_overlaps replaces its content
    and goes back to step 1. execute_requested is emitted with the choice per layer (layer identity
    to action), the split choices of the neighbour layers (identity to True if the parts of an area may become
    separate objects) and the choice per part of the edited areas (object key to PartChoices) when the user
    clicks Perform; layers that are to be clipped and are not in the map have
    been added by then.
    """

    execute_requested = pyqtSignal(dict, dict, dict)

    def __init__(self, tr: Callable[[str], str], parent=None, canvas=None):
        """
        :param tr: Translation function
        :param parent: Parent widget
        :param canvas: The map canvas, where a part is shown when its row in the table is pointed at
        """
        super().__init__(parent)
        self._tr = tr
        self._highlighter = PartHighlighter(canvas, self._edited_crs)
        self._wfs_url = ""
        self._authcfg = ""
        self._edited_layer_id = ""
        self._edited_type_name = ""
        self._layers: List[AffectedLayer] = []
        self._combos: Dict[str, QComboBox] = {}
        self._explanations: Dict[str, QLabel] = {}
        self._split_preview: Optional[Callable[[Dict[str, str]], List[SplitItem]]] = None
        self._split_checks: Dict[str, QCheckBox] = {}
        self._splits: Dict[str, bool] = {}
        self._part_choices: Dict[str, PartChoices] = {}
        self._part_tables: Dict[str, PartsTable] = {}
        self._part_rows: Dict[str, list] = {}
        self._added_count = 0
        self._slot_width = STATE_SLOT_WIDTH
        self._state_offset = 0
        self._choices: Dict[str, str] = {}
        self._busy = False
        self._final = False

        self.setWindowTitle(tr("Overlapping layers"))
        self.setModal(False)
        self.setWindowFlag(Qt.WindowType.Tool, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setMinimumWidth(640)
        self.setObjectName(DIALOG_NAME)
        self._theme = _theme()
        self.setStyleSheet(_stylesheet(self._theme))

        self._indicator = _StepIndicator([tr("Affected layers"), tr("Solution"), tr("Summary")], self._theme)
        intro = _wrapped_label(
            tr("The area overlaps objects in these layers and can't be saved until the overlap is removed."))

        self._pages = QStackedWidget()
        self._pages.addWidget(self._build_layers_page(intro))
        self._pages.addWidget(self._build_choices_page())
        self._pages.addWidget(self._build_summary_page())

        self._back_button = self._button(tr("Back"), "arrow_back")
        self._back_button.clicked.connect(lambda: self._navigate(-1))
        self._next_button = self._button(tr("Next"), "arrow_forward", primary=True)
        self._next_button.setLayoutDirection(Qt.LayoutDirection.RightToLeft)  # icon after the text
        self._next_button.clicked.connect(lambda: self._navigate(1))
        self._perform_button = self._button(tr("Perform"), "check", primary=True)
        self._perform_button.clicked.connect(self._perform)
        cancel_button = self._button(tr("Cancel"))
        cancel_button.clicked.connect(self.close)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        for button in (self._back_button, self._next_button, self._perform_button, cancel_button):
            buttons.addWidget(button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(MARGIN, MARGIN, MARGIN, MARGIN)
        layout.setSpacing(MARGIN)
        layout.addWidget(self._indicator)
        layout.addWidget(self._pages, 1)
        layout.addWidget(self._build_warning())
        layout.addLayout(buttons)
        self._go_to(0)

    @staticmethod
    def _button(text: str, icon: str = "", primary: bool = False) -> QPushButton:
        """A button; the primary one is filled green with a white icon, the others are outlined."""
        button = QPushButton(text)
        if primary:
            button.setObjectName("primary")
        if icon:
            button.setIcon(material_icon(icon, color=QColor("#ffffff") if primary else None))
            button.setIconSize(QSize(ICON_SIZE, ICON_SIZE))
        return button

    def set_overlaps(self, overlaps: List[Overlap], wfs_url: str, authcfg: str, edited_layer_id: str,
                     edited_type_name: str = "") -> None:
        """
        Replace the content of the dialog. The step and the choices are kept if the dialog is open and the
        same layers of the same edited layer are involved; otherwise it goes back to step 1.

        :param overlaps: Overlaps from the server
        :param wfs_url: WFS service URL of the edited layer
        :param authcfg: Authentication configuration of the edited layer, may be empty
        :param edited_layer_id: Id of the edited layer; added layers go directly below it
        :param edited_type_name: WFS type name of the edited layer
        """
        self._apply_theme()
        self._set_final(False)
        layers = affected_layers(overlaps, project_wfs_layers(), wfs_url, self._tr("Unknown layer"))
        unchanged = (self.isVisible() and edited_layer_id == self._edited_layer_id
                     and [layer.identity for layer in layers] == [layer.identity for layer in self._layers])
        self._wfs_url = wfs_url
        self._authcfg = authcfg
        self._edited_layer_id = edited_layer_id
        self._edited_type_name = edited_type_name
        self._layers = layers
        self._fill_layers()
        if unchanged:
            self._go_to(self._pages.currentIndex())
        else:
            self._reset()

    def set_split_preview(self, preview: Callable[[Dict[str, str]], List[SplitItem]]) -> None:
        """Set the function that tells, from the choices, where an area would become several parts."""
        self._split_preview = preview

    def _apply_theme(self) -> None:
        """Take the colours of the current palette, in case the theme changed since the dialog was made."""
        theme = _theme()
        if theme != self._theme:
            self._theme = theme
            self.setStyleSheet(_stylesheet(theme))
            self._indicator.set_theme(theme)

    def has_problems(self) -> bool:
        """True if the warning box is showing."""
        return not self._warning.isHidden()

    def finish(self) -> None:
        """Nothing overlaps any more: show only the warning and Cancel, so the warning is not lost."""
        self._set_final(True)

    def _set_final(self, final: bool) -> None:
        if final == self._final:
            return
        self._final = final
        self._indicator.setVisible(not final)
        self._pages.setVisible(not final)
        self.layout().setAlignment(self._warning, Qt.AlignmentFlag.AlignTop if final else Qt.AlignmentFlag(0))
        if final:
            for button in (self._back_button, self._next_button, self._perform_button):
                button.hide()
            self.adjustSize()
        else:
            self._go_to(self._pages.currentIndex())

    def _reset(self) -> None:
        self._set_final(False)
        self._choices = {}
        self._splits = {}
        self._part_choices = {}
        self._added_count = 0
        self._combos.clear()
        self._go_to(0)

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt override
        """Forget the choices when the dialog is hidden, so the next time starts from step 1."""
        self._warning.hide()
        self._reset()
        self._highlighter.clear()
        super().hideEvent(event)

    def _build_layers_page(self, intro: QLabel) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING)
        self._list = QListWidget()
        self._list.setObjectName("layerList")
        self._list.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._add_button = self._button(self._tr("Add all layers to map"), "add")
        self._add_button.clicked.connect(self._add_all_layers)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self._add_button)
        layout.addWidget(intro)
        layout.addWidget(self._list, 1)
        layout.addLayout(row)
        return page

    def _build_choices_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING)
        layout.addWidget(_wrapped_label(self._tr("What should be done about the overlap with each layer?")))
        self._choices_grid = QGridLayout()
        self._choices_grid.setHorizontalSpacing(SPACING)
        self._choices_grid.setVerticalSpacing(SPACING)
        layout.addLayout(self._choices_grid)
        layout.addWidget(self._build_lock_note())
        layout.addStretch(1)
        return page

    def _build_lock_note(self) -> QWidget:
        """A muted line that explains the lock next to a choice; shown only if some layer has one."""
        self._lock_note = QWidget()
        layout = QHBoxLayout(self._lock_note)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING)
        layout.addWidget(_icon_label("lock", color=self._theme.muted), 0, Qt.AlignmentFlag.AlignTop)
        text = _muted_label(
            self._tr("Layers with a lock can not be changed by you, so their areas can not be clipped."))
        text.setWordWrap(True)
        layout.addWidget(text, 1)
        self._lock_note.hide()
        return self._lock_note

    def _build_summary_page(self) -> QWidget:
        """The summary can be long, so it scrolls and the buttons below it stay in view."""
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, SPACING, 0)  # room for the scroll bar
        layout.setSpacing(SPACING)
        self._summary_layout = QVBoxLayout()
        self._summary_layout.setSpacing(SPACING)
        layout.addLayout(self._summary_layout)
        layout.addStretch(1)
        scroll = _PageScrollArea(MAX_SUMMARY_HEIGHT)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        return scroll

    def _sections(self) -> List[tuple]:
        """The layers in two groups, the edited layer and the others; a group without layers is left out."""
        own = [layer for layer in self._layers if is_edited_layer(layer, self._edited_type_name)]
        others = [layer for layer in self._layers if layer not in own]
        sections = [(self._tr("Your layer"), own), (self._tr("Other layers"), others)]
        return [(title, layers) for title, layers in sections if layers]

    def _own(self, layer: AffectedLayer) -> bool:
        return is_edited_layer(layer, self._edited_type_name)

    def _edited_title(self) -> str:
        edited_layer = QgsProject.instance().mapLayer(self._edited_layer_id)
        return edited_layer.name() if edited_layer else ""

    def _fill_layers(self) -> None:
        self._list.clear()
        self._measure_state_column()
        sections = self._sections()
        # The column title goes once, over the first group that has a layer other than the edited one
        titled = next((index for index, (_, layers) in enumerate(sections)
                       if any(not self._own(layer) for layer in layers)), 0)
        for index, (title, layers) in enumerate(sections):
            self._add_list_row(self._section_heading(title, self._tr("In the map") if index == titled else ""))
            for layer in layers:
                self._add_list_row(self._layer_row(layer))
        self._add_button.setEnabled(any(layer.addable for layer in self._layers))

    def _section_heading(self, title: str, column_title: str = "") -> QWidget:
        """The heading of a group of rows; the column title is above the state column, at its left edge."""
        heading = QWidget()
        layout = QHBoxLayout(heading)
        layout.setContentsMargins(4, 6, 4, 0)
        layout.setSpacing(SPACING)
        layout.addWidget(_caption(title), 1)
        if column_title:
            column = QWidget()
            column.setFixedWidth(self._slot_width)
            column_layout = QHBoxLayout(column)
            column_layout.setContentsMargins(self._state_offset, 0, 0, 0)
            column_layout.addWidget(_caption(column_title))
            layout.addWidget(column)
        return heading

    def _add_row_button(self) -> QPushButton:
        """The small button that adds one layer to the map."""
        button = self._button(self._tr("Add"), "add")
        button.setObjectName("small")
        return button

    def _measure_state_column(self) -> None:
        """Set the slot width and the distance from its left edge to the state column; the slot grows if needed."""
        column_width = self._state_column_width()
        self._slot_width = max(STATE_SLOT_WIDTH, column_width)
        self._state_offset = self._slot_width - column_width

    def _state_column_width(self) -> int:
        """The width of the state column: the Add button, or a state text with its icon if that is wider."""
        width = self._add_button_width()
        texts = []
        if any(layer.in_map for layer in self._layers):
            texts.append(self._tr("In the map"))
        if any(not layer.in_map and not layer.addable for layer in self._layers):
            texts.append(self._tr("No permission"))
        for text in texts:
            label = _muted_label(text)
            label.setParent(self)
            label.ensurePolished()
            width = max(width, label.sizeHint().width() + SPACING + ICON_SIZE)
            label.deleteLater()
        return width

    def _add_button_width(self) -> int:
        """The width of the Add button of a row, measured with the style of the dialog."""
        button = self._add_row_button()
        button.setParent(self)
        button.ensurePolished()
        width = button.sizeHint().width()
        button.deleteLater()
        return width

    def _add_list_row(self, widget: QWidget) -> None:
        item = QListWidgetItem()
        item.setSizeHint(widget.sizeHint())
        self._list.addItem(item)
        self._list.setItemWidget(item, widget)

    def _layer_row(self, layer: AffectedLayer) -> QWidget:
        """A row: the layer icon, the name and, at the right, the state of the layer or a button to add it."""
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(SPACING)
        layout.addWidget(_icon_label("layers"))
        layout.addWidget(_layer_name(layer, self._tr, self._own(layer)), 1)
        # The slot has the same width in every row and its content starts at the same left edge as the heading
        slot = QWidget()
        slot.setFixedWidth(self._slot_width)
        slot_layout = QHBoxLayout(slot)
        slot_layout.setContentsMargins(self._state_offset, 0, 0, 0)
        slot_layout.setSpacing(SPACING)
        if layer.in_map:
            tip = self._tr("The layer is already in the map")
            slot_layout.addWidget(_muted_label(self._tr("In the map"), tip))
            slot_layout.addWidget(_icon_label("check", tip=tip, color=self._theme.accent_text))
        elif not layer.addable:
            tip = self._tr("You do not have permission to read the layer, so it can not be added to the map.")
            slot_layout.addWidget(_muted_label(self._tr("No permission"), tip))
            slot_layout.addWidget(_icon_label("lock", tip=tip, color=self._theme.muted))
        else:
            button = self._add_row_button()
            button.setToolTip(self._tr("Add the layer to the map"))
            button.clicked.connect(lambda _checked=False, identity=layer.identity: self._add_one_layer(identity))
            slot_layout.addWidget(button)
        slot_layout.addStretch(1)
        layout.addWidget(slot)
        return row

    def _add_all_layers(self) -> None:
        for layer in self._layers:
            if layer.addable:
                self._add_to_map(layer)
        self._fill_layers()

    def _add_one_layer(self, identity: str) -> None:
        for layer in self._layers:
            if layer.identity == identity and layer.addable:
                self._add_to_map(layer)
        # The button that was clicked is part of the list, so the list is rebuilt after the click is handled
        QTimer.singleShot(0, self._fill_layers)

    def _add_to_map(self, layer: AffectedLayer) -> None:
        """Add a layer below the edited layer and below the layers added before, so they stay in the order added."""
        if self._add_layer(layer, self._added_count):
            layer.in_map = True
            self._added_count += 1

    def _add_layer(self, layer: AffectedLayer, offset: int) -> bool:
        uri = build_wfs_layer_uri(self._wfs_url, layer.add_type_name, authcfg=self._authcfg or None)
        wfs_layer = QgsVectorLayer(uri, layer.title, "WFS")
        if not wfs_layer.isValid():
            log(f"Could not add layer '{layer.title}' ({layer.add_type_name}) from '{self._wfs_url}'.",
                Qgis.MessageLevel.Warning)
            return False
        add_below(wfs_layer, self._edited_layer_id, offset)
        return True

    def _action_text(self, action: str, layer: AffectedLayer) -> str:
        if action == ACTION_CLIP_MINE:
            return self._tr("Clip my area")
        if action == ACTION_CLIP_THEIRS:
            return self._tr("Clip the areas in {0}").format(layer.title)
        return self._tr("Do nothing")

    def _fill_choices(self) -> None:
        """Build one row per layer, with what the choice means below it; earlier selections are kept."""
        chosen = sanitize_choices(self._layers, self._current_choices(), self._edited_type_name)
        _clear(self._choices_grid)
        self._combos.clear()
        self._explanations.clear()

        row = 0
        for title, layers in self._sections():
            self._choices_grid.addWidget(_caption(title), row, 0, 1, 4)
            row += 1
            for layer in layers:
                self._add_choice_row(layer, chosen[layer.identity], row)
                row += 2
        self._choices_grid.setColumnStretch(1, 1)
        self._lock_note.setVisible(any(not layer.writable for layer in self._layers))

    def _add_choice_row(self, layer: AffectedLayer, chosen: str, row: int) -> None:
        """A row with the layer and a choice, and a muted line below it that explains the choice."""
        combo = QComboBox()
        combo.setMinimumWidth(COMBO_MIN_WIDTH)
        use_plain_list_view(combo)
        for action in allowed_actions(layer, self._edited_type_name):
            icon = material_icon(_action_icon_name(action), selected_color=QColor("#ffffff"))
            combo.addItem(icon, self._action_text(action, layer), action)
        combo.setCurrentIndex(max(0, combo.findData(chosen)))
        self._combos[layer.identity] = combo
        explanation = _wrapped_label("", "muted")
        self._explanations[layer.identity] = explanation
        combo.currentIndexChanged.connect(lambda _index, item=layer: self._explain(item))
        self._explain(layer)

        self._choices_grid.addWidget(_icon_label("layers"), row, 0)
        self._choices_grid.addWidget(_layer_name(layer, self._tr, self._own(layer), stacked=True), row, 1)
        self._choices_grid.addWidget(combo, row, 2)
        self._choices_grid.addWidget(explanation, row + 1, 1, 1, 2)
        if not layer.writable:
            lock = _icon_label("lock", color=self._theme.muted, tip=self._tr(
                "You do not have permission to change {0}, so its areas can not be clipped.").format(layer.title))
            self._choices_grid.addWidget(lock, row, 3)

    def _explain(self, layer: AffectedLayer) -> None:
        """Show what the current choice of a layer means, and make room for it."""
        combo = self._combos.get(layer.identity)
        label = self._explanations.get(layer.identity)
        if combo is None or label is None:
            return
        label.setText(action_explanation(layer, combo.currentData(), self._tr, self._edited_title(),
                                         self._edited_type_name))
        self._grow_to_fit()

    def _current_choices(self) -> Dict[str, str]:
        if self._combos:
            return {identity: combo.currentData() for identity, combo in self._combos.items()}
        return self._choices

    def _summary_card(self, layer: AffectedLayer, action: str) -> QFrame:
        """A card: the icon of the choice, the name of the layer in bold and what happens below it."""
        card = QFrame()
        card.setObjectName("card")
        layout = QHBoxLayout(card)
        layout.setContentsMargins(MARGIN, 10, MARGIN, 10)
        layout.setSpacing(MARGIN)
        chip = QFrame()
        chip.setObjectName("iconChip")
        chip.setFixedSize(32, 32)
        chip_layout = QHBoxLayout(chip)
        chip_layout.setContentsMargins(0, 0, 0, 0)
        chip_layout.addWidget(_icon_label(_action_icon_name(action), color=self._theme.accent_text))
        layout.addWidget(chip, 0, Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(2)
        name = QLabel(layer.title)
        name.setTextFormat(Qt.TextFormat.PlainText)
        name.setWordWrap(True)
        name.setObjectName("name")
        text.addWidget(name)
        text.addWidget(_wrapped_label(action_description(layer, action, self._tr), "muted"))
        layout.addLayout(text, 1)
        return card

    def _info_box(self, html: str) -> QFrame:
        """A soft green box with an info icon and a text with markup."""
        return self._info_box_with(_wrapped_label(html, rich=True))

    def _info_box_with(self, text: QLabel, *below: QWidget) -> QFrame:
        """A soft green box with an info icon and a label, and the given widgets below the label."""
        box = QFrame()
        box.setObjectName("info")
        layout = QHBoxLayout(box)
        layout.setContentsMargins(MARGIN, 10, MARGIN, 10)
        layout.setSpacing(MARGIN)
        layout.addWidget(_icon_label("info", color=self._theme.accent_text), 0, Qt.AlignmentFlag.AlignTop)
        column = QVBoxLayout()
        column.setSpacing(SPACING)
        text.setStyleSheet("background: transparent; border: 0;")
        column.addWidget(text)
        for widget in below:
            column.addWidget(widget)
        layout.addLayout(column, 1)
        return box

    def _caution_box(self, html: str) -> QFrame:
        """An amber box with a warning icon and a text with markup; it stands out from the green info boxes."""
        box = QFrame()
        box.setObjectName("caution")
        layout = QHBoxLayout(box)
        layout.setContentsMargins(MARGIN, 10, MARGIN, 10)
        layout.setSpacing(MARGIN)
        layout.addWidget(_icon_label("warning", color=QColor(WARNING)), 0, Qt.AlignmentFlag.AlignTop)
        text = _wrapped_label(html, rich=True)
        text.setStyleSheet("background: transparent; border: 0;")
        layout.addWidget(text, 1)
        return box

    def show_clipped_layers(self, neighbour_titles: List[str], edited_title: str) -> None:
        """Tell that the neighbour layers are clipped but not saved, and in which order to save the layers."""
        text = save_order_text(neighbour_titles, edited_title, self._tr, done=True,
                               emphasis=lambda name: f"<b>{escape(name)}</b>")
        if not text:
            return
        parent = self if self.isVisible() else self.parent()
        box = QMessageBox(QMessageBox.Icon.Information, self._tr("Overlapping layers"), text,
                          QMessageBox.StandardButton.Ok, parent)
        box.setTextFormat(Qt.TextFormat.RichText)
        box.exec()

    def _build_warning(self) -> QFrame:
        """The box for what could not be done; it is not part of a step, so it stays when the step changes."""
        self._warning = QFrame()
        self._warning.setObjectName("warning")
        layout = QHBoxLayout(self._warning)
        layout.setContentsMargins(MARGIN, 10, MARGIN, 10)
        layout.setSpacing(MARGIN)
        layout.addWidget(_icon_label("warning", color=QColor(WARNING)), 0, Qt.AlignmentFlag.AlignTop)
        self._warning_text = _wrapped_label()
        self._warning_text.setStyleSheet("background: transparent; border: 0;")
        layout.addWidget(self._warning_text, 1)
        self._warning.hide()
        return self._warning

    def show_problems(self, lines: List[str]) -> None:
        """Show what could not be done, on whichever step the dialog is on, until the user moves on."""
        self._warning_text.setText("\n".join(lines))
        self._warning.setVisible(bool(lines))
        self._grow_to_fit()

    def set_busy(self, busy: bool) -> None:
        """Lock the buttons that move on or carry out while the choices are being carried out."""
        self._busy = busy
        for button in (self._back_button, self._next_button, self._perform_button):
            button.setEnabled(not busy)

    def _navigate(self, step: int) -> None:
        self._warning.hide()
        self._go_to(self._pages.currentIndex() + step)

    def _edited_crs(self):
        edited_layer = QgsProject.instance().mapLayer(self._edited_layer_id)
        return edited_layer.crs() if edited_layer else None

    def _fill_summary(self) -> None:
        """One card per layer in two groups, the notes about parts that can be split, then the note about saving."""
        self._highlighter.clear()
        _clear(self._summary_layout)
        choices = sanitize_choices(self._layers, self._choices, self._edited_type_name)
        for title, layers in self._sections():
            self._summary_layout.addWidget(_caption(title))
            for layer in layers:
                self._summary_layout.addWidget(self._summary_card(layer, choices[layer.identity]))

        self._split_checks.clear()
        self._part_tables.clear()
        items = self._split_preview(choices) if self._split_preview is not None else []
        for item in items:
            if item.scope == SPLIT_OWN:
                self._summary_layout.addWidget(self._parts_box(item))
            elif choices.get(item.scope) == ACTION_CLIP_THEIRS:  # a neighbour layer is only changed if clipped
                self._summary_layout.addWidget(self._split_option(item))

        notice = save_notice(self._layers, choices, self._tr, self._edited_title(),
                             self._edited_type_name, emphasis=lambda name: f"<b>{escape(name)}</b>")
        if notice:
            self._summary_layout.addWidget(self._caution_box(notice))

    def _parts_box(self, item: SplitItem) -> QFrame:
        """An info box with a table of the parts the edited areas are cut into, and a choice per part."""
        self._summary_line = _wrapped_label()
        self._small_line = _wrapped_label("", "muted")
        below: List[QWidget] = [self._small_line]
        if not all(parts.same_object for parts in item.objects):
            below.append(_wrapped_label(unsaved_area_note(self._tr), "muted"))
        decimal_point = QLocale().decimalPoint()
        for number, parts in enumerate(item.objects, start=1):
            if len(item.objects) > 1:
                below.append(_muted_label(self._tr("Area {0}").format(number)))
            small = [part.small for part in parts.parts]
            areas = [part.area for part in parts.parts]
            choices = resolve_part_choices(self._part_choices.get(parts.key), small, areas, parts.same_object)
            table = PartsTable(parts.parts, choices, self._tr, self._theme.tint_color, decimal_point,
                               parts.same_object)
            table.changed.connect(self._update_parts_texts)
            table.highlighted.connect(self._highlighter.show)
            self._part_tables[parts.key] = table
            below.append(table)
        self._part_rows = {parts.key: parts.parts for parts in item.objects}
        box = self._info_box_with(self._summary_line, *below)
        self._update_parts_texts()
        return box

    def _update_parts_texts(self) -> None:
        """Show what the choices in the table add up to, and remember them."""
        all_choices: List[str] = []
        removed_small = 0
        for key, table in self._part_tables.items():
            choices = table.choices()
            areas = [part.area for part in self._part_rows[key]]
            self._part_choices[key] = PartChoices(choices, parts_signature(areas))
            all_choices.extend(choices)
            removed_small += sum(1 for part, choice in zip(self._part_rows[key], choices)
                                 if part.small and choice == PART_REMOVE)
        self._summary_line.setText(parts_summary(all_choices, self._tr))
        self._small_line.setText(small_parts_text(removed_small, self._tr) if removed_small else "")
        self._small_line.setVisible(bool(removed_small))
        self._grow_to_fit()

    def _split_option(self, item: SplitItem) -> QFrame:
        """An info box that offers to make the parts of an area separate objects, with a checkbox."""
        note, check_text = split_note(item, self._tr)
        check = QCheckBox()
        check.setChecked(self._splits.get(item.scope, False))
        check.toggled.connect(lambda checked, scope=item.scope: self._splits.__setitem__(scope, checked))
        self._split_checks[item.scope] = check
        return self._info_box_with(_wrapped_label(note), self._check_line(check, check_text),
                                   _wrapped_label(small_parts_note(self._tr), "muted"))

    @staticmethod
    def _check_line(check: QCheckBox, text: str) -> QWidget:
        """A checkbox with a label that wraps, which a checkbox text does not; a click on the label toggles it."""
        line = QWidget()
        layout = QHBoxLayout(line)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING)
        label = _wrapped_label(text)
        label.setStyleSheet("background: transparent; border: 0;")
        label.mouseReleaseEvent = lambda _event: check.toggle()
        layout.addWidget(check, 0, Qt.AlignmentFlag.AlignTop)
        layout.addWidget(label, 1)
        return line

    def _go_to(self, index: int) -> None:
        index = max(0, min(index, STEP_COUNT - 1))
        if index != 2:
            self._highlighter.clear()
        if index == 1:
            self._fill_choices()
        if index == 2:
            self._choices = self._current_choices()
            self._fill_summary()
        self._pages.setCurrentIndex(index)
        self._grow_to_fit()
        self._indicator.set_current(index)
        self._back_button.setVisible(index > 0)
        self._next_button.setVisible(index < STEP_COUNT - 1)
        self._perform_button.setVisible(index == STEP_COUNT - 1)

    def _grow_to_fit(self) -> None:
        """Make the dialog taller if the page needs it, so wrapped text is not cut off; it never shrinks."""
        layout = self.layout()
        if not self.isVisible() or layout is None:
            return
        needed = max(self.sizeHint().height(), layout.totalHeightForWidth(self.width()))
        if needed > self.height():
            self.resize(self.width(), needed)

    def _perform(self) -> None:
        if self._busy:
            return
        self._warning.hide()
        choices = sanitize_choices(self._layers, self._choices, self._edited_type_name)
        for layer in self._layers:
            if choices[layer.identity] == ACTION_CLIP_THEIRS and not layer.in_map:
                self._add_to_map(layer)
        self._highlighter.clear()
        splits = {scope: check.isChecked() for scope, check in self._split_checks.items()}
        parts = {key: choice for key, choice in self._part_choices.items() if key in self._part_tables}
        self.execute_requested.emit(choices, splits, parts)
