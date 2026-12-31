from __future__ import annotations

import textwrap
from typing import TYPE_CHECKING, Callable, Iterable, Mapping

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QCheckBox, QMessageBox, QWidget

from .. import cardmenu, configio, credentials, grouping, sections, selection
from .cards import PipelineCard, ScriptCard

if TYPE_CHECKING:
    from ..db import ScriptDB
    from .shell import MainWindow

OFFER_CHARS_A_LINE = 72


def ask_delete(parent: QWidget, title: str, question: str, offer: str) -> bool | None:
    box = QMessageBox(QMessageBox.Icon.Question, title, question,
                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                      parent)
    box.setTextFormat(Qt.TextFormat.PlainText)
    also = QCheckBox(textwrap.fill(offer, OFFER_CHARS_A_LINE, break_on_hyphens=False))
    also.setAccessibleName(offer)
    also.setChecked(True)
    box.setCheckBox(also)
    agreed = box.exec() == QMessageBox.StandardButton.Yes
    with_secrets = also.isChecked()
    box.deleteLater()
    return with_secrets if agreed else None


def secrets_to_delete(prompt: tuple[str, str], unused: Mapping[str, str],
                      ask_yes_no: Callable[[str, str], bool],
                      ask_with_offer: Callable[[str, str, str], bool | None],
                      ) -> Mapping[str, str] | None:
    if not unused:
        return {} if ask_yes_no(*prompt) else None
    also = ask_with_offer(*prompt, cardmenu.secrets_offer(unused.values(), len(unused)))
    if also is None:
        return None
    return unused if also else {}


class MenuActions:
    def __init__(self, win: MainWindow) -> None:
        self.win = win

    def card_menu_items(self, kind: str, item_id: int,
                        section: str = sections.SCRIPTS) -> list:
        rec, group = self.win._records[(kind, item_id)]
        targets = cardmenu.copy_targets(
            self.win._db.list_groups() if self.win._db is not None else [], group)
        if kind == cardmenu.PIPELINE:
            return cardmenu.pipeline_menu(favorite=bool(rec.get("favorite")),
                                          color=rec.get("color"),
                                          copy_targets=targets)
        up, down = self._script_neighbours(item_id, group, section)
        return cardmenu.script_menu(favorite=bool(rec.get("favorite")),
                                    color=rec.get("color"),
                                    can_move_up=up is not None,
                                    can_move_down=down is not None,
                                    copy_targets=targets)

    def _script_neighbours(self, item_id: int, group: str,
                           section: str = sections.SCRIPTS) -> tuple:
        page = self.win.card_lists.get(group)
        cards = page.section(section).cards if page else []
        ids = [c.drag_payload.item_id for c in cards
               if c.drag_payload.kind == cardmenu.SCRIPT]
        return cardmenu.neighbours(ids, item_id)

    def on_card_menu(self, kind: str, item_id: int, key: str,
                     section: str = sections.SCRIPTS) -> None:
        if self.win._db is None or (kind, item_id) not in self.win._records:
            return
        db = self.win._db
        rec, group = self.win._records[(kind, item_id)]
        name = rec.get("name", "")
        is_pick, color = cardmenu.picked_highlight(key)
        target = cardmenu.picked_copy_target(key)
        if key == cardmenu.COPY:
            self.copy_item(kind, item_id)
            return
        if target is not None:
            self._copy_into(kind, item_id, target)
            return
        if is_pick:
            cardmenu.set_highlight(db, kind, item_id, color)
        elif key == cardmenu.FAVORITE:
            cardmenu.set_favorite(db, kind, item_id, not rec.get("favorite"))
        elif key in (cardmenu.MOVE_TOP, cardmenu.MOVE_UP, cardmenu.MOVE_DOWN):
            up, down = self._script_neighbours(item_id, group, section)
            if not cardmenu.move(db, key, item_id, up_id=up, down_id=down):
                return
        elif key == cardmenu.CLONE:
            cardmenu.clone(db, kind, item_id)
        elif key == cardmenu.DELETE:
            used_in = db.pipelines_using([item_id]) if kind == cardmenu.SCRIPT else []
            secrets = self._confirmed(db, cardmenu.delete_prompt(kind, name, used_in),
                                      [item_id] if kind == cardmenu.SCRIPT else [])
            if secrets is None:
                return
            cardmenu.delete(db, kind, item_id)
            self._discard(db, secrets)
        elif key in (cardmenu.SCHEDULE, cardmenu.HISTORY):
            from .smalldialogs import RunHistoryDialog, ScheduleDialog
            ids = ({"pipeline_id": item_id} if kind == cardmenu.PIPELINE
                   else {"script_id": item_id})
            if key == cardmenu.SCHEDULE:
                dlg = ScheduleDialog(self.win, db=db, title=name,
                                     on_save=self.win._defer_reload, **ids)
                dlg.startup = self.win._startup
                self.win.run_dialog(dlg)
            else:
                dlg = RunHistoryDialog(self.win, db=db, title=name, **ids)
                dlg.view.cleared.connect(self.win.detail.refresh)
                self.win.run_dialog(dlg)
            return
        elif key == cardmenu.EDIT and kind == cardmenu.PIPELINE:
            self.win._edit_pipeline(item_id, name)
            return
        elif key == cardmenu.EDIT:
            self.win.edit_script(item_id)
            return
        elif key == cardmenu.RUN_WITH and kind == cardmenu.SCRIPT:
            card = self.win._card_for(kind, item_id, section)
            if card is not None:
                self.win.run_with_param(card, rec)
            return
        else:
            return
        self.win._defer_reload()

    def _confirmed(self, db: ScriptDB, prompt: tuple[str, str],
                   script_ids: Iterable[int]) -> Mapping[str, str] | None:
        return secrets_to_delete(
            prompt, credentials.only_used_by(db, self.win._secrets, script_ids),
            self.win.ask_yes_no, self.win.ask_delete)

    def _discard(self, db: ScriptDB, secrets: Mapping[str, str]) -> None:
        problem = credentials.discard_unused(db, self.win._secrets, secrets)
        if problem is not None:
            self.win.warn(credentials.TITLE, problem)

    def copy_item(self, kind: str, item_id: int) -> None:
        self.win._copied = (kind, item_id)
        name = self.win._records.get((kind, item_id), ({}, ""))[0].get("name", "")
        self.win.statusBar().showMessage(
            f"Copied \u201c{name}\u201d \u2014 right-click a group tab, or press "
            "Ctrl+V on a row, to paste it there.")

    def copied_name(self) -> str | None:
        held = self.win._copied
        if held is None or self.win._db is None:
            return None
        return cardmenu.item_name(self.win._db, *held)

    def paste_into(self, group: str | None) -> None:
        held = self.win._copied
        if held is None or group is None:
            return
        self._copy_into(*held, group)

    def _copy_into(self, kind: str, item_id: int, group: str) -> None:
        if self.win._db is None:
            return
        name = cardmenu.item_name(self.win._db, kind, item_id)
        if name is None:
            self.win._copied = None
            self.win.statusBar().showMessage("Nothing to paste: it was deleted.")
            return
        cardmenu.copy_to_group(self.win._db, kind, item_id, group)
        self.win.statusBar().showMessage(cardmenu.copied_status(kind, name, group))
        self.win._defer_reload()

    def on_group_menu(self, group: str, key: str) -> None:
        if self.win._db is None or not group:
            return
        db = self.win._db
        status = None
        show = self.win.current_group()
        if key == cardmenu.PASTE:
            self.paste_into(group)
            return
        if key == cardmenu.RENAME_GROUP:
            new, problem = grouping.rename_target(
                group, self.win.ask_text("Rename Group", f"New name for '{group}':",
                                         group), db.list_groups())
            if problem:
                self.win.warn("Rename Group", problem)
            if new is None:
                return
            db.rename_group(group, new)
            show = grouping.active_after_rename(show, group, new)
        elif key == cardmenu.CLONE_GROUP:
            existing = db.list_groups()
            new = self.win.ask_text("Clone Group", f"Name for clone of '{group}':",
                                    grouping.unique_clone_name(group, existing))
            if new is None:
                return
            problem = grouping.validate_group_name(new, existing)
            if problem:
                if new.strip():
                    self.win.warn("Clone Group", problem)
                return
            scripts_n, pipes_n = db.clone_group(group, new.strip())
            show = new.strip()
            status = (f"Cloned '{group}' → '{show}' ({scripts_n} scripts, "
                      f"{pipes_n} pipelines).")
        elif key == cardmenu.BASE_DIR:
            from .smalldialogs import GroupBaseDirDialog
            current = db.get_group_base_dir(group)
            dlg = GroupBaseDirDialog(self.win, group_name=group, current_dir=current)
            self.win.run_dialog(dlg)
            change = grouping.base_dir_change(group, current, dlg.result)
            if change is None:
                return
            if change.confirm and not self.win.ask_yes_no(*change.confirm):
                return
            status, warning = grouping.apply_base_dir_change(db, group, change)
            if warning:
                self.win.warn(*warning)
        elif key == cardmenu.EXPORT_GROUP:
            path = self.win.ask_save_path(configio.export_title(group),
                                          configio.export_filename(group))
            if not path:
                return
            try:
                n_scripts, n_pipes = db.export_to_file(path, group_name=group)
            except Exception as exc:
                self.win.warn("Export Failed", str(exc))
                return
            self.win.statusBar().showMessage(
                configio.export_status(n_scripts, n_pipes, path))
            return
        elif key == cardmenu.DELETE_GROUP:
            if not self.win.ask_yes_no(*cardmenu.delete_group_prompt(group)):
                return
            db.delete_group(group)
            show = grouping.active_after_delete(show, group, db.list_groups())
        else:
            return
        QTimer.singleShot(0, lambda: (self.win.reload(), self.win.show_group(show)))
        if status:
            self.win.statusBar().showMessage(status)

    def export_all(self) -> None:
        if self.win._db is None:
            return
        path = self.win.ask_save_path(configio.export_title(None),
                                      configio.export_filename(None))
        if not path:
            return
        try:
            n_scripts, n_pipes = self.win._db.export_to_file(path)
        except Exception as exc:
            self.win.warn("Export Failed", str(exc))
            return
        self.win.statusBar().showMessage(configio.export_status(n_scripts, n_pipes,
                                                                path))

    def import_config(self) -> None:
        db = self.win._db
        if db is None:
            return
        path = self.win.ask_open_path(configio.IMPORT_TITLE)
        if not path:
            return
        mode = self.win.ask_import_mode()
        if mode is None:
            return
        scripts_before = {row[0] for row in db.list_all()}
        secrets_before = {key: name for _sid, _script, name, key in db.secret_references()}
        try:
            added, skipped = db.import_from_file(
                path, replace=mode == configio.REPLACE)
        except Exception as exc:
            self.win.warn("Import failed", str(exc))
            return
        self.win._defer_reload()
        self.win.statusBar().showMessage(configio.import_status(added, skipped))
        imported = {row[0] for row in db.list_all()} - scripts_before
        self._after_import(db, imported, secrets_before)

    def _after_import(self, db: ScriptDB, imported: Iterable[int],
                      secrets_before: Mapping[str, str]) -> None:
        notice = configio.missing_secrets_notice(
            credentials.missing_in(db, self.win._secrets, imported))
        if notice is not None:
            self.win.inform(*notice)
        unused = credentials.no_longer_used(db, self.win._secrets, secrets_before)
        if unused and self.win.ask_yes_no(
                *configio.unused_after_import_prompt(unused.values())):
            self._discard(db, unused)

    def delete_all(self) -> None:
        db = self.win._db
        if db is None:
            return
        prompt = configio.delete_all_prompt_from(db)
        if prompt is None:
            return
        secrets = self._confirmed(db, prompt, [row[0] for row in db.list_all()])
        if secrets is None:
            return
        db.delete_all()
        self._discard(db, secrets)
        self.win._defer_reload()

    def delete_selected(self) -> None:
        cards = self.win.selected_cards()
        pids = [c.pipeline_id for c in cards if isinstance(c, PipelineCard)]
        ids = [c.script_id for c in cards if isinstance(c, ScriptCard)]
        if not ids and not pids:
            self.win.inform(*selection.NOTHING_TO_DELETE)
            return
        db = self.win._db
        if db is None:
            return
        secrets = self._confirmed(db, selection.delete_prompt(
            len(ids), db.pipelines_using(ids), pipelines=len(pids)), ids)
        if secrets is None:
            return
        for pid in pids:
            db.delete_pipeline(pid)
        if ids:
            db.delete_many(ids)
        self._discard(db, secrets)
        self.win.set_select_mode(False)
        self.win._defer_reload()
