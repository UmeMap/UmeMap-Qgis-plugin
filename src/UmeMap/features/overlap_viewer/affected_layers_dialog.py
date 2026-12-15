# -*- coding: utf-8 -*-
"""
Affected Layers Dialog - Steps through what to do about overlaps with other layers.

Step 1 lists the layers the overlaps touch and offers to add the missing ones to the map. Step 2
asks what to do per layer: clip the edited area, clip the areas in that layer, or nothing. Step 3
summarises and carries the choices out when the user clicks Perform. A step indicator at the top
shows where the user is.
"""

from dataclasses import dataclass
from html import escape
from typing import Callable, Dict, List, Optional

from qgis.core import Qgis, QgsProject, QgsVectorLayer
from qgis.PyQt.QtCore import QSize, Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor, QFont, QPalette
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QListView, QListWidget, QListWidgetItem, QPushButton, QStackedWidget, QStyledItemDelegate, QVBoxLayout, QWidget,
)

from ...core.wfs_utils import build_wfs_layer_uri
from ...ui.utils import log
from .icons import material_icon, material_pixmap
from .layer_placement import add_below
from .overlap_model import (
    ACTION_CLIP_MINE, ACTION_CLIP_THEIRS, AffectedLayer, Overlap, action_description, affected_layers,
    allowed_actions, object_count_text, sanitize_choices, save_notice,
)
from .project_layers import project_wfs_layers

STEP_COUNT = 3
MARGIN = 12
SPACING = 8
ICON_SIZE = 18
BADGE_SIZE = 24
CHECK_SLOT_WIDTH = 22
COMBO_MIN_WIDTH = 250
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
    tint: str
    hover: str
    muted_css: str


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
        tint="rgba(0,160,30,0.14)", hover="rgba(0,160,30,0.10)", muted_css=_rgba(muted))


def _stylesheet(theme: _Theme) -> str:
    """The style of the dialog; every rule starts with the object name of the dialog, so nothing else is styled."""
    d = f"#{DIALOG_NAME}"
    return f"""
{d} QPushButton {{ background: transparent; border: 1px solid {theme.border}; border-radius: 8px;
    padding: 5px 14px; font-weight: 600; min-height: 20px; }}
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
{d} QFrame#card {{ background: palette(base); border: 1px solid {theme.soft_border}; border-radius: 8px; }}
{d} QFrame#info {{ background: {theme.tint}; border: 1px solid rgba(0,160,30,0.35); border-radius: 8px; }}
{d} QFrame#warning {{ background: rgba(245,158,11,0.14); border: 1px solid rgba(245,158,11,0.55);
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


def _layer_name(layer: AffectedLayer, tr: Callable[[str], str]) -> QWidget:
    """The name of a layer with the number of overlapped objects after it, in muted text."""
    widget = QWidget()
    layout = QHBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(SPACING)
    title = QLabel(layer.title)
    title.setTextFormat(Qt.TextFormat.PlainText)
    layout.addWidget(title)
    layout.addWidget(_muted_label(object_count_text(layer.overlap_count, tr),
                                  tr("Number of objects in the layer that your area overlaps")))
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


class AffectedLayersDialog(QDialog):
    """
    Steps through what to do about the overlaps; layers missing from the map can be added.

    The dialog does not take focus from the map, and is reused: set_overlaps replaces its content
    and goes back to step 1. execute_requested is emitted with the choice per layer (layer identity
    to action) when the user clicks Perform; layers that are to be clipped and are not in the map
    have been added by then.
    """

    execute_requested = pyqtSignal(dict)

    def __init__(self, tr: Callable[[str], str], parent=None):
        """
        :param tr: Translation function
        :param parent: Parent widget
        """
        super().__init__(parent)
        self._tr = tr
        self._wfs_url = ""
        self._authcfg = ""
        self._edited_layer_id = ""
        self._edited_type_name = ""
        self._layers: List[AffectedLayer] = []
        self._checks: Dict[str, QCheckBox] = {}
        self._combos: Dict[str, QComboBox] = {}
        self._choices: Dict[str, str] = {}
        self._busy = False
        self._final = False

        self.setWindowTitle(tr("Overlapping layers"))
        self.setModal(False)
        self.setWindowFlag(Qt.WindowType.Tool, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setMinimumWidth(580)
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
        close_button = self._button(tr("Close"))
        close_button.clicked.connect(self.close)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        for button in (self._back_button, self._next_button, self._perform_button, close_button):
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
        layers = affected_layers(overlaps, project_wfs_layers(), wfs_url)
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
        """Nothing overlaps any more: show only the warning and Close, so the warning is not lost."""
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
        self._combos.clear()
        self._go_to(0)

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt override
        """Forget the choices when the dialog is hidden, so the next time starts from step 1."""
        self._warning.hide()
        self._reset()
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
        self._add_button = self._button(self._tr("Add to map"), "add")
        self._add_button.clicked.connect(self._add_checked_layers)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self._add_button)
        layout.addWidget(intro)
        layout.addWidget(_caption(self._tr("Layers")))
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
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING)
        layout.addWidget(_caption(self._tr("Layers")))
        self._summary_layout = QVBoxLayout()
        self._summary_layout.setSpacing(SPACING)
        layout.addLayout(self._summary_layout)
        layout.addStretch(1)
        return page

    def _fill_layers(self) -> None:
        self._list.clear()
        self._checks.clear()
        for layer in self._layers:
            row = self._layer_row(layer)
            item = QListWidgetItem()
            item.setSizeHint(row.sizeHint())
            self._list.addItem(item)
            self._list.setItemWidget(item, row)
        self._add_button.setEnabled(any(layer.addable for layer in self._layers))

    def _layer_row(self, layer: AffectedLayer) -> QWidget:
        """A row: a slot for the checkbox, the layer icon, the name and a badge for its state."""
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(SPACING)
        # The slot has the same width in every row, so the rows line up whether or not there is a checkbox
        slot = QWidget()
        slot.setFixedWidth(CHECK_SLOT_WIDTH)
        slot_layout = QHBoxLayout(slot)
        slot_layout.setContentsMargins(0, 0, 0, 0)
        if layer.addable:
            check = QCheckBox()
            check.setChecked(True)
            self._checks[layer.identity] = check
            slot_layout.addWidget(check)
        layout.addWidget(slot)
        layout.addWidget(_icon_label("layers"))
        layout.addWidget(_layer_name(layer, self._tr), 1)
        if layer.in_map:
            tip = self._tr("The layer is already in the map")
            layout.addWidget(_muted_label(self._tr("In the map"), tip))
            layout.addWidget(_icon_label("check", tip=tip, color=self._theme.accent_text))
        elif not layer.addable:
            tip = self._tr("You do not have permission to read the layer, so it can not be added to the map.")
            layout.addWidget(_muted_label(self._tr("No permission"), tip))
            layout.addWidget(_icon_label("lock", tip=tip, color=self._theme.muted))
        return row

    def _add_checked_layers(self) -> None:
        offset = 0
        for layer in self._layers:
            check = self._checks.get(layer.identity)
            if not layer.addable or check is None or not check.isChecked():
                continue
            if self._add_layer(layer, offset):
                layer.in_map = True
                offset += 1
        self._fill_layers()

    def _add_layer(self, layer: AffectedLayer, offset: int) -> bool:
        uri = build_wfs_layer_uri(self._wfs_url, layer.type_name, authcfg=self._authcfg or None)
        wfs_layer = QgsVectorLayer(uri, layer.title, "WFS")
        if not wfs_layer.isValid():
            log(f"Could not add layer '{layer.title}' ({layer.type_name}) from '{self._wfs_url}'.",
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
        """Build one row per layer; earlier selections are kept."""
        chosen = sanitize_choices(self._layers, self._current_choices(), self._edited_type_name)
        _clear(self._choices_grid)
        self._combos.clear()

        self._choices_grid.addWidget(_caption(self._tr("Layer")), 0, 1)
        self._choices_grid.addWidget(_caption(self._tr("Action")), 0, 2)
        for row, layer in enumerate(self._layers, start=1):
            combo = QComboBox()
            combo.setMinimumWidth(COMBO_MIN_WIDTH)
            # A plain list view with the styled delegate, so the style sheet paints the rows on every platform
            view = QListView()
            view.setItemDelegate(QStyledItemDelegate(view))
            combo.setView(view)
            for action in allowed_actions(layer, self._edited_type_name):
                icon = material_icon(_action_icon_name(action), selected_color=QColor("#ffffff"))
                combo.addItem(icon, self._action_text(action, layer), action)
            combo.setCurrentIndex(max(0, combo.findData(chosen[layer.identity])))
            self._combos[layer.identity] = combo
            self._choices_grid.addWidget(_icon_label("layers"), row, 0)
            self._choices_grid.addWidget(_layer_name(layer, self._tr), row, 1)
            self._choices_grid.addWidget(combo, row, 2)
            if not layer.writable:
                lock = _icon_label("lock", color=self._theme.muted, tip=self._tr(
                    "You do not have permission to change {0}, so its areas can not be clipped.").format(layer.title))
                self._choices_grid.addWidget(lock, row, 3)
        self._choices_grid.setColumnStretch(1, 1)
        self._lock_note.setVisible(any(not layer.writable for layer in self._layers))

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
        box = QFrame()
        box.setObjectName("info")
        layout = QHBoxLayout(box)
        layout.setContentsMargins(MARGIN, 10, MARGIN, 10)
        layout.setSpacing(MARGIN)
        layout.addWidget(_icon_label("info", color=self._theme.accent_text), 0, Qt.AlignmentFlag.AlignTop)
        text = _wrapped_label(html, rich=True)
        text.setStyleSheet("background: transparent; border: 0;")
        layout.addWidget(text, 1)
        return box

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

    def _fill_summary(self) -> None:
        """One card per layer, then the note about saving in an info box."""
        _clear(self._summary_layout)
        choices = sanitize_choices(self._layers, self._choices, self._edited_type_name)
        for layer in self._layers:
            self._summary_layout.addWidget(self._summary_card(layer, choices[layer.identity]))

        edited_layer = QgsProject.instance().mapLayer(self._edited_layer_id)
        notice = save_notice(self._layers, choices, self._tr, edited_layer.name() if edited_layer else "",
                             self._edited_type_name, emphasis=lambda name: f"<b>{escape(name)}</b>")
        if notice:
            self._summary_layout.addWidget(self._info_box(notice))

    def _go_to(self, index: int) -> None:
        index = max(0, min(index, STEP_COUNT - 1))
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
        offset = 0
        for layer in self._layers:
            if choices[layer.identity] == ACTION_CLIP_THEIRS and not layer.in_map:
                if self._add_layer(layer, offset):
                    layer.in_map = True
                    offset += 1
        self.execute_requested.emit(choices)
