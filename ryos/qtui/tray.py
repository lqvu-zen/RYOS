"""The tray icon: `QSystemTrayIcon`, fed a snapshot of what is running.

The tooltip and menu contents are `traypolicy`'s. `QSystemTrayIcon` lives on
the UI thread, so its actions need no marshalling: they are signals,
connected like any other.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from .. import __version__, traypolicy
from .widgets import literal


class Tray(QObject):
    """Shows RYOS in the system tray, with its running jobs in the menu."""

    show_requested = Signal()
    exit_requested = Signal()
    job_requested = Signal(int)

    def __init__(self, icon: QIcon, parent: QObject | None = None, *,
                 title: str | None = None):
        super().__init__(parent)
        self._base_title = title or f"RYOS v{__version__}"
        self._jobs: list[tuple[int, str]] = []
        self._notes: dict[int, str] = {}
        self.icon = QSystemTrayIcon(icon, self)
        self.menu = QMenu()
        self.icon.setContextMenu(self.menu)
        self.icon.activated.connect(self._on_activated)
        self._rebuild()

    @property
    def available(self) -> bool:
        return QSystemTrayIcon.isSystemTrayAvailable()

    def start(self) -> None:
        if self.available:
            self.icon.show()

    def stop(self) -> None:
        self.icon.hide()
        self._jobs = []
        self._notes = {}
        self._rebuild()

    def set_jobs(self, jobs, notes: dict[int, str] | None = None) -> None:
        """Replace the running-job snapshot: ``(job_id, label)`` pairs, and
        each job's note (its time left) by id."""
        jobs = [(int(jid), str(label)) for jid, label in jobs]
        notes = dict(notes or {})
        changed = jobs != self._jobs
        self._jobs = jobs
        if changed:
            self._rebuild_menu()
        if changed or notes != self._notes:
            self._notes = notes
            self._retitle()

    @property
    def tooltip(self) -> str:
        return self.icon.toolTip()

    def _rebuild(self) -> None:
        self._rebuild_menu()
        self._retitle()

    def _retitle(self) -> None:
        title = traypolicy.tray_title(
            [label for _, label in self._jobs], self._base_title,
            [self._notes.get(jid, "") for jid, _ in self._jobs])
        if title != self.icon.toolTip():
            self.icon.setToolTip(title)

    def _rebuild_menu(self) -> None:
        self.menu.clear()
        for entry in traypolicy.tray_menu(self._jobs):
            if entry.key is None:
                self.menu.addSeparator()
                continue
            action = self.menu.addAction(literal(entry.label))
            action.setData(entry.key)
            if entry.default:
                font = action.font()
                font.setBold(True)
                action.setFont(font)
            action.triggered.connect(lambda _c=False, k=entry.key: self._pick(k))

    def _pick(self, key: str) -> None:
        job_id = traypolicy.job_from_key(key)
        if job_id is not None:
            self.job_requested.emit(job_id)
        elif key == traypolicy.SHOW:
            self.show_requested.emit()
        elif key == traypolicy.EXIT:
            self.exit_requested.emit()

    def _on_activated(self, reason) -> None:
        # A click on the icon is "Show RYOS".
        if reason in (QSystemTrayIcon.ActivationReason.Trigger,
                      QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show_requested.emit()
