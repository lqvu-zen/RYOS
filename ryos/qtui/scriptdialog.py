"""The Qt add/edit-script dialog.

Loads and saves through `scriptform.load_form` / `save_form` and validates
with `scriptform.validate` -- the same functions the Tk dialog uses -- so the
two cannot store a script differently. Everything toolkit-shaped is here: the
path row that switches to a relative box when the group has a base folder,
the preset list, and the prompts.

Every prompt goes through an attribute holding the real dialog (`warn`,
`ask_yes_no`, `ask_text`, `ask_file`, `ask_dir`), so a test can answer in its
place.

One Tk behaviour is deliberately not copied: adding a preset while editing
saves the presets, and overwrites the script's parameters, at once -- so
Cancel does not undo it. Here nothing is written until Save.
"""

from __future__ import annotations

import os
import re
from typing import Callable, cast

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QFileDialog, QFormLayout,
                               QFrame, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QListView, QListWidget,
                               QListWidgetItem, QMessageBox, QPlainTextEdit,
                               QPushButton, QScrollArea, QStyle,
                               QStyledItemDelegate, QVBoxLayout, QWidget)

from .. import credentials, screens, scriptform
from . import placement
from .menuactions import ask_delete, secrets_to_delete
from .widgets import ElidedLabel, button_row

BODY_WIDTH = 430
CHIPS_MAX_HEIGHT = 90
SPACE_SM = 4
SPACE_MD = 8
LONGEST_WORD = 30


class _ChipDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index) -> QSize:
        size = super().sizeHint(option, index)
        view = cast(QListWidget, self.parent())
        widest = view.viewport().width() - 2 * view.spacing()
        return QSize(min(size.width(), widest), size.height())


class _PresetChips(QListWidget):
    def __init__(self, name: str, on_resized: Callable[[], None]):
        super().__init__()
        self._on_resized = on_resized
        self._fitting = False
        self.setObjectName("presetChips")
        self.setAccessibleName(name)
        self.setFlow(QListView.Flow.LeftToRight)
        self.setWrapping(True)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setSpacing(SPACE_SM)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setItemDelegate(_ChipDelegate(self))
        self.setMaximumHeight(CHIPS_MAX_HEIGHT)

    def fit_height(self) -> bool:
        if self._fitting or not self.count():
            return False
        self._fitting = True
        before = self.maximumHeight()
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.doItemsLayout()
        last = self.visualItemRect(self.item(self.count() - 1))
        wanted = (last.bottom() + 1 + self.verticalScrollBar().value()
                  + self.spacing() + 2 * self.frameWidth())
        if wanted > CHIPS_MAX_HEIGHT:
            self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setFixedHeight(min(wanted, CHIPS_MAX_HEIGHT))
        self._fitting = False
        return self.maximumHeight() != before

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.fit_height():
            self._on_resized()


def _breakable(text: str) -> str:
    return re.sub(rf"(\S{{{LONGEST_WORD}}})(?=\S)", "\\1\u200b", text)


class SecretDialog(QDialog):
    def __init__(self, parent: QWidget | None, keep: Callable[[str, str], None],
                 name: str | None = None, note: str | None = None):
        super().__init__(parent)
        self._keep = keep
        self._name = name
        self.warn: Callable[[str, str], object] = \
            lambda title, text: QMessageBox.warning(self, title, text)
        self.setWindowTitle("Add Secret" if name is None else "Replace Secret")
        self.setMinimumWidth(BODY_WIDTH)

        col = QVBoxLayout(self)
        form = ScriptDialog._labels_above()
        col.addLayout(form)
        self.e_value = QLineEdit()
        self.e_value.setEchoMode(QLineEdit.EchoMode.Password)
        self.e_value.setAccessibleName("Value")
        self.e_name = QLineEdit() if name is None else None
        if self.e_name is not None:
            self.e_name.setAccessibleName("Name")
        self._first = self.e_name or self.e_value
        ScriptDialog._add_field(form, "Name:", self.e_name or QLabel(name))
        ScriptDialog._add_field(form, "Value:", self.e_value)
        ScriptDialog._add_hint(form, scriptform.SECRET_VALUE_HINT)
        if note is not None:
            ScriptDialog._add_hint(form, _breakable(note))

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.keep_button = buttons.addButton(
            "Add" if name is None else "Replace",
            QDialogButtonBox.ButtonRole.AcceptRole)
        self.keep_button.setDefault(True)
        buttons.accepted.connect(self.keep)
        buttons.rejected.connect(self.reject)
        col.addWidget(buttons)
        self._first.setFocus()

    def keep(self) -> bool:
        name = self.e_name.text().strip() if self.e_name is not None else self._name or ""
        try:
            self._keep(name, self.e_value.text())
        except ValueError as refusal:
            reason = str(refusal)
            about_value = reason == credentials.value_problem(self.e_value.text())
            self.warn(self.windowTitle(), reason)
            (self.e_value if about_value else self._first).setFocus()
            return False
        self.accept()
        return True

    def done(self, result: int) -> None:
        self.e_value.setText("")
        super().done(result)


class ScriptDialog(QDialog):
    """Add a script, or edit one and its presets."""

    def __init__(self, parent: QWidget | None = None, *, db,
                 script_id: int | None = None, default_group: str = "",
                 on_save: Callable[[], None] | None = None,
                 path_exists: Callable[[str], bool] | None = None,
                 secrets: credentials.Store = credentials.NoStore()):
        super().__init__(parent)
        self._store = secrets
        self._edits = credentials.SecretEdits(
            credentials.states(db, secrets, script_id) if script_id else None)
        self.db = db
        self.script_id = script_id
        self._on_save = on_save
        self._path_exists = path_exists or os.path.exists
        self._base_dirs = dict(db.list_groups_with_meta())
        self._base = ""
        self._relative = False       # the path box in use (scriptform.shows_relative)
        self.setWindowTitle("Edit Script" if script_id else "Add Script")

        self.warn: Callable[[str, str], object] = \
            lambda title, text: QMessageBox.warning(self, title, text)
        self.ask_yes_no: Callable[[str, str], bool] = \
            lambda title, text: QMessageBox.question(self, title, text) == \
            QMessageBox.StandardButton.Yes
        self.ask_delete: Callable[[str, str, str], bool | None] = \
            lambda title, question, offer: ask_delete(self, title, question, offer)
        self.ask_secret: Callable[[Callable[[str, str], None], str | None, str | None],
                                  bool] = self._ask_secret
        self.ask_text: Callable[[str, str, str], str | None] = self._ask_text
        self.ask_file: Callable[[str], str | None] = self._ask_file
        self.ask_dir: Callable[[str], str | None] = self._ask_dir

        col = QVBoxLayout(self)
        self._col = col
        body = QWidget()
        self._body_col = QVBoxLayout(body)
        self._body_col.setContentsMargins(0, 0, 0, 0)
        self._body_col.setSpacing(SPACE_MD)
        form = self._labels_above()
        self._body_col.addLayout(form)

        self.e_name = QLineEdit()
        self._add_field(form, "Name:", self.e_name)

        # Absolute path, for a group with no base folder...
        self.e_path = QLineEdit()
        self.abs_row, abs_browse = self._with_button(self.e_path, "Browse…", self.browse)
        self._abs_label = self._add_field(form, scriptform.SCRIPT_FILE_FIELD,
                                          self.abs_row, self.e_path)
        # ...or the base folder and a path under it.
        self.e_relpath = QLineEdit()
        self.rel_row, rel_browse = self._with_button(self.e_relpath, "Browse…", self.browse)
        self._rel_label = self._add_field(form, scriptform.SCRIPT_FILE_FIELD,
                                          self.rel_row, self.e_relpath)
        self.base_label = ElidedLabel("")
        self.base_label.setObjectName("cardPath")
        form.addRow(self.base_label)

        self.e_params = QLineEdit()
        self.e_params.editingFinished.connect(self._name_from_params)
        self.e_params.returnPressed.connect(self.add_preset)
        params_row, add_button = self._with_button(self.e_params, "+ Preset", self.add_preset)
        self._add_field(form, "Parameters:", params_row, self.e_params)

        self.presets = _PresetChips("Presets", self._fit)
        self.presets.itemDoubleClicked.connect(lambda _item: self.use_preset())
        preset_buttons = QHBoxLayout()
        chip_buttons = []
        for label, slot in (("Use", self.use_preset), ("Edit", self.edit_preset),
                            ("Remove", self.remove_preset)):
            b = QPushButton(label)
            b.clicked.connect(slot)
            preset_buttons.addWidget(b)
            chip_buttons.append(b)
        preset_buttons.addStretch(1)
        self._preset_box = QWidget()
        preset_col = QVBoxLayout(self._preset_box)
        preset_col.setContentsMargins(0, 0, 0, 0)
        preset_col.setSpacing(SPACE_SM)
        preset_col.addWidget(self.presets)
        preset_col.addLayout(preset_buttons)
        form.addRow(self._preset_box)

        self.e_group = QComboBox()
        self.e_group.setEditable(True)
        # Filled before the signal is connected: selecting the first group must
        # not switch the path row before the stored path has been loaded.
        self.e_group.addItems(db.list_groups())
        self.e_group.currentTextChanged.connect(lambda _t: self.refresh_path_inputs())
        self._add_field(form, "Group:", self.e_group)

        self.temp_param = QCheckBox(scriptform.TEMP_PARAM_LABEL)
        form.addRow(self.temp_param)

        self.advanced_button = QPushButton()
        self.advanced_button.setObjectName("sectionHeader")
        self.advanced_button.setFlat(True)
        self.advanced_button.clicked.connect(
            lambda: self.set_advanced(self.advanced.isHidden()))
        self.advanced_note = ElidedLabel("", mode=Qt.TextElideMode.ElideRight)
        self.advanced_note.setObjectName("cardPath")
        self.advanced_note.setContentsMargins(0, 0, 0, SPACE_SM)
        header = QHBoxLayout()
        header.setSpacing(SPACE_MD)
        header.addWidget(self.advanced_button)
        header.addWidget(self.advanced_note, 1, Qt.AlignmentFlag.AlignBottom)
        header.addStretch(0)
        self._body_col.addLayout(header)

        self.advanced: QWidget = QWidget()
        more = self._labels_above(self.advanced)
        more.setContentsMargins(0, 0, 0, 0)
        self._forms = (form, more)
        self._body_col.addWidget(self.advanced)
        self._body_col.addStretch(1)

        self.e_interp = QComboBox()
        self.e_interp.setEditable(True)
        self.e_interp.addItems(list(scriptform.INTERPRETER_CHOICES))
        self._add_field(more, "Interpreter:", self.e_interp)
        self._add_hint(more, scriptform.INTERPRETER_HINT)

        self.e_workdir = QLineEdit()
        workdir_row, workdir_browse = self._with_button(self.e_workdir, "Browse…",
                                                        self.browse_workdir)
        self._add_field(more, "Working folder:", workdir_row, self.e_workdir)

        self.t_env = QPlainTextEdit()
        self.t_env.setObjectName("envEdit")
        self.t_env.setMaximumHeight(90)
        self.t_env.setTabChangesFocus(True)
        self._add_field(more, "Environment:", self.t_env)
        self._add_hint(more, scriptform.ENV_HINT)

        self.can_keep_secrets = not isinstance(secrets, credentials.NoStore)
        self.secrets = _PresetChips("Secrets", self._fit)
        self.secrets.itemDoubleClicked.connect(lambda _item: self.replace_secret())
        self.secrets.itemSelectionChanged.connect(self._on_secret_chosen)
        self.add_secret_button = QPushButton("Add secret…")
        self.add_secret_button.clicked.connect(self.add_secret)
        self.add_secret_button.setEnabled(self.can_keep_secrets)
        self.replace_secret_button = QPushButton("Replace…")
        self.replace_secret_button.clicked.connect(self.replace_secret)
        self.remove_secret_button = QPushButton("Remove")
        self.remove_secret_button.clicked.connect(self.remove_secret)
        secret_stops = [self.secrets, self.add_secret_button,
                        self.replace_secret_button, self.remove_secret_button]
        secret_buttons = QHBoxLayout()
        for stop in secret_stops[1:]:
            secret_buttons.addWidget(stop)
        secret_buttons.addStretch(1)
        self._secret_box = QWidget()
        secret_col = QVBoxLayout(self._secret_box)
        secret_col.setContentsMargins(0, 0, 0, 0)
        secret_col.setSpacing(SPACE_SM)
        secret_col.addWidget(self.secrets)
        secret_col.addLayout(secret_buttons)
        self._add_field(more, scriptform.SECRETS_FIELD, self._secret_box, self.secrets)
        self._add_hint(more, scriptform.SECRETS_HINT if self.can_keep_secrets
                       else credentials.NEEDS_WINDOWS)

        self.launcher = QCheckBox(scriptform.LAUNCHER_LABEL)
        more.addRow(self.launcher)

        self.t_fail_on = QPlainTextEdit()
        self.t_fail_on.setObjectName("envEdit")
        self.t_fail_on.setMaximumHeight(self.t_env.maximumHeight())
        self.t_fail_on.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.t_fail_on.setTabChangesFocus(True)
        self._add_field(more, scriptform.FAIL_ON_FIELD, self.t_fail_on)
        self._add_hint(more, scriptform.FAIL_ON_HINT)
        self.fail_on_common = QCheckBox(scriptform.FAIL_ON_COMMON_LABEL)
        more.addRow(self.fail_on_common)

        for combo in (self.e_group, self.e_interp):
            combo.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            combo.installEventFilter(self)

        self.scroll_area = QScrollArea()
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setWidget(body)
        col.addWidget(self.scroll_area, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        self.delete_button = None
        if script_id:
            self.delete_button = QPushButton("Delete")
            self.delete_button.clicked.connect(self.delete)
        self._footer = button_row(buttons, self.delete_button)
        col.addWidget(self._footer)

        stops = [self.e_name, self.e_path, abs_browse, self.e_relpath, rel_browse,
                 self.e_params, add_button, self.presets, *chip_buttons,
                 self.e_group, self.temp_param, self.advanced_button,
                 self.e_interp, self.e_workdir, workdir_browse, self.t_env,
                 *secret_stops, self.launcher, self.t_fail_on, self.fail_on_common,
                 self.delete_button,
                 buttons.button(QDialogButtonBox.StandardButton.Save),
                 buttons.button(QDialogButtonBox.StandardButton.Cancel)]
        order = [w for w in stops if w is not None]
        for first, second in zip(order, order[1:]):
            QWidget.setTabOrder(first, second)

        self._fitted_on_show = False
        self.ensurePolished()
        body_min = max(form.minimumSize().width(), self.advanced.minimumSizeHint().width())
        self.scroll_area.setMinimumWidth(
            body_min + self.scroll_area.verticalScrollBar().sizeHint().width())
        margins = col.contentsMargins()
        self._start_width = (max(BODY_WIDTH, self.scroll_area.minimumWidth())
                             + margins.left() + margins.right())

        self._load(scriptform.load_form(db, script_id, default_group))

    # -- building ------------------------------------------------------------
    @staticmethod
    def _labels_above(parent: QWidget | None = None) -> QFormLayout:
        form = QFormLayout(parent) if parent is not None else QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setVerticalSpacing(SPACE_SM)
        return form

    @staticmethod
    def _add_field(form: QFormLayout, text: str, field: QWidget,
                   buddy: QWidget | None = None) -> QLabel:
        label = QLabel(text)
        label.setContentsMargins(0, SPACE_SM, 0, 0)
        label.setBuddy(buddy or field)
        form.addRow(label, field)
        return label

    @staticmethod
    def _add_hint(form: QFormLayout, text: str) -> None:
        hint = QLabel(text)
        hint.setTextFormat(Qt.TextFormat.PlainText)
        hint.setObjectName("cardPath")
        hint.setWordWrap(True)
        form.addRow(hint)

    @staticmethod
    def _with_button(edit: QLineEdit, text: str, slot) -> tuple[QWidget, QPushButton]:
        row = QWidget()
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(edit, 1)
        button = QPushButton(text)
        button.clicked.connect(slot)
        lay.addWidget(button)
        return row, button

    def set_advanced(self, is_open: bool) -> None:
        focused = self.focusWidget()
        if not is_open and focused is not None and self.advanced.isAncestorOf(focused):
            self.advanced_button.setFocus()
        self.advanced.setVisible(is_open)
        summary = "" if is_open else scriptform.advanced_summary(self.form())
        self.advanced_button.setText(scriptform.advanced_header(is_open))
        self.advanced_button.setAccessibleName(
            "Advanced, open" if is_open else "Advanced, closed")
        self.advanced_button.setAccessibleDescription(summary)
        self.advanced_note.setText(summary)
        self.advanced_note.setVisible(not is_open)
        self._fit(shrink=not is_open)

    def _relayout(self) -> None:
        for layout in (*self._forms, self._body_col):
            layout.invalidate()
        self._body_col.activate()

    def _fit(self, shrink: bool = False) -> None:
        self._relayout()
        shown = self.isVisible()
        margins = self._col.contentsMargins()
        width = self.width() if shown else self._start_width
        inner = width - margins.left() - margins.right()
        content = (self._body_col.totalHeightForWidth(inner)
                   if self._body_col.hasHeightForWidth()
                   else self._body_col.totalSizeHint().height())
        height = (margins.top() + content + self._col.spacing()
                  + self._footer.sizeHint().height() + margins.bottom())
        parent = self.parentWidget()
        anchor = self if shown or parent is None else parent.window()
        centre = anchor.frameGeometry().center()
        area = placement.work_area_at(centre.x(), centre.y())
        frame = self.frameGeometry().height() - self.height() if shown else 0
        if frame <= 0:
            frame = self.style().pixelMetric(QStyle.PixelMetric.PM_TitleBarHeight, None, self)
        if area is not None:
            height = min(height, area[3] - frame)
        if shown and not shrink:
            height = max(height, self.height())
        self.resize(width, height)
        if shown and area is not None:
            x, y = screens.clamp_to_work_area(
                self.x(), self.y(), self.frameGeometry().width(), height + frame, area)
            if (x, y) != (self.x(), self.y()):
                self.move(x, y)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._fitted_on_show:
            self._fitted_on_show = True
            self._fit(shrink=True)

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Type.Wheel and isinstance(obj, QComboBox):
            event.ignore()
            return True
        return super().eventFilter(obj, event)

    def _load(self, form: scriptform.ScriptForm) -> None:
        self.e_name.setText(form.name)
        self.e_path.setText(form.path)
        self.e_params.setText(form.params)
        self.e_interp.setCurrentText(form.interpreter)
        self.temp_param.setChecked(form.temp_param)
        self.launcher.setChecked(form.detached)
        self.e_workdir.setText(form.work_dir)
        self.t_env.setPlainText(form.env_text)
        self.t_fail_on.setPlainText(form.fail_on_text)
        self.fail_on_common.setChecked(form.fail_on_common)
        self._presets = list(form.presets)
        self._fill_presets()
        self._fill_secrets()
        # Setting the group last converts the path into its relative form.
        self.e_group.setCurrentText(form.group)
        self.refresh_path_inputs()
        self.set_advanced(scriptform.opens_advanced(form))

    # -- the path row --------------------------------------------------------------
    def current_path(self) -> str:
        return scriptform.resolve_path(
            base_dir=self._base, relative=self.e_relpath.text(),
            absolute=self.e_path.text(), use_relative=self._relative)

    def refresh_path_inputs(self) -> None:
        """Show the relative box when the group has a base folder, else the
        absolute one, carrying the path across either way."""
        path = self.current_path()
        base = self._base_dirs.get(self.e_group.currentText().strip(), "")
        relative = scriptform.shows_relative(path, base)
        if relative:
            self.e_relpath.setText(scriptform.relative_field(path, base))
            self.e_path.clear()
        else:
            self.e_path.setText(path)
            self.e_relpath.clear()
        self._base, self._relative = base, relative
        self.base_label.setText(scriptform.BASE_FOLDER_PREFIX + base)
        self.base_label.setToolTip(base)
        for w in (self.abs_row, self._abs_label):
            w.setVisible(not relative)
        self.base_label.setVisible(bool(base))
        for w in (self.rel_row, self._rel_label):
            w.setVisible(relative)
        self._fit()

    def browse(self) -> None:
        path = self.ask_file(self._base)
        if not path:
            return
        if self._base:
            refusal = scriptform.browse_refusal(path, self._base)
            if refusal is not None:
                self.warn(refusal.title, refusal.message)
                return
            if self._relative:
                self.e_relpath.setText(scriptform.relative_under_base(path, self._base) or "")
            else:
                # A script kept outside, browsed back inside its folder:
                # the relative box takes over.
                self.e_path.setText(path)
                self.refresh_path_inputs()
        else:
            self.e_path.setText(path)
        if not self.e_name.text().strip():
            self.e_name.setText(scriptform.name_from_path(path))

    def browse_workdir(self) -> None:
        chosen = self.ask_dir(self.e_workdir.text().strip())
        if chosen:
            self.e_workdir.setText(os.path.normpath(chosen))

    def _name_from_params(self) -> None:
        if not self.e_name.text().strip() and self.e_params.text().strip():
            self.e_name.setText(self.e_params.text().strip())

    # -- presets (kept in the dialog until Save) ------------------------------------
    def _fill_presets(self) -> None:
        self.presets.clear()
        for label, _p in self._presets:
            item = QListWidgetItem(label)
            item.setToolTip(label)
            self.presets.addItem(item)
        self._preset_box.setVisible(bool(self._presets))
        self.presets.fit_height()
        self._fit()

    def preset_params(self) -> list:
        return [p for _label, p in self._presets]

    def add_preset(self) -> None:
        grown = scriptform.with_preset(self._presets, self.e_params.text())
        if grown is not None:
            self._presets = grown
            self._fill_presets()

    def _selected_preset(self) -> int | None:
        row = self.presets.currentRow()
        return row if 0 <= row < len(self._presets) else None

    def use_preset(self) -> None:
        idx = self._selected_preset()
        if idx is not None:
            self.e_params.setText(self._presets[idx][1])

    def edit_preset(self) -> None:
        idx = self._selected_preset()
        if idx is None:
            return
        new = self.ask_text("Preset", "Parameters:", self._presets[idx][1])
        if new and new.strip():
            self._presets[idx] = (new.strip(), new.strip())
            self._fill_presets()
            self.presets.setCurrentRow(idx)

    def remove_preset(self) -> None:
        idx = self._selected_preset()
        if idx is not None:
            del self._presets[idx]
            self._fill_presets()

    def _fill_secrets(self, choose: str | None = None) -> None:
        self.secrets.clear()
        for name in self._edits.names:
            item = QListWidgetItem(self._edits.label(name))
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setToolTip(item.text())
            self.secrets.addItem(item)
            if name == choose:
                self.secrets.setCurrentItem(item)
        self.secrets.setVisible(bool(self._edits.names))
        self._on_secret_chosen()
        self.secrets.fit_height()
        self._fit()

    def _chosen_secret(self) -> str | None:
        chosen = self.secrets.selectedItems()
        return chosen[0].data(Qt.ItemDataRole.UserRole) if chosen else None

    def _on_secret_chosen(self) -> None:
        chosen = self._chosen_secret() is not None
        self.replace_secret_button.setEnabled(chosen and self.can_keep_secrets)
        self.remove_secret_button.setEnabled(chosen)

    def add_secret(self) -> None:
        if self.can_keep_secrets and self.ask_secret(self._edits.add, None, None):
            self._fill_secrets(self._edits.names[-1])

    def replace_secret(self) -> None:
        name = self._chosen_secret()
        if name is None or not self.can_keep_secrets:
            return
        note = None
        if self.script_id and self._edits.shares_key(name):
            note = credentials.shared_note(
                credentials.also_used_by(self.db, self.script_id, name))
        if self.ask_secret(self._edits.replace, name, note):
            self._fill_secrets(name)

    def remove_secret(self) -> None:
        name = self._chosen_secret()
        if name is not None:
            self._edits.remove(name)
            self.add_secret_button.setFocus()
            self._fill_secrets()

    # -- saving ----------------------------------------------------------------------
    def check(self) -> scriptform.Check:
        """The verdict on what is currently entered."""
        path = self.current_path()
        return scriptform.validate(
            name=self.e_name.text(), path=path,
            interpreter=self.e_interp.currentText(), base_dir=self._base,
            group_name=self.e_group.currentText().strip(),
            path_exists=bool(path) and self._path_exists(path),
            fail_on_text=self.t_fail_on.toPlainText())

    def form(self) -> scriptform.ScriptForm:
        return scriptform.ScriptForm(
            name=self.e_name.text(), path=self.current_path(),
            params=self.e_params.text(), interpreter=self.e_interp.currentText(),
            group=self.e_group.currentText(),
            temp_param=self.temp_param.isChecked(),
            detached=self.launcher.isChecked(), work_dir=self.e_workdir.text(),
            env_text=self.t_env.toPlainText(), presets=list(self._presets),
            fail_on_text=self.t_fail_on.toPlainText(),
            fail_on_common=self.fail_on_common.isChecked(),
            secrets=self._edits.names)

    def save(self) -> bool:
        verdict = self.check()
        if verdict.kind == scriptform.REFUSE:
            self.warn(verdict.title, verdict.message)
            if verdict.title == scriptform.FAIL_ON_TITLE:
                self._go_to_bad_pattern()
            else:
                self._go_to_missing_field()
            return False
        if verdict.needs_confirmation and not self.ask_yes_no(verdict.title,
                                                              verdict.message):
            return False
        self.script_id = scriptform.save_form(self.db, self.script_id, self.form())
        problem = self._edits.apply(self.db, self._store, self.script_id)
        if self._on_save is not None:
            self._on_save()
        if problem is not None:
            self.warn(credentials.TITLE, problem)
            if self._edits.pending:
                self._go_to_unsaved_secret(self._edits.waiting[0])
                return False
        self.accept()
        return True

    def done(self, result: int) -> None:
        self._edits.clear()
        super().done(result)

    def _go_to_unsaved_secret(self, name: str) -> None:
        self.setWindowTitle("Edit Script")
        self._fill_secrets(name)
        self.set_advanced(True)
        self.secrets.setFocus()
        self._relayout()
        self.scroll_area.ensureWidgetVisible(self.secrets)

    def _go_to_missing_field(self) -> None:
        if not self.e_name.text().strip():
            field = self.e_name
        else:
            field = self.e_relpath if self._relative else self.e_path
        field.setFocus()
        self._relayout()
        self.scroll_area.ensureWidgetVisible(field)

    def _go_to_bad_pattern(self) -> None:
        line = scriptform.bad_failure_line(self.t_fail_on.toPlainText())
        if line is None:
            return
        self.set_advanced(True)
        self.t_fail_on.setFocus()
        self.t_fail_on.setTextCursor(
            QTextCursor(self.t_fail_on.document().findBlockByNumber(line - 1)))
        self.t_fail_on.ensureCursorVisible()
        self._relayout()
        self.scroll_area.ensureWidgetVisible(self.t_fail_on, 0, self.t_fail_on.height())

    def delete(self) -> bool:
        if not self.script_id:
            return False
        secrets = secrets_to_delete(
            scriptform.delete_prompt(self.db.pipelines_using([self.script_id])),
            credentials.only_used_by(self.db, self._store, [self.script_id]),
            self.ask_yes_no, self.ask_delete)
        if secrets is None:
            return False
        self.db.delete(self.script_id)
        problem = credentials.discard_unused(self.db, self._store, secrets)
        if self._on_save is not None:
            self._on_save()
        if problem is not None:
            self.warn(credentials.TITLE, problem)
        self.accept()
        return True

    # -- the real prompts -------------------------------------------------------------
    def _ask_secret(self, keep: Callable[[str, str], None], name: str | None,
                    note: str | None) -> bool:
        dlg = SecretDialog(self, keep, name, note)
        kept = dlg.exec() == QDialog.DialogCode.Accepted
        dlg.deleteLater()
        return kept

    def _ask_text(self, title: str, prompt: str, initial: str) -> str | None:
        text, ok = QInputDialog.getText(self, title, prompt, text=initial)
        return text if ok else None

    def _ask_file(self, start_dir: str) -> str | None:
        path, _filter = QFileDialog.getOpenFileName(self, "Select Script", start_dir)
        return path or None

    def _ask_dir(self, start_dir: str) -> str | None:
        return QFileDialog.getExistingDirectory(self, "Working folder",
                                                start_dir) or None
