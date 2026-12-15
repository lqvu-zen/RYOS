"""The running-jobs section.

One row per in-flight job: a colour strip marking script or pipeline, the
job's name, how long it has been going, and a stop button. The elapsed label
is `jobs.format_elapsed`, shared with the Tk section, so both tick identically.

Rows are keyed by job id rather than held in a list: a job can finish while
the ticker is mid-sweep, and looking one up by id is what keeps a finished
job's row from being refreshed after its widget has gone.
"""

from __future__ import annotations

from datetime import datetime
from typing import Callable

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget)

from .. import estimate
from ..jobs import format_elapsed, running_heading
from .icons import IconButton
from .widgets import ElidedLabel, set_tooltip

#: How often the elapsed labels are refreshed. Once a second is enough for a
#: seconds-resolution label and costs nothing.
TICK_MS = 1000

#: Width of the strip down the left of each row.
STRIP_WIDTH = 5

NAME_ESTIMATE_GAP = 2


class RunningRow(QFrame):
    """One in-flight job."""

    stop_requested = Signal(object)

    def __init__(self, job, palette: dict, parent: QWidget | None = None):
        super().__init__(parent)
        self.job = job
        self.setObjectName("runningRow")
        # Tinted and edged in the strip's colour (the stylesheet), so it is
        # not mistaken for one more card in the list above.
        self.setProperty("kind", "pipeline" if getattr(job, "kind", "") == "pipeline"
                         else "script")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 3, 6, 3)
        row.setSpacing(8)

        strip = QWidget()
        strip.setFixedWidth(STRIP_WIDTH)
        colour = (palette.get("pipe_accent", palette["accent"])
                  if getattr(job, "kind", "") == "pipeline"
                  else palette.get("running", palette["accent"]))
        strip.setStyleSheet(f"background: {colour};")
        row.addWidget(strip)

        # Shortened in the middle, so a pipeline's "Steps 2-3/5" stays in
        # view; a plain label was cut off mid-word ("Steps 2-").
        self.name_label = ElidedLabel(job.name, mode=Qt.TextElideMode.ElideMiddle)
        self.name_label.setObjectName("runningName")
        self.estimate_label = ElidedLabel("", mode=Qt.TextElideMode.ElideRight)
        self.estimate_label.setObjectName("runningEstimate")
        self.estimate_label.setAccessibleName("Time left")
        self.estimate_label.setVisible(self._usual() is not None)
        if self._usual() is not None:
            self.estimate_label.setText(self._estimate_text())
        names = QVBoxLayout()
        names.setContentsMargins(0, 0, 0, 0)
        names.setSpacing(NAME_ESTIMATE_GAP)
        names.addWidget(self.name_label)
        names.addWidget(self.estimate_label)
        row.addLayout(names, 1)

        self.time_label = QLabel(self._elapsed())
        self.time_label.setObjectName("runningTime")
        row.addWidget(self.time_label)

        self.stop_button = IconButton("stop", "Stop", role="ink", size=12)
        self.stop_button.setObjectName("stop")
        self.stop_button.setAccessibleName("Stop")
        self.stop_button.clicked.connect(
            lambda: self.stop_requested.emit(self.job))
        row.addWidget(self.stop_button)

    def _usual(self) -> float | None:
        return getattr(self.job, "usual_seconds", None)

    def _estimate_text(self) -> str:
        elapsed = (datetime.now() - self.job.start_time).total_seconds()
        return estimate.describe(self._usual(), elapsed)

    def _elapsed(self) -> str:
        text = format_elapsed(self.job.start_time, datetime.now())
        retrying = getattr(self.job, "retrying", None)
        if retrying:
            # Which attempt, so a step stuck failing doesn't look like a
            # slow first run (issue #13).
            text = f"↻ retry {', '.join(retrying.values())}  ·  {text}"
        return text

    def set_narrow(self, narrow: bool) -> None:
        """Stop as its icon alone, so a narrow column leaves the name room."""
        self.stop_button.setText("" if narrow else "Stop")
        set_tooltip(self.stop_button, "Stop" if narrow else "")

    def tick(self) -> None:
        self.time_label.setText(self._elapsed())
        if self._usual() is not None:
            self.estimate_label.setText(self._estimate_text())
        # A pipeline renames itself as it advances through its steps.
        if self.name_label.full_text() != self.job.name:
            self.name_label.setText(self.job.name)


class RunningSection(QWidget):
    """The list of running jobs, shown only while there are any.

    With nothing running it used to say so, on a row of its own between the
    cards and the output bar -- next to a status bar already saying "Ready".

    `on_stop` is called with the job; stopping is the caller's business, and
    the row is removed when the job actually finishes rather than when the
    button is pressed -- a job that refuses to die should keep its row and its
    stop button.
    """

    #: The number of jobs shown, whenever it changes.
    changed = Signal(int)
    ticked = Signal()

    def __init__(self, palette: dict, parent: QWidget | None = None, *,
                 on_stop: Callable[[object], None] | None = None):
        super().__init__(parent)
        self._palette = palette
        self._on_stop = on_stop
        self._rows: dict[int, RunningRow] = {}
        self._narrow = False

        self._col = QVBoxLayout(self)
        self._col.setContentsMargins(0, 0, 0, 0)
        self._col.setSpacing(3)
        self.heading = QLabel("")
        self.heading.setObjectName("runningHeading")
        self._col.addWidget(self.heading)
        self._col.addStretch(0)

        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)
        self._refresh_empty()

    # -- rows --------------------------------------------------------------
    def add(self, job) -> RunningRow:
        """Show a job. Idempotent: a job already shown keeps its row."""
        existing = self._rows.get(job.job_id)
        if existing is not None:
            return existing
        row = RunningRow(job, self._palette)
        row.set_narrow(self._narrow)
        if self._on_stop is not None:
            row.stop_requested.connect(self._on_stop)
        self._rows[job.job_id] = row
        self._col.insertWidget(self._col.count() - 1, row)
        self._refresh_empty()
        if not self._timer.isActive():
            self._timer.start()
        return row

    def remove(self, job) -> None:
        """Drop a finished job's row. Safe to call for a job never added."""
        row = self._rows.pop(getattr(job, "job_id", job), None)
        if row is None:
            return
        self._col.removeWidget(row)
        row.hide()
        row.deleteLater()
        self._refresh_empty()
        if not self._rows:
            self._timer.stop()

    def clear(self) -> None:
        for job_id in list(self._rows):
            self.remove(job_id)

    def set_narrow(self, narrow: bool) -> None:
        """Rows for a narrow column (the Activity bar), or a full-width one."""
        self._narrow = narrow
        for row in self._rows.values():
            row.set_narrow(narrow)

    @property
    def count(self) -> int:
        return len(self._rows)

    # -- internals ---------------------------------------------------------
    def _refresh_empty(self) -> None:
        self.heading.setText(running_heading(len(self._rows)))
        self.setVisible(bool(self._rows))
        self.changed.emit(len(self._rows))

    def _tick(self) -> None:
        for row in list(self._rows.values()):
            row.tick()
        self.ticked.emit()
