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
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout,
                               QWidget)

from .. import estimate, liveruns, outputpanel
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
    output_requested = Signal(object)

    def __init__(self, job, palette: dict, parent: QWidget | None = None):
        super().__init__(parent)
        self.job = job
        self.elsewhere = bool(getattr(job, "elsewhere", False))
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
        self.name_label = ElidedLabel(job.name, self, Qt.TextElideMode.ElideMiddle)
        self.name_label.setObjectName("runningName")
        self.estimate_label = ElidedLabel("", self, Qt.TextElideMode.ElideRight)
        self.estimate_label.setObjectName("runningEstimate")
        self.estimate_label.setAccessibleName(
            "Run details" if self.elsewhere else "Time left")
        self.estimate_label.setVisible(self._has_second_line())
        if self._has_second_line():
            self.estimate_label.setText(self._estimate_text())
        self.time_label = QLabel(self._elapsed(), self)
        self.time_label.setObjectName("runningTime")
        self.stop_button = None
        self.output_button = None
        self.time_line = None
        if self.elsewhere:
            self.time_line = ElidedLabel(self._elapsed(), self, Qt.TextElideMode.ElideRight)
            self.time_line.setObjectName("runningTime")
            self.output_button = IconButton("terminal", outputpanel.OUTPUT_TITLE,
                                            role="ink", size=12)
            self.output_button.setObjectName("runningOutput")
            self.output_button.clicked.connect(
                lambda: self.output_requested.emit(self.job))
            self._cells = QGridLayout()
            self._cells.setContentsMargins(0, 0, 0, 0)
            self._cells.setHorizontalSpacing(row.spacing())
            self._cells.setVerticalSpacing(NAME_ESTIMATE_GAP)
            self._cells.setColumnStretch(0, 1)
            row.addLayout(self._cells, 1)
            self.set_narrow(False)
            return
        names = QVBoxLayout()
        names.setContentsMargins(0, 0, 0, 0)
        names.setSpacing(NAME_ESTIMATE_GAP)
        names.addWidget(self.name_label)
        names.addWidget(self.estimate_label)
        row.addLayout(names, 1)
        row.addWidget(self.time_label)
        self.stop_button = IconButton("stop", "Stop", role="ink", size=12)
        self.stop_button.setObjectName("stop")
        self.stop_button.setAccessibleName("Stop")
        self.stop_button.clicked.connect(
            lambda: self.stop_requested.emit(self.job))
        row.addWidget(self.stop_button)

    def _arrange(self, narrow: bool) -> None:
        """A command-line run's cells: side by side, or, narrow, the name
        across the row with the time and the note under it."""
        if narrow:
            places = ((self.name_label, 0, 0, 1, 2), (self.time_line, 1, 0, 1, 1),
                      (self.estimate_label, 2, 0, 1, 1), (self.output_button, 1, 1, 2, 1))
        else:
            places = ((self.name_label, 0, 0, 1, 1), (self.estimate_label, 1, 0, 1, 1),
                      (self.time_label, 0, 1, 2, 1), (self.output_button, 0, 2, 2, 1))
        while self._cells.count():
            self._cells.takeAt(0)
        self.time_label.setVisible(not narrow)
        self.time_line.setVisible(narrow)
        for widget, line, column, lines, columns in places:
            self._cells.addWidget(widget, line, column, lines, columns)

    def _usual(self) -> float | None:
        return getattr(self.job, "usual_seconds", None)

    def _has_second_line(self) -> bool:
        return self.elsewhere or self._usual() is not None

    def _estimate_text(self) -> str:
        now = datetime.now()
        elapsed = (now - self.job.start_time).total_seconds()
        left = estimate.describe(self._usual(), elapsed)
        if not self.elsewhere:
            return left
        return "  ·  ".join(p for p in (liveruns.note(self.job, now), left) if p)

    def _describe_output(self) -> None:
        saved = self.job.output_key is not None
        self.output_button.setEnabled(saved)
        set_tooltip(self.output_button,
                    outputpanel.OUTPUT_NOT_SAVED if not saved
                    else "" if self.output_button.text() else outputpanel.OUTPUT_TITLE)
        self.output_button.setAccessibleName(f"Show output of {self.job.name}")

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
        if self.output_button is not None:
            self.output_button.setText("" if narrow else outputpanel.OUTPUT_TITLE)
            self._describe_output()
            self._arrange(narrow)
            return
        self.stop_button.setText("" if narrow else "Stop")
        set_tooltip(self.stop_button, "Stop" if narrow else "")

    def tick(self) -> None:
        self.time_label.setText(self._elapsed())
        if self.time_line is not None:
            self.time_line.setText(self._elapsed())
        if self._has_second_line():
            self.estimate_label.setText(self._estimate_text())
        # A pipeline renames itself as it advances through its steps.
        if self.name_label.full_text() != self.job.name:
            self.name_label.setText(self.job.name)
            if self.output_button is not None:
                self._describe_output()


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
                 on_stop: Callable[[object], None] | None = None,
                 on_output: Callable[[object], None] | None = None):
        super().__init__(parent)
        self._palette = palette
        self._on_stop = on_stop
        self._on_output = on_output
        self._elsewhere: dict[int, object] = {}
        self._rows: dict[int, RunningRow] = {}
        self._narrow = False

        self._col = QVBoxLayout(self)
        self._col.setContentsMargins(0, 0, 0, 0)
        self._col.setSpacing(3)
        self.heading = QLabel("")
        self.heading.setObjectName("runningHeading")
        self._col.addWidget(self.heading)
        self.more_label = ElidedLabel("", mode=Qt.TextElideMode.ElideRight)
        self.more_label.setObjectName("cardPath")
        self.more_label.hide()
        self._col.addWidget(self.more_label)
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
        row = self._draw(job, self._col.indexOf(self.more_label))
        self._refresh_empty()
        return row

    def _draw(self, job, at: int) -> RunningRow:
        row = RunningRow(job, self._palette)
        row.set_narrow(self._narrow)
        if self._on_stop is not None:
            row.stop_requested.connect(self._on_stop)
        if self._on_output is not None:
            row.output_requested.connect(self._on_output)
        self._rows[job.job_id] = row
        self._col.insertWidget(at, row)
        if not self._timer.isActive():
            self._timer.start()
        return row

    def remove(self, job) -> None:
        """Drop a finished job's row. Safe to call for a job never added."""
        job_id = getattr(job, "job_id", job)
        if job_id not in self._rows:
            return
        self._erase(job_id)
        self._refresh_empty()

    def _erase(self, job_id: int) -> None:
        row = self._rows.pop(job_id)
        self._col.removeWidget(row)
        row.hide()
        row.deleteLater()
        if not self._rows:
            self._timer.stop()

    def show_elsewhere(self, runs) -> None:
        """Draw the newest runs of another process, oldest first; count all."""
        runs = {run.job_id: run for run in runs}
        shown = dict(list(runs.items())[-liveruns.SHOWN:])
        for job_id in [j for j in self._elsewhere if j in self._rows and j not in shown]:
            self._erase(job_id)
        before = set(self._elsewhere)
        self._elsewhere = runs
        at = self._col.indexOf(self.more_label)
        for run in reversed(shown.values()):
            row = self._rows.get(run.job_id)
            if row is None:
                self._draw(run, at)
            else:
                row.tick()
                at = self._col.indexOf(row)
        hidden = len(runs) - len(shown)
        self.more_label.setText(liveruns.more(hidden) if hidden else "")
        self.more_label.setVisible(hidden > 0)
        if before != set(runs):
            self._refresh_empty()

    def clear(self) -> None:
        self.show_elsewhere(())
        for job_id in list(self._rows):
            self.remove(job_id)

    def set_narrow(self, narrow: bool) -> None:
        """Rows for a narrow column (the Activity bar), or a full-width one."""
        self._narrow = narrow
        for row in self._rows.values():
            row.set_narrow(narrow)

    @property
    def count(self) -> int:
        own = sum(1 for job_id in self._rows if job_id not in self._elsewhere)
        return own + len(self._elsewhere)

    # -- internals ---------------------------------------------------------
    def _refresh_empty(self) -> None:
        count = self.count
        self.heading.setText(running_heading(count))
        self.setVisible(count > 0)
        self.changed.emit(count)

    def _tick(self) -> None:
        for row in list(self._rows.values()):
            row.tick()
        self.ticked.emit()
