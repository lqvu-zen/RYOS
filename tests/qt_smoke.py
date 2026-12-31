"""Real-Qt checks for the app's windows, dialogs and cards, one feature at a time.

The unit suite runs without Qt, so this is where widgets are built for real:
Qt gives real event synthesis (QTest) and real rendering, so checks here can
assert on what is actually painted. It exits 0 with a notice if PySide6 is
missing. tests/session_smoke.py drives a whole session instead.

Run it with:

    uv run --no-project --with PySide6 python tests/qt_smoke.py
"""

import sys
from pathlib import Path

# The card glyphs (▶ ↻ ★ ⚙) do not survive a cp1252 console, and a check that
# passes should not die printing its own result.
try:
    sys.stdout.reconfigure(encoding="utf-8")
except (AttributeError, OSError):
    pass

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from PySide6.QtWidgets import (QApplication, QLabel, QPlainTextEdit,
                                   QPushButton, QVBoxLayout, QWidget)
except ImportError:
    print("PySide6 not installed — skipping the Qt smoke checks.")
    print("  uv run --no-project --with PySide6 python tests/qt_smoke.py")
    raise SystemExit(0)

from ryos.qtui.stylesheet import (MissingPaletteKeys, missing_keys,  # noqa: E402
                                  stylesheet)
from ryos.themes import (SEEDS, build_palette,  # noqa: E402
                         contrast_ratio, load_presets)

PROBLEMS: list[str] = []

KNOWN_BUGS: list[str] = []


class _RecordingBridge:
    def __init__(self, db):
        from ryos.jobs import JobRegistry
        self.registry, self.db, self.started = JobRegistry(), db, []

    def run_script(self, sid, *a, **k):
        self.started.append(("script", sid))
        return True

    def run_pipeline(self, pid, *a, **k):
        self.started.append(("pipeline", pid))
        return True

    def stop(self):
        pass


def _click_like_a_person(app, win, widget, pos=None, where="") -> bool:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QAbstractButton

    label = where or (widget.objectName() or type(widget).__name__)
    if not widget.isVisible():
        PROBLEMS.append(f"{label}: not visible, so a person could not click it")
        return False
    if pos is None:
        pos = widget.rect().center()
    under = win.childAt(widget.mapTo(win, pos))
    on_it = under is widget or (under is not None and widget.isAncestorOf(under))
    if not on_it or (not isinstance(widget, QAbstractButton)
                     and isinstance(under, QAbstractButton)):
        PROBLEMS.append(f"{label}: {type(under).__name__} is under the click, "
                        "so it would miss")
        return False
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=QPoint(pos))
    app.processEvents()
    return True


def _send_drag(app, widget, pos, raw, drop=True) -> bool:
    """Enter, move, then drop -- Qt refuses a drop that no enter accepted.
    True when the drop indicator showed during the move."""
    from PySide6.QtCore import QMimeData, QPointF, Qt
    from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent

    from ryos.qtui.dragdrop import MIME

    mime = QMimeData()
    mime.setData(MIME, raw)
    args = (Qt.DropAction.MoveAction, mime, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier)
    app.sendEvent(widget, QDragEnterEvent(pos, *args))
    app.sendEvent(widget, QDragMoveEvent(pos, *args))
    indicator = getattr(widget, "indicator", None)
    shown = bool(indicator is not None and indicator.isVisible())
    if drop:
        app.sendEvent(widget, QDropEvent(QPointF(pos), *args))
    app.processEvents()
    app.processEvents()
    return shown


def _open_window(app, db, *, group="G", compact=False, workspace=False,
                 bridge=None, secrets=None):
    from ryos.credentials import NoStore
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    win = MainWindow(REFERENCE["light"], settings={
        "quick_run_enabled": False, "compact_mode": compact,
        "max_parallel_jobs": 10}, secrets=secrets or NoStore())
    if isinstance(bridge, _RecordingBridge):
        win._bridge = bridge
    elif bridge is not None:
        win.attach_jobs(bridge)
        bridge.start()
    win.resize(1600, 900)
    win.load_from_db(db)
    win.show_group(group)
    win.show()
    if workspace:
        win.set_workspace(True)
    for _ in range(3):
        app.processEvents()
    return win


def _close_window(app, win) -> None:
    win._quitting = True
    win.close()
    win.deleteLater()
    app.processEvents()


def _pump_until(app, predicate, timeout=15.0) -> bool:
    import time as _time
    end = _time.time() + timeout
    while _time.time() < end and not predicate():
        app.processEvents()
        _time.sleep(0.02)
    return predicate()


def _all_seeds() -> dict:
    """Every theme the project ships: built-ins, presets and the gallery."""
    import json
    seeds = dict(SEEDS)
    for pid, _label, seed in load_presets():
        seeds[pid] = seed
    gallery = Path(__file__).resolve().parents[1] / "theme-gallery"
    for fp in sorted(gallery.glob("*.json")):
        data = json.loads(fp.read_text(encoding="utf-8"))
        if isinstance(data.get("seed"), dict):
            seeds.setdefault(fp.stem, data["seed"])
    return seeds


def check_every_theme_generates(seeds):
    """Each shipped theme must satisfy the stylesheet's required keys."""
    for name, seed in sorted(seeds.items()):
        gaps = missing_keys(build_palette(seed))
        if gaps:
            PROBLEMS.append(f"{name}: palette missing {gaps}")
    print(f"  [ok] generate: {len(seeds)} themes, none missing keys")


def check_a_short_palette_is_refused():
    """A gap must raise, not emit CSS with holes in it.

    An unstyled widget inherits Qt's default theme, which on a dark palette
    means dark-on-dark -- easy to miss in a screenshot, unusable in practice.
    """
    try:
        stylesheet({"bg": "#000000"})
    except MissingPaletteKeys:
        print("  [ok] short-palette: refused, as it should be")
        return
    PROBLEMS.append("a palette missing almost every key still produced CSS")


def check_stylesheet_reaches_real_widgets(app, seeds):
    """Apply each theme and read back what the widgets are actually painted.

    Asserts on `bg`, which differs on every shipped theme, and additionally
    requires that the themes do not all paint the same colour. An earlier
    version asserted only on `btn_run_bg` and `out_bg` -- which turn out to be
    identical across all 13 themes, being reference defaults rather than
    seed-derived -- so it would have passed a stylesheet that ignored the
    palette entirely.
    """
    host = QWidget()
    col = QVBoxLayout(host)
    card = QLabel("card")
    card.setObjectName("cardName")
    col.addWidget(card)
    out = QPlainTextEdit()
    out.setObjectName("output")
    col.addWidget(out)
    host.show()

    seen = set()
    for name, seed in sorted(seeds.items()):
        pal = build_palette(seed)
        app.setStyleSheet(stylesheet(pal))
        app.processEvents()
        got = host.palette().window().color().name().lower()
        want = pal["bg"].lower()
        seen.add(got)
        if got != want:
            PROBLEMS.append(f"{name}: window painted {got}, palette says {want}")
        got_out = out.palette().base().color().name().lower()
        if got_out != pal["out_bg"].lower():
            PROBLEMS.append(
                f"{name}: output painted {got_out}, palette says {pal['out_bg']}")
    if len(seen) < 2:
        PROBLEMS.append(
            f"every theme painted the same background ({seen}) — the "
            f"stylesheet is probably ignoring the palette")
    print(f"  [ok] applied: {len(seeds)} themes, {len(seen)} distinct backgrounds")
    host.hide()


def check_disabled_button_differs(app, seeds):
    """The disabled state must be visibly different, on every theme.

    This is issue #7's rule, carried across to Qt: a disabled control that
    looks enabled is the bug, so assert the difference rather than trusting
    the stylesheet to have said it.

    The difference may land in either channel, and which one is theme-dependent.
    On light themes the neutral button already sits nearly flush with the card,
    so there is no room for a flatter slab and the dimmed label carries the
    state -- the same limitation recorded for the Tk build in issue #7. So the
    check requires a visible difference in background *or* text, and reports
    which, rather than demanding one specific channel move.
    """
    host = QWidget()
    col = QVBoxLayout(host)
    on = QPushButton("Go")
    off = QPushButton("Go")
    off.setEnabled(False)
    col.addWidget(on)
    col.addWidget(off)
    host.show()
    by_channel: dict = {}
    for name, seed in sorted(seeds.items()):
        pal = build_palette(seed)
        app.setStyleSheet(stylesheet(pal))
        app.processEvents()
        bg_on = on.palette().button().color().name().lower()
        bg_off = off.palette().button().color().name().lower()
        fg_on = on.palette().buttonText().color().name().lower()
        fg_off = off.palette().buttonText().color().name().lower()
        bg_delta = contrast_ratio(bg_on, bg_off)
        fg_delta = contrast_ratio(fg_on, fg_off)
        carriers = []
        if bg_delta >= 1.05:
            carriers.append("slab")
        if fg_delta >= 1.15:
            carriers.append("label")
        if not carriers:
            PROBLEMS.append(
                f"{name}: disabled is indistinguishable from enabled "
                f"(slab {bg_delta:.2f}:1, label {fg_delta:.2f}:1)")
        by_channel[name] = ("+".join(carriers) or "NOTHING", bg_delta, fg_delta)
    widest = max(len(n) for n in by_channel)
    for name, (carrier, bg_d, fg_d) in sorted(by_channel.items()):
        print(f"       {name:<{widest}}  {carrier:<11} "
              f"slab {bg_d:.2f}:1  label {fg_d:.2f}:1")
    print(f"  [ok] disabled: distinguishable on all {len(seeds)} themes")
    host.hide()


def check_scrolling_label(app):
    """The Qt marquee must run the same arithmetic as the Tk one.

    Both drive `ryos.marquee`, so this checks the wiring rather than the
    maths: a long label scrolls, a short one does not, hovering pauses it, and
    a full pass returns to the start.
    """
    from ryos import marquee
    from ryos.qtui.widgets import ScrollingLabel

    lab = ScrollingLabel("a very long piece of text that will not fit at all")
    lab.resize(80, 22)
    lab.show()
    app.processEvents()

    if not marquee.needs_scroll(lab._text_width, lab.width()):
        PROBLEMS.append("the long label did not consider itself scrollable")
    if not lab._timer.isActive():
        PROBLEMS.append("a scrollable label did not start its timer")

    # Drive a whole pass and confirm it returns to the start exactly once.
    wraps = 0
    for _ in range(marquee.pass_steps(lab._text_width) + 2):
        before = lab._offset
        lab._tick()
        if lab._offset == 0 and before != 0:
            wraps += 1
    if wraps != 1:
        PROBLEMS.append(f"a single pass wrapped {wraps} times, expected 1")

    # Hovering pauses and resets.
    lab._pause()
    if lab._timer.isActive() or lab._offset != 0:
        PROBLEMS.append("hovering did not pause and reset the marquee")

    short = ScrollingLabel("ok")
    short.resize(400, 22)
    short.show()
    app.processEvents()
    if marquee.needs_scroll(short._text_width, short.width()):
        PROBLEMS.append("a label that fits was treated as scrollable")
    if short._timer.isActive():
        PROBLEMS.append("a label that fits started scrolling")

    print("  [ok] marquee: scrolls when it must, rests when it fits, wraps once")
    lab.hide()
    short.hide()


def check_tooltip_is_native(app):
    """Tooltips should be one Qt call, not a reimplementation."""
    from ryos.qtui.widgets import set_tooltip
    w = QLabel("x")
    set_tooltip(w, "hello")
    if w.toolTip() != "hello":
        PROBLEMS.append(f"tooltip did not attach: {w.toolTip()!r}")
    else:
        print("  [ok] tooltip: native, no popup machinery")




def check_cards(app):
    """The Qt cards must hold the rules the Tk cards were fixed into.

    Three shipped issues live here, and porting is exactly when they get
    silently undone:

      #3  script and pipeline cards must present the same button columns, at
          the same widths, or a mixed list is ragged.
      #7  the pipeline card's fourth cell must read as a gap, not as a button
          whose icon failed to load.
      #4  the Run button becomes Retry after a failure.
    """
    from ryos import cardstyle
    from ryos.qtui.cards import BUTTON_WIDTH, PipelineCard, ScriptCard
    from ryos.themes import REFERENCE

    pal = REFERENCE["dark"]
    app.setStyleSheet(stylesheet(pal))

    from PySide6.QtCore import QPoint

    from ryos.qtui.stylesheet import stylesheet as _sheet
    app_sheet = _sheet(pal)
    for compact in (False, True):
        for size in cardstyle.SIZES:
            sc = ScriptCard(script_id=1, name="script.py", path="C:/x/script.py",
                            palette=pal, compact=compact, size=size)
            pc = PipelineCard(pipeline_id=1, name="pipe", step_count=3,
                              palette=pal, compact=compact, size=size)
            for c in (sc, pc):
                # Styled as the window styles them: the stylesheet is what
                # can paint a gap the wrong colour.
                c.setStyleSheet(app_sheet)
                c.resize(520, 60)
                c.show()
            app.processEvents()
            tag = f"compact={compact} size={size}"

            # A row's buttons wait for the pointer, in space kept for them:
            # Run must not move when they appear.
            run_x = sc.run_button.mapTo(sc, QPoint(0, 0)).x()
            if not compact and (sc.edit_button.isVisible() or sc.fav_button.isVisible()):
                PROBLEMS.append(f"{tag}: a row showed Edit or ☆ before the pointer came")
            for c in (sc, pc):
                c.set_hovered(True)
            app.processEvents()
            if sc.run_button.mapTo(sc, QPoint(0, 0)).x() != run_x:
                PROBLEMS.append(f"{tag}: Run moved when the row's buttons appeared")

            # #3: the same cells, the same widths, at the same x. A compact
            # row shows the star and Run only; the others are hidden.
            s_cells = [sc.fav_button, sc.edit_button, sc.param_button, sc.run_button]
            p_cells = [pc.fav_button, pc.edit_button, pc.spacer, pc.run_button]
            if len(s_cells) != len(p_cells):
                PROBLEMS.append(f"{tag}: card types have different column counts")
            run_side = cardstyle.RUN_DIAMETER[compact]
            for i, (a, b) in enumerate(zip(s_cells, p_cells)):
                want_w = run_side if i == 3 else BUTTON_WIDTH
                if a.width() != b.width():
                    PROBLEMS.append(
                        f"{tag}: column {i} widths differ — "
                        f"script {a.width()} vs pipeline {b.width()} (#3)")
                if a.width() != want_w:
                    PROBLEMS.append(
                        f"{tag}: column {i} is {a.width()}px, not {want_w}")
                if a.isVisible() != b.isVisible():
                    PROBLEMS.append(f"{tag}: column {i} shows on one card type only")
                elif a.isVisible() and a.mapTo(sc, QPoint(0, 0)).x() != \
                        b.mapTo(pc, QPoint(0, 0)).x():
                    PROBLEMS.append(f"{tag}: column {i} is not at the same x (#3)")
            middle_shown = [w.isVisible() for w in s_cells[1:3] + p_cells[1:3]]
            if any(middle_shown) == compact:
                PROBLEMS.append(f"{tag}: Edit and the middle column shown={middle_shown}")
            if sc.run_button.height() != run_side:
                PROBLEMS.append(f"{tag}: Run is {sc.run_button.width()}x"
                                f"{sc.run_button.height()}, not round ({run_side})")

            # #7: the spacer must read as a gap in the card -- drawn in the
            # card's own colour, not as a hole of the window colour (the
            # catch-all QWidget rule painted it so). Compared with the card
            # just beside it, not a fixed colour: the card may be drawn in its
            # hover colour, depending on the pointer. (Every button is quiet
            # now, so a button-coloured slab is no longer the risk it was.)
            shot = pc.grab().toImage()
            scale = shot.devicePixelRatio()         # 1.25 on a 125% screen

            def px(point):
                # The image is in device pixels; widget points are logical.
                return shot.pixelColor(int(point.x() * scale),
                                       int(point.y() * scale)).name().lower()
            if not compact:
                centre = pc.spacer.mapTo(pc, pc.spacer.rect().center())
                drawn = px(centre)
                card_there = px(QPoint(pc.spacer.mapTo(pc, QPoint(0, 0)).x() - 2,
                                       centre.y()))
                if drawn != card_there:
                    PROBLEMS.append(f"{tag}: the spacer is drawn {drawn}; the card "
                                    f"beside it is {card_there} (#7)")

            # padding follows the shared table
            want = cardstyle.card_padding(compact, size)
            m = sc._row.contentsMargins()
            if (m.left(), m.top()) != want:
                PROBLEMS.append(
                    f"{tag}: padding {(m.left(), m.top())} != {want}")
            for c in (sc, pc):
                c.hide()
                c.deleteLater()

    # A favourite's gold star always shows; a favourite chip is a pill
    # whose Run is round (a stylesheet min-height once squashed it flat).
    fav = ScriptCard(script_id=2, name="fav", path="f.py", palette=pal,
                     is_favorite=True)
    chip = PipelineCard(pipeline_id=2, name="a long favourite pipeline name",
                        step_count=1, palette=pal, is_favorite=True, chip=True)
    for c in (fav, chip):
        c.setStyleSheet(app_sheet)
        c.show()
    app.processEvents()
    if not fav.fav_button.isVisible():
        PROBLEMS.append("a favourite row hid its gold star until hovered")
    run = chip.run_button
    if run.width() != run.height() or run.width() != cardstyle.CHIP_RUN_DIAMETER \
            or chip.height() < run.height() + 2 or not chip.property("chip"):
        PROBLEMS.append(f"the favourite chip is {chip.width()}x{chip.height()}, "
                        f"its Run {run.width()}x{run.height()}")
    for c in (fav, chip):
        c.hide()
        c.deleteLater()

    # #4: Run becomes Retry after a failure, on both card types.
    seen = {}
    for status, want_state in ((None, cardstyle.RUN), ("ok", cardstyle.RUN),
                               ("error", cardstyle.RETRY)):
        sc = ScriptCard(script_id=1, name="s", path="x.py", palette=pal,
                        last_status=status)
        pc = PipelineCard(pipeline_id=1, name="p", step_count=1, palette=pal,
                          last_status=status)
        for kind, card in (("script", sc), ("pipeline", pc)):
            got = card.run_button.property("runState")
            seen[f"{kind}-{status}"] = card.run_button.text()
            if got != want_state:
                PROBLEMS.append(
                    f"{kind} with last_status={status!r}: run button is "
                    f"{got!r}, expected {want_state!r} (#4)")
            card.deleteLater()

    # #10: on compact rows the kind tag and the outcome are columns -- the
    # tag sits at the same x whether or not the row has an outcome yet, and
    # stays put when one lands.
    rows = [cls(**{key: 1}, name="n", palette=pal, compact=True,
                last_status=status, **extra)
            for cls, key, extra in ((PipelineCard, "pipeline_id", {"step_count": 1}),
                                    (ScriptCard, "script_id", {"path": "x.bat"}))
            for status in ("ok", None, "retrying")]
    for r in rows:
        r.resize(320, 40)
        r.show()
    app.processEvents()

    def tag_x(card):
        tag = card.findChild(QLabel, "pipeTag") or card.findChild(QLabel, "scriptTag")
        return tag.mapTo(card, tag.rect().topRight()).x()
    for group in (rows[:3], rows[3:]):
        xs = [tag_x(r) for r in group]
        if len(set(xs)) != 1:
            PROBLEMS.append(f"compact rows: kind tag right edges at {xs}, "
                            "not one column (#10)")
    # An empty slot (no outcome yet) is part of the row, not a box of the
    # window colour beside Run -- the #7 hole again, from the catch-all rule.
    for r in (rows[1], rows[4]):
        slot = r.findChild(QWidget, "resultSlot")
        shot = r.grab().toImage()
        scale = shot.devicePixelRatio()
        centre = slot.mapTo(r, slot.rect().center())
        drawn = shot.pixelColor(int(centre.x() * scale), int(centre.y() * scale)).name()
        row_there = shot.pixelColor(int(centre.x() * scale), int(1 * scale)).name()
        if drawn != row_there:
            PROBLEMS.append(f"compact row: the empty outcome slot is drawn {drawn}; "
                            f"the row around it is {row_there}")
    before = tag_x(rows[1])
    rows[1].set_last_status("error")
    app.processEvents()
    if tag_x(rows[1]) != before:
        PROBLEMS.append("compact row: the kind tag moved when an outcome landed (#10)")
    for r in rows:
        r.hide()
        r.deleteLater()
    print(f"  [ok] cards: columns aligned, Run round, spacer reads as a gap, "
          f"run/retry {seen['script-error']}/{seen['script-ok']}")




def check_options_form(app):
    """The options form is generated from the schema, and round-trips.

    The point of generating it is that no setting can be forgotten: every
    schema field must get a control, every control must read back, and the
    values must come out coerced -- through the same function the Tk dialog
    uses, so the two front-ends cannot disagree about what an empty box means.
    """
    from ryos import settings_schema
    from ryos.qtui.dialogs import OptionsDialog
    from ryos.settings import _SETTINGS_DEFAULTS

    dlg = OptionsDialog(dict(_SETTINGS_DEFAULTS))
    app.processEvents()

    # Every field has a control.
    missing = [f.key for f in settings_schema.FIELDS if f.key not in dlg._rows]
    if missing:
        PROBLEMS.append(f"options form has no control for: {missing}")

    # Every tab with fields is present.
    tab_names = {dlg.tabs.tabText(i) for i in range(dlg.tabs.count())}
    for tab in settings_schema.TABS:
        # Escaped: Qt would hide a bare "&" as a shortcut marker.
        if settings_schema.fields_for(tab) and tab.replace("&", "&&") not in tab_names:
            PROBLEMS.append(f"options form is missing the {tab!r} tab "
                            f"(or shows it with its '&' eaten)")

    # Defaults round-trip unchanged: opening and saving must be a no-op.
    values = dlg.values()
    for key, want in _SETTINGS_DEFAULTS.items():
        if key not in dlg._rows:
            continue
        if values.get(key) != want:
            PROBLEMS.append(
                f"{key}: opening and saving changed {want!r} to "
                f"{values.get(key)!r}")

    # A spin box must not silently cap a large value at Qt's default of 99.
    row = dlg._rows["max_output_lines"]
    row.set_value(50_000)
    if dlg.values()["max_output_lines"] != 50_000:
        PROBLEMS.append(
            f"max_output_lines capped at {dlg.values()['max_output_lines']}")

    # Out-of-range input is clamped by the schema, not merely by the widget.
    for key, raw, want in (("max_output_lines", 5, 100),
                           ("max_parallel_jobs", -4, 0)):
        if settings_schema.coerce(key, raw) != want:
            PROBLEMS.append(f"{key}: {raw} did not coerce to {want}")

    # The list field survives the comma round trip.
    lst = dlg._rows["quick_run_index_extensions"]
    lst.set_value(".py, .js")
    got = dlg.values()["quick_run_index_extensions"]
    if got != [".py", ".js"]:
        PROBLEMS.append(f"extensions round-tripped as {got!r}")

    offer = dlg._rows.get("offer_release_candidates")
    if offer is None:
        PROBLEMS.append("options form has no Offer release candidates row")
    else:
        if offer.value() is not False:
            PROBLEMS.append("Offer release candidates is ticked by default")
        offer.set_value(True)
        if dlg.values()["offer_release_candidates"] is not True:
            PROBLEMS.append("ticking Offer release candidates did not read back")
        page = next((dlg.tabs.widget(i) for i in range(dlg.tabs.count())
                     if dlg.tabs.tabText(i) == settings_schema.LOGGING), None)
        if page is None or not page.isAncestorOf(offer.widget):
            PROBLEMS.append("Offer release candidates is not on the Logging tab")

    print(f"  [ok] options: {len(dlg._rows)} fields across "
          f"{dlg.tabs.count()} tabs, generated and round-tripping")
    dlg.deleteLater()


def check_script_dialog(app):
    """Add a script from the shell, edit it back, delete it -- on a real database.

    Starts with no groups, so Add Script has to ask for one first, as Tk does.
    Every field is read back from the database, and reopening checks the load
    path. The verdicts are `scriptform.validate`, shared with Tk.
    """
    import json
    import sys as _sys
    import tempfile

    from PySide6.QtWidgets import QCheckBox

    from ryos import scriptform
    from ryos.db import ScriptDB
    from ryos.qtui.scriptdialog import ScriptDialog
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    tmp = Path(tempfile.mkdtemp())
    base = tmp / "base"
    (base / "sub").mkdir(parents=True)
    tool = base / "sub" / "tool.py"
    tool.write_text("print(1)\n", encoding="utf-8")
    outside = tmp / "outside.py"
    outside.write_text("print(2)\n", encoding="utf-8")
    db = ScriptDB(tmp / "scripts.db")

    win = MainWindow(REFERENCE["dark"], settings={"quick_run_enabled": False})
    win.load_from_db(db)
    opened: list = []
    win.run_dialog = opened.append
    win.ask_text = lambda title, prompt, initial: "First"

    def settle():
        for _ in range(3):
            app.processEvents()

    # -- no groups yet: Add Script asks for one, then opens in it --------------------
    win.add_script_button.click()
    settle()
    if db.list_groups() != ["First"] or len(opened) != 1:
        PROBLEMS.append(f"Add Script with no groups: groups {db.list_groups()}, "
                        f"{len(opened)} dialog(s)")
    elif opened[0].e_group.currentText() != "First":
        PROBLEMS.append("the new script did not default to the group on screen")
    db.create_group("Based", base_dir=str(base))

    # -- fill in every field ------------------------------------------------------------
    dlg = ScriptDialog(db=db, default_group="Based")
    warned: list = []
    dlg.warn = lambda title, text: warned.append(title)
    dlg.ask_yes_no = lambda title, text: True
    if not dlg.rel_row.isVisibleTo(dlg) or dlg.abs_row.isVisibleTo(dlg):
        PROBLEMS.append("a group with a base folder did not show the relative box")
    dlg.ask_file = lambda start: str(outside)
    dlg.browse()
    if warned != ["Path outside group directory"] or dlg.e_relpath.text():
        PROBLEMS.append("browsing outside the base folder was not refused")
    dlg.ask_file = lambda start: str(tool)
    dlg.browse()
    if dlg.e_relpath.text() != str(Path("sub") / "tool.py") or dlg.e_name.text() != "tool":
        PROBLEMS.append(f"browse under the base gave {dlg.e_relpath.text()!r}, "
                        f"name {dlg.e_name.text()!r}")
    dlg.e_params.setText("--fast")
    dlg.add_preset()
    dlg.add_preset()                                       # the same one again
    dlg.e_params.setText("--slow")
    dlg.add_preset()
    if dlg.preset_params() != ["--fast", "--slow"]:
        PROBLEMS.append(f"presets {dlg.preset_params()}")
    dlg.presets.setCurrentRow(0)
    dlg.use_preset()
    if dlg.e_params.text() != "--fast":
        PROBLEMS.append("Use did not copy the preset into Parameters")
    dlg.e_interp.setCurrentText(_sys.executable)
    dlg.temp_param.setChecked(True)
    dlg.launcher.setChecked(True)
    dlg.ask_dir = lambda start: str(tmp)
    dlg.browse_workdir()
    dlg.t_env.setPlainText("A=1\n# a comment\nB=x=y\n")
    if not dlg.save():
        PROBLEMS.append(f"a complete form did not save: {warned}")
    sid = dlg.script_id
    rec = db.get(sid)
    if rec is None:
        PROBLEMS.append("nothing was stored")
        return
    if (rec[1], rec[2], rec[3], rec[5], rec[6]) != (
            "tool", str(tool), "--fast", "Based", 1):
        PROBLEMS.append(f"stored {rec[:7]}")
    if json.loads(rec[7]) != {"A": "1", "B": "x=y"} or rec[8] != str(tmp):
        PROBLEMS.append(f"env/work dir stored as {rec[7]!r}, {rec[8]!r}")
    if not db.is_detached(sid):
        PROBLEMS.append("the launcher box was not stored")
    if [p[2] for p in db.list_param_presets(sid)] != ["--fast", "--slow"]:
        PROBLEMS.append("presets were not stored")

    # -- the card's gear reopens it with everything loaded ----------------------------
    win.reload()
    settle()
    opened.clear()
    card = next(c for c in win.card_lists["Based"].cards
                if c.drag_payload.item_id == sid)
    card.edit_button.click()
    if len(opened) != 1 or opened[0].script_id != sid:
        PROBLEMS.append("the script card's gear did not open its dialog")
        return
    dlg = opened[0]
    if dlg.form() != scriptform.load_form(db, sid):
        PROBLEMS.append(f"reopening lost something: {dlg.form()} vs "
                        f"{scriptform.load_form(db, sid)}")
    if dlg.e_relpath.text() != str(Path("sub") / "tool.py") or dlg.delete_button is None:
        PROBLEMS.append("editing showed the wrong path, or no Delete")

    # Moving to a group without a folder shows the full path, not the relative one.
    dlg.e_group.setCurrentText("First")
    if dlg.e_path.text() != str(tool) or not dlg.abs_row.isVisibleTo(dlg):
        PROBLEMS.append(f"switching group showed {dlg.e_path.text()!r}")
    dlg.e_group.setCurrentText("Based")

    # Presets change nothing until Save -- unlike Tk, Cancel means cancel.
    dlg.e_params.setText("--extra")
    dlg.add_preset()
    dlg.reject()
    if [p[2] for p in db.list_param_presets(sid)] != ["--fast", "--slow"] \
            or db.get(sid)[3] != "--fast":
        PROBLEMS.append("Cancel still wrote the new preset or parameters")

    # Clearing the environment really clears it (save_form passes "", which
    # means "clear"; None would mean "leave it alone" and keep A and B).
    dlg = ScriptDialog(db=db, script_id=sid)
    dlg.t_env.setPlainText("")
    dlg.save()
    if db.get(sid)[7] or scriptform.load_form(db, sid).env_text:
        PROBLEMS.append(f"clearing the environment left {db.get(sid)[7]!r}")

    dlg = ScriptDialog(db=db, script_id=sid)
    dlg.show()
    app.processEvents()
    offered = [b.text() for b in dlg.findChildren(QCheckBox) if "agent" in b.text().lower()]
    if offered:
        PROBLEMS.append(f"the script dialog still offers {offered}")
    if not dlg.t_env.isVisible():
        PROBLEMS.append("an existing script with an interpreter opened with Advanced closed")
    dlg.close()

    # -- verdicts: refuse, and ask about a missing file ---------------------------------
    dlg = ScriptDialog(db=db, default_group="First", path_exists=lambda p: False)
    warned.clear()
    dlg.warn = lambda title, text: warned.append(title)
    asked: list = []
    dlg.ask_yes_no = lambda title, text: asked.append(title) or False
    if dlg.save() or warned != ["Missing Info"]:
        PROBLEMS.append("an empty form was not refused")
    dlg.e_name.setText("ghost")
    dlg.e_path.setText(str(tmp / "ghost.py"))
    before = len(db.list_all())
    if dlg.save() or asked != ["Warning"] or len(db.list_all()) != before:
        PROBLEMS.append("declining 'file not found' still saved")

    # -- load order: a based group listed first must not swallow the path ----------
    # The group box selects its first entry before the form loads. That is safe
    # only while the box is filled before its change signal is connected; if
    # that order flips, a based first group would put the dialog in relative
    # mode and the stored absolute path would be lost.
    plain = db.add("plain", str(outside), "", _sys.executable, "First")
    db.reorder_groups(["Based", "First"])
    dlg = ScriptDialog(db=db, script_id=plain)
    if dlg.current_path() != str(outside) or dlg.e_path.text() != str(outside):
        PROBLEMS.append(f"loading a script lost its path: {dlg.current_path()!r}")

    # -- a script kept outside its group's folder opens, and saves, as stored ----------
    # The relative box would show only its file name, and an unchanged Save
    # re-pointed it to <base>/<name> (caught by the 2.2.0 release check).
    kept = db.add("kept", str(outside), "--x", _sys.executable, "Based")
    dlg = ScriptDialog(db=db, script_id=kept, path_exists=lambda p: True)
    if dlg.current_path() != str(outside) or not dlg.abs_row.isVisibleTo(dlg) \
            or dlg.rel_row.isVisibleTo(dlg):
        PROBLEMS.append(f"a script outside its base opened as {dlg.current_path()!r}")
    asked = []
    dlg.ask_yes_no = lambda title, text: asked.append(title) or False
    if dlg.save() or asked != ["Outside the base folder"]:
        PROBLEMS.append(f"saving outside the base did not ask first: {asked}")
    dlg.ask_yes_no = lambda title, text: True
    dlg.e_params.setText("--y")
    if not dlg.save() or db.get(kept)[2:4] != (str(outside), "--y"):
        PROBLEMS.append(f"saving a script outside its base changed its path: {db.get(kept)[2]!r}")

    # -- delete asks first ------------------------------------------------------------
    dlg = ScriptDialog(db=db, script_id=sid)
    dlg.ask_yes_no = lambda title, text: False
    dlg.delete()
    if db.get(sid) is None:
        PROBLEMS.append("declining Delete still deleted")
    dlg.ask_yes_no = lambda title, text: True
    dlg.delete()
    if db.get(sid) is not None:
        PROBLEMS.append("confirming Delete did not delete")

    judged = db.add("judged", str(outside), "", _sys.executable, "First")
    kept_rules = (["boom", "exit [0-9]+"], True)
    dlg = ScriptDialog(db=db, script_id=judged)
    dlg.t_fail_on.setPlainText("boom\n\nexit [0-9]+")
    dlg.fail_on_common.setChecked(True)
    if not dlg.save() or db.failure_rules(judged) != kept_rules:
        PROBLEMS.append(f"failure patterns stored as {db.failure_rules(judged)!r}")
    dlg = ScriptDialog(db=db, script_id=judged)
    if (dlg.t_fail_on.toPlainText() != "boom\nexit [0-9]+"
            or not dlg.fail_on_common.isChecked()
            or dlg.form() != scriptform.load_form(db, judged)):
        PROBLEMS.append(f"failure patterns not shown again: {dlg.form()}")
    refused: list = []
    dlg.warn = lambda title, text: refused.append((title, text))
    dlg.e_name.setText("renamed")
    dlg.t_fail_on.setPlainText("fine\n\nfoo(\nlast")
    if (dlg.save() or [t for t, _x in refused] != [scriptform.FAIL_ON_TITLE]
            or not refused[0][1].startswith("Line 3:")):
        PROBLEMS.append(f"a bad pattern was not refused: {refused}")
    if db.get(judged)[1] != "judged" or db.failure_rules(judged) != kept_rules:
        PROBLEMS.append("a refused save still wrote something")
    if (dlg.t_fail_on.textCursor().blockNumber() != 2
            or dlg.focusWidget() is not dlg.t_fail_on
            or dlg.t_fail_on.toPlainText() != "fine\n\nfoo(\nlast"):
        PROBLEMS.append("the refusal did not leave the cursor on the bad line")
    dlg.t_fail_on.setPlainText("other")
    dlg.fail_on_common.setChecked(False)
    dlg.reject()
    if db.failure_rules(judged) != kept_rules:
        PROBLEMS.append("Cancel wrote the failure patterns")

    check_script_dialog_advanced(app, db, str(outside), _sys.executable)

    print("  [ok] script dialog: first group, relative path under a base, "
          "browse refusal, presets, launcher/work dir/env stored, gear reloads, "
          "Cancel writes nothing, verdicts, delete, failure patterns")
    win.deleteLater()


def check_script_dialog_advanced(app, db, path, interpreter):
    from unittest import mock

    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QApplication, QDialogButtonBox

    from ryos.qtui import placement
    from ryos.qtui.scriptdialog import ScriptDialog

    def settle():
        for _ in range(3):
            app.processEvents()

    def shown(**kwargs):
        dlg = ScriptDialog(db=db, **kwargs)
        dlg.warn = lambda title, text: None
        dlg.ask_yes_no = lambda title, text: True
        dlg.show()
        settle()
        return dlg

    dlg = shown(default_group="First")
    four = (dlg.e_name, dlg.e_path, dlg.e_params, dlg.e_group, dlg.temp_param)
    if not dlg.advanced.isHidden() or not all(w.isVisible() for w in four) \
            or dlg.t_env.isVisible() or dlg._preset_box.isVisible():
        PROBLEMS.append("a new script did not open with four fields and Advanced closed")
    if dlg.advanced_note.full_text() != "Nothing set":
        PROBLEMS.append(f"a blank fold reads {dlg.advanced_note.full_text()!r}")
    closed_width, closed_height = dlg.width(), dlg.height()
    dlg.advanced_button.click()
    settle()
    area = placement.work_area_at(dlg.x(), dlg.y())
    save = dlg._footer.findChild(QDialogButtonBox).button(
        QDialogButtonBox.StandardButton.Save)
    if dlg.width() != closed_width:
        PROBLEMS.append(f"opening Advanced changed the width {closed_width} -> {dlg.width()}")
    if dlg.frameGeometry().height() > area[3] or not save.isVisible() \
            or not dlg.rect().contains(save.mapTo(dlg, save.rect().bottomRight())):
        PROBLEMS.append(f"Advanced open: height {dlg.height()} of {area[3]}, or Save off it")
    dlg.t_env.setPlainText("A=1")
    dlg.advanced_button.click()
    settle()
    if (dlg.advanced_note.full_text() != "1 environment variable"
            or dlg.advanced_button.accessibleName() != "Advanced, closed"
            or dlg.height() != closed_height):
        PROBLEMS.append(f"closing the fold: {dlg.advanced_note.full_text()!r}, "
                        f"height {dlg.height()} was {closed_height}")
    dlg.t_env.setPlainText("")
    dlg.e_name.setText("four")
    dlg.e_path.setText(path)
    if not dlg.save():
        PROBLEMS.append("the four visible fields were not enough to save")
    bare = dlg.script_id

    dlg = shown(script_id=bare)
    if not dlg.advanced.isHidden():
        PROBLEMS.append("a script with no advanced field set opened with Advanced open")
    dlg.advanced_button.click()
    dlg.e_workdir.setText(str(Path(path).parent))
    dlg.reject()
    if db.get(bare)[8]:
        PROBLEMS.append("Cancel wrote a changed advanced field")
    db.set_failure_rules(bare, [], True)
    dlg = shown(script_id=bare)
    if dlg.advanced.isHidden() or dlg.delete_button is None:
        PROBLEMS.append("a script with one advanced field set opened with Advanced closed")
    dlg.close()
    db.set_failure_rules(bare, [], False)

    with mock.patch.object(placement, "work_area_at", lambda x, y: (0, 0, 800, 500)):
        dlg = shown(script_id=bare)
        dlg.t_fail_on.setPlainText("foo(\nfine")
        if not dlg.advanced.isHidden() or dlg.save():
            PROBLEMS.append("a bad pattern in a closed Advanced was not refused")
        viewport = dlg.scroll_area.viewport()
        top = dlg.t_fail_on.mapTo(viewport, QPoint(0, 0))
        if (dlg.advanced.isHidden() or dlg.focusWidget() is not dlg.t_fail_on
                or not viewport.rect().contains(top)
                or not viewport.rect().contains(top + QPoint(0, dlg.t_fail_on.height() - 1))):
            PROBLEMS.append(f"the refused pattern box is not open, focused and in view: {top}")
        dlg.close()

        dlg = shown(script_id=bare)
        dlg.advanced_button.click()
        settle()
        bar, viewport = dlg.scroll_area.verticalScrollBar(), dlg.scroll_area.viewport()
        for field, text in ((dlg.e_name, ""), (dlg.e_path, "four")):
            dlg.e_name.setText(text)
            dlg.e_path.setText("" if text else path)
            bar.setValue(bar.maximum())
            settle()
            if field.mapTo(viewport, QPoint(0, 0)).y() >= 0:
                PROBLEMS.append("the missing-field case did not scroll the field away")
            dlg.save()
            top = field.mapTo(viewport, QPoint(0, 0))
            if (dlg.focusWidget() is not field or not viewport.rect().contains(top)
                    or not viewport.rect().contains(top + QPoint(0, field.height() - 1))):
                PROBLEMS.append(f"a missing required field is not focused and in view: {top}")
        dlg.close()

    long = "--long " + "x" * 193
    dlg = shown(default_group="First")
    for params in ("--a", long, "--c"):
        dlg.e_params.setText(params)
        dlg.add_preset()
    settle()
    widest = max(dlg.presets.visualItemRect(dlg.presets.item(i)).right()
                 for i in range(dlg.presets.count()))
    if dlg.width() != closed_width or widest >= dlg.presets.viewport().width():
        PROBLEMS.append(f"a long preset widened the dialog: {dlg.width()}, item to {widest}")
    if dlg.presets.item(1).text() != long or dlg.presets.item(1).toolTip() != long:
        PROBLEMS.append("the long preset chip lost its full text")
    dlg.presets.setCurrentRow(1)
    dlg.use_preset()
    if dlg.e_params.text() != long:
        PROBLEMS.append("Use did not copy the long preset whole")
    dlg.ask_text = lambda title, prompt, initial: "--b"
    dlg.edit_preset()
    if dlg.preset_params() != ["--a", "--b", "--c"] or dlg.presets.currentRow() != 1:
        PROBLEMS.append(f"Edit on the selected chip gave {dlg.preset_params()}")
    dlg.remove_preset()
    if dlg.preset_params() != ["--a", "--c"]:
        PROBLEMS.append("Remove with no chip selected removed one")
    dlg.presets.setCurrentRow(0)
    dlg.remove_preset()
    if dlg.preset_params() != ["--c"]:
        PROBLEMS.append(f"Remove on the selected chip left {dlg.preset_params()}")
    for number in range(60):
        dlg.e_params.setText(f"--n{number}")
        dlg.add_preset()
    settle()
    if dlg.presets.height() != 90 or not dlg.presets.verticalScrollBar().isVisible():
        PROBLEMS.append(f"61 presets gave a {dlg.presets.height()} px chip box")

    for combo, value in ((dlg.e_group, "First"), (dlg.e_interp, "python")):
        combo.setCurrentText(value)
        for target in (combo, combo.lineEdit()):
            for delta in (-120, 120):
                at = QPointF(5, 5)
                QApplication.sendEvent(target, QWheelEvent(
                    at, target.mapToGlobal(at), QPoint(0, 0), QPoint(0, delta),
                    Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                    Qt.ScrollPhase.NoScrollPhase, False))
        if combo.currentText() != value:
            PROBLEMS.append(f"the wheel changed {value!r} to {combo.currentText()!r}")
    dlg.close()

    dlg = shown(default_group="First")
    dlg.save()
    if dlg.focusWidget() is not dlg.e_name:
        PROBLEMS.append("a missing name did not get the focus")
    dlg.e_name.setText("n")
    dlg.save()
    if dlg.focusWidget() is not dlg.e_path:
        PROBLEMS.append("a missing script file did not get the focus")
    order = [dlg.e_name]
    dlg.e_name.setFocus()
    for _ in range(6):
        dlg.focusNextChild()
        order.append(dlg.focusWidget())
    if order[1] is not dlg.e_path or order[3] is not dlg.e_params \
            or order[5] is not dlg.e_group or order[6] is not dlg.temp_param:
        PROBLEMS.append(f"the tab order is {[type(w).__name__ for w in order]}")
    dlg.focusNextChild()
    if dlg.focusWidget() is not dlg.advanced_button:
        PROBLEMS.append("Tab after Ask each run did not reach Advanced")
    dlg.close()
    db.delete(bare)


def check_pipeline_editor(app):
    """Every editor control, against a real database.

    Each control writes as it changes, as in the Tk editor, so every check
    reads the result back from the database rather than from the widget.
    """
    import sys as _sys
    import tempfile

    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QCheckBox

    from ryos import pipelineparams, pipelinesteps
    from ryos.db import (FAIL_CONTINUE, TRIGGER_AFTER, TRIGGER_WITH,
                         WHEN_ON_FAILURE, ScriptDB)
    from ryos.qtui.pipeline import PipelineEditorDialog

    tmp = Path(tempfile.mkdtemp())
    db = ScriptDB(tmp / "editor.db")
    db.create_group("G")
    a = db.add("first", str(tmp / "a.py"), "", _sys.executable, "G")
    b = db.add("second", str(tmp / "b.py"), "", _sys.executable, "G")
    c = db.add("build", str(tmp / "one" / "build.py"), "", _sys.executable, "G")
    d = db.add("build", str(tmp / "two" / "make.py"), "", _sys.executable, "G")
    db.add("elsewhere", str(tmp / "x.py"), "", _sys.executable, "H")
    db.replace_param_presets(b, [("fast", "--fast"), ("slow", "--slow")])
    pid = db.create_pipeline("P", "G")
    for sid in (a, b, c):
        db.add_pipeline_step(pid, sid)

    saved: list = []
    dlg = PipelineEditorDialog(db=db, pipeline_id=pid, name="P", group="G",
                               on_save=lambda: saved.append(True))
    warned: list = []
    dlg.warn = lambda title, text: warned.append(title)
    app.processEvents()

    def steps():
        return db.list_pipeline_steps(pid)

    def shown():
        return [dlg.list.item(i).text() for i in range(dlg.list.count())]

    # -- what it shows -----------------------------------------------------------
    if shown() != pipelinesteps.step_labels(steps()):
        PROBLEMS.append("the editor list does not match step_labels()")
    adds = [dlg.add_combo.itemText(i) for i in range(dlg.add_combo.count())]
    if "elsewhere" in adds or not any("(build.py)" in x for x in adds) \
            or not any("(make.py)" in x for x in adds):
        PROBLEMS.append(f"Add Step offered {adds}")
    dlg.list.setCurrentRow(-1)
    app.processEvents()
    if any(w.isEnabled() for w in (dlg.up_button, dlg.down_button,
                                   dlg.remove_button, dlg.on_failure)):
        PROBLEMS.append("step controls are live with nothing selected")
    dlg.list.setCurrentRow(0)
    if dlg.up_button.isEnabled() or dlg.trigger_button.isEnabled():
        PROBLEMS.append("step 1 can move up, or run with a previous step")

    # -- moves and the trigger toggle --------------------------------------------
    dlg.down_button.click()
    if [s[1] for s in steps()] != [b, a, c] or dlg.selected_index() != 1:
        PROBLEMS.append(f"Down stored {[s[1] for s in steps()]}")
    dlg.trigger_button.click()
    if steps()[1][7] != TRIGGER_WITH or not shown()[1].startswith("∥"):
        PROBLEMS.append("With Prev was not stored, or not shown")
    if dlg.trigger_button.text() != "→ After Prev":
        PROBLEMS.append(f"the toggle then read {dlg.trigger_button.text()!r}")
    dlg.trigger_button.click()
    if steps()[1][7] != TRIGGER_AFTER:
        PROBLEMS.append("toggling back did not store 'after'")

    # -- policy: the combos load the step and write it back ------------------------
    dlg.on_failure.setCurrentText(pipelinesteps.FAIL_LABELS[FAIL_CONTINUE])
    dlg.retries.setCurrentText("3")
    dlg.run_when.setCurrentText(pipelinesteps.WHEN_LABELS[WHEN_ON_FAILURE])
    if pipelinesteps.policy_of(steps()[1]) != (FAIL_CONTINUE, 3, WHEN_ON_FAILURE):
        PROBLEMS.append(f"policy stored {pipelinesteps.policy_of(steps()[1])}")
    if "keeps going" not in shown()[1] or "3 retries" not in shown()[1]:
        PROBLEMS.append(f"the row lost its marks: {shown()[1]!r}")
    dlg.list.setCurrentRow(0)
    if dlg.retries.currentText() != "0":
        PROBLEMS.append("selecting another step kept the last step's retries")
    dlg.list.setCurrentRow(1)
    if dlg.retries.currentText() != "3":
        PROBLEMS.append("reselecting a step did not show its stored retries")

    # -- per-step preset: offered only where the script has presets -----------------
    dlg.list.setCurrentRow(0)                        # "second", which has presets
    choices = [dlg.preset.itemText(i) for i in range(dlg.preset.count())]
    if choices != [pipelinesteps.DEFAULT_PRESET, "--fast", "--slow"]:
        PROBLEMS.append(f"preset choices {choices}")
    dlg.preset.setCurrentText("--slow")
    if steps()[0][6] != "--slow" or "[--slow]" not in shown()[0]:
        PROBLEMS.append("choosing a step preset was not stored, or not shown")
    dlg.preset.setCurrentText(pipelinesteps.DEFAULT_PRESET)
    if steps()[0][6] is not None:
        PROBLEMS.append("choosing the script default did not clear the override")
    dlg.list.setCurrentRow(2)                        # "build", no presets
    if dlg.preset.isEnabled():
        PROBLEMS.append("the preset box is live for a script without presets")

    # -- add and remove --------------------------------------------------------------
    dlg.add_combo.setCurrentText(next(x for x in adds if "(make.py)" in x))
    dlg.add_button.click()
    if [s[1] for s in steps()][-1] != d or dlg.selected_index() != 3:
        PROBLEMS.append("Add did not append the chosen script and select it")
    dlg.remove_button.click()
    if [s[1] for s in steps()] != [b, a, c]:
        PROBLEMS.append(f"Remove left {[s[1] for s in steps()]}")

    dlg.name_edit.setText("   ")
    if dlg.save() or warned != [pipelinesteps.NAME_REQUIRED[0]]:
        PROBLEMS.append("an empty pipeline name was accepted")
    offered = [b.text() for b in dlg.findChildren(QCheckBox) if "agent" in b.text().lower()]
    if offered:
        PROBLEMS.append(f"the pipeline editor still offers {offered}")
    dlg.name_edit.setText(" Renamed ")

    box = dlg.params_edit
    told: list = []
    dlg.warn = lambda title, text: told.append((title, text))
    dlg.show()
    bad = "TARGET=staging\nno equals here\nNOTE="
    box.setPlainText(bad)
    if dlg.save() or not dlg.isVisible() or db.pipeline_params(pid) or saved \
            or db.list_pipelines("G")[0][1] != "P":
        PROBLEMS.append("a parameter line with no = was accepted, or half saved")
    if [t for t, _ in told] != [pipelineparams.PROBLEM_TITLE] or "Line 2" not in told[0][1]:
        PROBLEMS.append(f"the bad parameter line was told as {told}")
    if box.toPlainText() != bad or box.textCursor().selectedText() != "no equals here" \
            or dlg.focusWidget() is not box:
        PROBLEMS.append(f"after the refusal the box holds {box.toPlainText()!r}, selecting "
                        f"{box.textCursor().selectedText()!r}, focus on {dlg.focusWidget()}")
    for after in ("", "C=3"):
        box.clear()
        QTest.keyClicks(box, "A=1")
        box.insertPlainText("\U0001f680")
        QTest.keyClick(box, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        QTest.keyClicks(box, "bad")
        if after:
            QTest.keyClick(box, Qt.Key.Key_Return)
            QTest.keyClicks(box, after)
        if "\u2028" not in box.document().toRawText():
            PROBLEMS.append("Shift+Enter in the Parameters box made no soft line break")
        told.clear()
        if dlg.save() or "Line 2" not in told[0][1] \
                or box.textCursor().selectedText() != "bad":
            PROBLEMS.append(f"after Shift+Enter, then {after!r}, told {told}, selecting "
                            f"{box.textCursor().selectedText()!r}")
    box.setPlainText("TARGET = staging\n\nNOTE=")
    dlg.save()
    if db.list_pipelines("G")[0][1] != "Renamed" or saved != [True]:
        PROBLEMS.append("Save did not rename, or did not report back")
    if db.pipeline_params(pid) != [("TARGET", "staging"), ("NOTE", "")]:
        PROBLEMS.append(f"Save stored the parameters {db.pipeline_params(pid)}")

    again = PipelineEditorDialog(db=db, pipeline_id=pid, name="Renamed", group="G")
    if again.params_edit.toPlainText() != "TARGET=staging\nNOTE=":
        PROBLEMS.append(f"reopened, the box shows {again.params_edit.toPlainText()!r}")
    if again.params_edit.accessibleDescription() != pipelineparams.HINT:
        PROBLEMS.append("the Parameters box does not carry its hint for a screen reader")
    again.show()
    again.name_edit.setFocus()
    stops = []
    for _ in range(2):
        QTest.keyClick(again.focusWidget(), Qt.Key.Key_Tab)
        stops.append(again.focusWidget())
    if stops != [again.params_edit, again.list]:
        PROBLEMS.append(f"Tab from Name goes to {stops}")
    again.params_edit.setPlainText("OTHER=1")
    again.reject()
    if db.pipeline_params(pid) != [("TARGET", "staging"), ("NOTE", "")]:
        PROBLEMS.append("Cancel changed the stored parameters")
    again.deleteLater()
    print("  [ok] pipeline editor: labels, Add Step choices, move, with-prev, "
          "policy combos, step presets, add/remove, rename, all stored; parameters "
          "stored on Save, a bad line refused and selected, Cancel changes nothing")
    dlg.deleteLater()

    from ryos import stepvalues
    for name, body in (("sets.py", "print('::ryos set OUT=1')\n"),
                       ("uses.py", "import os\nprint(os.environ['OUT'])\n")):
        (tmp / name).write_text(body, encoding="utf-8")
    values = db.create_pipeline("Values", "G")
    for name in ("sets", "uses"):
        db.add_pipeline_step(values, db.add(name, str(tmp / f"{name}.py"), "",
                                            _sys.executable, "G"))
    passing = PipelineEditorDialog(db=db, pipeline_id=values, name="Values", group="G")

    def rows():
        return [passing.list.item(i).text() for i in range(passing.list.count())]
    if rows() != ["  1.  sets  \u00b7  sets OUT", "  2.  uses  \u00b7  uses OUT"]:
        PROBLEMS.append(f"the rows of a pipeline that passes a value read {rows()}")
    passing.list.setCurrentRow(0)
    passing.down_button.click()
    if rows() != ["  1.  uses", "  2.  sets  \u00b7  sets OUT"]:
        PROBLEMS.append(f"after a move the value marks read {rows()}")
    if passing.list.accessibleDescription() != stepvalues.HINT:
        PROBLEMS.append("the step list does not carry the value hint")
    from PySide6.QtWidgets import QComboBox, QLabel, QPushButton
    passing.show()
    app.processEvents()
    passing.resize(passing.minimumSize())
    app.processEvents()
    squeezed = [(type(w).__name__, w.height())
                for kind in (QComboBox, QPushButton)
                for w in passing.findChildren(kind)
                if w.height() < w.minimumSizeHint().height()]
    squeezed += [(w.text(), w.height()) for w in passing.findChildren(QLabel)
                 if w.wordWrap() and w.height() < w.heightForWidth(w.width())]
    if squeezed:
        PROBLEMS.append(f"at its minimum size the pipeline editor squeezes {squeezed}")
    passing.close()
    passing.deleteLater()
    print("  [ok] pipeline editor: rows say which steps set and use a value, "
          "and follow a reorder")


def check_shell(app):
    """The window: output routing, the buffer cap, search, and re-theming.

    Routing and trimming are `ryos.outputpanel`, shared with the Tk shell, so
    this checks the wiring — and the one thing the Tk shell cannot do at all:
    re-theme without rebuilding its widget tree.
    """
    from ryos import outputpanel
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE, SEEDS, build_palette

    win = MainWindow(REFERENCE["dark"],
                     settings={"max_output_lines": 10,
                               "auto_scroll_output": True})
    win.resize(700, 560)
    win.show()
    app.processEvents()

    # Cards render into a group tab and search narrows them.
    win.set_cards("G", [
        {"id": 1, "name": "alpha.py", "path": "/x/alpha.py"},
        {"id": 2, "name": "beta.py", "path": "/x/beta.py"},
        {"id": 3, "kind": "pipeline", "name": "nightly", "steps": 2},
    ])
    app.processEvents()
    if win.group_tabs.count() != 1:
        PROBLEMS.append(f"expected one group tab, got {win.group_tabs.count()}")

    win.search_box.setText("alpha")
    app.processEvents()
    visible = [c for c in win._cards if c.isVisible()]
    if len(visible) != 1:
        PROBLEMS.append(f"search for 'alpha' left {len(visible)} cards visible")
    if "1 of 3" not in win.search_hint.text():
        PROBLEMS.append(f"search hint reads {win.search_hint.text()!r}")

    win.search_box.setText("")
    app.processEvents()
    if len([c for c in win._cards if c.isVisible()]) != 3:
        PROBLEMS.append("clearing the search did not restore every card")

    # A job's output reaches its own tab and the mirror, exactly once each.
    win.add_output_tab("job:1", "alpha")
    win.append_output("hello from the job", tab_key="job:1")
    app.processEvents()
    own = win._output_tabs["job:1"].text.toPlainText()
    mirror = win._output_tabs[outputpanel.ALL].text.toPlainText()
    if "hello from the job" not in own:
        PROBLEMS.append("output did not reach the job's own tab")
    if mirror.count("hello from the job") != 1:
        PROBLEMS.append(
            f"the mirror tab has the line {mirror.count('hello from the job')} "
            f"times, expected once")

    # A job whose own tab was closed still reaches the mirror. Closing the
    # tab of a *running* job must not silently discard the rest of its
    # output -- the mirror is the whole point of having an "all" tab. This
    # matches the Tk shell; an earlier version of this check asserted the
    # opposite and was wrong.
    win.append_output("still running", tab_key="job:gone")
    app.processEvents()
    if "still running" not in win._output_tabs[outputpanel.ALL].text.toPlainText():
        PROBLEMS.append("a closed job tab's output vanished instead of "
                        "falling back to the mirror")

    # The buffer cap holds.
    for i in range(40):
        win.append_output(f"line {i}", tab_key="job:1")
    app.processEvents()
    lines = win._output_tabs["job:1"].text.blockCount()
    if lines > 12:      # cap of 10, plus Qt's trailing block slack
        PROBLEMS.append(f"buffer grew to {lines} lines against a cap of 10")

    # The mirror tab cannot be closed; a job tab can.
    before = win.output_tabs.count()
    win._close_output_tab(0)            # index 0 is "all"
    if win.output_tabs.count() != before:
        PROBLEMS.append("the mirror output tab was closeable")
    win._close_output_tab(1)
    if "job:1" in win._output_tabs:
        PROBLEMS.append("closing a job tab left it registered")

    # Re-theming is one call, and actually repaints.
    before_bg = win.palette().window().color().name().lower()
    light = build_palette(SEEDS["light"])
    win.apply_palette(light)
    app.processEvents()
    after_bg = win.palette().window().color().name().lower()
    if after_bg == before_bg:
        PROBLEMS.append("apply_palette did not change the window colour")
    if after_bg != light["bg"].lower():
        PROBLEMS.append(f"re-themed to {after_bg}, expected {light['bg']}")

    print("  [ok] shell: cards + search, output routed once to each tab, "
          "cap held, re-themed without a rebuild")
    win.hide()
    win.deleteLater()




def check_jobs_run(app):
    """Run a real script through the Qt bridge, to completion.

    This is the milestone the port exists for: the same JobController that
    drives the Tk app, driven from Qt. Everything here is real -- a real
    database, a real subprocess, the real queue -- so a passing check means
    the Qt side can run scripts, not that its wiring type-checks.
    """
    import sys as _sys
    import tempfile
    import time as _time

    from ryos.db import ScriptDB
    from ryos.qtui.jobs import JobBridge

    tmp = Path(tempfile.mkdtemp())
    script = tmp / "hello.py"
    script.write_text("print('from the qt bridge')\n", encoding="utf-8")
    failing = tmp / "boom.py"
    failing.write_text("import sys; sys.exit(3)\n", encoding="utf-8")

    db = ScriptDB(tmp / "qt.db")
    db.create_group("G")
    ok_id = db.add("hello", str(script), "", _sys.executable, "G")
    bad_id = db.add("boom", str(failing), "", _sys.executable, "G")

    bridge = JobBridge(db, {"max_parallel_jobs": 4})
    lines: list = []
    finished: list = []
    bridge.output.connect(lambda key, text, tag, *_step: lines.append(text))
    bridge.finished.connect(finished.append)
    bridge.start()

    def pump_until(predicate, timeout=25.0):
        end = _time.time() + timeout
        while _time.time() < end and not predicate():
            app.processEvents()
            _time.sleep(0.02)
        return predicate()

    # A successful run reaches completion and its output arrives.
    started = bridge.run_script(ok_id, "hello", str(script), "",
                                _sys.executable)
    if not started:
        PROBLEMS.append("the Qt bridge refused to start a valid script")
    if not pump_until(lambda: len(finished) >= 1):
        PROBLEMS.append("a script run never finished under the Qt bridge")
    body = "".join(lines)
    if "from the qt bridge" not in body:
        PROBLEMS.append(f"the script's output never arrived: {body[:120]!r}")

    # The run is recorded, with its real exit code.
    runs = db.list_runs(script_id=ok_id)
    if not runs:
        PROBLEMS.append("a completed run was not written to history")
    elif runs[0][7] != "ok":
        PROBLEMS.append(f"a successful run recorded status {runs[0][7]!r}")

    # A failing script is recorded as such, not merely as finished.
    finished.clear()
    bridge.run_script(bad_id, "boom", str(failing), "", _sys.executable)
    if not pump_until(lambda: len(finished) >= 1):
        PROBLEMS.append("a failing script never finished")
    bad_runs = db.list_runs(script_id=bad_id)
    if not bad_runs or bad_runs[0][7] != "error":
        PROBLEMS.append(
            f"a failing run recorded {bad_runs[0][7] if bad_runs else None!r}, "
            f"expected 'error'")

    # The cap is enforced through the same planner the Tk app uses.
    refusals: list = []
    bridge._settings["max_parallel_jobs"] = 0
    bridge.registry.add(__import__("ryos.jobs", fromlist=["Job"]).Job(
        99, "script", None, None, "busy", "job:99", "G"))
    bridge._settings["max_parallel_jobs"] = 1
    if bridge.run_script(ok_id, "hello", str(script), "", _sys.executable,
                         on_refusal=refusals.append):
        PROBLEMS.append("the Qt bridge ignored the parallel-job cap")
    if not refusals or refusals[0].title != "Too many jobs":
        PROBLEMS.append(f"cap refusal was {refusals!r}")

    bridge.stop()
    print("  [ok] jobs: ran a real script to completion, recorded ok and "
          "error, honoured the job cap")




def check_running_section(app):
    """A real run appears in the running list and leaves when it finishes.

    Driven through JobBridge rather than by constructing rows, because the
    thing worth checking is the wiring: started adds a row, finished removes
    it, and a job that is stopped still gets removed when it actually dies
    rather than when the button was pressed.
    """
    import sys as _sys
    import tempfile
    import time as _time

    from ryos.db import ScriptDB
    from ryos.qtui.jobs import JobBridge
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    tmp = Path(tempfile.mkdtemp())
    quick = tmp / "quick.py"
    quick.write_text("print('done')\n", encoding="utf-8")
    slow = tmp / "slow.py"
    slow.write_text("import time\nfor _ in range(200): time.sleep(0.1)\n",
                    encoding="utf-8")

    db = ScriptDB(tmp / "run.db")
    db.create_group("G")
    quick_id = db.add("quick", str(quick), "", _sys.executable, "G")
    slow_id = db.add("slow", str(slow), "", _sys.executable, "G")

    win = MainWindow(REFERENCE["dark"], settings={"max_parallel_jobs": 4})
    bridge = JobBridge(db, {"max_parallel_jobs": 4})
    win.attach_jobs(bridge)
    bridge.start()
    win.show()
    app.processEvents()

    def pump_until(predicate, timeout=25.0):
        end = _time.time() + timeout
        while _time.time() < end and not predicate():
            app.processEvents()
            _time.sleep(0.02)
        return predicate()

    if win.running.count != 0:
        PROBLEMS.append("the running section started with rows in it")

    # A run appears...
    bridge.run_script(quick_id, "quick", str(quick), "", _sys.executable)
    if not pump_until(lambda: win.running.count == 1):
        PROBLEMS.append("a started job never appeared in the running section")
    # ...and leaves when it finishes.
    if not pump_until(lambda: win.running.count == 0):
        PROBLEMS.append("a finished job kept its row")

    # Its output tab was opened for it.
    if len(win._output_tabs) < 2:
        PROBLEMS.append("a started job did not get its own output tab")

    # Stopping: the row goes when the job actually dies, not on the click.
    bridge.run_script(slow_id, "slow", str(slow), "", _sys.executable)
    if not pump_until(lambda: win.running.count == 1):
        PROBLEMS.append("the long-running job never appeared")
    else:
        row = next(iter(win.running._rows.values()))
        label_before = row.time_label.text()
        # The list must stand apart from the cards: a heading saying what it
        # is, and each row framed and tinted rather than drawn on the window.
        from PySide6.QtGui import QColor
        from ryos.jobs import running_heading
        if (win.running.heading.text() != running_heading(1)
                or not win.running.heading.isVisibleTo(win)):
            PROBLEMS.append(f"the running list's heading reads "
                            f"{win.running.heading.text()!r}")
        app.processEvents()
        img = row.grab().toImage()
        window_bg = QColor(REFERENCE["dark"]["bg"]).name()
        edge = img.pixelColor(img.width() // 2, 0).name()
        inside = img.pixelColor(int(img.width() * 0.6), 2).name()
        if edge == window_bg or inside == window_bg:
            PROBLEMS.append(f"a running row is drawn on the window colour "
                            f"(edge {edge}, fill {inside}), not framed")
        row.stop_button.click()
        if not pump_until(lambda: win.running.count == 0):
            PROBLEMS.append("stopping a job did not clear its row")
        if not label_before:
            PROBLEMS.append("the elapsed label was empty")

    bridge.stop()
    print("  [ok] running: a real job appears, ticks, and leaves on finish; "
          "stop clears it")
    win.hide()
    win.deleteLater()




def check_time_left(app):
    """A run with enough history shows its usual duration and time left on
    the Running list (normal, compact, maximised), the status bar, the detail
    pane and the tray tooltip; one with too little shows none."""
    import sys as _sys
    import tempfile
    from datetime import datetime, timedelta

    from PySide6.QtGui import QIcon, QPixmap

    from ryos.db import RUN_SCRIPT, ScriptDB
    from ryos.qtui.jobs import JobBridge
    from ryos.qtui.tray import Tray

    tmp = Path(tempfile.mkdtemp())
    slow = tmp / "slow.py"
    slow.write_text("import time\nfor _ in range(300): time.sleep(0.1)\n",
                    encoding="utf-8")
    db = ScriptDB(tmp / "left.db")
    db.create_group("G")
    known = db.add("known", str(slow), "", _sys.executable, "G")
    fresh = db.add("fresh", str(slow), "", _sys.executable, "G")
    start = datetime(2026, 1, 1, 10, 0, 0)
    for sid, count in ((known, 3), (fresh, 2)):
        for _ in range(count):
            db.record_run(RUN_SCRIPT, name="x", script_id=sid, started_at=start,
                          finished_at=start + timedelta(seconds=1),
                          status="ok", exit_code=0)
    longer = "taking longer than usual"
    pix = QPixmap(16, 16)
    pix.fill()

    def run_in(mode, **window):
        bridge = JobBridge(db, {"max_parallel_jobs": 4})
        win = _open_window(app, db, bridge=bridge, **window)
        tray = Tray(QIcon(pix), title="RYOS test")
        win.attach_tray(tray)
        bridge.run_script(fresh, "fresh", str(slow), "", _sys.executable)
        if not _pump_until(app, lambda: win.running.count == 1):
            PROBLEMS.append(f"time left ({mode}): a run never appeared")
        else:
            row = next(iter(win.running._rows.values()))
            if row.estimate_label.isVisibleTo(win):
                PROBLEMS.append(f"time left ({mode}): a script with 2 successful "
                                f"runs shows an estimate")
            if longer in tray.tooltip:
                PROBLEMS.append(f"time left ({mode}): the tooltip estimates a "
                                f"script with 2 successful runs")
            row.stop_button.click()
            _pump_until(app, lambda: win.running.count == 0)

        bridge.run_script(known, "known", str(slow), "", _sys.executable)
        if not _pump_until(app, lambda: win.running.count == 1):
            PROBLEMS.append(f"time left ({mode}): the run never appeared")
            bridge.stop()
            _close_window(app, win)
            return
        row = next(iter(win.running._rows.values()))
        want = "usually 1s  \u00b7  " + longer
        if not _pump_until(app, lambda: row.estimate_label.full_text() == want, 8):
            PROBLEMS.append(f"time left ({mode}): the row reads "
                            f"{row.estimate_label.full_text()!r}, not {want!r}")
        if not row.estimate_label.isVisibleTo(win):
            PROBLEMS.append(f"time left ({mode}): the estimate line is hidden")
        if row.estimate_label.accessibleName() != "Time left":
            PROBLEMS.append(f"time left ({mode}): the estimate has no accessible name")
        if f"({longer})" not in tray.tooltip:
            PROBLEMS.append(f"time left ({mode}): tooltip {tray.tooltip!r}")
        if window.get("workspace"):
            win.select_item("script", known)
            for _ in range(3):
                app.processEvents()
            if not win.detail.live.isVisibleTo(win.detail) \
                    or not win.detail.live.full_text().startswith("Running since"):
                PROBLEMS.append(f"time left ({mode}): the pane line reads "
                                f"{win.detail.live.full_text()!r}")
            if not _pump_until(app, lambda: f"1 running, {longer}"
                               in win.activity_status.text(), 5):
                PROBLEMS.append(f"time left ({mode}): the status bar reads "
                                f"{win.activity_status.text()!r}")
            if not win.activity.isAncestorOf(win.running):
                PROBLEMS.append(f"time left ({mode}): the Running list is not in "
                                f"the Activity bar")
            win.select_item("script", fresh)
            for _ in range(3):
                app.processEvents()
            if win.detail.live.isVisibleTo(win.detail):
                PROBLEMS.append(f"time left ({mode}): the pane shows another "
                                f"item's run")
            win.select_item("script", known)
        row.stop_button.click()
        if not _pump_until(app, lambda: win.running.count == 0):
            PROBLEMS.append(f"time left ({mode}): stopping did not clear the row")
        for _ in range(3):
            app.processEvents()
        if longer in tray.tooltip:
            PROBLEMS.append(f"time left ({mode}): the tooltip kept the estimate "
                            f"after the run ended")
        if window.get("workspace") and win.detail.live.isVisibleTo(win.detail):
            PROBLEMS.append(f"time left ({mode}): the pane kept its line after Stop")
        bridge.stop()
        _close_window(app, win)

    run_in("normal")
    run_in("compact", compact=True)
    run_in("maximised", workspace=True)
    print("  [ok] time left: usual duration and time left on the row (normal, "
          "compact, Activity bar), status bar, detail pane and tray tooltip; "
          "none with 2 successful runs; gone after Stop")


def check_run_stats(app):
    """A script's and a pipeline's figures, in the History dialog opened from
    the row's menu (normal, compact, maximised) and, maximised, in the pane's
    facts and History tab; no line without finished runs or after Clear."""
    import sys as _sys
    import tempfile
    from datetime import datetime, timedelta

    from ryos import cardmenu, detail
    from ryos.db import RUN_PIPELINE, RUN_SCRIPT, RUN_STEP, ScriptDB

    script_line = ("Success rate 75%, 6 of 8 finished runs  \u00b7  "
                   "Usual time 11s, lately 20% slower")
    script_facts = [("Success rate", "75%, 6 of 8 finished runs"),
                    ("Usual time", "11s, lately 20% slower")]
    pipeline_line = ("Success rate 50%, 2 of 4 finished runs  \u00b7  "
                     "Fails most step 2 build, 3 times")
    pipeline_facts = [("Success rate", "50%, 2 of 4 finished runs"),
                      ("Fails most", "step 2 build, 3 times")]
    start = datetime(2026, 1, 1, 10, 0, 0)

    def run_in(mode, **window):
        tmp = Path(tempfile.mkdtemp())
        db = ScriptDB(tmp / "stats.db")
        db.create_group("G")
        sid = db.add("figures", str(tmp / "f.py"), "", _sys.executable, "G")
        never = db.add("never", str(tmp / "n.py"), "", _sys.executable, "G")
        pid = db.create_pipeline("ship", "G")

        def record(kind, minute, status, seconds=1, name="x", **ids):
            began = start + timedelta(minutes=minute)
            db.record_run(kind, name=name, started_at=began,
                          finished_at=began + timedelta(seconds=seconds),
                          status=status, **ids)

        for minute, seconds in enumerate((1, 1, 10, 10, 10, 12, 12, 12)):
            record(RUN_SCRIPT, minute, "error" if minute < 2 else "ok", seconds,
                   script_id=sid)
        for minute, status in enumerate(("ok", "ok", "error", "error")):
            record(RUN_PIPELINE, minute, status, pipeline_id=pid)
        for minute in (1, 2, 3):
            record(RUN_STEP, minute, "error", name="build", pipeline_id=pid,
                   step_index=2)
        win = _open_window(app, db, **window)
        dialogs: list = []
        win.run_dialog = dialogs.append

        def settle():
            for _ in range(3):
                app.processEvents()

        def history_of(kind, item_id):
            dialogs.clear()
            win.on_card_menu(kind, item_id, cardmenu.HISTORY)
            return dialogs[-1]

        def pane_figures():
            grid = win.detail.facts
            said = {}
            for i in range(0, grid.count(), 2):
                key = grid.itemAt(i).widget().text()
                said[key] = grid.itemAt(i + 1).widget().full_text()
            return [(k, v) for k, v in said.items()
                    if k in ("Success rate", "Usual time", "Fails most")]

        def check_pane_forgot(path):
            if pane_figures() or win.detail.last_title.text() != detail.NOT_RUN:
                PROBLEMS.append(f"run stats ({mode}): after Clear from {path} the pane "
                                f"says {pane_figures()} and "
                                f"{win.detail.last_title.text()!r}")

        items = (("script", sid, script_line, script_facts),
                 ("pipeline", pid, pipeline_line, pipeline_facts),
                 ("script", never, "", []))
        for kind, item_id, line, pairs in items:
            dlg = history_of(kind, item_id)
            shown = dlg.stats.isVisibleTo(dlg)
            if dlg.stats.full_text() != line or shown != bool(line):
                PROBLEMS.append(f"run stats ({mode}): the {kind} dialog reads "
                                f"{dlg.stats.full_text()!r} (shown {shown})")
            if (dlg.stats.accessibleName() != "Statistics"
                    or dlg.stats.accessibleDescription() != line):
                PROBLEMS.append(f"run stats ({mode}): the {kind} line is not named "
                                f"for a screen reader")
            if not window.get("workspace"):
                continue
            win.select_item(kind, item_id)
            win.detail.show_tab(detail.TABS[0])
            settle()
            if pane_figures() != pairs:
                PROBLEMS.append(f"run stats ({mode}): the {kind} pane says "
                                f"{pane_figures()}")
            win.detail.show_tab(detail.HISTORY_TAB)
            settle()
            view = win.detail.history_view
            if view.stats.full_text() != line or view.stats.isHidden() == bool(line):
                PROBLEMS.append(f"run stats ({mode}): the {kind} History tab reads "
                                f"{view.stats.full_text()!r}")
        dlg = history_of("script", sid)
        dlg.clear()
        if dlg.stats.isVisibleTo(dlg) or dlg.stats.full_text():
            PROBLEMS.append(f"run stats ({mode}): the line stayed after Clear")
        if window.get("workspace"):
            win.select_item("pipeline", pid)
            win.detail.show_tab(detail.HISTORY_TAB)
            settle()
            win.detail.history_view.clear()
            win.detail.show_tab(detail.TABS[0])
            settle()
            check_pane_forgot("the History tab")
            record(RUN_SCRIPT, 30, "ok", script_id=sid)
            win.select_item("script", sid)
            settle()
            if not pane_figures():
                PROBLEMS.append(f"run stats ({mode}): no figures to clear")
            win.run_dialog = lambda opened: opened.clear()
            win.on_card_menu("script", sid, cardmenu.HISTORY)
            settle()
            check_pane_forgot("the History dialog")
        _close_window(app, win)

    run_in("normal")
    run_in("compact", compact=True)
    run_in("maximised", workspace=True)
    print("  [ok] run statistics: success rate, usual time and failing step in the "
          "History dialog (normal, compact, maximised), the detail pane and its "
          "History tab; no line without runs or after Clear")


def check_small_dialogs(app):
    """The seven remaining dialogs, success and refusal paths, on a real DB.

    Each keeps its Tk counterpart's result contract (None means cancelled),
    so the shell can swap one for the other. Driven through the methods their
    OK buttons call rather than exec(), which would block on a click; the
    message boxes are stubbed for the same reason, and counted, so a refusal
    that should warn is seen to warn.
    """
    import datetime as _dt
    import json as _json
    import tempfile

    from PySide6.QtWidgets import QMessageBox

    from ryos.db import RUN_SCRIPT, ScriptDB
    from ryos.qtui import smalldialogs as sd
    from ryos.scheduling import INTERVAL, WEEKLY

    warnings: list = []
    real_warning, real_question = QMessageBox.warning, QMessageBox.question
    QMessageBox.warning = staticmethod(
        lambda parent, title, text, *a, **k: warnings.append(title))
    QMessageBox.question = staticmethod(
        lambda *a, **k: QMessageBox.StandardButton.Yes)
    try:
        # -- NewGroupDialog --------------------------------------------------
        dlg = sd.NewGroupDialog(existing=["Build"])
        dlg.e_name.setText("   ")
        if dlg.accept_form() or not warnings:
            PROBLEMS.append("a blank group name was accepted without a warning")
        warnings.clear()
        dlg.e_name.setText("Build")
        if dlg.accept_form():
            PROBLEMS.append("a duplicate group name was accepted")
        dlg.e_name.setText("  Deploy  ")
        dlg.e_dir.setText(" C:/work ")
        if not dlg.accept_form() or dlg.result != ("Deploy", "C:/work"):
            PROBLEMS.append(f"new group result was {dlg.result!r}")
        dlg.deleteLater()

        # -- GroupBaseDirDialog: three distinct outcomes ------------------------
        dlg = sd.GroupBaseDirDialog(group_name="G", current_dir="C:/old")
        if dlg.result is not None:
            PROBLEMS.append("an untouched base-dir dialog was not 'cancelled'")
        dlg.e_dir.setText("C:/new")
        dlg.accept_form()
        if dlg.result != "C:/new":
            PROBLEMS.append(f"base dir set to {dlg.result!r}")
        dlg2 = sd.GroupBaseDirDialog(group_name="G", current_dir="C:/old")
        dlg2.clear()
        if dlg2.result != "":
            PROBLEMS.append("Clear did not produce the empty-string result")
        dlg.deleteLater()
        dlg2.deleteLater()

        # -- ParamPickerDialog ---------------------------------------------------
        dlg = sd.ParamPickerDialog(script_name="build", default_params="--all",
                                   presets=[(1, "Fast", "--fast"),
                                            (2, "--dry", "--dry")])
        labels = [r.text() for r in dlg.radios]
        if labels != ["Default", "Fast", "--dry"]:
            PROBLEMS.append(f"picker labels were {labels}")
        dlg.accept_form()
        if dlg.result != "--all":
            PROBLEMS.append(f"default choice gave {dlg.result!r}")
        dlg = sd.ParamPickerDialog(script_name="build", default_params="--all",
                                   presets=[(1, "Fast", "--fast")])
        dlg.select(1)
        dlg.accept_form()
        if dlg.result != "--fast":
            PROBLEMS.append(f"preset choice gave {dlg.result!r}")
        dlg.deleteLater()

        # -- PresetEntryDialog / TempParamDialog ---------------------------------
        dlg = sd.PresetEntryDialog(params="")
        warnings.clear()
        if dlg.accept_form() or not warnings:
            PROBLEMS.append("an empty preset was accepted without a warning")
        dlg.e_params.setText(" -v ")
        if not dlg.accept_form() or dlg.result != "-v":
            PROBLEMS.append(f"preset result {dlg.result!r}")
        tmp_dlg = sd.TempParamDialog(saved_params="--x")
        # The answer is appended to the saved parameters, so they are shown,
        # never pre-filled -- pre-filling passed them twice.
        if tmp_dlg.e_params.text() or "--x" not in tmp_dlg.saved_label.text():
            PROBLEMS.append("the temp-param box was pre-filled, or hid the saved params")
        tmp_dlg.e_params.setText("")
        if not tmp_dlg.accept_form() or tmp_dlg.result != "":
            PROBLEMS.append("empty one-off parameters were refused; they mean "
                            "'none' and must be allowed")
        dlg.deleteLater()
        tmp_dlg.deleteLater()

        # -- CloseToTrayPromptDialog ----------------------------------------------
        dlg = sd.CloseToTrayPromptDialog()
        dlg.remember.setChecked(True)
        dlg.choose(sd.TRAY)
        if (dlg.result, dlg.dont_ask) != (sd.TRAY, True):
            PROBLEMS.append(f"tray choice gave {(dlg.result, dlg.dont_ask)}")
        dlg = sd.CloseToTrayPromptDialog()
        dlg.remember.setChecked(True)
        dlg.reject()
        if (dlg.result, dlg.dont_ask) != (sd.CANCEL, False):
            PROBLEMS.append("dismissing the tray prompt was not a plain cancel "
                            f"({dlg.result!r}, dont_ask={dlg.dont_ask})")
        dlg.deleteLater()

        # -- RunHistoryDialog on a real database ------------------------------------
        tmp = Path(tempfile.mkdtemp())
        db = ScriptDB(tmp / "dlg.db")
        db.create_group("G")
        a = db.add("a", "/a.py", "", "", "G")
        b = db.add("b", "/b.py", "", "", "G")
        now = _dt.datetime.now()
        for status in ("ok", "error", "ok"):
            db.record_run(RUN_SCRIPT, name="a", script_id=a, started_at=now,
                          finished_at=now, status=status, exit_code=0)
        db.record_run(RUN_SCRIPT, name="b", script_id=b, started_at=now,
                      finished_at=now, status="ok", exit_code=0)
        hist = sd.RunHistoryDialog(db=db, script_id=a, title="a")
        shown = hist.table.toPlainText().splitlines()
        if len(shown) != 4:                        # header + 3 rows
            PROBLEMS.append(f"history showed {len(shown)} lines, expected 4")
        if not hist.summary.text():
            PROBLEMS.append("history summary was empty")
        removed = hist.clear()
        if removed != 3 or db.list_runs(script_id=b) == []:
            PROBLEMS.append(f"clearing a's history removed {removed} rows "
                            f"or touched b's")
        if hist.clear_button.isEnabled():
            PROBLEMS.append("Clear stayed enabled with nothing left to clear")
        nobody = sd.RunHistoryDialog(db=db)
        if nobody.clear() != 0 or not db.list_runs(script_id=b):
            PROBLEMS.append("a history dialog for no item cleared everything")
        hist.deleteLater()
        nobody.deleteLater()

        # -- ScheduleDialog: create, reload, refuse, remove -------------------------
        asked: list = []
        sched = sd.ScheduleDialog(db=db, script_id=a, title="a",
                                  ask_login=lambda: asked.append(1) or False)
        if sched.current_mode() != INTERVAL or sched.minutes.value() != 30:
            PROBLEMS.append("a new schedule did not start at every 30 minutes")
        sched.mode.setCurrentIndex(sched.mode.findData(WEEKLY))
        sched.at.setText("07:45")
        for i, box in enumerate(sched.day_boxes):
            box.setChecked(i in (1, 4))
        sched.enabled.setChecked(True)
        sched.catch_up.setCurrentIndex(sched.catch_up.findData("skip"))
        if not sched.preview.text() or "check" in sched.preview.text():
            PROBLEMS.append(f"a valid spec showed no preview: "
                            f"{sched.preview.text()!r}")
        if not sched.accept_form():
            PROBLEMS.append("a valid weekly schedule was refused")
        row = db.get_schedule(script_id=a)
        if row is None:
            PROBLEMS.append("saving did not write a schedule")
        else:
            spec = _json.loads(row[5])
            if (row[4], spec.get("days"), spec.get("at"), row[7], bool(row[6])) \
                    != (WEEKLY, [1, 4], "07:45", "skip", True):
                PROBLEMS.append(f"saved schedule was {row!r}")
        # Reopening shows exactly what was saved.
        again = sd.ScheduleDialog(db=db, script_id=a, ask_login=lambda: False)
        got = (again.current_mode(), again.at.text(),
               [i for i, bx in enumerate(again.day_boxes) if bx.isChecked()],
               again.catch_up.currentData(), again.enabled.isChecked())
        if got != (WEEKLY, "07:45", [1, 4], "skip", True):
            PROBLEMS.append(f"reopened schedule loaded as {got}")
        # A weekly schedule with no days is refused.
        for bx in again.day_boxes:
            bx.setChecked(False)
        warnings.clear()
        if again.accept_form() or "Check the schedule" not in warnings:
            PROBLEMS.append("a weekly schedule with no days was not refused")
        again.remove()
        if db.get_schedule(script_id=a) is not None:
            PROBLEMS.append("Remove schedule left the schedule in place")
        sched.deleteLater()
        again.deleteLater()

        # -- the run-at-login offer rule ---------------------------------------------
        probe = sd.ScheduleDialog(db=db, script_id=b, ask_login=lambda: False)
        switched: list = []
        if probe.offer_run_at_login(ask=lambda: True, platform="linux",
                                    enable=switched.append):
            PROBLEMS.append("run-at-login was offered off Windows")
        if probe.offer_run_at_login(ask=lambda: True, platform="win32",
                                    startup_enabled=True,
                                    enable=switched.append):
            PROBLEMS.append("run-at-login was offered when already on")
        if not probe.offer_run_at_login(ask=lambda: True, platform="win32",
                                        startup_enabled=False,
                                        enable=switched.append) \
                or switched != [True]:
            PROBLEMS.append("accepting the offer did not switch startup on")
        if probe.offer_run_at_login(ask=lambda: False, platform="win32",
                                    startup_enabled=False,
                                    enable=switched.append) \
                or switched != [True]:
            PROBLEMS.append("declining the offer still switched startup on")
        probe.deleteLater()
    finally:
        QMessageBox.warning, QMessageBox.question = real_warning, real_question

    print("  [ok] small dialogs: 7 ported; groups, params, tray prompt, "
          "history and schedules on a real DB, refusals warn")




def check_quick_run_shows_new_row(app):
    """Issue #30: a Quick Run of a file that is not a script yet must put its
    row on screen -- in the group and on All -- in every layout. check_quick_run
    builds with set_cards (no database), so it could not see this."""
    import shutil
    import tempfile
    import time as _time

    from ryos.db import ScriptDB
    from ryos.qtui.jobs import JobBridge
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    def pump(seconds):
        end = _time.monotonic() + seconds
        while _time.monotonic() < end:
            app.processEvents()
            _time.sleep(0.01)

    def rows(pages):
        return [c for p in pages for c in p.cards
                if getattr(c, "_name", "") == "newtool"]

    before = len(PROBLEMS)
    for layout in ("compact", "normal", "maximised"):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "newtool.py").write_text(
            "import time; time.sleep(0.6); print('hi')\n", encoding="utf-8")
        db = ScriptDB(tmp / "t.db")
        db.create_group("G", base_dir=str(tmp))
        settings = {"compact_mode": layout == "compact",
                    "quick_run_enabled": True}
        win = MainWindow(REFERENCE["light"], settings=settings)
        bridge = JobBridge(db, settings)
        win.attach_jobs(bridge)
        bridge.start()
        win.load_from_db(db)
        if layout == "maximised":
            win.set_workspace(True)
        win.show_group("G")
        pump(0.1)
        started = win.quick_run_submit("G", str(tmp), "newtool.py")
        pump(0.2)
        in_group = rows([win.card_lists["G"]])
        if not started:
            PROBLEMS.append(f"quick run ({layout}): did not start")
        if not in_group:
            PROBLEMS.append(f"quick run ({layout}): no row for the new script")
        elif in_group[0]._last_status != "running":
            PROBLEMS.append(f"quick run ({layout}): row says "
                            f"{in_group[0]._last_status!r} while running")
        if not rows(win.all_pages.values()):
            PROBLEMS.append(f"quick run ({layout}): no row on All")
        end = _time.monotonic() + 15
        while _time.monotonic() < end and len(bridge.registry):
            pump(0.05)
        pump(0.3)
        in_group = rows([win.card_lists["G"]])
        if in_group and in_group[0]._last_status != "ok":
            PROBLEMS.append(f"quick run ({layout}): row says "
                            f"{in_group[0]._last_status!r} after the run")
        bar = win.quick_run_bars.get("G")
        if bar is None or bar.isVisible():
            PROBLEMS.append(f"quick run ({layout}): bar missing or left open")
        bridge.stop()
        _close_window(app, win)
        pump(0.05)
        shutil.rmtree(tmp, ignore_errors=True)
    if len(PROBLEMS) == before:
        print("  [ok] quick run of a new file adds its row in the compact, "
              "normal and maximised layouts")


def check_quick_run(app):
    """The Qt Quick Run bar, end to end, with the real background index.

    The old Tk harness could never check the index's worker-thread hand-off:
    its after(0, ...) raised when no mainloop was running, so it primed the
    index by hand. Here the index is built on its
    real worker thread and the result has to arrive on the UI thread through
    MainThreadInvoker -- which is the part most likely to be silently broken,
    since the obvious QTimer.singleShot would simply never fire.
    """
    import tempfile
    import time as _time

    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    from ryos import quickrun as qr
    from ryos.db import ScriptDB
    from ryos.qtui.jobs import JobBridge
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    tmp = Path(tempfile.mkdtemp())
    for name in ("alpha_tool.py", "alpine.py", "beta_tool.py"):
        (tmp / name).write_text("print('qr ran')\n", encoding="utf-8")
    (tmp / "sub").mkdir()
    (tmp / "sub" / "alpha_tool.py").write_text("print(2)\n", encoding="utf-8")

    db = ScriptDB(tmp / "qr.db")
    db.create_group("G", base_dir=str(tmp))
    win = MainWindow(REFERENCE["dark"],
                     settings={"quick_run_enabled": True,
                               "quick_run_autocomplete": True,
                               "quick_run_max_suggestions": 10,
                               "quick_run_index_extensions": [],
                               "max_parallel_jobs": 4})
    bridge = JobBridge(db, {"max_parallel_jobs": 4})
    win.attach_jobs(bridge)
    bridge.start()
    win.set_cards("G", [], base_dir=str(tmp))
    win.show()
    app.processEvents()

    def pump_until(predicate, timeout=20.0):
        end = _time.time() + timeout
        while _time.time() < end and not predicate():
            app.processEvents()
            _time.sleep(0.02)
        return predicate()

    def key(k):
        app.sendEvent(bar.entry, QKeyEvent(QEvent.Type.KeyPress, k,
                                           Qt.KeyboardModifier.NoModifier))
        app.processEvents()

    bar = win.quick_run_bars.get("G")
    if bar is None:
        PROBLEMS.append("a group with a base folder got no Quick Run bar")
        return
    bar.open()

    # The real worker thread builds the index; its result must come back.
    if not pump_until(lambda: win._qr_index.cached(str(tmp)) is not None):
        PROBLEMS.append("the background index never reached the UI thread -- "
                        "the cross-thread hand-off is broken")
        return

    # Typing shows ranked suggestions, top one pre-selected.
    bar.entry.setText("alp")
    bar.refresh()
    shown = [bar.suggestions.item(i).text()
             for i in range(bar.suggestions.count())]
    if not shown or not any("alpha_tool" in s for s in shown):
        PROBLEMS.append(f"'alp' suggested {shown}")
    if bar.suggestions.currentRow() != 0:
        PROBLEMS.append("the best match was not pre-selected")

    # Typing parameters hides the list.
    bar.entry.setText("alpine.py --x")
    bar.refresh()
    if bar.suggestions_open:
        PROBLEMS.append("suggestions stayed open while typing parameters")

    # Down/Up clamp at the ends rather than wrapping.
    bar.entry.setText("alp")
    bar.refresh()
    last = bar.suggestions.count() - 1
    for _ in range(last + 3):
        key(Qt.Key.Key_Down)
    if bar.suggestions.currentRow() != last:
        PROBLEMS.append("Down wrapped past the last suggestion")
    for _ in range(last + 3):
        key(Qt.Key.Key_Up)
    if bar.suggestions.currentRow() != 0:
        PROBLEMS.append("Up wrapped past the first suggestion")

    # Tab completes and leaves room for parameters; focus stays in the box.
    key(Qt.Key.Key_Tab)
    if not bar.entry.text().endswith(" ") or bar.suggestions_open:
        PROBLEMS.append(f"Tab left {bar.entry.text()!r}, list open="
                        f"{bar.suggestions_open}")

    # Escape closes one layer per press: the list, then the bar.
    bar.entry.setText("alp")
    bar.refresh()
    key(Qt.Key.Key_Escape)
    if bar.suggestions_open or not bar.isVisible():
        PROBLEMS.append("first Escape did not close only the list")
    key(Qt.Key.Key_Escape)
    if bar.isVisible():
        PROBLEMS.append("second Escape did not close the bar")

    # The placeholder shown while indexing is never accepted.
    bar.open()
    bar.show_suggestions([qr.INDEXING])
    if bar.suggestions.currentRow() != -1:
        PROBLEMS.append("the 'indexing' placeholder was pre-selected")
    before = bar.entry.text()
    bar.accept_suggestion(qr.INDEXING, submit=True)
    if bar.entry.text() != before:
        PROBLEMS.append("the 'indexing' placeholder was accepted")

    # Several matches ask; declining runs nothing.
    finished: list = []
    bridge.finished.connect(finished.append)
    asked: list = []
    started = win.quick_run_submit("G", str(tmp), "alpha_tool",
                                   choose=lambda c: asked.append(c) or None)
    if not asked or started:
        PROBLEMS.append("an ambiguous name did not ask which, or ran anyway")

    # A miss says why and runs nothing.
    errors: list = []
    if win.quick_run_submit("G", str(tmp), "nothing_like_it",
                            on_error=errors.append) or not errors:
        PROBLEMS.append("an unknown script neither refused nor said why")

    # One match registers the script and runs it, with typed parameters.
    before = len(db.list_all())
    if not win.quick_run_submit("G", str(tmp), "beta_tool.py --fast"):
        PROBLEMS.append("a unique match did not start")
    elif not pump_until(lambda: len(finished) >= 1):
        PROBLEMS.append("the Quick Run job never finished")
    made = [r for r in db.list_all() if r[1] == "beta_tool"]
    if len(db.list_all()) != before + 1 or not made:
        PROBLEMS.append("submitting did not register the script")
    elif made[0][3] != "--fast":
        PROBLEMS.append(f"typed parameters were saved as {made[0][3]!r}")

    # Running it again reuses the record instead of adding a second.
    finished.clear()
    win.quick_run_submit("G", str(tmp), "beta_tool.py")
    pump_until(lambda: len(finished) >= 1)
    if len([r for r in db.list_all() if r[1] == "beta_tool"]) != 1:
        PROBLEMS.append("running the same script twice registered it twice")

    bridge.stop()
    print(f"  [ok] quick run: real index thread, {len(shown)} suggestions, "
          f"keys clamp, Esc one layer, ambiguity asks, reuse not duplicate")
    win.hide()
    win.deleteLater()




def check_drag_and_drop(app):
    """Reorder by dropping in the list, move by dropping on a tab.

    Drops are real QDropEvents delivered to the real widgets, against a real
    database, so what is checked is the whole path from event to stored order.
    Starting a drag is checked with QDrag.exec swapped for a recorder, since
    the real one blocks until a physical mouse button is released.
    """
    import tempfile

    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    from ryos.db import ScriptDB
    from ryos.qtui.dragdrop import MIME, CardPayload
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    tmp = Path(tempfile.mkdtemp())
    inside = tmp / "base"
    inside.mkdir()
    db = ScriptDB(tmp / "dnd.db")
    db.create_group("G", base_dir=str(inside))
    db.create_group("H", base_dir=str(tmp / "elsewhere"))
    # H's folder has its own b.py, so moving "b" there follows into it.
    (tmp / "elsewhere").mkdir()
    (tmp / "elsewhere" / "b.py").write_text("", encoding="utf-8")
    ids = [db.add(n, str(inside / f"{n}.py"), "", "", "G")
           for n in ("a", "b", "c")]
    loose = db.add("loose", str(tmp / "loose.py"), "", "", "")
    p1 = db.create_pipeline("p1", "G")
    p2 = db.create_pipeline("p2", "G")

    win = MainWindow(REFERENCE["dark"], settings={"quick_run_enabled": False})
    win.resize(700, 600)
    win.show()
    win.load_from_db(db)
    app.processEvents()

    def order(group):
        return [r[0] for r in db.list_all() if (r[8] or "") == group]

    def drag_to(widget, pos, raw):
        return _send_drag(app, widget, pos, raw)

    def drop_on(widget, pos, payload):
        drag_to(widget, pos, payload.encode())

    # Tabs are keyed by group, so "Ungrouped" maps back to ""; All has no key.
    keys = [win.group_tab_bar.tabData(i) for i in range(win.group_tabs.count())]
    labels = [win.group_tabs.tabText(i) for i in range(win.group_tabs.count())]
    if keys != [None, "G", "H", ""] or (labels[0], labels[-1]) != ("All", "Ungrouped"):
        PROBLEMS.append(f"tabs were {list(zip(labels, keys))}")

    # -- reorder: drop "c" above "a" -----------------------------------------
    win.show_group("G")
    app.processEvents()
    lst = win.card_lists["G"].section("scripts")
    card_a = next(c for c in lst.cards if c.drag_payload.item_id == ids[0])
    above_a = QPoint(10, card_a.geometry().y() + 2)
    drop_on(lst, above_a, CardPayload("script", ids[2], "G"))
    if order("G") != [ids[2], ids[0], ids[1]]:
        PROBLEMS.append(f"dropping c above a gave order {order('G')}")
    if win.current_group() != "G":
        PROBLEMS.append("reloading after a drop switched away from the group")

    # Pipelines reorder among pipelines, not against scripts.
    lst = win.card_lists["G"].section("pipelines")
    card_p1 = next(c for c in lst.cards if c.drag_payload.kind == "pipeline"
                   and c.drag_payload.item_id == p1)
    drop_on(lst, QPoint(10, card_p1.geometry().y() + 2),
            CardPayload("pipeline", p2, "G"))
    if [p[0] for p in db.list_pipelines("G")] != [p2, p1]:
        PROBLEMS.append("pipelines did not reorder among themselves")

    # A card from another group is refused by this list.
    before = order("G")
    drop_on(win.card_lists["G"].section("scripts"), QPoint(10, 5),
            CardPayload("script", loose, ""))
    if order("G") != before or order("") != [loose]:
        PROBLEMS.append("a drop from another group was accepted by the list")

    # -- move: drop "b" on tab H; it follows from G's folder into H's ----------
    bar = win.group_tab_bar
    h_index = keys.index("H")
    drop_on(bar, bar.tabRect(h_index).center(), CardPayload("script", ids[1], "G"))
    if ids[1] not in order("H"):
        PROBLEMS.append("dropping on tab H did not move the script there")
    if db.get(ids[1])[2] != str(tmp / "elsewhere" / "b.py"):
        PROBLEMS.append(f"a moved script did not follow into H's folder: {db.get(ids[1])[2]!r}")
    if "outside" in win.statusBar().currentMessage():
        PROBLEMS.append("a script re-pointed into H's folder still warned")

    # A script kept outside G's folder has nothing to follow, so it warns.
    far = db.add("far", str(tmp / "far.py"), "", "", "G")
    win.reload()
    app.processEvents()
    drop_on(bar, bar.tabRect(h_index).center(), CardPayload("script", far, "G"))
    if far not in order("H") or db.get(far)[2] != str(tmp / "far.py"):
        PROBLEMS.append("a script outside G's folder did not move to H as it was")
    if "outside" not in win.statusBar().currentMessage():
        PROBLEMS.append("moving a script outside the new group's folder did "
                        f"not warn: {win.statusBar().currentMessage()!r}")

    # Dropping on its own tab changes nothing.
    before_g = order("G")
    g_index = [win.group_tab_bar.tabData(i)
               for i in range(win.group_tabs.count())].index("G")
    drop_on(win.group_tab_bar, win.group_tab_bar.tabRect(g_index).center(),
            CardPayload("script", ids[0], "G"))
    if order("G") != before_g:
        PROBLEMS.append("dropping a card on its own tab changed the order")

    # Dropping on "Ungrouped" moves to "", not to a group named "Ungrouped".
    u_index = [win.group_tab_bar.tabData(i)
               for i in range(win.group_tabs.count())].index("")
    drop_on(win.group_tab_bar, win.group_tab_bar.tabRect(u_index).center(),
            CardPayload("script", ids[0], "G"))
    if ids[0] not in order("") or "Ungrouped" in db.list_groups():
        PROBLEMS.append("dropping on 'Ungrouped' did not ungroup the script")

    # A payload that is not ours is ignored everywhere.
    snapshot = {g: order(g) for g in ("G", "H", "")}
    drag_to(bar, bar.tabRect(h_index).center(), b"not json")
    if {g: order(g) for g in ("G", "H", "")} != snapshot:
        PROBLEMS.append("a malformed drag payload changed something")

    # -- starting a drag: the threshold decides, the payload travels ------------
    win.show_group("H")
    app.processEvents()
    card = win.card_lists["H"].cards[0]
    started: list = []
    card.drag_runner = lambda drag: started.append(
        CardPayload.decode(drag.mimeData().data(MIME).data()))

    def mouse(kind, pos, buttons):
        ev = QMouseEvent(kind, QPointF(pos), QPointF(card.mapToGlobal(pos)),
                         Qt.MouseButton.LeftButton, buttons,
                         Qt.KeyboardModifier.NoModifier)
        app.sendEvent(card, ev)

    press = QPoint(20, 10)
    mouse(QEvent.Type.MouseButtonPress, press, Qt.MouseButton.LeftButton)
    mouse(QEvent.Type.MouseMove, press + QPoint(3, 2), Qt.MouseButton.LeftButton)
    if started:
        PROBLEMS.append("a 3-pixel twitch started a drag")
    mouse(QEvent.Type.MouseMove, press + QPoint(0, 12), Qt.MouseButton.LeftButton)
    if len(started) != 1 or started[0] != card.drag_payload:
        PROBLEMS.append(f"a real drag did not start with the card's payload: "
                        f"{started}")
    mouse(QEvent.Type.MouseButtonRelease, press, Qt.MouseButton.NoButton)

    print("  [ok] drag and drop: reorder (scripts and pipelines apart), move "
          "to tab follows the folder or warns, own tab no-op, Ungrouped maps to '', "
          "threshold respected")
    win.hide()
    win.deleteLater()




def check_drag_on_compact_chip_and_maximised(app):
    """Dragging works from every kind of row: a compact row, a maximised
    row and a favourite chip start a drag from their name (never from a
    button) past the threshold; compact and maximised rows reorder, with the
    line showing; compact rows and chips move to another group's pill, and
    the file follows into its folder. The maximised list has no pills."""
    import tempfile

    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QAbstractButton

    from ryos.db import ScriptDB
    from ryos.qtui.dragdrop import MIME, CardPayload

    def make_db(favourite=False):
        tmp = Path(tempfile.mkdtemp())
        inside = tmp / "base"
        inside.mkdir()
        (tmp / "elsewhere").mkdir()
        (tmp / "elsewhere" / "b.py").write_text("", encoding="utf-8")
        db = ScriptDB(tmp / "dnd.db")
        db.create_group("G", base_dir=str(inside))
        db.create_group("H", base_dir=str(tmp / "elsewhere"))
        ids = [db.add(n, str(inside / f"{n}.py"), "", "", "G")
               for n in ("a", "b", "c")]
        if favourite:
            db.set_favorite_script(ids[0], True)
        return tmp, db, ids

    def order(db):
        return [r[0] for r in db.list_all() if (r[8] or "") == "G"]

    def drag_starts(widget, surface):
        started: list = []
        widget.drag_runner = lambda drag: started.append(
            CardPayload.decode(drag.mimeData().data(MIME).data()))
        press = widget.name_label.mapTo(widget, widget.name_label.rect().center())
        under = widget.childAt(press)
        if isinstance(under, QAbstractButton):
            PROBLEMS.append(f"{surface}: the name's centre is a button, so a "
                            "press there is a click")

        def mouse(kind, pos, buttons):
            app.sendEvent(widget, QMouseEvent(
                kind, QPointF(pos), QPointF(widget.mapToGlobal(pos)),
                Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier))

        mouse(QEvent.Type.MouseButtonPress, press, Qt.MouseButton.LeftButton)
        mouse(QEvent.Type.MouseMove, press + QPoint(3, 2), Qt.MouseButton.LeftButton)
        if started:
            PROBLEMS.append(f"{surface}: a 3-pixel twitch started a drag")
        mouse(QEvent.Type.MouseMove, press + QPoint(0, 12), Qt.MouseButton.LeftButton)
        if started != [widget.drag_payload]:
            PROBLEMS.append(f"{surface}: a real drag did not start with the "
                            f"row's payload: {started}")
        mouse(QEvent.Type.MouseButtonRelease, press, Qt.MouseButton.NoButton)

    def reorders(win, db, ids, surface):
        lst = win.card_lists["G"].section("scripts")
        first = lst.cards[0]
        shown = _send_drag(app, lst, QPoint(10, first.geometry().y() + 2),
                           CardPayload("script", ids[2], "G").encode())
        if not shown:
            PROBLEMS.append(f"{surface}: no drop line showed while dragging over "
                            "the list")
        if order(db) != [ids[2], ids[0], ids[1]]:
            PROBLEMS.append(f"{surface}: dropping c above a gave {order(db)}")

    def moves(win, db, ids, tmp, payload, surface):
        bar = win.group_tab_bar
        keys = [bar.tabData(i) for i in range(bar.count())]
        _send_drag(app, bar, bar.tabRect(keys.index("H")).center(), payload.encode())
        if db.get(payload.item_id)[5] != "H":
            PROBLEMS.append(f"{surface}: dropping on pill H did not move the script")
        elif db.get(payload.item_id)[2] != str(tmp / "elsewhere" / "b.py"):
            PROBLEMS.append(f"{surface}: the moved script did not follow into H's "
                            f"folder: {db.get(payload.item_id)[2]!r}")

    tmp, db, ids = make_db()
    win = _open_window(app, db, compact=True)
    try:
        drag_starts(win.card_lists["G"].section("scripts").cards[0], "compact row")
        reorders(win, db, ids, "compact row")
    finally:
        _close_window(app, win)
    tmp, db, ids = make_db()
    win = _open_window(app, db, compact=True)
    try:
        moves(win, db, ids, tmp, CardPayload("script", ids[1], "G"), "compact row")
    finally:
        _close_window(app, win)

    tmp, db, ids = make_db()
    win = _open_window(app, db, workspace=True)
    try:
        drag_starts(win.card_lists["G"].section("scripts").cards[0], "maximised row")
        reorders(win, db, ids, "maximised row")
        if win.group_tab_bar.isVisible():
            PROBLEMS.append("maximised: group pills showed, so a row could be "
                            "dragged onto one")
    finally:
        _close_window(app, win)

    tmp, db, ids = make_db(favourite=True)
    win = _open_window(app, db)
    try:
        chips = win.card_lists["G"].favorite_cards
        if len(chips) != 1:
            PROBLEMS.append(f"{len(chips)} favourite chips, not 1")
        else:
            drag_starts(chips[0], "favourite chip")
    finally:
        _close_window(app, win)
    tmp, db, ids = make_db(favourite=True)
    db.set_favorite_script(ids[0], False)
    db.set_favorite_script(ids[1], True)
    win = _open_window(app, db)
    try:
        chip = win.card_lists["G"].favorite_cards[0]
        moves(win, db, ids, tmp, chip.drag_payload, "favourite chip")
    finally:
        _close_window(app, win)
    print("  [ok] drag (compact row, maximised row, favourite chip): starts "
          "from the name past the threshold, reorders with the drop line "
          "(compact, maximised), moves to a pill and follows the folder "
          "(compact, chip); the maximised list has no pills")


def check_schedules(app):
    """The bridge's own timer fires due schedules, by the policy Tk uses.

    Nothing here calls the sweep by hand for the first run: the bridge is
    started and the check waits for its timer, so a sweep that is never
    armed fails here rather than in a user's overnight job.
    """
    import json
    import sys as _sys
    import tempfile
    import time as _time
    from datetime import datetime, timedelta

    from ryos import schedule_runner
    from ryos.db import ScriptDB
    from ryos.qtui.jobs import JobBridge

    tmp = Path(tempfile.mkdtemp())
    quick = tmp / "quick.py"
    quick.write_text("print('scheduled')\n", encoding="utf-8")
    slow = tmp / "slow.py"
    slow.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")

    db = ScriptDB(tmp / "sched.db")
    db.create_group("G")
    sid = db.add("quick", str(quick), "", _sys.executable, "G")
    past = datetime.now() - timedelta(minutes=5)
    every_hour = json.dumps({"minutes": 60})
    db.add_schedule("script", script_id=sid, spec_type="interval",
                            spec=every_hour, enabled=True, next_run_at=past)

    bridge = JobBridge(db, {"max_parallel_jobs": 4})
    statuses: list = []
    bridge.status.connect(statuses.append)

    def pump_until(predicate, timeout=25.0):
        end = _time.time() + timeout
        while _time.time() < end and not predicate():
            app.processEvents()
            _time.sleep(0.02)
        return predicate()

    # -- the timer, not the test, fires it ---------------------------------
    bridge.start()
    runs = lambda: db.list_runs(script_id=sid)  # noqa: E731
    if not pump_until(lambda: runs() and runs()[0][6] is not None,
                      timeout=schedule_runner.FIRST_TICK_MS / 1000 + 20):
        PROBLEMS.append("the bridge's schedule timer never fired a due run")
    else:
        if runs()[0][10] != "schedule":
            PROBLEMS.append(f"scheduled run tagged {runs()[0][10]!r}")
        row = db.get_schedule(script_id=sid)
        if not row[8] or datetime.fromisoformat(row[8]) <= datetime.now():
            PROBLEMS.append("next_run_at was not advanced past now")
    if bridge.run_due_schedules() != 0:
        PROBLEMS.append("a schedule fired twice for one due time")

    # -- an ungrouped pipeline is found, not disabled as missing -------------
    pid = db.create_pipeline("loose", "")
    db.add_pipeline_step(pid, sid)
    db.add_schedule("pipeline", pipeline_id=pid, spec_type="interval",
                             spec=every_hour, enabled=True, next_run_at=past)
    if bridge.run_due_schedules() != 1:
        PROBLEMS.append("a due ungrouped pipeline did not start")
    if not db.get_schedule(pipeline_id=pid)[6]:
        PROBLEMS.append("an ungrouped pipeline's schedule was disabled")
    if not pump_until(lambda: len(bridge.registry) == 0):
        PROBLEMS.append("finished jobs were never unregistered, so they "
                        "count toward the cap and block their schedules")

    # -- overlap: never stack a second run on one still going ----------------
    slow_id = db.add("slow", str(slow), "", _sys.executable, "G")
    db.add_schedule("script", script_id=slow_id, spec_type="interval",
                    spec=json.dumps({"minutes": 1}), enabled=True,
                    next_run_at=past)
    first = bridge.run_due_schedules()
    slow_sched = db.get_schedule(script_id=slow_id)[0]
    db.mark_schedule_fired(slow_sched, past)
    second = bridge.run_due_schedules()
    if first != 1 or second != 0 or len(bridge.registry) != 1:
        PROBLEMS.append("a schedule stacked a second run on a running one")

    # -- a target that has gone disables its schedule ---------------------------
    gone = db.add("gone", str(quick), "", _sys.executable, "G")
    db.add_schedule("script", script_id=gone, spec_type="interval",
                    spec=every_hour, enabled=True, next_run_at=past)
    db.delete(gone)
    bridge.run_due_schedules()
    rows = [r for r in db.list_schedules() if r[2] == gone]
    if rows and rows[0][6]:
        PROBLEMS.append("a schedule for a deleted script stayed enabled")

    # -- a refusal reports to the status line, keeps the schedule ---------------
    broken = db.add("broken", str(tmp / "nope.py"), "", _sys.executable, "G")
    db.add_schedule("script", script_id=broken, spec_type="interval",
                    spec=every_hour, enabled=True, next_run_at=past)
    bridge.run_due_schedules()
    if not any("Scheduled run refused" in s for s in statuses):
        PROBLEMS.append(f"a refused scheduled run said nothing: {statuses}")
    if not db.get_schedule(script_id=broken)[6]:
        PROBLEMS.append("a refused run disabled its schedule")

    bridge.stop()             # terminates the slow run
    print("  [ok] schedules: timer fires and tags, advances, no double fire, "
          "ungrouped pipeline found, no overlap, missing target disabled, "
          "refusal reported")




def check_context_menus(app):
    """Right-click a card and a tab, then pick entries from the real menus.

    The menu comes from a real QContextMenuEvent and each entry is picked by
    triggering its QAction, so the path from click to database is the one a
    user takes. Only the prompts are answered by the test.
    """
    import sys as _sys
    import tempfile

    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QContextMenuEvent

    from ryos import cardmenu
    from ryos.db import ScriptDB
    from ryos.qtui.menus import actions_by_key
    from ryos.qtui.pipeline import PipelineEditorDialog
    from ryos.qtui.shell import MainWindow
    from ryos.qtui.smalldialogs import (GroupBaseDirDialog, RunHistoryDialog,
                                        ScheduleDialog)
    from ryos.themes import REFERENCE, readable_highlight

    tmp = Path(tempfile.mkdtemp())
    base = tmp / "base"
    base.mkdir()
    db = ScriptDB(tmp / "menus.db")
    db.create_group("G", base_dir=str(base))
    db.create_group("H")
    a = db.add("a", str(base / "a.py"), "", _sys.executable, "G",
               detached=1, env_vars="K=V", work_dir=str(tmp))
    b = db.add("b", str(base / "b.py"), "", _sys.executable, "G")
    c = db.add("c", str(base / "c.py"), "", _sys.executable, "G")
    pid = db.create_pipeline("p", "G")
    db.add_pipeline_step(pid, a)

    palette = REFERENCE["dark"]
    win = MainWindow(palette, settings={"quick_run_enabled": False})
    win.resize(700, 600)
    win.show()
    win.load_from_db(db)
    app.processEvents()

    shown: list = []
    win.popup = lambda menu, pos: shown.append(menu)
    asked: list = []
    answers = {"yes": True, "text": None}
    win.ask_yes_no = lambda title, q: asked.append(title) or answers["yes"]
    win.ask_text = lambda title, prompt, initial: answers["text"]
    warned: list = []
    win.warn = lambda title, msg: warned.append((title, msg))
    dialogs: list = []
    win.run_dialog = lambda dlg: dialogs.append(dlg)

    def settle():
        for _ in range(3):
            app.processEvents()

    def card_for(kind, item_id):
        for group_page in win.card_lists.values():
            for card in group_page.cards:
                if (card.drag_payload.kind, card.drag_payload.item_id) == (kind, item_id):
                    return card
        raise AssertionError(f"no card for {kind} {item_id}")

    def right_click(widget, pos):
        shown.clear()
        app.sendEvent(widget, QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, pos, widget.mapToGlobal(pos)))
        return actions_by_key(shown[-1]) if shown else {}

    def pick(kind, item_id, key):
        acts = right_click(card_for(kind, item_id), QPoint(30, 10))
        if key not in acts:
            PROBLEMS.append(f"{kind} menu had no {key!r}: {sorted(acts)}")
            return
        acts[key].trigger()
        settle()

    def order():
        return [r[0] for r in db.list_all() if r[8] == "G"]

    # -- what the menus contain ------------------------------------------------
    acts = right_click(card_for("script", a), QPoint(30, 10))
    if not acts:
        PROBLEMS.append("right-clicking a card opened no menu")
    else:
        if acts[cardmenu.MOVE_UP].isEnabled() or acts[cardmenu.MOVE_TOP].isEnabled():
            PROBLEMS.append("the first card offered Move Up / Move to Top")
        if not acts[cardmenu.MOVE_DOWN].isEnabled():
            PROBLEMS.append("the first card could not Move Down")
        swatches = [k for k, act in acts.items()
                    if k.startswith("highlight:") and not act.icon().isNull()]
        if len(swatches) != len(cardmenu.HIGHLIGHTS):
            PROBLEMS.append(f"highlight entries with swatches: {swatches}")
    acts = right_click(card_for("script", c), QPoint(30, 10))
    if acts and acts[cardmenu.MOVE_DOWN].isEnabled():
        PROBLEMS.append("the last card offered Move Down")
    acts = right_click(card_for("pipeline", pid), QPoint(30, 10))
    if cardmenu.EDIT not in acts or cardmenu.MOVE_UP in acts:
        PROBLEMS.append(f"the pipeline menu was wrong: {sorted(acts)}")

    # -- card actions ------------------------------------------------------------
    pick("script", a, cardmenu.MOVE_DOWN)
    if order() != [b, a, c]:
        PROBLEMS.append(f"Move Down gave {order()}")
    pick("script", c, cardmenu.MOVE_TOP)
    if order()[0] != c:
        PROBLEMS.append(f"Move to Top gave {order()}")

    pick("script", b, cardmenu.FAVORITE)
    if not next(r for r in db.list_all() if r[0] == b)[10]:
        PROBLEMS.append("Add to Favorites did not store the favourite")
    card_for("script", b).fav_button.click()      # the star button too
    settle()
    if next(r for r in db.list_all() if r[0] == b)[10]:
        PROBLEMS.append("the star button did not remove the favourite")

    pick("script", b, cardmenu.highlight_key("red"))
    want = readable_highlight("red", palette["card_bg"], palette["card_hover"])
    if want not in card_for("script", b).name_label.styleSheet():
        PROBLEMS.append("a red highlight did not colour the card's name")
    acts = right_click(card_for("script", b), QPoint(30, 10))
    if not acts[cardmenu.highlight_key("red")].text().startswith("●"):
        PROBLEMS.append("the menu did not mark the current highlight")

    before = len(db.list_all())
    pick("script", a, cardmenu.CLONE)
    copy = max(r[0] for r in db.list_all())
    rec = db.get(copy)
    if len(db.list_all()) != before + 1 or rec[1] != "a (copy)":
        PROBLEMS.append("Clone did not add 'a (copy)'")
    elif not db.is_detached(copy) or rec[7] != "K=V" or rec[8] != str(tmp):
        PROBLEMS.append("Clone lost detached / env vars / working folder")

    answers["yes"] = False
    pick("script", copy, cardmenu.DELETE)
    if db.get(copy) is None or asked[-1:] != ["Delete"]:
        PROBLEMS.append("declining the delete prompt still deleted")
    answers["yes"] = True
    pick("script", copy, cardmenu.DELETE)
    if db.get(copy) is not None:
        PROBLEMS.append("confirming the delete prompt did not delete")

    dialogs.clear()
    pick("script", a, cardmenu.SCHEDULE)
    pick("pipeline", pid, cardmenu.HISTORY)
    pick("pipeline", pid, cardmenu.EDIT)
    kinds = [type(d) for d in dialogs]
    if kinds != [ScheduleDialog, RunHistoryDialog, PipelineEditorDialog]:
        PROBLEMS.append(f"dialogs opened from the menu: {kinds}")
    dialogs.clear()
    card_for("pipeline", pid).edit_button.click()        # the ⚙ button
    settle()
    if [type(d) for d in dialogs] != [PipelineEditorDialog]:
        PROBLEMS.append("the pipeline card's ⚙ did not open the editor")

    # -- the group-tab menu ----------------------------------------------------------
    bar = win.group_tab_bar
    keys = [bar.tabData(i) for i in range(bar.count())]

    def tab_click(group):
        return right_click(bar, bar.tabRect(keys.index(group)).center())

    db.add("loose", str(tmp / "loose.py"), "", _sys.executable, "")
    win.reload()
    settle()
    keys = [bar.tabData(i) for i in range(bar.count())]
    tab_click("")
    if shown:
        PROBLEMS.append("the Ungrouped tab offered a group menu")

    answers["text"] = "H"                     # clashes with another group
    tab_click("G")[cardmenu.RENAME_GROUP].trigger()
    settle()
    if "G" not in db.list_groups() or not warned:
        PROBLEMS.append("renaming onto an existing group was not refused")

    answers["text"] = "G2"
    win.show_group("G")
    tab_click("G")[cardmenu.RENAME_GROUP].trigger()
    settle()
    keys = [bar.tabData(i) for i in range(bar.count())]
    if "G2" not in db.list_groups() or win.current_group() != "G2":
        PROBLEMS.append("rename did not rename, or lost the selected group")

    answers["text"] = None                    # accept nothing: cancelled
    tab_click("G2")[cardmenu.CLONE_GROUP].trigger()
    settle()
    if len(db.list_groups()) != 2:
        PROBLEMS.append("cancelling Clone Group still cloned")
    answers["text"] = "G2 (copy)"
    keys = [bar.tabData(i) for i in range(bar.count())]
    tab_click("G2")[cardmenu.CLONE_GROUP].trigger()
    settle()
    if "G2 (copy)" not in db.list_groups() or win.current_group() != "G2 (copy)":
        PROBLEMS.append("Clone Group did not clone and show the copy")

    moved = tmp / "moved"
    moved.mkdir()

    def answer_base_dir(dlg):
        dialogs.append(dlg)
        if isinstance(dlg, GroupBaseDirDialog):
            dlg.e_dir.setText(str(moved))
            dlg.accept_form()
    win.run_dialog = answer_base_dir
    asked.clear()
    keys = [bar.tabData(i) for i in range(bar.count())]
    tab_click("G2")[cardmenu.BASE_DIR].trigger()
    settle()
    if db.get_group_base_dir("G2") != str(moved) or asked != ["Re-map paths"]:
        PROBLEMS.append(f"moving the base folder: stored "
                        f"{db.get_group_base_dir('G2')!r}, asked {asked}")
    if "remapped" not in win.statusBar().currentMessage():
        PROBLEMS.append("the base folder change reported nothing")

    out = tmp / "export.json"
    win.ask_save_path = lambda title, initial: str(out)
    keys = [bar.tabData(i) for i in range(bar.count())]
    tab_click("G2")[cardmenu.EXPORT_GROUP].trigger()
    settle()
    if not out.exists() or "Exported" not in win.statusBar().currentMessage():
        PROBLEMS.append("Export group wrote nothing")

    keys = [bar.tabData(i) for i in range(bar.count())]
    tab_click("G2 (copy)")[cardmenu.DELETE_GROUP].trigger()
    settle()
    if "G2 (copy)" in db.list_groups():
        PROBLEMS.append("Delete Group did not delete")
    if win.current_group() not in db.list_groups() + [""]:
        PROBLEMS.append(f"after deleting, showing {win.current_group()!r}")

    print("  [ok] context menus: right-click opens the shared menus, moves "
          "disabled at the ends, swatches, favourite/highlight/move/clone/"
          "delete, dialogs, and the tab menu's rename/clone/base dir/export/"
          "delete with their prompts")
    win.hide()
    win.deleteLater()




def check_row_menu_on_chip_compact_and_pane(app):
    """The row menu does the same on a compact row, a favourite chip and the
    maximised list and pane: its entries in the normal row's order, highlight,
    favourite (a chip leaves Favorites at once), clone, delete asking by name,
    the three dialogs, and Move Down on a compact row."""
    import sys as _sys
    import tempfile

    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QContextMenuEvent

    from ryos import cardmenu, sections
    from ryos.db import ScriptDB
    from ryos.qtui.menus import actions_by_key
    from ryos.qtui.smalldialogs import (PresetEntryDialog, RunHistoryDialog,
                                        ScheduleDialog)
    from ryos.themes import readable_highlight

    def make_db():
        tmp = Path(tempfile.mkdtemp())
        base = tmp / "base"
        base.mkdir()
        db = ScriptDB(tmp / "menus.db")
        db.create_group("G", base_dir=str(base))
        db.create_group("H")
        ids = {n: db.add(n, str(base / f"{n}.py"), "", _sys.executable, "G")
               for n in ("a", "b", "c")}
        db.set_favorite_script(ids["a"], True)
        pid = db.create_pipeline("p", "G")
        db.add_pipeline_step(pid, ids["a"])
        db.set_favorite_pipeline(pid, True)
        return db, ids, pid

    def stored(db, kind, item_id):
        if kind == cardmenu.SCRIPT:
            return bool(next(r for r in db.list_all() if r[0] == item_id)[10])
        return bool(next(r for r in db.list_pipelines("G") if r[0] == item_id)[2])

    def settle():
        for _ in range(3):
            app.processEvents()

    shown: list = []
    db, ids, pid = make_db()
    win = _open_window(app, db, bridge=_RecordingBridge(db))
    win.popup = lambda menu, _pos: shown.append(menu)
    reference = {}
    try:
        for kind, item_id, section in (
                (cardmenu.SCRIPT, ids["b"], sections.SCRIPTS),
                (cardmenu.PIPELINE, pid, sections.PIPELINES)):
            card = next(c for c in win.card_lists["G"].section(section).cards
                        if (c.drag_payload.kind, c.drag_payload.item_id)
                        == (kind, item_id))
            shown.clear()
            app.sendEvent(card, QContextMenuEvent(
                QContextMenuEvent.Reason.Mouse, QPoint(30, 10),
                card.mapToGlobal(QPoint(30, 10))))
            reference[kind] = list(actions_by_key(shown[-1]))
    finally:
        _close_window(app, win)

    def exercise(surface, *, compact=False, workspace=False, via="row",
                 chip=False):
        db, ids, pid = make_db()
        win = _open_window(app, db, compact=compact, workspace=workspace,
                           bridge=_RecordingBridge(db))
        shown.clear()
        win.popup = lambda menu, _pos: shown.append(menu)
        asked: list = []
        answers = {"yes": True}
        win.ask_yes_no = lambda title, q: asked.append(q) or answers["yes"]
        dialogs: list = []
        win.run_dialog = lambda dlg: dialogs.append(dlg)
        palette = win._palette
        target = ids["a"] if chip else ids["b"]
        target_name = "a" if chip else "b"

        def card_of(kind, item_id):
            if chip:
                pool = win.card_lists["G"].favorite_cards
            else:
                pool = win.card_lists["G"].section(
                    sections.PIPELINES if kind == cardmenu.PIPELINE
                    else sections.SCRIPTS).cards
            return next((c for c in pool if (c.drag_payload.kind,
                                             c.drag_payload.item_id)
                         == (kind, item_id)), None)

        def open_menu(kind, item_id):
            shown.clear()
            if via == "pane":
                win.select_item(kind, item_id, sections.PIPELINES
                                if kind == cardmenu.PIPELINE else sections.SCRIPTS)
                settle()
                _click_like_a_person(app, win, win.detail.more,
                                     where=f"{surface}: the pane's three dots")
            else:
                card = card_of(kind, item_id)
                if card is None:
                    PROBLEMS.append(f"{surface}: no row for {kind} {item_id}")
                    return {}
                app.sendEvent(card, QContextMenuEvent(
                    QContextMenuEvent.Reason.Mouse, QPoint(30, 10),
                    card.mapToGlobal(QPoint(30, 10))))
            return actions_by_key(shown[-1]) if shown else {}

        def pick(kind, item_id, key):
            acts = open_menu(kind, item_id)
            if key not in acts:
                PROBLEMS.append(f"{surface}: the {kind} menu had no {key!r}: "
                                f"{sorted(acts)}")
                return False
            acts[key].trigger()
            settle()
            return True

        def chip_names():
            return [c._name for c in win.card_lists["G"].favorite_cards]

        def group_names():
            return [r[1] for r in db.list_all() if r[8] == "G"]

        try:
            if workspace and not win.workspace:
                PROBLEMS.append(f"{surface}: the maximised layout did not turn on")
                return
            for kind, item_id in ((cardmenu.SCRIPT, target), (cardmenu.PIPELINE, pid)):
                got = list(open_menu(kind, item_id))
                if got != reference[kind]:
                    PROBLEMS.append(f"{surface}: the {kind} menu offers {got}, not "
                                    f"the normal row's {reference[kind]}")
            if compact and not workspace:
                before = [r[0] for r in db.list_all() if r[8] == "G"]
                if pick(cardmenu.SCRIPT, ids["a"], cardmenu.MOVE_DOWN):
                    after = [r[0] for r in db.list_all() if r[8] == "G"]
                    if after[:2] != [before[1], before[0]]:
                        PROBLEMS.append(f"{surface}: Move Down on a gave {after}")

            if pick(cardmenu.SCRIPT, target, cardmenu.highlight_key("red")):
                want = readable_highlight("red", palette["card_bg"],
                                          palette["card_hover"])
                card = card_of(cardmenu.SCRIPT, target)
                if card is None or want not in card.name_label.styleSheet():
                    PROBLEMS.append(f"{surface}: a red highlight did not colour "
                                    "the row's name")
                if via == "pane" and readable_highlight(
                        "red", palette["bg"]) not in win.detail.name.styleSheet():
                    PROBLEMS.append(f"{surface}: a red highlight did not colour "
                                    "the pane's name")
                acts = open_menu(cardmenu.SCRIPT, target)
                key = cardmenu.highlight_key("red")
                if key not in acts or not acts[key].text().startswith("●"):
                    PROBLEMS.append(f"{surface}: the menu did not mark the "
                                    "current highlight")

            for kind, item_id, name in ((cardmenu.SCRIPT, target, target_name),
                                        (cardmenu.PIPELINE, pid, "p")):
                before = stored(db, kind, item_id)
                if pick(kind, item_id, cardmenu.FAVORITE):
                    if stored(db, kind, item_id) == before:
                        PROBLEMS.append(f"{surface}: Favorite did not flip the "
                                        f"{kind}'s star")
                    if (name in chip_names()) == before:
                        PROBLEMS.append(
                            f"{surface}: the {kind} "
                            f"{'stayed in' if before else 'did not join'} "
                            "Favorites after the menu flipped its star")
                if kind == cardmenu.SCRIPT:
                    db.set_favorite_script(item_id, before)
                else:
                    db.set_favorite_pipeline(item_id, before)
                win.reload()
                settle()

            if pick(cardmenu.SCRIPT, target, cardmenu.CLONE):
                copy_name = f"{target_name} (copy)"
                if group_names().count(copy_name) != 1:
                    PROBLEMS.append(f"{surface}: Clone did not add {copy_name!r} "
                                    f"to G: {group_names()}")
                else:
                    copy_id = next(r[0] for r in db.list_all()
                                   if r[1] == copy_name and r[8] == "G")
                    if card_of(cardmenu.SCRIPT, copy_id) is None and via != "pane":
                        PROBLEMS.append(f"{surface}: the clone has no row to "
                                        "right-click")
                    else:
                        answers["yes"] = False
                        asked.clear()
                        pick(cardmenu.SCRIPT, copy_id, cardmenu.DELETE)
                        if db.get(copy_id) is None or len(asked) != 1 \
                                or copy_name not in asked[0]:
                            PROBLEMS.append(f"{surface}: declining the delete "
                                            f"question {asked} still deleted, or "
                                            "it did not name the item")
                        answers["yes"] = True
                        pick(cardmenu.SCRIPT, copy_id, cardmenu.DELETE)
                        if db.get(copy_id) is not None:
                            PROBLEMS.append(f"{surface}: confirming the delete "
                                            "question did not delete")

            dialogs.clear()
            pick(cardmenu.SCRIPT, target, cardmenu.SCHEDULE)
            pick(cardmenu.PIPELINE, pid, cardmenu.HISTORY)
            pick(cardmenu.SCRIPT, target, cardmenu.RUN_WITH)
            kinds = [type(d) for d in dialogs]
            if kinds != [ScheduleDialog, RunHistoryDialog, PresetEntryDialog]:
                PROBLEMS.append(f"{surface}: dialogs opened from the menu: {kinds}")
        finally:
            _close_window(app, win)

    exercise("compact row", compact=True)
    exercise("favourite chip", chip=True)
    exercise("maximised row", workspace=True)
    exercise("maximised pane", workspace=True, via="pane")
    print("  [ok] row menu (compact row, favourite chip, maximised row and "
          "pane): entries in the normal order, highlight, favourite (a chip "
          "leaves Favorites at once), clone, delete asks by name, schedule / "
          "history / run with open their dialogs, Move Down on a compact row")


def check_select_mode(app):
    """Select mode: tick, select all, run past the cap, delete -- for real.

    Runs go through a real JobBridge, so "started 2 of 3" is counted from the
    registry, not from what the window thinks it asked for.
    """
    import sys as _sys
    import tempfile
    import time as _time

    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtTest import QTest

    import ryos.jobs
    from ryos import selection
    from ryos.db import ScriptDB
    from ryos.qtui.cards import PipelineCard
    from ryos.qtui.jobs import JobBridge
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    tmp = Path(tempfile.mkdtemp())
    db = ScriptDB(tmp / "select.db")
    db.create_group("G")
    db.create_group("H")
    ids = []
    for i in range(3):
        script = tmp / f"s{i}.py"
        script.write_text(f"print('selected {i}')\n", encoding="utf-8")
        ids.append(db.add(f"s{i}", str(script), "", _sys.executable, "G"))
    other = tmp / "other.py"
    other.write_text("print('other')\n", encoding="utf-8")
    db.add("other", str(other), "", _sys.executable, "H")
    pid = db.create_pipeline("p", "G")
    db.add_pipeline_step(pid, ids[0])

    settings = {"quick_run_enabled": False, "max_parallel_jobs": 2}
    win = MainWindow(REFERENCE["dark"], settings=settings)
    bridge = JobBridge(db, {"max_parallel_jobs": 2})
    win.attach_jobs(bridge)
    bridge.start()
    win.resize(700, 600)
    win.show()
    win.load_from_db(db)
    win.show_group("G")
    app.processEvents()

    told: list = []
    win.inform = lambda title, text: told.append(title)
    answers = {"yes": False}
    asked: list = []

    def ask(title, q):
        asked.append(q)
        return answers["yes"]

    win.ask_yes_no = ask

    def pump_until(predicate, timeout=25.0):
        end = _time.time() + timeout
        while _time.time() < end and not predicate():
            app.processEvents()
            _time.sleep(0.02)
        return predicate()

    # -- entering ------------------------------------------------------------
    if win.select_bar.isVisible():
        PROBLEMS.append("the select bar showed before select mode")
    win.select_action.trigger()
    app.processEvents()
    cards = win.selectable_cards()
    if (not win.select_bar.isVisible()
            or win.select_action.text() != selection.LEAVE_LABEL):
        PROBLEMS.append("Options > Select scripts did not enter select mode")
    if (len(cards) != 4 or not isinstance(cards[0], PipelineCard)
            or not all(c.checkbox.isVisible() for c in cards)):
        PROBLEMS.append(f"{len(cards)} selectable cards; the pipeline and "
                        "every script should show a box")
    if win.select_label.text() != selection.HINT:
        PROBLEMS.append("the bar did not start with the hint")

    # -- a click on the row ticks it ------------------------------------------
    activated: list = []
    cards[0].activated.connect(lambda: activated.append(1))
    row_click = QPoint(cards[0].width() // 2, 4)
    QTest.mouseClick(cards[0], Qt.MouseButton.LeftButton, pos=row_click)
    if not cards[0].checkbox.isChecked() or not activated:
        PROBLEMS.append("a click on a pipeline row did not tick it (and choose it)")
    QTest.mouseClick(cards[0], Qt.MouseButton.LeftButton, pos=row_click)
    if cards[0].checkbox.isChecked():
        PROBLEMS.append("a second click on the row did not untick it")
    # A button keeps its click: Run and the star are not the row.
    for button in (cards[2].run_button, cards[2].fav_button):
        button.clicked.disconnect()
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        if cards[2].checkbox.isChecked():
            PROBLEMS.append("clicking a row's button also ticked the row")
    # A drag is not a click.
    dragged: list = []
    cards[3].drag_runner = lambda drag: dragged.append(drag)

    def mouse(kind, pos, buttons):
        ev = QMouseEvent(kind, QPointF(pos), QPointF(cards[3].mapToGlobal(pos)),
                         Qt.MouseButton.LeftButton, buttons,
                         Qt.KeyboardModifier.NoModifier)
        app.sendEvent(cards[3], ev)

    start = QPoint(20, 4)
    mouse(QEvent.Type.MouseButtonPress, start, Qt.MouseButton.LeftButton)
    mouse(QEvent.Type.MouseMove, start + QPoint(0, 12), Qt.MouseButton.LeftButton)
    mouse(QEvent.Type.MouseButtonRelease, start, Qt.MouseButton.NoButton)
    if len(dragged) != 1 or cards[3].checkbox.isChecked():
        PROBLEMS.append(f"a drag gave {len(dragged)} drags and ticked="
                        f"{cards[3].checkbox.isChecked()}; it should be one "
                        "drag and no tick")

    # -- ticking -------------------------------------------------------------
    cards[0].checkbox.click()
    cards[1].checkbox.click()
    if win.select_label.text() != "2 of 4 selected":
        PROBLEMS.append(f"bar said {win.select_label.text()!r} for 2 of 4")
    win.select_all_button.click()
    if (len(win.selected_cards()) != 4
            or win.select_all_button.text() != "Deselect All"):
        PROBLEMS.append("Select All did not tick every script and pipeline")
    win.select_all_button.click()
    if win.selected_cards():
        PROBLEMS.append("Deselect All left something ticked")

    # -- running -------------------------------------------------------------
    win.run_selected_button.click()
    if told != [selection.NOTHING_TO_RUN[0]] or len(bridge.registry):
        PROBLEMS.append("running nothing did not explain itself")
    told.clear()

    win.select_all_button.click()
    win.run_selected_button.click()
    if len(bridge.registry) != 2 or told != ["Job limit reached"]:
        PROBLEMS.append(f"past the cap: {len(bridge.registry)} started, "
                        f"told {told}")
    if ("pipeline", pid) not in ryos.jobs.own_runs(bridge.registry.all()):
        PROBLEMS.append("the ticked pipeline, first in the list, did not start")
    if len(win.selected_cards()) != 4:
        PROBLEMS.append("the selection was cleared, so skipped scripts "
                        "cannot be retried")
    if not pump_until(lambda: len(bridge.registry) == 0):
        PROBLEMS.append("the selected runs never finished")
    told.clear()
    # The window and the bridge each copy their settings; raise both caps.
    win._settings["max_parallel_jobs"] = bridge._settings["max_parallel_jobs"] = 10
    win.run_selected_button.click()
    if len(bridge.registry) != 4 or told:
        PROBLEMS.append("under the cap, not every selected item started")
    if win.statusBar().currentMessage() != "Started 3 scripts and 1 pipeline.":
        PROBLEMS.append(f"status after running: "
                        f"{win.statusBar().currentMessage()!r}")
    pump_until(lambda: len(bridge.registry) == 0)

    # -- a refused run says why, instead of doing nothing ---------------------
    warned: list = []
    win.warn = lambda title, text: warned.append(title)
    db.add("gone", str(tmp / "missing.py"), "", _sys.executable, "H")
    win.set_select_mode(False)
    win.reload()
    app.processEvents()
    gone = next(c for c in win.card_lists["H"].cards if c._name == "gone")
    gone.run_button.click()
    if not warned or len(bridge.registry):
        PROBLEMS.append("running a missing script was refused silently")
    win.set_select_mode(True)

    # -- the tab decides the scope --------------------------------------------
    win.show_group("H")
    app.processEvents()
    if win.select_label.text() != selection.HINT or len(win.selectable_cards()) != 2:
        PROBLEMS.append("switching tabs did not re-scope the selection")
    win.show_group("G")
    app.processEvents()

    # -- a reload keeps the mode and the ticks (SM-16) -------------------------
    for c in win.selectable_cards():
        c.checkbox.setChecked(False)
    first = win.selectable_cards()[0]
    ticked = win._card_item(first)
    first.checkbox.setChecked(True)
    win._set_favorite(ticked[0], ticked[1], True)
    for _ in range(3):
        app.processEvents()
    if (not win.select_mode or not win.select_bar.isVisible()
            or [win._card_item(c) for c in win.selected_cards()] != [ticked]):
        PROBLEMS.append("starring a ticked row left select mode or dropped the tick")
    win._set_favorite(ticked[0], ticked[1], False)
    for _ in range(3):
        app.processEvents()
    if (not win.select_mode
            or [win._card_item(c) for c in win.selected_cards()] != [ticked]):
        PROBLEMS.append("unstarring a ticked row left select mode or dropped the tick")
    win.set_workspace(True)
    for _ in range(3):
        app.processEvents()
    if (not win.select_mode
            or [win._card_item(c) for c in win.selected_cards()] != [ticked]):
        PROBLEMS.append("maximising lost select mode or the ticks")
    win.set_workspace(False)
    for _ in range(3):
        app.processEvents()
    if (not win.select_mode
            or [win._card_item(c) for c in win.selected_cards()] != [ticked]):
        PROBLEMS.append("restoring the window lost select mode or the ticks")

    # -- deleting ------------------------------------------------------------
    for c in win.selectable_cards():
        c.checkbox.setChecked(False)
    win.selectable_cards()[0].checkbox.click()
    win.selectable_cards()[3].checkbox.click()
    answers["yes"] = False
    asked.clear()
    win.delete_selected_button.click()
    app.processEvents()
    if (len([r for r in db.list_all() if r[8] == "G"]) != 3
            or not db.list_pipelines("G")):
        PROBLEMS.append("declining Delete Selected still deleted")
    answers["yes"] = True
    asked.clear()
    win.delete_selected_button.click()
    for _ in range(3):
        app.processEvents()
    if len(asked) != 1 or not asked[0].startswith("Delete 1 script and 1 pipeline?"):
        PROBLEMS.append(f"Delete Selected asked {asked}")
    left = [r[0] for r in db.list_all() if r[8] == "G"]
    if left != ids[:2] or db.list_pipelines("G"):
        PROBLEMS.append(f"Delete Selected left {left} and pipelines "
                        f"{db.list_pipelines('G')}")
    if win.select_mode or win.select_bar.isVisible():
        PROBLEMS.append("select mode survived the reload after deleting")

    bridge.stop()
    print("  [ok] select mode: enters from Options, scripts and pipelines "
          "tickable, a row click ticks (buttons and drags do not), count and "
          "Select All, one notice past the cap with the selection kept, tab "
          "re-scopes, delete asks once for both kinds")
    win.hide()
    win.deleteLater()


def check_select_on_compact_and_maximised(app):
    """Select mode on compact rows and the maximised list: ticking with real
    row clicks, Select All, Run selected, Delete selected, a search active,
    exactly three buttons, and ticking on the All tab."""
    import sys as _sys
    import tempfile

    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QPushButton

    from ryos.db import ScriptDB

    def make_db():
        tmp = Path(tempfile.mkdtemp())
        db = ScriptDB(tmp / "select.db")
        db.create_group("G")
        db.create_group("H")
        ids = {}
        for name, group in (("s0", "G"), ("s1", "G"), ("s2", "G"), ("h0", "H")):
            script = tmp / f"{name}.py"
            script.write_text("print(1)\n", encoding="utf-8")
            ids[name] = db.add(name, str(script), "", _sys.executable, group)
        pid = db.create_pipeline("p", "G")
        db.add_pipeline_step(pid, ids["s0"])
        return db, ids, pid

    for surface in ("compact rows", "maximised list"):
        db, ids, pid = make_db()
        bridge = _RecordingBridge(db)
        win = _open_window(app, db, compact=surface == "compact rows",
                           workspace=surface == "maximised list", bridge=bridge)
        asked: list = []
        told: list = []
        win.ask_yes_no = lambda title, q, asked=asked: asked.append(q) or True
        win.inform = lambda title, text, told=told: told.append(title)

        def settle():
            for _ in range(3):
                app.processEvents()

        def card(name):
            return next(c for c in win.selectable_cards() if c._name == name)

        def tick(name):
            target = card(name)
            return _click_like_a_person(
                app, win, target, pos=QPoint(target.width() // 2, 4),
                where=f"{surface}: the {name} row in select mode")

        def press(button, what):
            return _click_like_a_person(app, win, button,
                                        where=f"{surface}: {what}")

        try:
            if surface == "maximised list" and not win.workspace:
                PROBLEMS.append("maximised: the layout did not turn on")
                continue
            win.set_select_mode(True)
            settle()
            tick("s0")
            tick("p")
            if win.select_label.text() != "2 of 4 selected":
                PROBLEMS.append(f"{surface}: two row clicks gave "
                                f"{win.select_label.text()!r}")
            press(win.select_all_button, "Select All")
            if len(win.selected_cards()) != 4:
                PROBLEMS.append(f"{surface}: Select All ticked "
                                f"{len(win.selected_cards())} of 4")
            press(win.run_selected_button, "Run selected")
            if set(bridge.started) != {("script", ids["s0"]), ("script", ids["s1"]),
                                       ("script", ids["s2"]), ("pipeline", pid)} \
                    or len(bridge.started) != 4:
                PROBLEMS.append(f"{surface}: Run selected started {bridge.started}")
            if win.statusBar().currentMessage() != "Started 3 scripts and 1 pipeline.":
                PROBLEMS.append(f"{surface}: Run selected said "
                                f"{win.statusBar().currentMessage()!r}")
            press(win.select_all_button, "Deselect All")
            if win.selected_cards():
                PROBLEMS.append(f"{surface}: Deselect All left something ticked")

            win.set_select_mode(True)
            win.search_box.setText("s1")
            settle()
            shown = [c._name for c in win.selectable_cards() if not c.isHidden()]
            if shown != ["s1"]:
                PROBLEMS.append(f"{surface}: the search for s1 left {shown} showing")
            press(win.select_all_button, "Select All with a search")
            ticked = win.selected_cards()
            hidden_ticked = [c._name for c in ticked if c.isHidden()]
            if hidden_ticked:
                PROBLEMS.append(f"{surface}: with a search for s1, Select All "
                                f"ticked hidden rows {hidden_ticked}")
            bridge.started.clear()
            press(win.run_selected_button, "Run selected with a search")
            if bridge.started != [("script", ids["s1"])]:
                PROBLEMS.append(f"{surface}: with a search for s1, Run selected "
                                f"started {bridge.started}")
            win.search_box.clear()
            settle()

            win.set_select_mode(False)
            ids["tmp"] = db.add("tmp", str(Path(tempfile.mkdtemp()) / "tmp.py"),
                                "", _sys.executable, "G")
            tmp_pipeline = db.create_pipeline("tmpP", "G")
            win.reload()
            settle()
            win.set_select_mode(True)
            settle()
            tick("tmp")
            tick("tmpP")
            asked.clear()
            press(win.delete_selected_button, "Delete selected")
            settle()
            if len(asked) != 1 or not asked[0].startswith(
                    "Delete 1 script and 1 pipeline?"):
                PROBLEMS.append(f"{surface}: Delete selected asked {asked}")
            if db.get(ids["tmp"]) is not None or any(
                    p[0] == tmp_pipeline for p in db.list_pipelines("G")):
                PROBLEMS.append(f"{surface}: Delete selected left the ticked "
                                "script or pipeline")
            if win.select_mode or win.select_bar.isVisible():
                PROBLEMS.append(f"{surface}: select mode survived deleting")
            if surface == "maximised list" and not win.workspace:
                PROBLEMS.append("maximised: deleting left the maximised layout")

            win.set_select_mode(True)
            settle()
            buttons = [b.text() for b in win.select_bar.findChildren(QPushButton)
                       if b.isVisibleTo(win)]
            if buttons != ["Select All", "Run selected", "Delete selected"]:
                PROBLEMS.append(f"{surface}: the select bar shows {buttons}")

            win.show_group(None)
            settle()
            if not win.showing_all():
                PROBLEMS.append(f"{surface}: the All tab did not show")
            for c in win.selectable_cards():
                c.checkbox.setChecked(False)
            tick("s1")
            tick("h0")
            if sorted(c._name for c in win.selected_cards()) != ["h0", "s1"]:
                PROBLEMS.append(f"{surface}, All tab: two row clicks ticked "
                                f"{[c._name for c in win.selected_cards()]}")
        finally:
            _close_window(app, win)
    print("  [ok] select mode (compact rows, maximised list): real row clicks "
          "tick, Select All, Run selected starts all, Delete selected asks once "
          "and leaves the mode, a search active, three buttons, ticking on All")


def check_select_with_a_search(app):
    """Select mode while a search hides rows (SM-13): Select All, the count,
    Run and Delete take only the rows the search shows; a row ticked before
    it keeps its tick and is left alone until it shows."""
    import sys as _sys
    import tempfile

    from PySide6.QtCore import QPoint

    from ryos import selection
    from ryos.db import ScriptDB

    def make_db():
        tmp = Path(tempfile.mkdtemp())
        db = ScriptDB(tmp / "select.db")
        ids = {}
        for group, names in (("G", ("alpha1", "alpha2", "beta1")),
                             ("H", ("alpha3", "beta2")), ("Z", ("gamma",))):
            db.create_group(group)
            for name in names:
                script = tmp / f"{name}.py"
                script.write_text("print(1)\n", encoding="utf-8")
                ids[name] = ("script", db.add(name, str(script), "",
                                              _sys.executable, group))
        for name in ("alpha pipe", "beta pipe"):
            pid = db.create_pipeline(name, "G")
            db.add_pipeline_step(pid, ids["beta1"][1])
            ids[name] = ("pipeline", pid)
        return db, ids

    in_group = {"alpha1", "alpha2", "alpha pipe"}
    cases = (
        ("G", "beta1", in_group, "3 of 3 selected", "2 of 5 selected",
         "Delete 2 scripts and 1 pipeline?"),
        (None, "gamma", in_group | {"alpha3"}, "4 of 4 selected", "2 of 8 selected",
         "Delete 3 scripts and 1 pipeline?"),
    )
    for surface in ("normal rows", "compact rows", "maximised list"):
        for tab, before, found, bar, bar_after, prompt in cases:
            where = f"{surface}, {tab or 'All'}"
            db, ids = make_db()
            bridge = _RecordingBridge(db)
            win = _open_window(app, db, group=tab, compact=surface == "compact rows",
                               workspace=surface == "maximised list",
                               bridge=bridge)
            asked: list = []
            win.ask_yes_no = lambda title, q, asked=asked: asked.append(q) or True
            win.inform = lambda title, text, where=where: PROBLEMS.append(
                f"{where}: said {title!r}: {text!r}")

            def settle():
                for _ in range(3):
                    app.processEvents()

            def pages():
                return (list(win.all_pages.values()) if tab is None
                        else [win.card_lists[tab]])

            def rows():
                return [c for page in pages() for c in page.cards]

            def boxes():
                return {c._name for c in rows() if c.checkbox.isChecked()}

            def tick(name):
                page, row = next((p, c) for p in pages() for c in p.cards
                                 if c._name == name)
                page.show_row(row)
                settle()
                _click_like_a_person(app, win, row, pos=QPoint(row.width() // 2, 4),
                                     where=f"{where}: the {name} row")

            def press(button, what):
                _click_like_a_person(app, win, button, where=f"{where}: {what}")

            def expect(what, got, wanted):
                if got != wanted:
                    PROBLEMS.append(f"{where}: {what}: {got!r}, not {wanted!r}")

            try:
                win.set_select_mode(True)
                settle()
                tick(before)
                win.search_box.setText("alpha")
                settle()
                expect("the bar with the only ticked row hidden",
                       win.select_label.text(), selection.HINT)

                press(win.select_all_button, "Select All")
                expect("Select All ticked", boxes(), found | {before})
                expect("the bar", win.select_label.text(), bar)
                expect("the button", win.select_all_button.text(), "Deselect All")

                press(win.run_selected_button, "Run selected")
                expect("Run selected started", sorted(bridge.started),
                       sorted(ids[n] for n in found))

                win.reload()
                settle()
                expect("ticks after a reload", boxes(), found | {before})
                expect("the bar after a reload", win.select_label.text(), bar)

                press(win.select_all_button, "Deselect All")
                expect("Deselect All left", boxes(), {before})
                tick("alpha1")
                win.search_box.clear()
                settle()
                expect("the bar with the search cleared",
                       win.select_label.text(), bar_after)
                expect("the button with the search cleared",
                       win.select_all_button.text(), "Select All")

                win.search_box.setText("alpha")
                settle()
                press(win.select_all_button, "Select All again")
                asked.clear()
                press(win.delete_selected_button, "Delete selected")
                settle()
                expect("Delete selected asked", [q.startswith(prompt) for q in asked],
                       [True])
                left = {r[1] for r in db.list_all()} | {
                    p[1] for p in db.list_pipelines("G")}
                expect("Delete selected left", left, set(ids) - found)
            finally:
                _close_window(app, win)
    print("  [ok] select mode with a search: Select All, the count, Run, Delete and "
          "an earlier tick waits "
          "(normal, compact, maximised, All)")


def check_select_bar_fits(app):
    """The select bar's buttons and count stay readable (SM-15, SM-13).

    Found by the 2.3.1 release test: with five buttons the bar's one row
    needed about 750 px, so at the 480 minimum, at 540 and in the maximised
    list's 380 px column every button was cut and the count wrapped a word a
    line. Full and compact rows, normal and maximised.
    """
    import sys as _sys
    import tempfile

    from PySide6.QtCore import Qt

    from ryos import selection
    from ryos.db import ScriptDB
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    tmp = Path(tempfile.mkdtemp())
    db = ScriptDB(tmp / "bar.db")
    db.create_group("G")
    ids = []
    for i in range(3):
        script = tmp / f"s{i}.py"
        script.write_text("print(1)\n", encoding="utf-8")
        ids.append(db.add(f"s{i}", str(script), "", _sys.executable, "G"))
    pid = db.create_pipeline("p", "G")
    db.add_pipeline_step(pid, ids[0])

    def pump():
        for _ in range(8):
            app.processEvents()

    def fits(win, where):
        bar, label = win.select_bar, win.select_label
        area = bar.layout().contentsRect()
        room = area.width()
        shown = [b for b in (win.select_all_button, win.run_selected_button,
                             win.delete_selected_button) if b.isVisibleTo(win)]
        for b in shown:
            # Only a button wider than the whole bar may be cut.
            if b.width() < min(b.sizeHint().width(), room):
                PROBLEMS.append(f"select bar, {where}: {b.text()!r} is "
                                f"{b.width()} px of {b.sizeHint().width()}")
            if b.sizeHint().width() <= room and b.geometry().right() > area.right():
                PROBLEMS.append(f"select bar, {where}: {b.text()!r} runs past the bar")
            if b.geometry().bottom() > area.bottom():
                PROBLEMS.append(f"select bar, {where}: {b.text()!r} is cut off below")
        for i, a in enumerate(shown):
            for b in shown[i + 1:]:
                if a.geometry().intersects(b.geometry()):
                    PROBLEMS.append(f"select bar, {where}: {a.text()!r} "
                                    f"overlaps {b.text()!r}")
        text = label.text()
        if text != selection.HINT and \
                label.fontMetrics().horizontalAdvance(text) > label.width():
            PROBLEMS.append(f"select bar, {where}: {text!r} wraps in {label.width()} px")
        if label.height() < label.heightForWidth(label.width()):
            PROBLEMS.append(f"select bar, {where}: the message is cut off")
        if label.width() < room // 2:
            PROBLEMS.append(f"select bar, {where}: the message is squeezed "
                            f"to {label.width()} of {room} px")

    for compact in (False, True):
        win = MainWindow(REFERENCE["dark"], settings={
            "quick_run_enabled": False, "compact_mode": compact})
        win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        win.move(-4000, -4000)
        win.resize(540, 640)
        win.show()
        win.load_from_db(db)
        win.show_group("G")
        pump()
        for width in (MainWindow.MIN_WIDTH, 540, "maximised"):
            if width == "maximised":
                win.resize(1600, 900)
                pump()
                win.set_workspace(True)     # what maximising does
            else:
                win.resize(width, 640)
            pump()
            # After set_workspace: its reload leaves select mode (SM-16).
            win.set_select_mode(True)
            pump()
            where = (f"{'compact' if compact else 'full'} rows, "
                     f"{width}")
            fits(win, where + ", hint")
            win.selectable_cards()[0].checkbox.click()
            pump()
            if win.select_label.text() != "1 of 4 selected":
                PROBLEMS.append(f"select bar, {where}: ticking said "
                                f"{win.select_label.text()!r}")
            fits(win, where + ", count")
            win.select_all_button.click()
            pump()
            if len(win.selected_cards()) != 4:
                PROBLEMS.append(f"select bar, {where}: Select All ticked "
                                f"{len(win.selected_cards())} of 4")
            fits(win, where + ", Deselect All")
            if width == MainWindow.MIN_WIDTH and \
                    win.minimumSizeHint().width() > MainWindow.MIN_WIDTH:
                PROBLEMS.append(f"select bar, {where}: the window's minimum "
                                f"grew to {win.minimumSizeHint().width()}")
            win.set_select_mode(False)
        win.hide()
        win.deleteLater()
    print("  [ok] select bar: every button whole and the count on one line at "
          "480, 540 and maximised, full and compact rows")


def check_group_management(app):
    """New group, drag a tab to reorder, export/import, Delete All -- for real.

    The tab reorder is a real press-move-release on the tab bar; the order
    checked is the one stored in the database.
    """
    import sys as _sys
    import tempfile

    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    from ryos.db import ScriptDB
    from ryos.qtui.shell import MainWindow
    from ryos.qtui.smalldialogs import NewGroupDialog
    from ryos.themes import REFERENCE

    tmp = Path(tempfile.mkdtemp())
    db = ScriptDB(tmp / "groups.db")
    for g in ("A", "B", "C"):
        db.create_group(g)
    for i, g in enumerate(("A", "A", "B", "C")):
        db.add(f"s{i}", str(tmp / f"s{i}.py"), "", _sys.executable, g)
    db.add("loose", str(tmp / "loose.py"), "", _sys.executable, "")

    win = MainWindow(REFERENCE["dark"], settings={"quick_run_enabled": False})
    win.resize(800, 600)
    win.show()
    win.load_from_db(db)
    app.processEvents()

    asked: list = []
    answers = {"yes": False}
    win.ask_yes_no = lambda title, q: asked.append(q) or answers["yes"]
    warned: list = []
    win.warn = lambda title, msg: warned.append((title, msg))

    def settle():
        for _ in range(3):
            app.processEvents()

    bar = win.group_tab_bar

    # -- new group, from the + button -----------------------------------------
    def fill_new_group(dlg):
        if isinstance(dlg, NewGroupDialog):
            dlg.e_name.setText("  New  ")
            dlg.e_dir.setText(str(tmp))
            dlg.accept_form()
    win.run_dialog = fill_new_group
    win.new_group_button.click()
    settle()
    if db.list_groups()[-1:] != ["New"] or db.get_group_base_dir("New") != str(tmp):
        PROBLEMS.append(f"+ did not create 'New': {db.list_groups()}")
    if win.current_group() != "New":
        PROBLEMS.append("the new group was not brought to the front")

    # -- drag tab C in front of A, with the mouse --------------------------------
    def mouse(kind, pos, buttons):
        app.sendEvent(bar, QMouseEvent(
            kind, QPointF(pos), QPointF(bar.mapToGlobal(pos)),
            Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier))

    keys = bar.tab_keys()
    start = bar.tabRect(keys.index("C")).center()
    end = bar.tabRect(keys.index("A")).center() - QPoint(8, 0)
    mouse(QEvent.Type.MouseButtonPress, start, Qt.MouseButton.LeftButton)
    for step in range(1, 11):
        mouse(QEvent.Type.MouseMove, start + (end - start) * step / 10,
              Qt.MouseButton.LeftButton)
    mouse(QEvent.Type.MouseButtonRelease, end, Qt.MouseButton.NoButton)
    settle()
    if db.list_groups() != ["C", "A", "B", "New"]:
        PROBLEMS.append(f"dragging tab C to the front stored {db.list_groups()}")

    for key, where in (("", 0), (None, -1)):
        bar.moveTab(bar.tab_keys().index(key),
                    where if where >= 0 else bar.count() - 1)
        mouse(QEvent.Type.MouseButtonRelease, QPoint(5, 5), Qt.MouseButton.NoButton)
        settle()
    if bar.tab_keys() != [None, "C", "A", "B", "New", ""] \
            or db.list_groups() != ["C", "A", "B", "New"]:
        PROBLEMS.append(f"after moving Ungrouped: tabs {bar.tab_keys()}, "
                        f"stored {db.list_groups()}")

    # -- export all, then import into another window's database -------------------
    out = tmp / "all.json"
    win.ask_save_path = lambda title, initial: str(out)
    win.export_all()
    if not out.exists() or "all.json" not in win.statusBar().currentMessage():
        PROBLEMS.append("Export all groups wrote nothing, or did not say where")

    other_db = ScriptDB(tmp / "other.db")
    other = MainWindow(REFERENCE["dark"], settings={"quick_run_enabled": False})
    other.load_from_db(other_db)
    other.ask_open_path = lambda title: str(out)
    other.ask_import_mode = lambda: "merge"
    other.import_config()
    settle()
    if set(other_db.list_groups()) != {"A", "B", "C", "New"}:
        PROBLEMS.append(f"import brought in {other_db.list_groups()}")
    if len(other_db.list_all()) != 5 or "5 script(s) added" not in \
            other.statusBar().currentMessage():
        PROBLEMS.append(f"import: {len(other_db.list_all())} scripts, "
                        f"{other.statusBar().currentMessage()!r}")
    if set(other.card_lists) != {"A", "B", "C", "New", ""}:
        PROBLEMS.append("the imported groups did not appear as tabs")
    other.import_config()                                # again: all skipped
    settle()
    if len(other_db.list_all()) != 5:
        PROBLEMS.append("importing the same file twice duplicated scripts")
    other.deleteLater()

    # -- Delete All counts every script, not the tab on screen ---------------------
    win.show_group("B")                  # one card showing, five in the database
    asked.clear()
    answers["yes"] = False
    win.delete_all_action.trigger()
    settle()
    if not asked or "5 scripts" not in asked[0] or len(db.list_all()) != 5:
        PROBLEMS.append(f"Delete All asked {asked} with one card on screen")
    answers["yes"] = True
    win.delete_all_action.trigger()
    settle()
    if db.list_all():
        PROBLEMS.append("confirming Delete All left scripts behind")
    asked.clear()
    win.delete_all_action.trigger()
    if asked:
        PROBLEMS.append("Delete All asked with nothing to delete")

    print("  [ok] group management: + makes and shows a group, a mouse drag "
          "reorders tabs, All stays first and Ungrouped last, export/import round-trips, "
          "Delete All names the real count")
    win.hide()
    win.deleteLater()




def check_tray_and_close(app):
    """Tray menu and tooltip, close/minimise to tray, a second launch, quit.

    The second launch is the real `single_instance` listener on a loopback
    socket, sent a real handshake -- not `acquire()`, which would touch the
    user's own lock file. Settings saving and application quit are stubbed:
    both default to doing nothing, so no smoke run can write real settings.
    """
    import secrets
    import socket
    import sys as _sys
    import tempfile
    import time as _time

    from PySide6.QtGui import QIcon, QPixmap

    from ryos import traypolicy
    from ryos.db import ScriptDB
    from ryos.qtui.jobs import JobBridge
    from ryos.qtui.shell import MainWindow
    from ryos.qtui.smalldialogs import CloseToTrayPromptDialog
    from ryos.qtui.tray import Tray
    from ryos.single_instance import SingleInstance
    from ryos.themes import REFERENCE

    def pump_until(predicate, timeout=15.0):
        end = _time.time() + timeout
        while _time.time() < end and not predicate():
            app.processEvents()
            _time.sleep(0.02)
        return predicate()

    pix = QPixmap(16, 16)
    pix.fill()
    tray = Tray(QIcon(pix), title="RYOS test")

    # -- the menu and tooltip follow the job snapshot --------------------------------
    picked: list = []
    tray.job_requested.connect(lambda jid: picked.append(("job", jid)))
    tray.show_requested.connect(lambda: picked.append(("show",)))
    tray.exit_requested.connect(lambda: picked.append(("exit",)))
    tray.set_jobs([(4, "alpha"), (9, "⚡ pipe — Step 2/3: b")])
    labels = [a.text() for a in tray.menu.actions() if not a.isSeparator()]
    if labels != ["alpha", "⚡ pipe — Step 2/3: b", "Show RYOS", "Exit"]:
        PROBLEMS.append(f"tray menu {labels}")
    if tray.tooltip != traypolicy.tray_title(["alpha", "⚡ pipe — Step 2/3: b"],
                                              "RYOS test"):
        PROBLEMS.append(f"tray tooltip {tray.tooltip!r}")
    by_key = {a.data(): a for a in tray.menu.actions()}
    for key in (traypolicy.job_key(9), traypolicy.SHOW, traypolicy.EXIT):
        by_key[key].trigger()
    if picked != [("job", 9), ("show",), ("exit",)]:
        PROBLEMS.append(f"tray actions emitted {picked}")
    tray.set_jobs([])
    if tray.tooltip != "RYOS test":
        PROBLEMS.append("the tooltip kept jobs that had finished")

    # -- a window with the tray, a bridge and a real instance listener ---------------
    tmp = Path(tempfile.mkdtemp())
    slow = tmp / "slow.py"
    slow.write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    db = ScriptDB(tmp / "tray.db")
    db.create_group("G")
    db.add("slow", str(slow), "", _sys.executable, "G")

    saved: list = []
    quits: list = []
    settings = {"quick_run_enabled": False, "close_to_tray": False,
                "prompt_close_to_tray": True, "max_parallel_jobs": 4}
    win = MainWindow(REFERENCE["dark"], settings=settings,
                     save_settings=lambda s: saved.append(dict(s)))
    win.on_quit = lambda: quits.append(True)
    bridge = JobBridge(db, {"max_parallel_jobs": 4})
    win.attach_jobs(bridge)
    bridge.start()
    tray.start = lambda: None               # no real icon in the taskbar
    win.attach_tray(tray)
    win.tray_available = lambda: True       # offscreen CI has no tray
    win.load_from_db(db)
    win.show()
    app.processEvents()

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(4)
    token = secrets.token_hex(8)
    lock = SingleInstance(sock=sock, token=token)
    win.attach_instance(lock, interval_ms=20)

    # A running job reaches the tray.
    win.card_lists["G"].cards[0].run_button.click()
    if not pump_until(lambda: "slow" in tray.tooltip):
        PROBLEMS.append(f"a running job never reached the tray: {tray.tooltip!r}")

    # -- close asks; each answer does what it says ------------------------------------
    answers = {"result": "cancel", "dont_ask": False}

    def answer(dlg):
        if isinstance(dlg, CloseToTrayPromptDialog):
            dlg.result, dlg.dont_ask = answers["result"], answers["dont_ask"]
    win.run_dialog = answer
    win.close()
    app.processEvents()
    if not win.isVisible() or quits or saved:
        PROBLEMS.append("Cancel on the close prompt did something")
    answers.update(result="tray", dont_ask=False)
    win.close()
    app.processEvents()
    if win.isVisible() or not win.hidden_to_tray or quits:
        PROBLEMS.append("choosing the tray did not hide the window")
    if not saved or not saved[-1].get("close_to_tray") \
            or saved[-1].get("prompt_close_to_tray"):
        PROBLEMS.append(f"choosing the tray was not remembered: {saved[-1:]}")
    if len(bridge.registry) != 1:
        PROBLEMS.append("hiding to the tray stopped the running job")

    # -- a second launch restores it, through the real listener -----------------------
    port = sock.getsockname()[1]
    with socket.create_connection(("127.0.0.1", port), timeout=2) as c:
        c.sendall(f"{token} RESTORE\n".encode())
        reply = c.recv(16)
    if reply != b"OK\n" or not pump_until(lambda: win.isVisible()):
        PROBLEMS.append(f"a second launch did not restore the window ({reply!r})")
    if win.hidden_to_tray:
        PROBLEMS.append("restored, but still marked hidden")

    # Remembered: closing now goes straight to the tray, no prompt.
    win.run_dialog = lambda dlg: PROBLEMS.append("prompted again after 'tray'")
    win.close()
    app.processEvents()
    if win.isVisible():
        PROBLEMS.append("close did not go straight to the tray")
    tray.show_requested.emit()
    app.processEvents()

    # -- minimising goes to the tray --------------------------------------------------
    win.showMinimized()
    if not pump_until(lambda: win.hidden_to_tray and not win.isVisible(), 5):
        PROBLEMS.append("minimising did not hide to the tray")
    if not bridge.registry.all():
        PROBLEMS.append("the running job was gone before the tray could "
                        "jump to it (did a close quit the app?)")
        win.deleteLater()
        return
    job = bridge.registry.all()[0]
    tray.job_requested.emit(job.job_id)
    app.processEvents()
    if not win.isVisible() or win.output_tabs.currentWidget() is not \
            win._output_tabs.get(job.tab_key):
        PROBLEMS.append("picking a job in the tray did not show its output")

    # -- quit with a job alive asks, and only then stops everything ---------------------
    asked: list = []
    win.ask_yes_no = lambda title, q: asked.append(title) or False
    tray.exit_requested.emit()
    app.processEvents()
    if asked != ["Still Running"] or quits or not job.active_processes():
        PROBLEMS.append(f"declining quit: asked {asked}, quit {quits}")
    win.ask_yes_no = lambda title, q: True
    tray.exit_requested.emit()
    app.processEvents()
    if quits != [True] or win.isVisible():
        PROBLEMS.append("confirming quit did not quit")
    if not job.stopped:
        PROBLEMS.append("quitting left the job running")
    if tray.icon.isVisible():
        PROBLEMS.append("quitting left the tray icon up")
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            PROBLEMS.append("quitting did not release the instance listener")
    except OSError:
        pass

    print("  [ok] tray and close: menu/tooltip follow jobs, close prompt answers, "
          "remembered tray, second launch restores, minimise hides, job jump, "
          "quit asks then stops jobs, tray and listener")
    win.deleteLater()




def check_update_downloads_in_the_background(app, pump_until):
    import tempfile
    import threading
    from types import SimpleNamespace
    from unittest import mock

    from ryos import __version__, notifications, updates
    from ryos.db import ScriptDB
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    release = updates.Release("v999.0.0", "https://example.invalid/r", False, {})

    candidate = updates.Release("v999.0.0-rc2", "https://example.invalid/rc", True, {})

    def window(layout, allowed=True, offer=False):
        tmp = Path(tempfile.mkdtemp())
        db = ScriptDB(tmp / "u.db")
        db.create_group("G", base_dir=str(tmp))
        settings = {"quick_run_enabled": False, "compact_mode": layout == "compact",
                    "auto_download_update": allowed}
        seen = SimpleNamespace(fetched=[], downloads=[], finished=[], handled=[],
                               opened=[], offers=[], gate=threading.Event())

        def fetch_release(prereleases=False):
            seen.fetched.append(threading.current_thread() is threading.main_thread())
            seen.offers.append(prereleases)
            return candidate if prereleases else release

        def download_update(r):
            seen.downloads.append((r, threading.current_thread()
                                   is threading.main_thread()))
            seen.gate.wait(5)
            return updates.Outcome(True, "fake", tmp / "RYOS-windows.zip")

        win = MainWindow(REFERENCE["dark"], settings=settings,
                         fetch_release=fetch_release, download_update=download_update)
        win.open_url = seen.opened.append
        win.inform = lambda *_a: None
        win.load_from_db(db)
        if layout == "maximised":
            win.set_workspace(True)
        win.show()
        if offer:
            win.apply_settings({"offer_release_candidates": True})
        real_result = win._update_result
        win._update_result = lambda result, manual: (
            real_result(result, manual), seen.handled.append(manual))
        real_done = win._update_downloaded
        win._update_downloaded = lambda outcome: (
            seen.finished.append(threading.current_thread()
                                 is threading.main_thread()),
            real_done(outcome))
        return win, seen

    def checked_twice(win, seen):
        win.check_for_updates()
        win.check_for_updates()
        if not pump_until(lambda: len(seen.handled) == 2):
            PROBLEMS.append("background download: the checks never reported back")
        seen.gate.set()
        pump_until(lambda: seen.finished, timeout=3.0)
        for _ in range(5):
            app.processEvents()

    with mock.patch.dict(sys.modules,
                         {"ryos._build_info": SimpleNamespace(VARIANT="windows")}):
        for layout in ("normal", "compact", "maximised"):
            win, seen = window(layout)
            checked_twice(win, seen)
            where = f"background download ({layout})"
            if win.update_banner is None or not win.update_banner.isVisible():
                PROBLEMS.append(f"{where}: no visible banner")
                win.close()
                continue
            if "RYOS-windows.zip" not in win.update_label.text():
                PROBLEMS.append(f"{where}: banner said {win.update_label.text()!r}")
            if seen.fetched != [False, False]:
                PROBLEMS.append(f"{where}: fetch threads {seen.fetched}")
            if seen.offers != [False, False]:
                PROBLEMS.append(f"{where}: asked for release candidates {seen.offers}")
            if [d[1] for d in seen.downloads] != [False]:
                PROBLEMS.append(f"{where}: downloads {seen.downloads} (want one, "
                                "off the UI thread)")
            elif seen.downloads[0][0] is not release:
                PROBLEMS.append(f"{where}: downloaded the wrong release")
            if seen.finished != [True]:
                PROBLEMS.append(f"{where}: download result handled {seen.finished}")
            if win.update_staged is None or win._update_download_running:
                PROBLEMS.append(f"{where}: finished download not recorded")
            win.update_download.click()
            if seen.opened != ["https://example.invalid/r"]:
                PROBLEMS.append(f"{where}: Download opened {seen.opened}")
            win.close()

        win, seen = window("normal")
        win._settings["auto_download_update"] = False
        checked_twice(win, seen)
        if win.update_banner is None:
            PROBLEMS.append("background download off: the check showed no banner")
        if seen.downloads:
            PROBLEMS.append(f"background download off: downloaded {seen.downloads}")
        win.close()

        for layout in ("normal", "compact", "maximised"):
            win, seen = window(layout, offer=True)
            checked_twice(win, seen)
            where = f"release candidates ({layout})"
            if seen.offers != [True, True]:
                PROBLEMS.append(f"{where}: asked for release candidates {seen.offers}")
            if win.update_banner is None or not win.update_banner.isVisible():
                PROBLEMS.append(f"{where}: no visible banner")
                win.close()
                continue
            if "v999.0.0-rc2" not in win.update_label.text():
                PROBLEMS.append(f"{where}: banner said {win.update_label.text()!r}")
            if [d[1] for d in seen.downloads] != [False] \
                    or seen.downloads[0][0] is not candidate:
                PROBLEMS.append(f"{where}: downloads {seen.downloads} (want the "
                                "candidate once, off the UI thread)")
            if seen.finished != [True]:
                PROBLEMS.append(f"{where}: download result handled {seen.finished}")
            win.close()

    win, seen = window("normal")
    checked_twice(win, seen)
    if win.update_banner is None or win.update_label.text() != notifications.banner_text(
            "v999.0.0", __version__, "RYOS-portable.zip"):
        PROBLEMS.append("from source: the banner changed")
    if seen.downloads:
        PROBLEMS.append(f"from source: downloaded {seen.downloads}")
    win.close()

    import functools
    import io
    import json

    asked_urls: list = []
    api = "http://127.0.0.1:9/api/releases"
    entry = {"tag_name": "v999.0.0-rc2", "html_url": "https://example.invalid/rc",
             "prerelease": True, "assets": []}

    class _Opened(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def canned(request, timeout=None):
        asked_urls.append(request.full_url)
        body = [entry] if request.full_url == api else dict(entry, tag_name="v999.0.0")
        return _Opened(json.dumps(body).encode())
    for offer, want in ((False, api + "/latest"), (True, api)):
        asked_urls.clear()
        wired = MainWindow(
            REFERENCE["dark"],
            settings={"quick_run_enabled": False, "auto_download_update": False,
                      "offer_release_candidates": offer},
            fetch_release=functools.partial(
                updates.fetch_release, open_url=canned, api=api))
        wired.inform = lambda *_a: None
        wired.show()
        wired.check_for_updates()
        if not pump_until(lambda: wired.update_banner is not None, timeout=5.0):
            PROBLEMS.append(f"release candidates wiring (offer {offer}): no banner")
        if asked_urls and asked_urls[0] != want:
            PROBLEMS.append(f"release candidates wiring (offer {offer}): asked "
                            f"{asked_urls}, wanted {want}")
        wired.close()


def check_restart_to_update(app, pump_until=None):
    """Restart to update and Help -> Roll back, in normal, compact and
    maximised, with a fake Updater: a temporary install, the helper's spawn
    recorded instead of run, and the process probe and write probe given."""
    import os
    import queue
    import shutil
    import sqlite3
    import sys as _sys
    import tempfile
    import threading
    import time as _time
    import zipfile
    from contextlib import closing
    from types import SimpleNamespace
    from unittest import mock

    from PySide6.QtCore import QPoint

    from ryos import __version__, selfupdate, swap, updates
    from ryos.db import ScriptDB
    from ryos.qtui.jobs import JobBridge
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    if pump_until is None:
        def pump_until(predicate, timeout=20.0):
            end = _time.time() + timeout
            while _time.time() < end and not predicate():
                app.processEvents()
                _time.sleep(0.02)
            return predicate()

    old = {"RYOS.exe": b"old window", "ryos-cli.exe": b"old cli", "lib/a.pyc": b"old"}
    new = {"RYOS.exe": b"new window", "ryos-cli.exe": b"new cli!", "lib/a.pyc": b"new a"}
    release = updates.Release("v999.0.0", "https://example.invalid/r", False, {})

    made: list = []

    def window(layout, *, blockers=(), problem=None, inert=False):
        tmp = Path(tempfile.mkdtemp())
        made.append(tmp)
        install = tmp / "apps" / "RYOS"
        for name, body in old.items():
            (install / name).parent.mkdir(parents=True, exist_ok=True)
            (install / name).write_bytes(body)
        zip_path = tmp / "RYOS-windows.zip"
        with zipfile.ZipFile(zip_path, "w") as z:
            for name, body in new.items():
                z.writestr(name, body)
        slow = tmp / "slow.py"
        slow.write_text("import time\ntime.sleep(1.5)\n", encoding="utf-8")
        db = ScriptDB(tmp / "u.db")
        db.create_group("G", base_dir=str(tmp))
        sid = db.add("slow", str(slow), "", _sys.executable, "G")
        seen = SimpleNamespace(spawned=[], quits=[], asked=[], told=[], opened=[],
                               answers=[], released=[], install=install, zip=zip_path,
                               db=db, sid=sid, slow=slow, gate=threading.Event())
        seen.gate.set()

        def staged(tag):
            seen.gate.wait(10)
            return zip_path if tag == "v999.0.0" else None
        updater = selfupdate.Updater(
            install=install, which="windows",
            running_from=lambda _f: list(blockers), write_problem=lambda _i: problem,
            staged=staged,
            spawn=lambda argv, cwd: seen.spawned.append(list(argv)),
            effects=swap.Effects(wait_for_exit=lambda p, t: True,
                                 spawn=lambda a, c: None, sleep=lambda s: None))
        settings = {"quick_run_enabled": False, "compact_mode": layout == "compact"}
        win = MainWindow(REFERENCE["dark"], settings=settings,
                         fetch_release=lambda prereleases=False: release,
                         download_update=lambda r: updates.Outcome(True, "fake", zip_path),
                         updater=None if inert else updater)
        win.on_quit = lambda: seen.quits.append(True)
        win.open_url = seen.opened.append
        win.inform = lambda title, text: seen.told.append(text)
        win.warn = lambda title, text: seen.told.append(text)

        def ask(title, question):
            seen.asked.append(question)
            return seen.answers.pop(0) if seen.answers else True
        win.ask_yes_no = ask
        bridge = JobBridge(db, {"max_parallel_jobs": 4})
        win.attach_jobs(bridge)
        bridge.start()
        win.load_from_db(db)
        if layout == "maximised":
            win.set_workspace(True)
        win.show()
        win.attach_instance(SimpleNamespace(signals=queue.Queue(),
                                            release=lambda: seen.released.append(True)),
                            interval_ms=50)
        app.processEvents()
        return win, seen, bridge

    def ready(win, where):
        win.check_for_updates()
        if not pump_until(lambda: win._update_state == "ready", 10):
            PROBLEMS.append(f"{where}: a finished download never showed Ready "
                            f"(state {win._update_state})")
            return False
        return True

    def visible_and_whole(win, where, *widgets):
        for _ in range(5):
            app.processEvents()
        bar = win.update_banner.mapTo(win, QPoint(0, 0))
        for w in widgets:
            if not w.isVisible():
                PROBLEMS.append(f"{where}: {w.text()!r} is not visible")
            elif w.width() < w.sizeHint().width() or \
                    w.mapTo(win, QPoint(w.width(), 0)).x() > win.width():
                PROBLEMS.append(f"{where}: {w.text()!r} is clipped ({w.width()} of "
                                f"{w.sizeHint().width()} wide, right edge at "
                                f"{w.mapTo(win, QPoint(w.width(), 0)).x()} of {win.width()})")
        if bar.x() < 0 or win.update_banner.width() > win.width():
            PROBLEMS.append(f"{where}: the banner does not fit the window")

    def done(win, bridge):
        bridge.stop()
        _close_window(app, win)

    with mock.patch.dict(sys.modules,
                         {"ryos._build_info": SimpleNamespace(VARIANT="windows")}):
        for layout in ("normal", "compact", "maximised"):
            where = f"restart to update ({layout})"

            win, seen, bridge = window(layout)
            if ready(win, where):
                want = selfupdate.ready_text("v999.0.0", __version__)
                if win.update_label.text() != want:
                    PROBLEMS.append(f"{where}: Ready said {win.update_label.text()!r}")
                if win.update_restart.text() != selfupdate.RESTART_LABEL \
                        or win.update_later.text() != selfupdate.LATER_LABEL:
                    PROBLEMS.append(f"{where}: Ready buttons "
                                    f"{win.update_restart.text()!r}/{win.update_later.text()!r}")
                if win.update_download.isVisible():
                    PROBLEMS.append(f"{where}: Ready still shows Download")
                visible_and_whole(win, where, win.update_restart, win.update_later)
                win.update_later.click()
                app.processEvents()
                if win.update_banner is not None:
                    PROBLEMS.append(f"{where}: Later did not hide the banner")
                win.check_for_updates()
                pump_until(lambda: win.update_banner is not None, 5)
                for _ in range(10):
                    app.processEvents()
                if win._update_state == "ready":
                    PROBLEMS.append(f"{where}: Ready came back after Later")
            done(win, bridge)

            win, seen, bridge = window(layout)
            if ready(win, where):
                seen.gate.clear()
                win.update_restart.click()
                app.processEvents()
                if win._update_state != "staging" or win.update_label.text() !=                         selfupdate.staging_text("v999.0.0"):
                    PROBLEMS.append(f"{where}: not staging: {win._update_state} "
                                    f"{win.update_label.text()!r}")
                if win.update_restart.isEnabled() or win.update_later.isEnabled()                         or win.update_close.isVisible():
                    PROBLEMS.append(f"{where}: staging leaves Restart, Later or the "
                                    "close button usable")
                if seen.asked or seen.spawned:
                    PROBLEMS.append(f"{where}: staging asked {seen.asked} or spawned "
                                    f"{seen.spawned} before the helper was ready")
                seen.gate.set()
                if not pump_until(lambda: seen.quits, 10) or len(seen.spawned) != 1:
                    PROBLEMS.append(f"{where}: after staging spawned {seen.spawned}, "
                                    f"quit {seen.quits}")
            done(win, bridge)

            win, seen, bridge = window(layout)
            if ready(win, where):
                bridge.run_script(seen.sid, "slow", str(seen.slow), "", _sys.executable)
                pump_until(lambda: len(bridge.registry) == 1, 5)
                win.update_restart.click()
                app.processEvents()
                if not seen.asked or "1 run is going" not in seen.asked[0]:
                    PROBLEMS.append(f"{where}: with a run going it asked {seen.asked}")
                if win._update_state != "waiting" or win.update_label.text() != \
                        selfupdate.waiting_text(1):
                    PROBLEMS.append(f"{where}: not waiting: {win.update_label.text()!r}")
                elif not win.update_later.isVisible() or \
                        win.update_later.text() != selfupdate.CANCEL_LABEL:
                    PROBLEMS.append(f"{where}: waiting has no Cancel")
                else:
                    win.update_later.click()
                    app.processEvents()
                    if win._update_state != "ready" or win.update_label.text() !=                             selfupdate.ready_text("v999.0.0", __version__):
                        PROBLEMS.append(f"{where}: Cancel while waiting left "
                                        f"{win._update_state}")
                    win.update_restart.click()
                    app.processEvents()
                    if win._update_state != "waiting":
                        PROBLEMS.append(f"{where}: waiting again after Cancel: "
                                        f"{win._update_state}")
                if seen.spawned:
                    PROBLEMS.append(f"{where}: spawned the helper while a run was going")
                if not pump_until(lambda: seen.quits, 20):
                    PROBLEMS.append(f"{where}: never restarted once the run finished")
                elif len(seen.spawned) != 1:
                    PROBLEMS.append(f"{where}: spawned {seen.spawned}")
                else:
                    argv = seen.spawned[0]
                    if argv[argv.index("--wait-pid") + 1] != str(os.getpid()) \
                            or "--restart" not in argv \
                            or argv[argv.index("--version") + 1] != "v999.0.0":
                        PROBLEMS.append(f"{where}: helper line {argv}")
                if len(seen.asked) != 2:
                    PROBLEMS.append(f"{where}: asked other than once per click, or again "
                                    f"after the run: {seen.asked}")
                if seen.quits != [True] or seen.released != [True] or win.isVisible():
                    PROBLEMS.append(f"{where}: shut down {seen.quits}, instance "
                                    f"released {seen.released}")
            done(win, bridge)

            win, seen, bridge = window(layout, blockers=[selfupdate.Process(31337,
                                                                            "ryos-cli.exe")])
            if ready(win, where):
                win.update_restart.click()
                app.processEvents()
                if not seen.asked or "ryos-cli.exe (process 31337)" not in seen.asked[0] \
                        or "next time RYOS starts" not in seen.asked[0]:
                    PROBLEMS.append(f"{where}: blocked asked {seen.asked}")
                if selfupdate.pending_at_start(seen.install) != "v999.0.0":
                    PROBLEMS.append(f"{where}: yes did not ask for the next start")
                if win.update_label.text() != selfupdate.at_start_text("v999.0.0") \
                        or not win.update_restart.isVisible():
                    PROBLEMS.append(f"{where}: at-next-start banner "
                                    f"{win.update_label.text()!r}")
                if seen.spawned or seen.quits:
                    PROBLEMS.append(f"{where}: blocked, yet it went ahead")
            done(win, bridge)

            problem = "RYOS cannot write in C:\\Program Files (Access is denied)."
            win, seen, bridge = window(layout, problem=problem)
            if ready(win, where):
                win.update_restart.click()
                app.processEvents()
                if not any(problem in t for t in seen.told):
                    PROBLEMS.append(f"{where}: not writable told {seen.told}")
                if seen.opened != ["https://example.invalid/r"]:
                    PROBLEMS.append(f"{where}: not writable opened {seen.opened}")
                if win._update_state != "available" or not win.update_download.isVisible():
                    PROBLEMS.append(f"{where}: not writable left state {win._update_state}")
                if seen.spawned:
                    PROBLEMS.append(f"{where}: not writable spawned {seen.spawned}")
            done(win, bridge)

            win, seen, bridge = window(layout, inert=True)
            win.help_menu.aboutToShow.emit()
            if win.rollback_action.isEnabled() or \
                    win.rollback_action.text() != selfupdate.rollback_label(None):
                PROBLEMS.append(f"{where}: inert Roll back is {win.rollback_action.text()!r}, "
                                f"enabled {win.rollback_action.isEnabled()}")
            win.check_for_updates()
            pump_until(lambda: win.update_banner is not None, 5)
            for _ in range(10):
                app.processEvents()
            if win._update_state != "available" or not win.update_download.isVisible():
                PROBLEMS.append(f"{where}: an inert updater left Available "
                                f"({win._update_state})")
            done(win, bridge)

            win, seen, bridge = window(layout)
            win.help_menu.aboutToShow.emit()
            if win.rollback_action.isEnabled():
                PROBLEMS.append(f"{where}: Roll back enabled with nothing to roll back to")
            result = swap.apply_update(seen.install, seen.zip, version="v999.0.0",
                                       from_version="1.0.0", which="windows",
                                       effects=win.updater.effects, from_compatible=1)
            if result.code != swap.DONE:
                PROBLEMS.append(f"{where}: could not set up a previous build: "
                                f"{result.message}")
            with closing(sqlite3.connect(seen.db.db_path)) as conn:
                conn.execute("UPDATE meta SET value='2' WHERE key='compatible_from'")
                conn.commit()
            win.help_menu.aboutToShow.emit()
            if not win.rollback_action.isEnabled() or \
                    win.rollback_action.text() != "Roll back to RYOS 1.0.0\u2026":
                PROBLEMS.append(f"{where}: Roll back is {win.rollback_action.text()!r}, "
                                f"enabled {win.rollback_action.isEnabled()}")
            seen.answers.append(False)
            win.rollback_action.trigger()
            app.processEvents()
            if not seen.asked or "layout 2" not in seen.asked[0] \
                    or "Roll back RYOS to 1.0.0? RYOS restarts." not in seen.asked[0]:
                PROBLEMS.append(f"{where}: the rollback warning asked {seen.asked}")
            if seen.spawned:
                PROBLEMS.append(f"{where}: No to the warning still rolled back")
            win.rollback_action.trigger()
            if not pump_until(lambda: seen.quits, 10) or len(seen.spawned) != 1 \
                    or "--rollback" not in seen.spawned[0]:
                PROBLEMS.append(f"{where}: rolling back spawned {seen.spawned}")
            done(win, bridge)

    for folder in made:
        shutil.rmtree(folder, ignore_errors=True)
    print("  [ok] restart to update: Ready, Later, Staging, wait for runs (Cancel, again) then restart, "
          "blocked asks for the next start, not writable opens the page, "
          "Help -> Roll back with its warning, in normal, compact and maximised")


def check_updates_and_notify(app):
    """The update banner and notices, and job-finished toasts.

    The fetch and the toast are injected: the real ones call GitHub and pop a
    Windows toast. What is checked is everything around them -- that the
    fetch runs off the UI thread, and what each result shows.
    """
    import sys as _sys
    import tempfile
    import threading
    import time as _time

    from ryos import __version__, buildinfo, notifications
    from ryos.db import ScriptDB
    from ryos.qtui.jobs import JobBridge
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    def pump_until(predicate, timeout=10.0):
        end = _time.time() + timeout
        while _time.time() < end and not predicate():
            app.processEvents()
            _time.sleep(0.02)
        return predicate()

    reply = {"value": ("v999.0.0", "https://example.invalid/r")}
    threads: list = []

    offers: list = []

    def fetch(prereleases=False):
        threads.append(threading.current_thread() is threading.main_thread())
        offers.append(prereleases)
        return reply["value"]

    toasts: list = []
    settings = {"quick_run_enabled": False, "notify_on_complete": True}
    bare_downloads: list = []
    win = MainWindow(REFERENCE["dark"], settings=settings, fetch_release=fetch,
                     download_update=bare_downloads.append,
                     notifier=lambda title, body: toasts.append(title))
    told: list = []
    win.inform = lambda title, text: told.append(title)
    opened: list = []
    win.open_url = opened.append
    win.show()

    # -- a newer release: a banner, once, that opens the release page ---------------
    win.check_for_updates()
    if not pump_until(lambda: win.update_banner is not None):
        PROBLEMS.append("a newer release never showed the banner")
        return
    if threads != [False]:
        PROBLEMS.append("the update fetch ran on the UI thread")
    if offers != [False]:
        PROBLEMS.append(f"the update fetch asked for release candidates: {offers}")
    if win.update_label.text() != notifications.banner_text(
            "v999.0.0", __version__, buildinfo.download_name()):
        PROBLEMS.append(f"banner said {win.update_label.text()!r}")
    win.update_download.click()
    if opened != ["https://example.invalid/r"]:
        PROBLEMS.append(f"Download opened {opened}")
    banner = win.update_banner
    # Wait for the result to be handled, not just for the fetch to start: on
    # a slow runner it arrived after the dismissal below and re-showed the
    # banner (seen on CI).
    handled: list = []
    real_result = win._update_result
    win._update_result = lambda result, manual: (real_result(result, manual),
                                                 handled.append(manual))
    win.check_for_updates(manual=True)
    if not pump_until(lambda: handled):
        PROBLEMS.append("the second update check never reported back")
    app.processEvents()
    if win.update_banner is not banner or told:
        PROBLEMS.append("a second check added a second banner, or a notice")
    win.dismiss_update_banner()
    app.processEvents()
    if win.update_banner is not None:
        PROBLEMS.append("✕ did not dismiss the banner")

    # -- manual checks say when there is nothing, automatic ones stay quiet ---------
    reply["value"] = (f"v{__version__}", "https://example.invalid/r")
    win.update_action.trigger()
    pump_until(lambda: told)
    if told != ["Up to date"] or win.update_banner is not None:
        PROBLEMS.append(f"current version, manual: told {told}")
    told.clear()
    reply["value"] = None
    win.check_for_updates(manual=True)
    pump_until(lambda: told)
    if told != [notifications.UNREACHABLE_NOTICE[0]]:
        PROBLEMS.append(f"unreachable, manual: told {told}")
    told.clear()
    before = len(handled)
    win.check_for_updates()
    if not pump_until(lambda: len(handled) > before):
        PROBLEMS.append("the automatic update check never reported back")
    app.processEvents()
    if told:
        PROBLEMS.append("an automatic check that failed said something")
    if bare_downloads:
        PROBLEMS.append(f"a bare (tag, url) check downloaded {bare_downloads}")

    check_update_downloads_in_the_background(app, pump_until)

    # -- a finished job toasts, unless the setting is off ----------------------------
    tmp = Path(tempfile.mkdtemp())
    quick = tmp / "q.py"
    quick.write_text("print('done')\n", encoding="utf-8")
    db = ScriptDB(tmp / "notify.db")
    db.create_group("G")
    sid = db.add("q", str(quick), "", _sys.executable, "G")
    bridge = JobBridge(db, {"max_parallel_jobs": 4})
    win.attach_jobs(bridge)
    bridge.start()
    bridge.run_script(sid, "q", str(quick), "", _sys.executable)
    if not pump_until(lambda: toasts, 20):
        PROBLEMS.append("a finished job sent no notification")
    toasts.clear()
    win._settings["notify_on_complete"] = False
    bridge.run_script(sid, "q", str(quick), "", _sys.executable)
    pump_until(lambda: len(bridge.registry) == 0, 20)
    app.processEvents()
    if toasts:
        PROBLEMS.append("notify_on_complete off still sent a notification")
    bridge.stop()

    print("  [ok] updates and notify: fetch off the UI thread, one banner that "
          "opens the release, manual up-to-date / unreachable notices, quiet "
          "automatic failure, job toasts follow the setting")
    win.hide()
    win.deleteLater()




def check_window_placement(app):
    """Where the window opens, snaps, is remembered, and restores to.

    A made-up two-monitor desktop is injected, so the numbers are the same on
    any machine. It sits on the smoke screen (`SMOKE_ORIGIN`) so the windows
    stay off the screen someone is using: A is 760x800 at the origin, B is
    760x800 beside it.
    """
    from PySide6.QtCore import Qt

    from ryos.qtui.dialogs import OptionsDialog
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    ox, oy = SMOKE_ORIGIN
    A, B = (ox, oy, 760, 800), (ox + 760, oy, 760, 800)

    def area_at(x, y):
        return A if x < ox + 760 else B

    def window(settings, cursor=B, **kw):
        base = {"quick_run_enabled": False, "window_width": 540,
                "window_height": 640, "open_on_cursor_monitor": True,
                "remember_window_geometry": True}
        base.update(settings)
        saved: list = []
        win = MainWindow(REFERENCE["dark"], settings=base,
                         save_settings=lambda s: saved.append(dict(s)))
        win.cursor_area = lambda: cursor
        win.area_at = area_at
        win.show()
        app.processEvents()
        win.apply_placement(**kw)
        # Wait out the DPI guard: if the window was born on a differently
        # scaled screen, Windows' own correction lands a few ms after
        # placement and the guard puts the geometry back after that.
        import time as _time
        end = _time.time() + MainWindow.GEOMETRY_GUARD_S + 0.2
        while _time.time() < end:
            app.processEvents()
            _time.sleep(0.01)
        return win, saved

    def at(win):
        return (win.x(), win.y(), win.width(), win.height())

    # Saved on A, cursor on B: same offset, moved to B.
    saved_on_a = f"540x640+{ox + 100}+{oy + 50}"
    win, _ = window({"window_geometry": saved_on_a})
    if at(win) != (ox + 860, oy + 50, 540, 640):
        # Seen intermittently (2026-09-24): every placement off by x-1, y-8,
        # w+2, h+8 in one run, clean in the next, never in isolation. The
        # detail below is so the next occurrence says why.
        PROBLEMS.append(f"saved geometry moved to the cursor monitor at {at(win)} "
                        f"(frame {win.frameGeometry().getRect()}, "
                        f"client {win.geometry().getRect()}, "
                        f"screen {win.screen().name()} @ {win.devicePixelRatioF()}, "
                        f"margins {win.windowHandle().frameMargins()}, "
                        f"active {win.isActiveWindow()})")
    win.deleteLater()

    # A login launch restores exactly where it was, whatever the cursor.
    win, _ = window({"window_geometry": saved_on_a}, launched_at_startup=True)
    if at(win) != (ox + 100, oy + 50, 540, 640):
        PROBLEMS.append(f"a login launch opened at {at(win)}")
    win.deleteLater()

    # Nothing saved: centred on the cursor's monitor.
    win, _ = window({"remember_window_geometry": False,
                     "window_geometry": saved_on_a})
    if at(win) != (ox + 870, oy + 80, 540, 640):
        PROBLEMS.append(f"centring on the cursor monitor gave {at(win)}")
    win.deleteLater()

    # Snap to a corner of the cursor's monitor, and always on top.
    win, saved = window({"snap_corner": "bottom-right", "always_on_top": True})
    if (win.x(), win.y()) != (ox + 970, oy + 150):
        PROBLEMS.append(f"bottom-right snap on B gave {(win.x(), win.y())}")
    if not win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint or not win.isVisible():
        PROBLEMS.append("always-on-top was not applied, or hid the window")
    win.deleteLater()

    # -- remembered on quit, even from the tray --------------------------------------
    win, saved = window({})
    win.move(ox + 200, oy + 60)
    app.processEvents()
    win.hide_to_tray()
    win.quit_app()
    if not saved or saved[-1].get("window_geometry") != f"540x640+{ox + 200}+{oy + 60}":
        PROBLEMS.append(f"quitting from the tray saved "
                        f"{saved[-1].get('window_geometry') if saved else None!r}")

    # -- a second launch restores onto the cursor's monitor ---------------------------
    win, _ = window({"window_geometry": saved_on_a}, cursor=A)
    win.cursor_area = lambda: B
    win.hide_to_tray()
    win.restore_from_tray(follow_cursor=True)
    app.processEvents()
    if (win.x(), win.y()) != (ox + 860, oy + 50) or not win.isVisible():
        PROBLEMS.append(f"restoring to the cursor monitor gave {at(win)}")
    win.deleteLater()

    # -- Advanced options opens, and saving applies to the window ---------------------
    win, saved = window({})
    dialogs: list = []
    win.run_dialog = dialogs.append
    win.options_action.trigger()
    if len(dialogs) != 1 or not isinstance(dialogs[0], OptionsDialog):
        PROBLEMS.append("Options > Advanced options did not open the dialog")
    else:
        win.apply_settings({"window_width": 600, "always_on_top": True,
                            "snap_corner": "top-left"})
        app.processEvents()
        if win.width() != 600 or (win.x(), win.y()) != (ox + 770, oy + 10):
            PROBLEMS.append(f"applied options left the window at {at(win)}")
        if not win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint:
            PROBLEMS.append("applied options did not set always-on-top")
        if not saved or saved[-1].get("window_width") != 600:
            PROBLEMS.append("applied options were not saved")
        # Compact cards take effect on the rebuilt card list.
        import tempfile
        from ryos.db import ScriptDB
        db = ScriptDB(Path(tempfile.mkdtemp()) / "opts.db")
        db.create_group("G")
        db.add("s", "/x/s.py", "", "", "G")
        win.load_from_db(db)
        path_shown = hasattr(win.card_lists["G"].cards[0], "path_label")
        win.apply_settings({"compact_mode": True})
        for _ in range(3):
            app.processEvents()
        if not path_shown or hasattr(win.card_lists["G"].cards[0], "path_label"):
            PROBLEMS.append("turning on compact cards did not rebuild them")
    win.deleteLater()

    print("  [ok] window placement: moved to the cursor monitor, login restores "
          "in place, centred, corner snap, on top, remembered from the tray, "
          "restore follows the cursor, options apply")




def check_sections_and_favorites(app):
    """Favorites / Pipelines / Scripts sections, on a real database.

    A favourite shows twice, as in Tk: in Favorites and in its own section.
    Moving or dropping a favourite in Favorites moves it among favourites.
    """
    import sys as _sys
    import tempfile

    from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt
    from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent

    from ryos import cardmenu, sections
    from ryos.db import ScriptDB
    from ryos.qtui.dragdrop import MIME, CardPayload
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    tmp = Path(tempfile.mkdtemp())
    db = ScriptDB(tmp / "fav.db")
    db.create_group("G")
    db.create_group("H")
    ids = {n: db.add(n, str(tmp / f"{n}.py"), "", _sys.executable, "G")
           for n in ("alpha", "bravo", "charlie", "delta")}
    db.set_favorite_script(ids["bravo"], True)
    db.set_favorite_script(ids["delta"], True)
    p1 = db.create_pipeline("pipe-one", "G")
    db.create_pipeline("pipe-two", "G")
    db.set_favorite_pipeline(p1, True)

    win = MainWindow(REFERENCE["dark"], settings={"quick_run_enabled": False})
    win.resize(700, 900)
    shown_menus: list = []
    win.popup = lambda menu, pos: shown_menus.append(menu)
    win.show()
    win.load_from_db(db)
    win.show_group("G")
    app.processEvents()

    def settle():
        for _ in range(3):
            app.processEvents()

    def names(key, group="G"):
        return [c._name for c in win.card_lists[group].section(key).cards]

    def order():
        return [r[1] for r in db.list_all() if r[8] == "G"]

    # -- what each section holds ----------------------------------------------------
    if names(sections.FAVORITES) != ["pipe-one", "bravo", "delta"]:
        PROBLEMS.append(f"Favorites held {names(sections.FAVORITES)}")
    if names(sections.PIPELINES) != ["pipe-one", "pipe-two"]:
        PROBLEMS.append(f"Pipelines held {names(sections.PIPELINES)}")
    if names(sections.SCRIPTS) != ["alpha", "bravo", "charlie", "delta"]:
        PROBLEMS.append(f"Scripts held {names(sections.SCRIPTS)}")
    page = win.card_lists["G"]
    headers = [page.sections[k].header.text() for k in sections.ORDER]
    if headers != [sections.header_text(k, False) for k in sections.ORDER]:
        PROBLEMS.append(f"section headers {headers}")
    empty_h = win.card_lists["H"].sections[sections.FAVORITES]
    if empty_h.empty.isHidden() or not empty_h.cards.isHidden():
        PROBLEMS.append("an empty section did not say so")

    # -- collapsing survives a reload, and is per group -------------------------------
    page.sections[sections.SCRIPTS].header.click()
    if not page.section(sections.SCRIPTS).isHidden():
        PROBLEMS.append("clicking the Scripts header did not collapse it")
    win.reload()
    settle()
    page = win.card_lists["G"]
    if not page.section(sections.SCRIPTS).isHidden() \
            or not page.sections[sections.SCRIPTS].header.text().startswith(
                sections.COLLAPSED_MARK):
        PROBLEMS.append("a collapsed section opened again on reload")
    if win.card_lists["H"].sections[sections.SCRIPTS].empty.isHidden():
        PROBLEMS.append("collapsing in one group collapsed another")
    page.sections[sections.SCRIPTS].header.click()
    if page.section(sections.SCRIPTS).isHidden():
        PROBLEMS.append("clicking again did not expand it")

    # -- a move from the menu moves among the section it was shown in ----------------
    def menu_pick(section, name, key):
        card = next(c for c in win.card_lists["G"].section(section).cards
                    if c._name == name)
        shown_menus.clear()
        from PySide6.QtGui import QContextMenuEvent
        app.sendEvent(card, QContextMenuEvent(QContextMenuEvent.Reason.Mouse,
                                              QPoint(20, 10),
                                              card.mapToGlobal(QPoint(20, 10))))
        from ryos.qtui.menus import actions_by_key
        acts = actions_by_key(shown_menus[-1])
        return acts, key

    acts, key = menu_pick(sections.FAVORITES, "bravo", cardmenu.MOVE_DOWN)
    if acts[cardmenu.MOVE_UP].isEnabled():
        PROBLEMS.append("the first favourite script offered Move Up")
    acts[key].trigger()
    settle()
    if order() != ["alpha", "delta", "charlie", "bravo"]:
        PROBLEMS.append(f"Move Down in Favorites gave {order()} "
                        "(it should swap with the next favourite)")
    acts, key = menu_pick(sections.SCRIPTS, "charlie", cardmenu.MOVE_UP)
    acts[key].trigger()
    settle()
    if order() != ["alpha", "charlie", "delta", "bravo"]:
        PROBLEMS.append(f"Move Up in Scripts gave {order()}")

    # -- dropping in Favorites reorders the shared script order ------------------------
    fav = win.card_lists["G"].section(sections.FAVORITES)
    target = next(c for c in fav.cards if c._name == "delta")
    mime = QMimeData()
    mime.setData(MIME, CardPayload("script", ids["bravo"], "G").encode())
    pos = QPoint(10, target.geometry().y() + 2)
    args = (Qt.DropAction.MoveAction, mime, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier)
    app.sendEvent(fav, QDragEnterEvent(pos, *args))
    app.sendEvent(fav, QDragMoveEvent(pos, *args))
    app.sendEvent(fav, QDropEvent(QPointF(pos), *args))
    settle()
    if order().index("bravo") > order().index("delta"):
        PROBLEMS.append(f"dropping bravo above delta in Favorites gave {order()}")

    # -- the star takes it out of Favorites ---------------------------------------------
    star = next(c for c in win.card_lists["G"].section(sections.SCRIPTS).cards
                if c._name == "delta")
    star.fav_button.click()
    settle()
    if names(sections.FAVORITES) != ["pipe-one", "bravo"]:
        PROBLEMS.append(f"unstarring left Favorites as {names(sections.FAVORITES)}")

    # -- search counts items, and shows a favourite in both places ----------------------
    win.search_box.setText("bravo")
    app.processEvents()
    both = [c for c in win._cards if c._name == "bravo"]
    others = [c for c in win._cards if c._name != "bravo"]
    # Favorites and Scripts, on G's tab and again on All: four cards, one item.
    if win.search_hint.text() != "1 of 6" or len(both) != 4 \
            or any(c.isHidden() for c in both) or not all(c.isHidden() for c in others):
        PROBLEMS.append(f"search: hint {win.search_hint.text()!r}, "
                        f"{len(both)} bravo cards")
    win.search_box.clear()

    # -- select mode ticks the group's scripts and pipelines, not the favourite copies --
    win.set_select_mode(True)
    if len(win.selectable_cards()) != 6:
        PROBLEMS.append(f"select mode offered {len(win.selectable_cards())} cards")
    if any(c.checkbox.isVisible() for c in win.card_lists["G"].favorite_cards):
        PROBLEMS.append("a favourite copy showed a select box")
    win.set_select_mode(False)

    print("  [ok] sections: Favorites / Pipelines / Scripts filled and ordered, "
          "empty text, collapse per group kept across reload, moves and drops "
          "among favourites, star, search counts items, select skips copies")
    win.hide()
    win.deleteLater()




def check_theme_editor_and_appearance(app):
    """The theme editor, and Options > Appearance applying live.

    Everything is written to a throwaway themes folder, never the user's.
    """
    import tempfile

    from ryos.qtui.appearance import AppearanceDialog
    from ryos.qtui.shell import MainWindow
    from ryos.qtui.theme_editor import ThemeEditorDialog
    from ryos.themes import (ADVANCED_KEYS, SEEDS, build_palette,
                             load_user_themes, palette_for)
    from ryos.themes import REFERENCE

    # -- the editor on its own ---------------------------------------------------------
    saved: list = []
    ed = ThemeEditorDialog(seed=SEEDS["dark"], taken_names={"Light", "Dark"},
                           on_save=lambda name, seed: saved.append((name, seed)))
    warned: list = []
    ed.warn = lambda title, text: warned.append(text)
    if ed.save() or "name" not in (warned[-1:] or [""])[0]:
        PROBLEMS.append("the editor saved a theme with no name")
    ed.name_edit.setText("dark")
    if ed.save() or "already exists" not in warned[-1]:
        PROBLEMS.append("the editor took a built-in theme's name (any case)")
    ed.ask_color = lambda current, title: "#FF00AA"
    ed.choose("accent")
    if ed.seed["accent"] != "#ff00aa" or "#ff00aa" not in ed.swatches["accent"].styleSheet():
        PROBLEMS.append("choosing the accent did not take")
    want = build_palette(ed.seed)["btn_mod_bg"]
    if want not in ed.p_mod.styleSheet():
        PROBLEMS.append("the preview did not follow the new accent")
    adv = ADVANCED_KEYS[0][0]
    ed.ask_color = lambda current, title: "#123456"
    ed.choose(adv, advanced=True)
    if ed.seed.get(adv) != "#123456" or not ed.adv_resets[adv].isEnabled():
        PROBLEMS.append("an advanced override was not set")
    ed.reset(adv)
    if adv in ed.seed or ed.adv_resets[adv].isEnabled():
        PROBLEMS.append("↺ did not reset an advanced colour to auto")
    light = next(b for b in ed.mode_buttons.buttons() if b.property("mode") == "light")
    light.click()
    if ed.seed["mode"] != "light":
        PROBLEMS.append("the Base radio did not change the mode")
    ed.ask_color = lambda current, title: ed.seed["bg"]
    ed.choose("text")                       # text the same as the background
    if not ed.warnings.text():
        PROBLEMS.append("unreadable text raised no contrast warning")
    ed.ask_color = lambda current, title: "#111111"
    ed.choose("text")
    ed.name_edit.setText("  Mine  ")
    if not ed.save() or saved[-1][0] != "Mine":
        PROBLEMS.append(f"a valid theme did not save: {warned[-1:]}")

    # -- Appearance through the shell --------------------------------------------------
    tmp = Path(tempfile.mkdtemp())
    stored: list = []
    win = MainWindow(REFERENCE["light"],
                     settings={"quick_run_enabled": False, "theme": "light",
                               "themes_dir": str(tmp)},
                     save_settings=lambda s: stored.append(dict(s)))
    dialogs: list = []
    win.run_dialog = dialogs.append
    win.appearance_action.trigger()
    dlg = dialogs[-1] if dialogs and isinstance(dialogs[-1], AppearanceDialog) else None
    if dlg is None:
        PROBLEMS.append("Options > Appearance did not open the dialog")
        return
    original_bg = win._palette["bg"]

    dlg.theme_combo.setCurrentIndex(1)            # Dark
    if dlg.theme != "dark" or win._palette["bg"] != palette_for("dark", None, {})["bg"]:
        PROBLEMS.append("picking Dark did not preview it live")
    if stored:
        PROBLEMS.append("a live preview saved settings")
    dlg.ask_color = lambda current: "#22AA55"
    dlg.pick_accent()
    if win._palette["accent"] != "#22aa55":
        PROBLEMS.append("the accent did not preview live")

    def fill(editor):
        editor.name_edit.setText("Mine")
        editor.save()
    dlg.run_editor = fill
    dlg.create_theme()
    if "Mine" not in load_user_themes(tmp) or dlg.theme != "Mine":
        PROBLEMS.append("Create did not write and select the theme")
    if not (dlg.edit_button.isEnabled() and dlg.delete_button.isEnabled()):
        PROBLEMS.append("Edit/Delete stayed off for a custom theme")
    if win._palette["bg"] != palette_for("Mine", "#22aa55", win.custom_themes())["bg"]:
        PROBLEMS.append("the new custom theme was not applied")

    def rename(editor):
        editor.name_edit.setText("Renamed")
        editor.save()
    dlg.run_editor = rename
    dlg.edit_theme()
    if set(load_user_themes(tmp)) != {"Renamed"}:
        PROBLEMS.append(f"renaming left {set(load_user_themes(tmp))}")

    out = tmp / "shared.json"
    dlg.ask_save_path = lambda initial: str(out)
    dlg.export_theme()
    dlg.ask_open_path = lambda: str(out)
    dlg.import_theme()
    if set(load_user_themes(tmp)) != {"Renamed", "Renamed (2)"}:
        PROBLEMS.append(f"import did not add a second copy: {set(load_user_themes(tmp))}")

    dlg.ask_yes_no = lambda title, text: True
    dlg.delete_theme()
    if "Renamed (2)" in load_user_themes(tmp) or dlg.theme != "light":
        PROBLEMS.append("Delete did not remove the theme and fall back to Light")

    # Cancel puts back the look the dialog opened with, and saves nothing.
    dlg.select_theme("dark")
    dlg.reject()
    if win._palette["bg"] != original_bg or win._settings["theme"] != "light" \
            or win._settings.get("accent_color") or stored:
        PROBLEMS.append("Cancel did not restore the original appearance")

    # Save keeps it, and stores it.
    win.appearance_action.trigger()
    dlg = dialogs[-1]
    dlg.select_theme("dark")
    dlg.save()
    if win._settings["theme"] != "dark" or not stored or stored[-1]["theme"] != "dark":
        PROBLEMS.append("Save did not keep and store the theme")

    print("  [ok] theme editor and appearance: name rules, colours, advanced "
          "override/reset, mode, contrast warning, live preview, create/rename/"
          "export/import/delete, Cancel restores, Save stores")
    win.deleteLater()




def check_all_tab(app):
    """The All tab: every group on one page, and never mistaken for a group."""
    import sys as _sys
    import tempfile

    from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt
    from PySide6.QtGui import (QContextMenuEvent, QDragEnterEvent,
                               QDragMoveEvent, QDropEvent)
    from PySide6.QtWidgets import QLabel

    from ryos import sections
    from ryos.db import ScriptDB
    from ryos.qtui.dragdrop import MIME, CardPayload
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    def settle():
        for _ in range(3):
            app.processEvents()

    def make(settings=None, groups=("A", "B"), loose=True):
        tmp = Path(tempfile.mkdtemp())
        db = ScriptDB(tmp / "all.db")
        ids = {}
        for g in groups:
            db.create_group(g)
            for n in ("1", "2"):
                ids[f"{g}{n}"] = db.add(f"{g}{n}", str(tmp / f"{g}{n}.py"), "",
                                        _sys.executable, g)
        if loose:
            ids["loose"] = db.add("loose", str(tmp / "l.py"), "", _sys.executable, "")
        saved: list = []
        win = MainWindow(REFERENCE["dark"],
                         settings={"quick_run_enabled": False, **(settings or {})},
                         save_settings=lambda s: saved.append(dict(s)))
        win.resize(700, 900)
        win.show()
        win.load_from_db(db)
        settle()
        return win, db, ids, saved

    # -- where the tabs go, and what the All page holds ---------------------------------
    win, db, ids, saved = make()
    bar = win.group_tab_bar
    if bar.tab_keys() != [None, "A", "B", ""] or win.group_tabs.tabText(0) != "All":
        PROBLEMS.append(f"tabs were {bar.tab_keys()}")
    if win.current_group() != "A":
        PROBLEMS.append("with nothing remembered, it did not open on the first group")
    win.show_group(None)
    all_body = win.group_tabs.currentWidget().widget()
    headers = [w.text() for w in all_body.findChildren(QLabel)
               if w.objectName() == "groupHeader"]
    if headers != ["A", "B", "OTHER"]:
        PROBLEMS.append(f"All headers {headers}")
    if [c._name for c in win.all_pages["B"].section(sections.SCRIPTS).cards] != ["B1", "B2"]:
        PROBLEMS.append("the All page's B block did not hold B's scripts")

    # -- the All tab is not a group -------------------------------------------------------
    shown: list = []
    win.popup = lambda menu, pos: shown.append(menu)
    rect = bar.tabRect(0)
    app.sendEvent(bar, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, rect.center(),
                                         bar.mapToGlobal(rect.center())))
    if shown:
        PROBLEMS.append("right-clicking All offered a group menu")

    def drag(widget, pos, payload):
        mime = QMimeData()
        mime.setData(MIME, payload.encode())
        args = (Qt.DropAction.MoveAction, mime, Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier)
        app.sendEvent(widget, QDragEnterEvent(pos, *args))
        app.sendEvent(widget, QDragMoveEvent(pos, *args))
        app.sendEvent(widget, QDropEvent(QPointF(pos), *args))
        settle()

    drag(bar, rect.center(), CardPayload("script", ids["A1"], "A"))
    if db.get(ids["A1"])[5] != "A" or "All" in db.list_groups():
        PROBLEMS.append("dropping a card on All moved it")

    # -- but its blocks work like the group tabs ---------------------------------------
    win.show_group(None)
    settle()
    block = win.all_pages["A"].section(sections.SCRIPTS)
    first = block.cards[0]
    drag(block, QPoint(10, first.geometry().y() + 2),
         CardPayload("script", ids["A2"], "A"))
    order = [r[1] for r in db.list_all() if r[8] == "A"]
    if order != ["A2", "A1"] or not win.showing_all():
        PROBLEMS.append(f"a drop in All's A block gave {order}, "
                        f"showing all: {win.showing_all()}")

    win.all_pages["B"].sections[sections.PIPELINES].header.click()
    win.reload()
    settle()
    if not win.card_lists["B"].section(sections.PIPELINES).isHidden():
        PROBLEMS.append("collapsing in All did not collapse the group's own tab")
    win.card_lists["B"].sections[sections.PIPELINES].header.click()

    win.set_select_mode(True)
    if sorted(c._name for c in win.selectable_cards()) != ["A1", "A2", "B1", "B2", "loose"]:
        PROBLEMS.append(f"select mode in All offered {[c._name for c in win.selectable_cards()]}")
    win.set_select_mode(False)

    # -- quitting remembers the group on screen, and All as None -------------------------
    win.show_group("B")
    win.quit_app()
    if not saved or saved[-1].get("last_group") != "B":
        PROBLEMS.append(f"quit remembered {saved[-1].get('last_group') if saved else None!r}")
    win.deleteLater()

    win, db, ids, saved = make({"remember_last_group": True, "last_group": "B"})
    if win.current_group() != "B":
        PROBLEMS.append("the remembered group was not opened")
    win.show_group(None)
    win.quit_app()
    if saved[-1].get("last_group") is not None:
        PROBLEMS.append("leaving on All did not remember All")
    win.deleteLater()

    win, db, ids, saved = make({"remember_last_group": False, "last_group": "B"})
    if win.current_group() != "A":
        PROBLEMS.append("with remembering off, it still opened the remembered group")
    win.quit_app()
    if saved[-1].get("last_group") != "B":
        PROBLEMS.append("with remembering off, quitting overwrote last_group")
    win.deleteLater()

    # -- no named groups: no header; nothing at all: the empty message -------------------
    win, *_ = make(groups=())
    win.show_group(None)
    body = win.group_tabs.currentWidget().widget()
    if [w for w in body.findChildren(QLabel) if w.objectName() == "groupHeader"]:
        PROBLEMS.append("ungrouped-only All showed an 'Other' header")
    win.deleteLater()
    win, *_ = make(groups=(), loose=False)
    if win.group_tab_bar.tab_keys() != [None] or not win.showing_all() \
            or win.all_empty.text() != sections.ALL_EMPTY:
        PROBLEMS.append("an empty database did not open on All with the empty message")
    if win.add_script_button.text() != sections.ADD_SCRIPT_LABEL:
        PROBLEMS.append("the Add button does not match the message that names it")
    win.deleteLater()

    print("  [ok] all tab: first, headed blocks with Other, not a group (menu, drop), "
          "drops and collapse work inside it, select spans groups, last group "
          "remembered and honoured, empty and ungrouped-only cases")




def check_mixed_dpi_placement(app):
    """Placing the window across monitors with different scaling is exact,
    and saving then restoring it does not grow it.

    Windows answers a move onto a monitor with different scaling with its own
    resize and move a few ms later, a frame's width off: 540x640 became
    542x648, and grew again on every start. This needs two real screens with
    different scale factors; without them it says it was skipped rather than
    passing quietly.
    """
    import time as _time

    from PySide6.QtGui import QGuiApplication

    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    import os
    if os.environ.get("RYOS_SMOKE_BOTH_SCREENS") != "1":
        print("  [skip] mixed DPI: moves windows across every screen; set "
              "RYOS_SMOKE_BOTH_SCREENS=1 to run it")
        return
    screens = QGuiApplication.screens()
    pair = next(((a, b) for a in screens for b in screens
                 if a.devicePixelRatio() != b.devicePixelRatio()), None)
    if pair is None:
        print("  [skip] mixed DPI: needs two screens with different scaling "
              f"(have {[s.devicePixelRatio() for s in screens]})")
        return
    def pump(seconds=0.8):
        end = _time.time() + seconds
        while _time.time() < end:
            app.processEvents()
            _time.sleep(0.01)

    def cycles(born_on, lands_on, settle_first):
        """Three starts, each born on one screen and restored onto the other.

        ``settle_first`` lets the new window settle on its first screen before
        it is placed; without it, placement follows show() at once, as at a
        real start -- the case the scale-change check must see coming.
        """
        src, dst = born_on.availableGeometry(), lands_on.availableGeometry()
        want = f"540x640+{dst.x() + 60}+{dst.y() + 40}"
        saved, history = want, []
        for _run in range(3):
            stored: list = []
            win = MainWindow(REFERENCE["dark"],
                             settings={"quick_run_enabled": False,
                                       "window_geometry": saved,
                                       "remember_window_geometry": True,
                                       "open_on_cursor_monitor": False},
                             save_settings=lambda s, st=stored: st.append(dict(s)))
            win.move(src.x() + 40, src.y() + 40)
            win.show()
            if settle_first:
                pump(0.3)
            else:
                app.processEvents()
            win.apply_placement(launched_at_startup=True)
            pump()
            history.append(win.geometry_string())
            win.quit_app()
            saved = stored[-1]["window_geometry"] if stored else None
            win.deleteLater()
            pump(0.2)
        if history != [want] * 3 or saved != want:
            PROBLEMS.append(
                f"mixed DPI {born_on.devicePixelRatio()}x -> "
                f"{'settled ' if settle_first else 'at once '}"
                f"{lands_on.devicePixelRatio()}x: wanted {want} every start, "
                f"got {history}, then saved {saved!r}")

    a, b = pair
    for settle_first in (True, False):
        cycles(a, b, settle_first)
        cycles(b, a, settle_first)
    print(f"  [ok] mixed DPI: {a.devicePixelRatio()}x <-> {b.devicePixelRatio()}x "
          f"both ways, settled and at once, placed exactly, three save/restore "
          f"cycles each without growing")




def check_run_with_params_and_new_pipeline(app):
    """Run with the card's preset, the ask-each-run prompt, ▶+, + Pipeline.

    The scripts print their arguments, so what is checked is what each run
    actually received, through a real JobBridge.
    """
    import sys as _sys
    import tempfile
    import time as _time

    from ryos import pipelinesteps, scriptform
    from ryos.db import ScriptDB
    from ryos.qtui.jobs import JobBridge
    from ryos.qtui.pipeline import PipelineEditorDialog
    from ryos.qtui.shell import MainWindow
    from ryos.qtui.smalldialogs import PresetEntryDialog, TempParamDialog
    from ryos.themes import REFERENCE

    tmp = Path(tempfile.mkdtemp())
    echo = tmp / "echo.py"
    echo.write_text("import sys\nprint('ARGS=' + '|'.join(sys.argv[1:]))\n",
                    encoding="utf-8")
    db = ScriptDB(tmp / "params.db")
    db.create_group("G")
    plain = db.add("plain", str(echo), "--base", _sys.executable, "G")
    db.replace_param_presets(plain, [("fast", "--fast"), ("slow", "--slow")])
    db.add("asks", str(echo), "--saved", _sys.executable, "G", 1)

    win = MainWindow(REFERENCE["dark"], settings={"quick_run_enabled": False,
                                                  "max_parallel_jobs": 4})
    bridge = JobBridge(db, {"max_parallel_jobs": 4})
    lines: list = []
    bridge.output.connect(lambda key, text, tag, *_step: lines.append(text))
    win.attach_jobs(bridge)
    bridge.start()
    win.load_from_db(db)
    win.show_group("G")
    answers = {"temp": "--once", "preset": "--new"}

    def dialogs(dlg):
        if isinstance(dlg, TempParamDialog):
            if answers["temp"] is not None:
                dlg.e_params.setText(answers["temp"])
                dlg.accept_form()
        elif isinstance(dlg, PresetEntryDialog):
            dlg.e_params.setText(answers["preset"])
            dlg.accept_form()
        elif isinstance(dlg, PipelineEditorDialog):
            opened.append(dlg)
    opened: list = []
    win.run_dialog = dialogs

    def pump_until(predicate, timeout=20.0):
        end = _time.time() + timeout
        while _time.time() < end and not predicate():
            app.processEvents()
            _time.sleep(0.02)
        return predicate()

    def card(name):
        return next(c for c in win.card_lists["G"].section("scripts").cards
                    if c._name == name)

    def ran_with(expected):
        want = f"ARGS={expected}"
        ok = pump_until(lambda: any(want in ln for ln in lines))
        pump_until(lambda: len(bridge.registry) == 0)
        return ok

    # -- the drop-down decides what Run passes ------------------------------------------
    combo = card("plain").params_combo
    if combo is None or [combo.itemText(i) for i in range(combo.count())] != [
            scriptform.NO_PARAMS_LABEL, "--base", "--fast", "--slow"]:
        PROBLEMS.append("a script with presets showed no, or the wrong, drop-down")
    if card("asks").params_combo is not None:
        PROBLEMS.append("a script without presets showed a drop-down")
    # Its own saved parameters, though no preset matches them, are what Run
    # passes by default -- they used to be dropped, running the script bare.
    if combo is not None and combo.currentText() != "--base":
        PROBLEMS.append(f"the drop-down starts on {combo.currentText()!r}, "
                        f"not the script's own parameters")
    lines.clear()
    card("plain").run_button.click()
    if not ran_with("--base"):
        PROBLEMS.append(f"Run did not pass the script's own parameters: {lines[-3:]}")
    lines.clear()
    combo.setCurrentText("--slow")
    card("plain").run_button.click()
    if not ran_with("--slow"):
        PROBLEMS.append(f"Run did not pass the chosen preset: {lines[-3:]}")
    combo.setCurrentText(scriptform.NO_PARAMS_LABEL)
    lines.clear()
    card("plain").run_button.click()
    if not ran_with(""):
        PROBLEMS.append(f"'(no parameters)' still passed some: {lines[-3:]}")

    # -- ask each run: appended to the saved ones; cancel runs nothing --------------------
    lines.clear()
    card("asks").run_button.click()
    if not ran_with("--saved|--once"):
        PROBLEMS.append(f"the temp param was not appended once: {lines[-3:]}")
    answers["temp"] = None                          # cancel the prompt
    lines.clear()
    card("asks").run_button.click()
    app.processEvents()
    if len(bridge.registry) or any("ARGS=" in ln for ln in lines):
        PROBLEMS.append("cancelling the temp-param prompt still ran the script")

    # -- ▶+ runs with new parameters and keeps them ---------------------------------------
    lines.clear()
    card("plain").param_button.click()
    if not ran_with("--new"):
        PROBLEMS.append(f"▶+ did not run with what was typed: {lines[-3:]}")
    for _ in range(3):
        app.processEvents()
    if db.get(plain)[3] != "--new" or "--new" not in [p[2] for p in db.list_param_presets(plain)]:
        PROBLEMS.append("▶+ did not keep the parameters and add them as a preset")

    # -- + Pipeline: refused on All, created in the group on screen, editor opened ---------
    told: list = []
    win.inform = lambda title, text: told.append(title)
    win.ask_text = lambda title, prompt, initial: "Deploy"
    def add_pipeline():
        menus: list = []
        win.popup = lambda menu, _pos: menus.append(menu)
        win.add_more_button.click()
        next(a for a in menus[-1].actions()
             if a.text() == pipelinesteps.ADD_PIPELINE_LABEL).trigger()

    win.show_group(None)
    add_pipeline()
    if told != [pipelinesteps.SELECT_GROUP_FIRST[0]] or db.list_pipelines("G"):
        PROBLEMS.append("+ Pipeline on the All tab did not ask for a group first")
    win.show_group("G")
    add_pipeline()
    made = db.list_pipelines("G")
    if [p[1] for p in made] != ["Deploy"] or len(opened) != 1 \
            or opened[0].pipeline_id != made[0][0] or win.current_group() != "G":
        PROBLEMS.append(f"+ Pipeline made {made}, opened {len(opened)} editor(s)")

    bridge.stop()
    print("  [ok] run with params: drop-down chooses what Run passes, (no "
          "parameters), temp param appended once, cancel runs nothing, ▶+ runs "
          "and keeps, + Pipeline refused on All then created and opened")
    win.deleteLater()


def check_pipeline_params_ask(app):
    """A pipeline with parameters asks once as it starts, whichever surface
    started it: prefilled, Cancel starts nothing, and every step and retry
    gets the values given."""
    import sys as _sys
    import tempfile

    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QDialogButtonBox, QLabel

    from ryos import sections
    from ryos.db import ScriptDB
    from ryos.qtui.jobs import JobBridge
    from ryos.qtui.smalldialogs import PipelineParamsDialog

    tmp = Path(tempfile.mkdtemp())
    db = ScriptDB(tmp / "ask.db")
    db.create_group("G")
    marker = tmp / "tried"
    (tmp / "flaky.py").write_text(
        "import os, pathlib, sys\nprint('T=' + os.environ['TARGET'], flush=True)\n"
        f"m = pathlib.Path({str(marker)!r})\n"
        "if not m.exists():\n    m.write_text('x')\n    sys.exit(1)\n", encoding="utf-8")
    (tmp / "plain.py").write_text(
        "import os\nprint('T=' + os.environ.get('TARGET', 'unset'))\n", encoding="utf-8")
    flaky = db.add("flaky", str(tmp / "flaky.py"), "", _sys.executable, "G")
    plain = db.add("plain", str(tmp / "plain.py"), "", _sys.executable, "G")

    def pipeline(name, params, *script_ids):
        pid = db.create_pipeline(name, "G")
        steps = [db.add_pipeline_step(pid, sid) for sid in script_ids]
        db.set_pipeline_params(pid, params)
        return pid, steps
    ship, steps = pipeline("ship", [("TARGET", "staging"), ("NOTE", "")], flaky, plain)
    db.set_step_policy(steps[0], retries=1)
    bare, _ = pipeline("bare", [], plain)
    other, _ = pipeline("other", [("TARGET", "dev")], plain)
    empty, _ = pipeline("empty", [("TARGET", "dev")])
    db.set_favorite_pipeline(ship, True)

    asked: list = []

    def answering(*answers):
        queue = list(answers)

        def run_dialog(dlg):
            if not isinstance(dlg, PipelineParamsDialog):
                PROBLEMS.append(f"starting a pipeline opened {type(dlg).__name__}")
                return
            asked.append((dlg.windowTitle(),
                          {n: f.text() for n, f in dlg.fields.items()}))
            answer = queue.pop(0) if queue else None
            if answer is None:
                dlg.reject()
                return
            for name, value in answer.items():
                dlg.fields[name].setText(value)
            dlg.accept_form()
        return run_dialog

    def row(win, name):
        return next(c for c in win.card_lists["G"].section(sections.PIPELINES).cards
                    if c._name == name)

    prefilled = ("Run ship", {"TARGET": "staging", "NOTE": ""})

    bridge = JobBridge(db, {"max_parallel_jobs": 4})
    lines: list = []
    bridge.output.connect(lambda key, text, tag, *_step: lines.extend(text.splitlines()))
    win = _open_window(app, db, bridge=bridge)
    win.run_dialog = answering({"TARGET": "live"})
    row(win, "ship").run_button.click()
    _pump_until(app, lambda: len(bridge.registry) == 0 and lines.count("T=live") >= 3, 25.0)
    if asked != [prefilled]:
        PROBLEMS.append(f"a two-step pipeline with a retry asked {asked}")
    if [ln for ln in lines if ln.startswith("T=")] != ["T=live"] * 3:
        PROBLEMS.append(f"its steps and retry got {[ln for ln in lines if 'T=' in ln]}")
    asked.clear()
    lines.clear()
    win.run_dialog = answering(None)
    row(win, "ship").run_button.click()
    app.processEvents()
    if len(asked) != 1 or len(bridge.registry) or lines:
        PROBLEMS.append(f"Cancel: asked {len(asked)}, {len(bridge.registry)} running")
    asked.clear()
    row(win, "bare").run_button.click()
    _pump_until(app, lambda: len(bridge.registry) == 0 and "T=unset" in lines)
    if asked or "T=unset" not in lines:
        PROBLEMS.append(f"a pipeline with no parameters asked {asked}, printed {lines}")
    refused: list = []
    win._show_refusal = lambda refusal: refused.append(refusal.title)
    row(win, "empty").run_button.click()
    if asked or refused != ["Empty Pipeline"]:
        PROBLEMS.append(f"an empty pipeline with parameters asked {asked}, said {refused}")
    bridge.stop()
    _close_window(app, win)

    class _Bridge(_RecordingBridge):
        def run_pipeline(self, pid, *a, params=None, **k):
            self.started.append((pid, params))
            return True

    def normal(win):
        row(win, "ship").run_button.click()

    def chip(win):
        next(c for c in win.card_lists["G"].favorite_cards
             if c._name == "ship").run_button.click()

    def all_tab(win):
        win.show_group(None)
        next(c for c in win.all_pages["G"].section(sections.PIPELINES).cards
             if c._name == "ship").run_button.click()

    def pane(win):
        win.select_item("pipeline", ship, sections.PIPELINES)
        app.processEvents()
        win.detail.run.click()

    for where, press, how in (
            ("a normal row", normal, {}), ("a compact row", normal, {"compact": True}),
            ("a favourite chip", chip, {}), ("All", all_tab, {}),
            ("the detail pane", pane, {"workspace": True})):
        bridge = _Bridge(db)
        win = _open_window(app, db, bridge=bridge, **how)
        asked.clear()
        win.run_dialog = answering({"NOTE": "hi"})
        press(win)
        if asked != [prefilled] or bridge.started != [(ship, {"TARGET": "staging",
                                                              "NOTE": "hi"})]:
            PROBLEMS.append(f"Run on {where}: asked {asked}, started {bridge.started}")
        _close_window(app, win)

    bridge = _Bridge(db)
    win = _open_window(app, db, bridge=bridge)
    win.set_select_mode(True)
    app.processEvents()
    for name in ("ship", "bare", "other"):
        QTest.mouseClick(row(win, name), Qt.MouseButton.LeftButton,
                         pos=QPoint(row(win, name).width() // 2, 4))
    asked.clear()
    win.run_dialog = answering(None, {})
    win.run_selected_button.click()
    if [t for t, _ in asked] != ["Run ship", "Run other"] \
            or bridge.started != [(bare, None), (other, {"TARGET": "dev"})]:
        PROBLEMS.append(f"Run selected asked {asked}, started {bridge.started}")

    many = [(f"P{i}", str(i)) for i in range(19)] + [("N" * 64, "last")]
    dlg = PipelineParamsDialog(win, name="ship", params=many)
    dlg.show()
    app.processEvents()
    fields = list(dlg.fields.values())
    run = dlg.buttons.button(QDialogButtonBox.StandardButton.Ok)
    if dlg.focusWidget() is not fields[0] or fields[0].selectedText() != "0":
        PROBLEMS.append("the first parameter is not focused with its text selected")
    view = dlg.scroll_area.viewport()

    def in_view(field):
        return view.rect().contains(field.geometry().translated(field.parentWidget().pos()))
    if in_view(fields[-1]):
        PROBLEMS.append("20 parameters fit without scrolling, so nothing below was checked")
    if not dlg.rect().contains(run.rect().translated(run.mapTo(dlg, QPoint(0, 0)))) \
            or not run.isVisible():
        PROBLEMS.append("Run is off the dialog with 20 parameters")
    if dlg.height() > 640:
        PROBLEMS.append(f"with 20 parameters the dialog is {dlg.height()} px high")
    for field in fields[1:]:
        QTest.keyClick(dlg.focusWidget(), Qt.Key.Key_Tab)
        app.processEvents()
        if dlg.focusWidget() is not field or not in_view(field):
            PROBLEMS.append(f"Tab did not bring {field.accessibleName()[:8]} into view")
            break
    label = next(w for w in dlg.findChildren(QLabel) if w.buddy() is fields[-1])
    if fields[-1].accessibleName() != "N" * 64 or label.toolTip() != "N" * 64 \
            or "\u2026" not in label.text():
        PROBLEMS.append("a long parameter name is not shortened with its full name kept")
    if min(f.height() for f in fields) < 24 or run.height() < 24:
        PROBLEMS.append("a field or Run is under 24 px high")
    QTest.keyClick(fields[-1], Qt.Key.Key_Return)
    if dlg.isVisible() or dlg.result != dict(many):
        PROBLEMS.append(f"Enter gave {dlg.result}")
    dlg.deleteLater()
    dlg = PipelineParamsDialog(win, name="ship", params=many)
    dlg.show()
    QTest.keyClick(dlg.focusWidget(), Qt.Key.Key_Escape)
    if dlg.isVisible() or dlg.result is not None:
        PROBLEMS.append(f"Esc gave {dlg.result}")
    dlg.deleteLater()
    _close_window(app, win)
    print("  [ok] pipeline parameters: asked once per run, prefilled, for every step and "
          "retry, from every surface; Cancel starts nothing; 20 of them scroll")


def _close_all_keeps_running(app, win, where) -> None:
    from types import SimpleNamespace

    from ryos import outputpanel

    all_key = outputpanel.ALL
    for key in ("close:1", "close:2", "close:3"):
        win.add_output_tab(key, key)
    win.append_output("done line\n", tab_key="close:1")
    win.append_output("still going\n", tab_key="close:2")
    win.append_output("before close\n", tab_key="close:3")
    win._close_output_key("close:3")
    win.append_output("after close\n", tab_key="close:3")
    win._bridge = SimpleNamespace(registry=SimpleNamespace(all=lambda: [
        SimpleNamespace(tab_key="close:2"), SimpleNamespace(tab_key="close:3")]))
    try:
        win.close_all_output()
        app.processEvents()
        all_pane = win._output_tabs[all_key]
        expected = ["still going", "before close", "after close"]
        if set(win._output_tabs) != {all_key, "close:2"}:
            PROBLEMS.append(f"Close All ({where}) left {set(win._output_tabs)}")
        if win._output_tabs["close:2"].plain_text() != "still going":
            PROBLEMS.append(f"Close All ({where}) changed the running tab's output")
        if all_pane.plain_text().splitlines() != expected \
                or all_pane.text.toPlainText().splitlines() != expected:
            PROBLEMS.append(f"Close All ({where}) left All as "
                            f"{all_pane.plain_text().splitlines()} / "
                            f"{all_pane.text.toPlainText().splitlines()}, "
                            f"not {expected} (#36)")
        if "done line" in all_pane.plain_text():
            PROBLEMS.append(f"Close All ({where}) kept a finished run's line in All")
        win._bridge = SimpleNamespace(registry=SimpleNamespace(all=lambda: []))
        win.close_all_output()
        app.processEvents()
        if set(win._output_tabs) != {all_key} or all_pane.lines \
                or all_pane.sources or all_pane.text.toPlainText():
            PROBLEMS.append(f"Close All ({where}) with nothing running left "
                            f"{set(win._output_tabs)} or text in All")
    finally:
        win._bridge = None


def _folded_summary_cycle(app, win, where) -> None:
    from types import SimpleNamespace

    from ryos import outputpanel

    win.set_output_expanded(False)
    if win.output_title.text() != "Output":
        PROBLEMS.append(f"{where}: folded with no runs the bar read "
                        f"{win.output_title.text()!r}")
    win.running.add = lambda job: None
    jobs = [SimpleNamespace(tab_key=f"job:{900 + i}", name=f"run {i}",
                            outcome=outcome)
            for i, outcome in enumerate(("ok", "error", "stopped"))]
    for job in jobs:
        win._on_job_started(job)
    for job in jobs:
        win._on_run_finished(job)
    want = "Output · 3 runs · 1 failed"
    if win.output_title.text() != want:
        PROBLEMS.append(f"{where}: folded summary read "
                        f"{win.output_title.text()!r}, not {want!r}")
    win.set_output_expanded(True)
    if win.output_title.text() != "Output":
        PROBLEMS.append(f"{where}: open, the title read {win.output_title.text()!r}")
    win.set_output_expanded(False)
    if win.output_title.text() != want:
        PROBLEMS.append(f"{where}: folding again lost the summary: "
                        f"{win.output_title.text()!r}")
    going = SimpleNamespace(tab_key="job:950", name="still going", outcome=None)
    win._on_job_started(going)
    win._bridge = SimpleNamespace(registry=SimpleNamespace(all=lambda: [going]))
    try:
        win.close_all_output()
        if win.output_title.text() != "Output · 1 run":
            PROBLEMS.append(f"{where}: after Close all with a run still going "
                            f"the bar read {win.output_title.text()!r}")
        win._bridge = SimpleNamespace(registry=SimpleNamespace(all=lambda: []))
        win.close_all_output()
    finally:
        win._bridge = None
    if win.output_title.text() != "Output":
        PROBLEMS.append(f"{where}: after Close all the bar read "
                        f"{win.output_title.text()!r}")
    if win._run_outcomes:
        PROBLEMS.append(f"{where}: Close all left outcomes {win._run_outcomes}")
    win.resize(type(win).MIN_WIDTH, win.height())
    app.processEvents()
    win.output_title.setText(outputpanel.folded_summary(9999, 9999))
    app.processEvents()
    label = win.output_title
    header = label.parentWidget()
    if header.height() < header.sizeHint().height():
        PROBLEMS.append(f"{where}: the folded bar is cut off: "
                        f"{header.height()} < {header.sizeHint().height()}")
    if label.geometry().intersects(win.output_toggle.geometry()):
        PROBLEMS.append(f"{where}: the worst-case summary overlaps Show output")
    if win.minimumSizeHint().width() > type(win).MIN_WIDTH:
        PROBLEMS.append(f"{where}: the worst-case summary widens the window: "
                        f"{win.minimumSizeHint().width()}")
    if label.width() < label.sizeHint().width():
        PROBLEMS.append(f"{where}: the worst-case summary is clipped: "
                        f"{label.width()} < {label.sizeHint().width()}")
    win._sync_output_summary()
    win.resize(2000, win.height())
    app.processEvents()
    if label.geometry().center().y() != win.output_toggle.geometry().center().y():
        PROBLEMS.append(f"{where}: with room, the summary and Show output "
                        "are not on one line")


def _folded_bar_is_never_painted_cut(app, win, where) -> None:
    from PySide6.QtCore import QEvent, QObject

    from ryos import outputpanel

    label, toggle = win.output_title, win.output_toggle
    header = label.parentWidget()
    frames: list = []

    class Frames(QObject):
        def eventFilter(self, _watched, event):
            if event.type() == QEvent.Type.Paint:
                frames.append((header.height(), header.sizeHint().height()))
            return False

    def two_lines():
        return label.geometry().bottom() < toggle.geometry().top()

    win.resize(900, win.height())
    _pump_until(app, lambda: header.width() == 900 and not two_lines(), 5.0)
    if two_lines():
        PROBLEMS.append(f"{where}: at 900 px plain Output is not on one line")
    count = 9999
    while label.sizeHint().width() < header.width() - 60:
        count = count * 10 + 9
        label.setText(outputpanel.folded_summary(count, count))
    long = label.text()
    label.setText(outputpanel.OUTPUT_TITLE)
    _pump_until(app, lambda: not two_lines(), 5.0)
    watcher = Frames()
    header.installEventFilter(watcher)
    try:
        for change, act in (
                ("the summary grew", lambda: label.setText(long)),
                ("the window narrowed", lambda: win.resize(900, win.height()))):
            frames.clear()
            act()
            if not _pump_until(app, lambda: two_lines() and frames
                               and header.height() == header.sizeHint().height(), 5.0):
                PROBLEMS.append(f"{where}: {change} and the summary did not get "
                                "a line of its own")
            cut = [frame for frame in frames if frame[0] < frame[1]]
            if cut:
                PROBLEMS.append(f"{where}: {change} and the folded bar was drawn "
                                f"cut off: {cut}")
            win.resize(2000, win.height())
            _pump_until(app, lambda: not two_lines(), 5.0)
    finally:
        header.removeEventFilter(watcher)
    win._sync_output_summary()
    app.processEvents()


def _folded_summary_from_real_runs(app) -> None:
    import tempfile

    from ryos.db import ScriptDB
    from ryos.qtui.jobs import JobBridge
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    tmp = Path(tempfile.mkdtemp())
    passing, failing = tmp / "fine.py", tmp / "boom.py"
    passing.write_text("print('fine')\n", encoding="utf-8")
    failing.write_text("import sys; sys.exit(3)\n", encoding="utf-8")
    db = ScriptDB(tmp / "folded.db")
    db.create_group("G")
    runs = [(db.add(path.stem, str(path), "", sys.executable, "G"), path)
            for path in (passing, failing)]
    win = MainWindow(REFERENCE["dark"], settings={"quick_run_enabled": False})
    bridge = JobBridge(db, {"max_parallel_jobs": 4})
    win.attach_jobs(bridge)
    finished: list = []
    bridge.finished.connect(finished.append)
    bridge.start()
    win.show()
    app.processEvents()
    try:
        for script_id, path in runs:
            if not bridge.run_script(script_id, path.stem, str(path), "",
                                     sys.executable):
                PROBLEMS.append(f"folded summary: {path.stem} did not start")
        if not _pump_until(app, lambda: len(finished) == len(runs), 25.0):
            PROBLEMS.append("folded summary: the real runs never finished")
        if win.output_expanded:
            PROBLEMS.append("folded summary: a run opened the folded panel")
        want = "Output · 2 runs · 1 failed"
        if win.output_title.text() != want:
            PROBLEMS.append("folded summary: after real runs the bar read "
                            f"{win.output_title.text()!r}, not {want!r}")
    finally:
        bridge.stop()
        _close_window(app, win)


def check_output_panel(app):
    """The output header and tabs: colour, errors only, find, clear, close
    all, the tab menu, collapse -- the Tk panel's behaviour."""
    import tempfile
    from types import SimpleNamespace

    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication

    from ryos import outputpanel
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    palette = REFERENCE["dark"]
    win = MainWindow(palette, settings={"quick_run_enabled": False,
                                        "max_output_lines": 6})
    win.show()
    app.processEvents()

    # -- starts collapsed, fits the window, opens on demand ---------------------------
    if win.output_expanded or not win.output_tabs.isHidden() \
            or win.output_toggle.text() != outputpanel.SHOW_OUTPUT:
        PROBLEMS.append("the output panel did not start collapsed, as in Tk")
    # A layout's minimum becomes the window's: every bar must fit inside the
    # window's own minimum, whatever the font (offscreen's needed 600 px).
    widths = [win.minimumSizeHint().width()]
    win.set_select_mode(True)
    widths.append(win.minimumSizeHint().width())
    win.set_select_mode(False)
    if max(widths) > MainWindow.MIN_WIDTH:
        PROBLEMS.append(f"the window cannot be {MainWindow.MIN_WIDTH} wide: "
                        f"minimum {widths}")
    win.output_toggle.click()
    if not win.output_expanded or win.output_tabs.isHidden() \
            or win.output_findbar.isHidden():
        PROBLEMS.append("Show Output did not open the panel and its find bar")

    # -- colour by tag, and "errors only" hides and restores ---------------------------
    win.add_output_tab("job:1", "job")
    win.output_tabs.setCurrentWidget(win._output_tabs["job:1"])
    for text, tag in (("plain one", None), ("bad thing", "stderr"),
                      ("status", "info"), ("plain two", None)):
        win.append_output(text + "\n", tab_key="job:1", tag=tag)
    pane = win._output_tabs["job:1"]
    doc = pane.text.document()
    first = [doc.findBlockByNumber(i).begin().fragment().charFormat()
             .foreground().color().name() for i in range(doc.blockCount())]
    if first[1] != palette["out_stderr"].lower() or first[0] != palette["out_stdout"].lower():
        PROBLEMS.append(f"lines were not coloured by tag: {first}")
    win.output_errors.setChecked(True)
    if pane.text.toPlainText() != "bad thing":
        PROBLEMS.append(f"errors only showed {pane.text.toPlainText()!r}")
    win.output_errors.setChecked(False)
    if pane.text.toPlainText().splitlines() != ["plain one", "bad thing", "status", "plain two"]:
        PROBLEMS.append("turning errors-only off did not bring every line back")

    # -- the cap holds while filtered, and drops the oldest lines ------------------------
    win.output_errors.setChecked(True)
    for i in range(5):
        win.append_output(f"err {i}\n", tab_key="job:1", tag="stderr")
    # The filtered view itself, before a rebuild could hide a bad trim: the
    # cap dropped "bad thing" (shown) and two hidden lines.
    if pane.text.toPlainText().splitlines() != [f"err {i}" for i in range(5)]:
        PROBLEMS.append(f"trimming while filtered left {pane.text.toPlainText()!r}")
    win.output_errors.setChecked(False)
    kept = pane.text.toPlainText().splitlines()
    if len(kept) != 6 or kept[0] != "plain two" or kept[-1] != "err 4":
        PROBLEMS.append(f"the cap while filtered kept {kept}")

    # -- find: count, step with Enter / Shift+Enter, Esc clears, per tab ---------------
    win.output_find.setText("err")
    if win.output_matches.text() != "0/5":
        PROBLEMS.append(f"find count said {win.output_matches.text()!r}")

    def key(k, mods=Qt.KeyboardModifier.NoModifier):
        app.sendEvent(win.output_find, QKeyEvent(QEvent.Type.KeyPress, k, mods))
    key(Qt.Key.Key_Return)
    key(Qt.Key.Key_Return)
    if win.output_matches.text() != "2/5":
        PROBLEMS.append(f"Enter twice gave {win.output_matches.text()!r}")
    key(Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    if win.output_matches.text() != "1/5":
        PROBLEMS.append(f"Shift+Enter gave {win.output_matches.text()!r}")
    if len(pane.text.extraSelections()) != 5:
        PROBLEMS.append("the matches were not highlighted")
    win.output_tabs.setCurrentWidget(win._output_tabs[outputpanel.ALL])
    if win.output_find.text() or win.output_errors.isChecked():
        PROBLEMS.append("one tab's search or filter carried over to another")
    win.output_tabs.setCurrentWidget(pane)
    if win.output_find.text() != "err":
        PROBLEMS.append("coming back to a tab lost its search")
    win.output_find.setText("nothing like this")
    if win.output_matches.text() != "no matches":
        PROBLEMS.append(f"no match said {win.output_matches.text()!r}")
    key(Qt.Key.Key_Escape)
    if win.output_find.text() or pane.text.extraSelections():
        PROBLEMS.append("Esc did not clear the search")

    # -- the tab menu: Copy, Save, and Close (not on All) ----------------------------
    shown: list = []
    win.popup = lambda menu, pos: shown.append(menu)
    bar = win.output_tabs.tabBar()

    def tab_menu(key_):
        shown.clear()
        index = win.output_tabs.indexOf(win._output_tabs[key_])
        win._show_output_tab_menu(bar.tabRect(index).center())
        return {a.data(): a for a in shown[-1].actions() if a.data()} if shown else {}

    if outputpanel.TAB_CLOSE in tab_menu(outputpanel.ALL):
        PROBLEMS.append("the All tab offered Close")
    acts = tab_menu("job:1")
    acts[outputpanel.TAB_COPY].trigger()
    if QApplication.clipboard().text() != pane.plain_text():
        PROBLEMS.append("Copy did not put the tab's output on the clipboard")
    out = Path(tempfile.mkdtemp()) / "out.txt"
    win.ask_save_path = lambda title, initial: str(out)
    acts[outputpanel.TAB_SAVE].trigger()
    if not out.exists() or out.read_text(encoding="utf-8") != pane.plain_text():
        PROBLEMS.append("Save did not write the tab's output")

    # -- Clear, and Close All keeps what is still running ------------------------------
    win.clear_output()
    if pane.lines or pane.text.toPlainText():
        PROBLEMS.append("Clear left output behind")
    _close_all_keeps_running(app, win, "normal rows")
    compact = MainWindow(REFERENCE["dark"], settings={"quick_run_enabled": False,
                                                      "compact_mode": True})
    compact.show()
    app.processEvents()
    _close_all_keeps_running(app, compact, "compact rows")
    _close_window(app, compact)
    from ryos import detail
    maxed = MainWindow(REFERENCE["dark"], settings={"quick_run_enabled": False})
    maxed.resize(1400, 800)
    maxed.show()
    maxed.set_workspace(True)
    app.processEvents()
    maxed.detail.show_tab(detail.OUTPUT_TAB)
    if not maxed.detail.isAncestorOf(maxed.output_tabs):
        PROBLEMS.append("Close All, maximised: the tabs are not in the detail pane")
    _close_all_keeps_running(app, maxed, "maximised")
    _close_window(app, maxed)
    win.add_output_tab("job:2", "two")
    if "job:2" in win._output_tabs:
        tab_menu("job:2")[outputpanel.TAB_CLOSE].trigger()
    if "job:2" in win._output_tabs:
        PROBLEMS.append("Close from the tab menu did not close it")

    # -- auto-open on a job, when the setting asks ---------------------------------------
    win.set_output_expanded(False)
    win._settings["auto_open_output"] = True
    win.running.add = lambda job: None
    win._on_job_started(SimpleNamespace(tab_key="job:3", name="three"))
    if not win.output_expanded:
        PROBLEMS.append("auto_open_output did not open the panel for a new job")

    # -- a run's tab goes right after All; the tab being read stays chosen (#31) -------
    from PySide6.QtWidgets import QTabBar
    tabs = win.output_tabs
    bar = tabs.tabBar()
    if win._output_keys()[0] != outputpanel.ALL:
        PROBLEMS.append(f"All is not first: {win._output_keys()}")
    tabs.setCurrentWidget(win._output_tabs["job:3"])
    reading = tabs.currentWidget()
    changes: list[int] = []
    tabs.currentChanged.connect(changes.append)
    win._output_tabs[outputpanel.ALL].append("earlier run\n", 1000)
    win._settings["auto_clear_output"] = True
    try:
        win._on_job_started(SimpleNamespace(tab_key="job:4", name="four"))
        win._on_job_started(SimpleNamespace(tab_key="job:5", name="five"))
    finally:
        win._settings["auto_clear_output"] = False
    if win._output_tabs[outputpanel.ALL].plain_text().strip():
        PROBLEMS.append("'Clear output between runs' left text in the All tab (OP-15)")
    tabs.currentChanged.disconnect(changes.append)
    order = win._output_keys()
    if order != [outputpanel.ALL, "job:5", "job:4", "job:3"]:
        PROBLEMS.append(f"output tabs read {order}, not newest first after All")
    if tabs.currentWidget() is not reading or changes:
        PROBLEMS.append("a new run's tab changed the tab being read")
    if bar.tabButton(0, QTabBar.ButtonPosition.RightSide) is not None:
        PROBLEMS.append("the All tab has a close button")
    for i in range(1, bar.count()):
        btn = bar.tabButton(i, QTabBar.ButtonPosition.RightSide)
        if btn is None or btn.objectName() != "tabClose":
            PROBLEMS.append(f"output tab {i} lost its close button")
    if not bar.rect().intersects(bar.tabRect(1)):
        PROBLEMS.append("the newest run's tab is out of the tab bar's view")
    folded = MainWindow(REFERENCE["dark"], settings={"quick_run_enabled": False})
    folded.show()
    app.processEvents()
    if folded.output_title.text() != "Output":
        PROBLEMS.append("the folded bar did not start as plain Output")
    _folded_summary_cycle(app, folded, "normal rows")
    _folded_bar_is_never_painted_cut(app, folded, "normal rows")
    _close_window(app, folded)
    folded = MainWindow(REFERENCE["dark"], settings={"quick_run_enabled": False,
                                                     "compact_mode": True})
    folded.show()
    app.processEvents()
    _folded_summary_cycle(app, folded, "compact rows")
    _folded_bar_is_never_painted_cut(app, folded, "compact rows")
    _close_window(app, folded)
    folded = MainWindow(REFERENCE["dark"], settings={"quick_run_enabled": False})
    folded.resize(1400, 800)
    folded.show()
    folded.set_workspace(True)
    app.processEvents()
    if not folded.output_title.isHidden():
        PROBLEMS.append("maximised: the output title is not hidden")
    folded.running.add = lambda job: None
    for i, outcome in enumerate(("error", "ok")):
        job = SimpleNamespace(tab_key=f"job:{800 + i}", name=f"run {i}",
                              outcome=outcome)
        folded._on_job_started(job)
        folded._on_run_finished(job)
    folded.set_workspace(False)
    app.processEvents()
    if folded.output_title.text() != "Output · 2 runs · 1 failed":
        PROBLEMS.append("after leaving the maximised layout the bar read "
                        f"{folded.output_title.text()!r}")
    _close_window(app, folded)
    _folded_summary_from_real_runs(app)
    print("  [ok] output panel: starts collapsed, fits 540, folded summary counts, colours by tag, errors "
          "only hides and restores, cap holds while filtered, find counts and "
          "steps, per-tab state, Esc, Copy/Save/Close, Clear, Close All keeps "
          "running runs' output in their tab and in All (N, C, D), auto-open, newest tab right after All")
    win.deleteLater()


def check_file_drop(app):
    """Files dropped on the window become scripts in the group on screen."""
    import tempfile

    from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
    from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent

    from ryos.db import ScriptDB
    from ryos.interpreter import detect_interpreter
    from ryos.qtui.dragdrop import MIME, CardPayload
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    tmp = Path(tempfile.mkdtemp())
    base = tmp / "base"
    (base / "folder").mkdir(parents=True)
    inside_py, inside_bat = base / "tool.py", base / "build.bat"
    outside = tmp / "elsewhere.py"
    for f in (inside_py, inside_bat, outside):
        f.write_text("x\n", encoding="utf-8")

    def settle():
        for _ in range(4):
            app.processEvents()

    def drop(win, mime):
        pos = QPoint(40, 40)
        args = (Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier)
        enter = QDragEnterEvent(pos, *args)
        app.sendEvent(win, enter)
        if not enter.isAccepted():
            return False
        app.sendEvent(win, QDragMoveEvent(pos, *args))
        app.sendEvent(win, QDropEvent(QPointF(pos), *args))
        settle()
        return True

    def files(*paths):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(x)) for x in paths])
        return mime

    def window(db):
        win = MainWindow(REFERENCE["dark"], settings={"quick_run_enabled": False})
        win.show()
        win.load_from_db(db)
        settle()
        return win

    # -- into a group with a base folder: inside added, outside warned, folder ignored --
    db = ScriptDB(tmp / "drop.db")
    db.create_group("G", base_dir=str(base))
    win = window(db)
    warned: list = []
    win.warn = lambda title, text: warned.append(text)
    win.show_group("G")
    if not drop(win, files(inside_py, inside_bat, base / "folder", outside)):
        PROBLEMS.append("the window refused a drop of files")
    got = sorted((r[1], r[2], r[4]) for r in db.list_all() if r[8] == "G")
    want = sorted([("tool", str(inside_py), detect_interpreter(str(inside_py))),
                   ("build", str(inside_bat), detect_interpreter(str(inside_bat)))])
    if got != want:
        PROBLEMS.append(f"dropping into G stored {got}")
    if len(warned) != 1 or "elsewhere.py" not in warned[0] or "1 file(s)" not in warned[0]:
        PROBLEMS.append(f"the file outside the base folder was not warned about: {warned}")
    shown = sorted(c._name for c in win.card_lists["G"].section("scripts").cards)
    if shown != ["build", "tool"]:
        PROBLEMS.append(f"the dropped scripts showed as cards {shown}")

    # -- a card being dragged is not a file drop ------------------------------------------
    card = QMimeData()
    card.setData(MIME, CardPayload("script", 1, "G").encode())
    if drop(win, card):
        PROBLEMS.append("the window took a card drag as a file drop")

    # -- on the All tab: ungrouped, and All stays in front ---------------------------------
    win.show_group(None)
    drop(win, files(outside))
    if [r[1] for r in db.list_all() if (r[8] or "") == ""] != ["elsewhere"] \
            or not win.showing_all():
        PROBLEMS.append("a drop on All did not go to ungrouped, or left the All tab")
    win.deleteLater()

    # -- no groups yet: asks for one, then adds there --------------------------------------
    db2 = ScriptDB(tmp / "empty.db")
    win = window(db2)
    win.ask_text = lambda title, prompt, initial: "First"
    drop(win, files(outside))
    if db2.list_groups() != ["First"] or [r[8] for r in db2.list_all()] != ["First"]:
        PROBLEMS.append(f"with no groups: groups {db2.list_groups()}, "
                        f"scripts in {[r[8] for r in db2.list_all()]}")
    win.deleteLater()

    print("  [ok] file drop: files into the group on screen with detected "
          "interpreters, folder ignored, outside the base warned, card drags "
          "refused, All goes to ungrouped, no groups asks first")


def check_outside_warning(app):
    """A run from the window outside its group's base folder asks first: Cancel
    runs nothing, Run anyway runs it, and the box in the warning stops it --
    saved, as the Options field would. A pipeline names its outside steps.
    On a compact row the tag is a small drawn icon that keeps its words."""
    import sys as _sys
    import tempfile

    from ryos import basefolder, cardstyle
    from ryos.db import ScriptDB
    from PySide6.QtWidgets import QLabel

    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    tmp = Path(tempfile.mkdtemp())
    (tmp / "base").mkdir()
    db = ScriptDB(tmp / "warn.db")
    db.create_group("G", base_dir=str(tmp / "base"))
    away = db.add("away", str(tmp / "x.py"), "", _sys.executable, "G")
    inside = db.add("in", str(tmp / "base" / "a.py"), "", _sys.executable, "G")
    pid = db.create_pipeline("pipe", "G")
    db.add_pipeline_step(pid, inside)
    db.add_pipeline_step(pid, away)

    saved: list = []
    win = MainWindow(REFERENCE["light"],
                     settings={"quick_run_enabled": False, "compact_mode": True},
                     save_settings=lambda s: saved.append(dict(s)))
    win._bridge = _RecordingBridge(db)
    win.load_from_db(db)
    win.show_group("G")
    app.processEvents()

    asked: list = []

    def answer(run, dont_warn=False):
        def run_dialog(dlg):
            asked.append(dlg.findChild(QLabel).text())
            dlg.remember.setChecked(dont_warn)
            dlg.choose_run() if run else dlg.reject()
        return run_dialog

    def row(name, section="scripts"):
        return next(c for c in win.card_lists["G"].section(section).cards
                    if c.name_label.text() == name)

    try:
        # Run selected goes through the same warning: a ticked pipeline asks once.
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest

        win.show()
        win.set_select_mode(True)
        app.processEvents()
        pipe_row = row("pipe", "pipelines")
        QTest.mouseClick(pipe_row, Qt.MouseButton.LeftButton,
                         pos=QPoint(pipe_row.width() // 2, 4))
        win.run_dialog = answer(False)
        win.run_selected_button.click()
        if len(asked) != 1 or "Step 2 runs" not in asked[-1] or win._bridge.started:
            PROBLEMS.append(f"Run selected on an outside pipeline: asked {asked}, "
                            f"started {win._bridge.started}")
        win.run_dialog = answer(True)
        win.run_selected_button.click()
        if win._bridge.started != [("pipeline", pid)]:
            PROBLEMS.append("Run selected did not start the ticked pipeline "
                            f"after Run anyway: {win._bridge.started}")
        win.set_select_mode(False)
        asked.clear()
        win._bridge.started.clear()

        db.set_favorite_script(away, True)
        db.set_favorite_pipeline(pid, True)
        win.reload()
        app.processEvents()

        def chip(name):
            return next(c for c in win.card_lists["G"].favorite_cards
                        if c._name == name)

        win.run_dialog = answer(False)
        if _click_like_a_person(app, win, chip("away").run_button,
                                where="outside warning, the chip's Run"):
            if len(asked) != 1 or win._bridge.started:
                PROBLEMS.append("Cancel on a chip's outside warning: asked "
                                f"{len(asked)}, started {win._bridge.started}")
        win.run_dialog = answer(True)
        _click_like_a_person(app, win, chip("away").run_button,
                             where="outside warning, the chip's Run")
        if win._bridge.started != [("script", away)]:
            PROBLEMS.append("Run anyway on a chip did not start the script: "
                            f"{win._bridge.started}")
        win._bridge.started.clear()
        asked.clear()
        _click_like_a_person(app, win, chip("pipe").run_button,
                             where="outside warning, the pipeline chip's Run")
        if win._bridge.started != [("pipeline", pid)] \
                or "Step 2 runs" not in (asked[-1] if asked else ""):
            PROBLEMS.append(f"the pipeline chip's warning: asked {asked}, "
                            f"started {win._bridge.started}")
        win._bridge.started.clear()
        asked.clear()

        win.resize(1200, 720)
        win.set_workspace(True)
        for _ in range(3):
            app.processEvents()
        row("away").activated.emit()
        app.processEvents()
        win.run_dialog = answer(False)
        if _click_like_a_person(app, win, win.detail.run,
                                where="outside warning, the pane's Run"):
            if len(asked) != 1 or win._bridge.started:
                PROBLEMS.append("Cancel on the pane's outside warning: asked "
                                f"{len(asked)}, started {win._bridge.started}")
        win.run_dialog = answer(True)
        _click_like_a_person(app, win, win.detail.run,
                             where="outside warning, the pane's Run")
        if win._bridge.started != [("script", away)]:
            PROBLEMS.append("Run anyway from the pane did not start the script: "
                            f"{win._bridge.started}")
        win._bridge.started.clear()
        asked.clear()
        row("pipe", "pipelines").activated.emit()
        app.processEvents()
        win.run_dialog = answer(False)
        if _click_like_a_person(app, win, win.detail.run,
                                where="outside warning, the pane's Run on a pipeline"):
            if len(asked) != 1 or win._bridge.started \
                    or "Step 2 runs" not in asked[-1]:
                PROBLEMS.append("Cancel on the pane's pipeline warning: asked "
                                f"{asked}, started {win._bridge.started}")
        win.run_dialog = answer(True)
        _click_like_a_person(app, win, win.detail.run,
                             where="outside warning, the pane's Run on a pipeline")
        if win._bridge.started != [("pipeline", pid)]:
            PROBLEMS.append("Run anyway from the pane did not start the pipeline: "
                            f"{win._bridge.started}")
        win.set_workspace(False)
        db.set_favorite_script(away, False)
        db.set_favorite_pipeline(pid, False)
        win.reload()
        app.processEvents()
        asked.clear()
        win._bridge.started.clear()

        win.run_dialog = answer(False, dont_warn=True)
        row("away").run_button.click()
        if win._bridge.started or len(asked) != 1:
            PROBLEMS.append("Cancel on the outside warning still ran, or it never asked")
        if win._settings.get(basefolder.SETTING) is False or saved:
            PROBLEMS.append("Cancel with the box ticked still turned the warning off")
        win.run_dialog = answer(True)
        row("pipe", "pipelines").run_button.click()
        if ("pipeline", pid) not in win._bridge.started or "Step 2 runs" not in asked[-1]:
            PROBLEMS.append(f"the pipeline warning was {asked[-1:]!r}")
        row("in").run_button.click()
        if len(asked) != 2 or ("script", inside) not in win._bridge.started:
            PROBLEMS.append("a script inside the base folder was warned about")
        win.run_dialog = answer(True, dont_warn=True)
        row("away").run_button.click()
        if ("script", away) not in win._bridge.started \
                or win._settings.get(basefolder.SETTING) is not False \
                or not saved or saved[-1].get(basefolder.SETTING) is not False:
            PROBLEMS.append("Run anyway with the box ticked did not run and stop the warning")
        before = len(asked)
        row("away").run_button.click()
        if len(asked) != before:
            PROBLEMS.append("the warning came back after it was turned off")
        # The compact tag: a small icon, its words kept for tooltips and readers.
        badge = row("away").badges[0]
        if badge.objectName() != "tagBadgeIcon" or badge.width() > 16 \
                or badge.accessibleName() != cardstyle.OUTSIDE_BADGE_TEXT \
                or "outside" not in badge.toolTip():
            PROBLEMS.append("the compact outside tag is not the small named icon")
    finally:
        _close_window(app, win)
    print("  [ok] outside warning: asks before a run from the window, Cancel runs "
          "nothing, Run anyway runs, the box turns it off and is saved, pipelines "
          "name their steps, from rows, chips, the pane and Run selected; the "
          "compact tag is a small named icon")


def check_badges_banner_previews(app):
    """Card badges, the group banner, the steps popup and the hover preview."""
    import json
    import sys as _sys
    import tempfile
    from datetime import datetime, timedelta

    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QLabel

    from ryos import cardstyle, sections
    from ryos.db import ScriptDB
    from ryos.qtui.shell import MainWindow
    from ryos.qtui.smalldialogs import GroupBaseDirDialog
    from ryos.themes import REFERENCE

    tmp = Path(tempfile.mkdtemp())
    db = ScriptDB(tmp / "badges.db")
    db.create_group("G", base_dir=str(tmp))
    db.create_group("H")
    asks = db.add("asks", str(tmp / "a.py"), "--p", _sys.executable, "G", 1)
    db.add("plain", str(tmp / "b.py"), "", _sys.executable, "G")
    db.add("loose", str(tmp / "c.py"), "", _sys.executable, "")
    away = db.add("away", str(tmp.parent / "x.py"), "", _sys.executable, "G")
    pid_away = db.create_pipeline("pipeaway", "G")
    db.add_pipeline_step(pid_away, asks)
    db.add_pipeline_step(pid_away, away)
    pid = db.create_pipeline("pipe", "G")
    db.add_pipeline_step(pid, asks)
    second = db.add_pipeline_step(pid, asks)
    db.set_step_trigger_mode(second, "with")
    db.update_pipeline_step_params(second, "--x")
    soon = datetime.now() + timedelta(hours=1)
    every = json.dumps({"minutes": 60})
    db.add_schedule("script", script_id=asks, spec_type="interval", spec=every,
                    enabled=True, next_run_at=soon)
    db.add_schedule("pipeline", pipeline_id=pid, spec_type="interval", spec=every,
                    enabled=True, next_run_at=soon)

    def settle():
        for _ in range(4):
            app.processEvents()

    def window(settings):
        win = MainWindow(REFERENCE["dark"],
                         settings={"quick_run_enabled": False, **settings})
        win.show()
        win.load_from_db(db)
        win.show_group("G")
        settle()
        return win

    def card(win, name, section="scripts"):
        return next(c for c in win.card_lists["G"].section(section).cards
                    if c._name == name)

    win = window({})
    dialogs: list = []
    win.run_dialog = dialogs.append

    # -- badges --------------------------------------------------------------------------
    got = [b.text() for b in card(win, "asks").badges]
    if got != [cardstyle.TEMP_PARAM_BADGE.text, cardstyle.SCRIPT_SCHEDULED_BADGE.text]:
        PROBLEMS.append(f"the script badges were {got}")
    if card(win, "plain").badges:
        PROBLEMS.append("a plain script carried badges")
    away_card = card(win, "away")
    got = [b.text() for b in away_card.badges]
    if got != [cardstyle.OUTSIDE_BADGE_TEXT]:
        PROBLEMS.append(f"the outside-folder script's badges were {got}")
    elif str(tmp) not in away_card.badges[0].toolTip():
        PROBLEMS.append("the outside-folder badge did not name the base folder")
    got = [b.text() for b in card(win, "pipeaway", "pipelines").badges]
    if got != [cardstyle.OUTSIDE_BADGE_TEXT]:
        PROBLEMS.append(f"the pipeline with an outside step had badges {got}")
    elif "Step 2" not in card(win, "pipeaway", "pipelines").badges[0].toolTip():
        PROBLEMS.append("the pipeline badge did not name the step")
    got = [b.text() for b in card(win, "pipe", "pipelines").badges]
    if got != [cardstyle.PIPELINE_SCHEDULED_BADGE.text]:
        PROBLEMS.append(f"the pipeline badges were {got}")

    # -- the group banner ----------------------------------------------------------------
    folder = win.base_folder_button
    if not folder.isVisible() or folder.toolTip() != sections.banner_text(str(tmp)):
        PROBLEMS.append("G's base folder was not in the status bar")
    win.show_group("H")
    win.resize(1200, 700)
    settle()
    if folder.text() != sections.banner_text(""):
        PROBLEMS.append(f"a group with no folder showed {folder.text()!r}, not the hint")
    folder.click()
    if not dialogs or not isinstance(dialogs[-1], GroupBaseDirDialog):
        PROBLEMS.append("clicking the folder did not open the base-folder dialog")
    for group in ("", None):
        win.show_group(group)
        settle()
        if folder.isVisible():
            PROBLEMS.append(f"the status bar showed a base folder on {group!r}")
    win.show_group("G")
    settle()

    # -- a pipeline's steps, from a click on its step count --------------------------------
    steps = card(win, "pipe", "pipelines").steps_label
    release = QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(3, 3),
                          QPointF(steps.mapToGlobal(steps.rect().topLeft())),
                          Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
                          Qt.KeyboardModifier.NoModifier)
    app.sendEvent(steps, release)
    settle()
    popup = getattr(win, "steps_popup", None)
    texts = [w.text() for w in popup.findChildren(QLabel)] if popup else []
    if not popup or not popup.isVisible() or "∥" not in texts or "[--x]" not in texts:
        PROBLEMS.append(f"the steps popup showed {texts}")
    if popup:
        popup.close()

    # -- the hover preview, on compact cards only, and only when it is on ----------------
    if getattr(card(win, "plain"), "preview", None) is not None:
        PROBLEMS.append("a full-size card had a hover preview")
    win.deleteLater()
    win = window({"compact_mode": True})
    # One line has no room for settings badges, but the outside-folder
    # warning stays: a warning a view setting hides is no warning.
    if card(win, "asks").badges:
        PROBLEMS.append("a compact row still showed its settings badges")
    for name, section in (("away", "scripts"), ("pipeaway", "pipelines")):
        got = [b.accessibleName() for b in card(win, name, section).badges]
        if got != [cardstyle.OUTSIDE_BADGE_TEXT]:
            PROBLEMS.append(f"the compact {name!r} row showed {got}, not the outside warning")
    target = card(win, "asks")
    preview = getattr(target, "preview", None)
    if preview is None:
        PROBLEMS.append("a compact card had no hover preview")
    else:
        preview._show()
        texts = [w.text() for w in preview._popup.findChildren(QLabel)]
        if texts[:1] != ["asks"] or "--p" not in texts or "Path" not in texts:
            PROBLEMS.append(f"the preview showed {texts}")
        preview.hide_now()
    # The preview must take no room on the card. As a widget it was an
    # unsized 100x30 box in the card's corner, taking the clicks there: every
    # compact row's star, and the whole Run button of a favourite chip.
    win.show()
    settle()
    for button in (target.fav_button, target.run_button):
        under = target.childAt(button.mapTo(target, button.rect().center()))
        if under is not button and (under is None or not button.isAncestorOf(under)):
            PROBLEMS.append(f"on a compact row, {type(under).__name__} sits over the "
                            f"{button.objectName() or 'button'}, so clicks miss it")
    win.deleteLater()
    win = window({"compact_mode": True, "hover_preview": False})
    if getattr(card(win, "asks"), "preview", None) is not None:
        PROBLEMS.append("hover_preview off still gave a preview")
    win.deleteLater()

    print("  [ok] badges, banner, previews: temp-param and scheduled badges, "
          "outside-folder badge on a script and on a pipeline step, kept on compact rows, "
          "pipeline badge, the status-bar folder or hint and a click to set "
          "it, steps popup with ∥ and overrides, hover preview on compact cards "
          "only and only when on")


def check_header_and_pills(app):
    """The split + Script button, the + after the pills, and the status bar's
    base folder, in every layout and at the narrowest width."""
    import tempfile

    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from ryos import pipelinesteps, sections
    from ryos.db import ScriptDB
    from ryos.qtui.scriptdialog import ScriptDialog
    from ryos.qtui.shell import MainWindow
    from ryos.qtui.smalldialogs import GroupBaseDirDialog, NewGroupDialog
    from ryos.themes import REFERENCE

    def settle():
        for _ in range(5):
            app.processEvents()

    before = len(PROBLEMS)
    for layout in ("normal", "compact", "maximised"):
        tmp = Path(tempfile.mkdtemp())
        long_base = str(tmp / ("a very long folder name " * 4).strip())
        db = ScriptDB(tmp / "head.db")
        for i in range(9):
            db.create_group(f"Group {i}", base_dir=long_base if i == 0 else "")
        db.add("tool", str(tmp / "t.py"), "", "", "Group 0")
        db.add("loose", str(tmp / "l.py"), "", "", "")
        maximised = layout == "maximised"
        win = MainWindow(REFERENCE["light"], settings={
            "quick_run_enabled": False, "compact_mode": layout == "compact",
            "window_width": 1600 if maximised else 480})
        dialogs: list = []
        menus: list = []
        win.run_dialog = dialogs.append
        win.popup = lambda menu, _pos: menus.append(menu)
        win.ask_text = lambda *_a: f"made {len(dialogs)}"
        win.load_from_db(db)
        win.show()
        if maximised:
            win.set_workspace(True)
        settle()
        bar, plus = win.group_tab_bar, win.new_group_button
        tabs = win.group_tabs

        for how in ("click", "Space"):
            dialogs.clear()
            menus.clear()
            for button in (win.add_script_button, win.add_more_button):
                if how == "click":
                    _click_like_a_person(app, win, button,
                                         where=f"{layout} {button.objectName()}")
                else:
                    button.setFocus(Qt.FocusReason.TabFocusReason)
                    QTest.keyClick(button, Qt.Key.Key_Space)
                settle()
            if not dialogs or not isinstance(dialogs[0], ScriptDialog):
                PROBLEMS.append(f"{layout}: {how} on + Script opened {dialogs}")
            offered = [a.text() for a in menus[-1].actions()] if menus else []
            if offered != [pipelinesteps.ADD_PIPELINE_LABEL, "+ Group"]:
                PROBLEMS.append(f"{layout}: {how} on the arrow offered {offered}")
                continue
            dialogs.clear()
            have = len(db.list_pipelines("Group 0"))
            menus[-1].actions()[0].trigger()
            settle()
            if len(db.list_pipelines("Group 0")) != have + 1 or len(dialogs) != 1:
                PROBLEMS.append(f"{layout}: {how} + Pipeline made no pipeline")
            dialogs.clear()
            menus[-1].actions()[1].trigger()
            if not dialogs or not isinstance(dialogs[-1], NewGroupDialog):
                PROBLEMS.append(f"{layout}: {how} + Group opened {dialogs}")

        if maximised:
            if plus.isVisible():
                PROBLEMS.append("maximised: the + pill stayed without its pills")
            win.set_workspace(False)
            settle()
            if not plus.isVisible():
                PROBLEMS.append("restored: the + pill did not come back")
        else:
            if win.minimumSizeHint().width() > 480:
                PROBLEMS.append(f"{layout}: the window cannot be 480 px wide "
                                f"({win.minimumSizeHint().width()})")
            if bar.tab_keys()[:2] != [None, "Group 0"] or bar.tabRect(0).x() != 0:
                PROBLEMS.append(f"{layout}: All was not first and in view at "
                                f"launch (x {bar.tabRect(0).x()})")
            for group in ("Group 0", "Group 4", "Group 8"):
                win.show_group(group)
                settle()
                spot = plus.geometry()
                if (not plus.isVisible() or spot.intersects(bar.geometry())
                        or spot.right() > tabs.width() - 1):
                    PROBLEMS.append(f"{layout}, {group}: the + pill at {spot} "
                                    f"against the pills {bar.geometry()} in "
                                    f"{tabs.width()} px")
            win.show_group("Group 0")
            settle()

        if maximised:
            win.show_group("Group 0")
            settle()
        folder = win.base_folder_button
        suggest, bug = win.suggest_button, win.bug_button
        if (not folder.isVisible() or folder.toolTip() != long_base
                or folder.accessibleName() != f"Base folder: {long_base}"
                or "…" not in folder.text()):
            PROBLEMS.append(f"{layout}: the folder button reads {folder.text()!r}")
        if not (folder.geometry().right() < suggest.geometry().left()
                < bug.geometry().left()):
            PROBLEMS.append(f"{layout}: the status bar overlaps: {folder.geometry()} "
                            f"{suggest.geometry()} {bug.geometry()}")
        dialogs.clear()
        folder.setFocus(Qt.FocusReason.TabFocusReason)
        QTest.keyClick(folder, Qt.Key.Key_Space)
        settle()
        if not dialogs or not isinstance(dialogs[-1], GroupBaseDirDialog):
            PROBLEMS.append(f"{layout}: Space on the folder opened {dialogs}")
        win.show_group("Group 1")
        if not maximised:
            win.resize(1200, 700)
        settle()
        if folder.text() != sections.NO_BASE_DIR:
            PROBLEMS.append(f"{layout}: unset folder reads {folder.text()!r}")
        _close_window(app, win)
    if len(PROBLEMS) == before:
        print("  [ok] header and pills: + Script and its arrow by click and Space, "
              "All first and the + clear of nine groups at 480 px, hidden "
              "maximised, the folder button fits the status bar")


def check_quick_run_from_search(app):
    """Quick Run opens in the search box's place, with what was typed."""
    import tempfile

    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from ryos import sections
    from ryos.db import ScriptDB
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    def settle():
        for _ in range(5):
            app.processEvents()

    before = len(PROBLEMS)
    for layout in ("normal", "compact", "maximised"):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "alpha_tool.py").write_text("print(1)\n", encoding="utf-8")
        db = ScriptDB(tmp / "search.db")
        db.create_group("G", base_dir=str(tmp))
        db.create_group("H")
        db.add("zeta", str(tmp / "z.py"), "", "", "G")
        db.add("loose", str(tmp / "l.py"), "", "", "")

        def make(enabled=True):
            win = MainWindow(REFERENCE["light"], settings={
                "quick_run_enabled": enabled,
                "compact_mode": layout == "compact"})
            win.resize(1600, 900) if layout == "maximised" else win.resize(560, 700)
            win.load_from_db(db)
            win.show()
            win.activateWindow()
            if layout == "maximised":
                win.set_workspace(True)
            win.show_group("G")
            settle()
            return win

        def ctrl_k(win):
            QTest.keyClick(QApplication.focusWidget() or win, Qt.Key.Key_K,
                           Qt.KeyboardModifier.ControlModifier)
            settle()

        win = make()
        box, hint = win.search_box, win.quick_run_button

        def offered():
            return (box.placeholderText() == sections.QUICK_RUN_HINT
                    and hint.isVisible())

        def plain():
            return (box.placeholderText() == sections.SEARCH_HINT
                    and not hint.isVisible())

        def open_bar():
            return next((b for b in win.quick_run_bars.values()
                         if b.isVisible()), None)

        def back(how):
            settle()
            if open_bar() is not None or not win.search_row.isVisible():
                PROBLEMS.append(f"{layout}: after {how} the search row did not "
                                "come back")

        if not offered():
            PROBLEMS.append(f"{layout}: a group with a folder offered no Quick Run")
        tops = {}
        for group in ("G", "H"):
            win.show_group(group)
            settle()
            tops[group] = win.group_tabs.mapTo(win, win.group_tabs.rect().topLeft()).y()
        if tops["G"] != tops["H"] or hint.height() < 24:
            PROBLEMS.append(f"{layout}: the list moves with the Ctrl+K button "
                            f"{tops}, button {hint.height()} px")
        for group in ("H", "", None):
            win.show_group(group)
            box.setFocus()
            settle()
            ctrl_k(win)
            if not plain() or open_bar() is not None:
                PROBLEMS.append(f"{layout}: Quick Run was offered on {group!r}")
        win.show_group("G")
        box.setFocus()
        box.setText("alp")
        settle()
        ctrl_k(win)
        bar = open_bar()
        if bar is None:
            PROBLEMS.append(f"{layout}: Ctrl+K opened no bar")
            _close_window(app, win)
            continue
        row = next(c for c in win.card_lists["G"].section("scripts").cards)
        if (bar.entry.text() != "alp" or win.search_row.isVisible()
                or box.text() or row.isHidden()):
            PROBLEMS.append(f"{layout}: the bar holds {bar.entry.text()!r}, search "
                            f"row shown {win.search_row.isVisible()}")

        def suggested():
            return [bar.suggestions.item(i).text()
                    for i in range(bar.suggestions.count())]

        if not _pump_until(app, lambda: "alpha_tool.py" in suggested()):
            PROBLEMS.append(f"{layout}: the typed text suggested {suggested()}")
        ctrl_k(win)
        if bar.entry.selectedText() != "alp":
            PROBLEMS.append(f"{layout}: Ctrl+K again did not select the text")
        QTest.keyClick(bar.entry, Qt.Key.Key_Escape)
        QTest.keyClick(bar.entry, Qt.Key.Key_Escape)
        back("Esc twice")
        if QApplication.focusWidget() is not box:
            PROBLEMS.append(f"{layout}: Esc left the focus off the search box")
        _click_like_a_person(app, win, hint, where=f"{layout} Ctrl+K hint")
        if open_bar() is None:
            PROBLEMS.append(f"{layout}: the Ctrl+K button opened no bar")
        win.show_group("H")
        back("a group change")
        win.show_group("G")
        win.open_quick_run()
        win.reload()
        back("a reload")
        win.open_quick_run()
        win.go_to("search")
        back("the rail's Search")
        _close_window(app, win)

        win = make(enabled=False)
        box, hint = win.search_box, win.quick_run_button
        box.setFocus()
        ctrl_k(win)
        if not plain() or win.quick_run_bars or not win.search_row.isVisible():
            PROBLEMS.append(f"{layout}: Quick Run was offered with the option off")
        _close_window(app, win)
    if len(PROBLEMS) == before:
        print("  [ok] quick run from the search box: offered only with a folder "
              "and the option on, Ctrl+K carries the text, Esc, a group change, "
              "a reload and the rail bring the search back")


def check_long_text_fits(app):
    """Long paths, folders and parameters must not push the Run button away.

    Found by looking, not by any check: a QLabel's minimum width is its whole
    text, so a long path made each card -- and the page -- wider than the
    window, and the buttons sat off the right edge behind a sideways
    scrollbar. At the default 540 px, every card's Run button must be inside
    the visible list.
    """
    import sys as _sys
    import tempfile

    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QScrollArea

    from ryos.db import ScriptDB
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    tmp = Path(tempfile.mkdtemp())
    deep = tmp.joinpath(*["a-rather-long-folder-name"] * 8)
    deep.mkdir(parents=True)
    db = ScriptDB(tmp / "long.db")
    db.create_group("G", base_dir=str(deep))
    long_script = deep / ("a-script-with-a-very-long-descriptive-name" * 2 + ".py")
    long_script.write_text("x\n", encoding="utf-8")
    sid = db.add("A script whose name is also on the long side of things",
                 str(long_script), "--an --option --list " * 6, _sys.executable, "G")
    db.replace_param_presets(sid, [("long", "--preset " * 20)])
    pid = db.create_pipeline("A pipeline with a name that goes on and on", "G")
    db.add_pipeline_step(pid, sid)

    for compact in (False, True):
        win = MainWindow(REFERENCE["dark"],
                         settings={"quick_run_enabled": True, "compact_mode": compact,
                                   "window_width": 540, "window_height": 640})
        win.resize(540, 640)
        win.show()
        for _ in range(6):
            app.processEvents()
        # Measured, not assumed 540: moving onto a 1.25x screen rounds it.
        width = win.width()
        win.load_from_db(db)
        win.show_group("G")
        for _ in range(6):
            app.processEvents()
        page = win.card_lists["G"]
        scroll = next(w for w in (page.parentWidget(), page.parentWidget().parentWidget())
                      if isinstance(w, QScrollArea))
        viewport = scroll.viewport()
        if scroll.horizontalScrollBar().isVisible():
            PROBLEMS.append(f"long text gave the card list a sideways scrollbar "
                            f"(compact={compact})")
        for card in page.cards:
            right = card.run_button.mapTo(viewport, QPoint(card.run_button.width(), 0)).x()
            if right > viewport.width():
                PROBLEMS.append(f"a {card.drag_payload.kind} card's Run button ends at "
                                f"{right}, past the list's {viewport.width()} px "
                                f"(compact={compact})")
        if win.width() != width:
            PROBLEMS.append(f"long text widened the window from {width} "
                            f"to {win.width()}")
        win.deleteLater()
    print("  [ok] long text fits: long paths, folders and parameters leave every "
          "Run button in view at 540 px, full and compact, no sideways scrollbar")


#: Top-left of the screen the smoke's windows use; set in main().
SMOKE_ORIGIN = (0, 0)


def _smoke_screen(app):
    """A second screen when there is one, so a run never covers the screen
    someone is working on. RYOS_SMOKE_SCREEN=<n> picks another (0 = primary)."""
    import os
    screens = app.screens()
    primary = app.primaryScreen()
    others = [s for s in screens if s is not primary]
    wanted = os.environ.get("RYOS_SMOKE_SCREEN")
    if wanted and wanted.isdigit():
        return screens[min(int(wanted), len(screens) - 1)]
    return others[0] if others else primary


class _KeepOnSmokeScreen:
    """Puts every new top-level window on the smoke screen before it is shown.

    Done on Polish, which Qt sends just before a window first appears, so
    nothing flashes on another screen. A window a check has positioned itself
    (``WA_Moved``) is left where the check put it.
    """

    def __init__(self, app, area):
        from PySide6.QtCore import QEvent, QObject, Qt
        from PySide6.QtWidgets import QWidget

        class Filter(QObject):
            def eventFilter(self, obj, event):           # noqa: N802
                if (event.type() == QEvent.Type.Polish and obj.isWidgetType()
                        and obj.isWindow()
                        and not obj.testAttribute(Qt.WidgetAttribute.WA_Moved)):
                    # QWidget.move, not obj.move: a subclass may define its own.
                    QWidget.move(obj, area.x() + 40, area.y() + 40)
                return False
        self.filter = Filter()
        app.installEventFilter(self.filter)


def check_ticks_are_drawn(app):
    """A ticked box shows a tick, and a chosen radio button a dot.

    Found by looking: styling the indicator replaces Qt's own drawing, so the
    first version filled a ticked box with the accent and nothing more --
    a solid square that did not read as "on". The tick is an SVG named in
    the stylesheet; Qt draws nothing, silently, if it cannot load it.
    """
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import (QCheckBox, QRadioButton, QStyle,
                                   QStyleOptionButton)

    from ryos.qtui.stylesheet import stylesheet as _sheet
    from ryos.themes import REFERENCE, ink_on

    for theme in ("dark", "light"):
        pal = REFERENCE[theme]
        ink = QColor(ink_on(pal["accent"]))
        for cls, element in ((QCheckBox, QStyle.SubElement.SE_CheckBoxIndicator),
                             (QRadioButton, QStyle.SubElement.SE_RadioButtonIndicator)):
            box = cls("x")
            box.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
            box.setStyleSheet(_sheet(pal))
            box.setChecked(True)
            box.show()
            app.processEvents()
            opt = QStyleOptionButton()
            opt.initFrom(box)
            area = box.style().subElementRect(element, opt, box)
            shot = box.grab().toImage()
            scale = shot.devicePixelRatio()
            # A tick: pixels of the ink. A dot: the accent inside a ring of
            # the box colour -- a solid accent disc has no ring, an empty
            # box no accent.
            wanted = ([ink] if cls is QCheckBox
                      else [QColor(pal["accent"]), QColor(pal["card_bg"])])
            counts = [0] * len(wanted)
            cx, cy = area.center().x() * scale, area.center().y() * scale
            inner = 0.8 * min(area.width(), area.height()) / 2 * scale
            for x in range(int(area.left() * scale), int(area.right() * scale)):
                for y in range(int(area.top() * scale), int(area.bottom() * scale)):
                    if (x - cx) ** 2 + (y - cy) ** 2 > inner ** 2:
                        continue        # a round box's corners show the window
                    c = shot.pixelColor(x, y).getRgb()[:3]
                    for i, w in enumerate(wanted):
                        if sum(abs(a - b) for a, b in zip(c, w.getRgb()[:3])) < 40:
                            counts[i] += 1
            if min(counts) < 4:
                PROBLEMS.append(f"{theme}: a checked {cls.__name__} shows no mark "
                                f"inside its box ({counts} px)")
            box.close()
    print("  [ok] ticks: a checked box shows a tick and a chosen radio button a "
          "dot, light and dark")


def check_strip_and_preset(app):
    """The Favorites strip wraps its chips and drops by reading order; a row's
    preset chip chooses, through its menu, what Run passes."""
    from PySide6.QtCore import QPoint

    from ryos import scriptform
    from ryos.qtui.cards import ScriptCard
    from ryos.qtui.dragdrop import CardList, CardPayload
    from ryos.qtui.stylesheet import stylesheet as _sheet
    from ryos.themes import REFERENCE

    pal = REFERENCE["light"]
    strip = CardList("G", flow=True)
    strip.setStyleSheet(_sheet(pal))
    chips = []
    for i in range(5):
        chip = ScriptCard(script_id=i + 1, name=f"favourite number {i + 1}",
                          path="x.py", palette=pal, is_favorite=True, chip=True)
        strip.add_card(chip, "script", i + 1)
        chips.append(chip)
    strip.resize(420, 200)
    strip.show()
    app.processEvents()
    tops = sorted({c.geometry().top() for c in chips})
    if len(tops) < 2:
        PROBLEMS.append(f"the strip did not wrap at 420 px: rows at {tops}")
    if strip.heightForWidth(420) < chips[-1].geometry().bottom():
        PROBLEMS.append("the strip asks for less height than its chips take")
    moving = CardPayload("script", 5, "G")
    second = chips[1].geometry()
    before, rect = strip.flow_insertion_for(moving, QPoint(second.left() + 2,
                                                           second.center().y()))
    if before != 2 or rect is None:
        PROBLEMS.append(f"a drop on chip 2's left half lands before {before}")
    first_on_row_two = next(c for c in chips if c.geometry().top() == tops[1])
    before, _rect = strip.flow_insertion_for(
        moving, QPoint(chips[0].geometry().right() + 1, tops[1] - 1))
    if before != first_on_row_two.drag_payload.item_id:
        PROBLEMS.append(f"a drop past row one's end lands before {before}")
    before, _rect = strip.flow_insertion_for(moving, QPoint(410, 190))
    if before is not None:
        PROBLEMS.append(f"a drop after the last chip lands before {before}")
    strip.hide()
    strip.deleteLater()

    card = ScriptCard(script_id=9, name="presets", path="p.py", palette=pal,
                      param_choices=scriptform.card_param_choices(
                          "--a", [(1, "fast", "--fast")]))
    card.setStyleSheet(_sheet(pal))
    card.show()
    app.processEvents()
    shown: list = []

    def choose_fast(menu, _pos):
        shown.append([a.text() for a in menu.actions()])
        next(a for a in menu.actions() if a.text() == "--fast").trigger()
    card.menu_runner = choose_fast
    if card.params_combo is None or card.params_combo.isVisible() \
            or card.params_pick is None or not card.params_pick.isVisible():
        PROBLEMS.append("a row showed its drop-down, or no preset chip")
    else:
        card.params_pick.click()
        if card.selected_params("") != "--fast" or "--fast" not in card.params_pick.text():
            PROBLEMS.append(f"the preset menu {shown} chose "
                            f"{card.selected_params('')!r}, chip "
                            f"{card.params_pick.text()!r}")
    card.hide()
    card.deleteLater()
    print("  [ok] favourites strip wraps and drops by reading order; "
          "the preset chip's menu chooses what Run passes")


def check_review_fixes(app):
    """What the 2026-09-29 UI review fixed, kept fixed.

    A script's Edit and Run with parameters are in its right-click menu (the
    row shows their buttons only under the pointer); glyph buttons have names
    a screen reader can say; Run history's default is Close, not Clear; a new
    schedule starts on.
    """
    import sys as _sys
    import tempfile

    from PySide6.QtWidgets import QDialogButtonBox

    from ryos import cardmenu
    from ryos.db import ScriptDB
    from ryos.qtui.scriptdialog import ScriptDialog
    from ryos.qtui.shell import MainWindow
    from ryos.qtui.smalldialogs import (PresetEntryDialog, RunHistoryDialog,
                                        ScheduleDialog)
    from ryos.themes import REFERENCE

    tmp = Path(tempfile.mkdtemp())
    script = tmp / "s.py"
    script.write_text("print('hi')\n", encoding="utf-8")
    db = ScriptDB(tmp / "review.db")
    db.create_group("G")
    sid = db.add("tool", str(script), "", _sys.executable, "G")
    win = MainWindow(REFERENCE["light"], settings={"quick_run_enabled": False})
    win.load_from_db(db)
    opened: list = []
    win.run_dialog = lambda dlg: (opened.append(dlg), dlg.reject())
    try:
        keys = [i.key for i in win.card_menu_items(cardmenu.SCRIPT, sid)]
        if keys[:2] != [cardmenu.EDIT, cardmenu.RUN_WITH]:
            PROBLEMS.append(f"the script menu starts {keys[:3]}")
        win.on_card_menu(cardmenu.SCRIPT, sid, cardmenu.EDIT)
        win.on_card_menu(cardmenu.SCRIPT, sid, cardmenu.RUN_WITH)
        kinds = [type(d) for d in opened]
        if kinds != [ScriptDialog, PresetEntryDialog]:
            PROBLEMS.append(f"the menu's Edit / Run with opened {kinds}")

        row = win.card_lists["G"].section("scripts").cards[0]
        names = {b.accessibleName() for b in (row.run_button, row.edit_button,
                                              row.param_button, row.fav_button)}
        if names != {"Run tool", "Edit", "Run with parameters…", "Add to favorites"}:
            PROBLEMS.append(f"row buttons are named {sorted(names)}")
        if not win.new_group_button.accessibleName():
            PROBLEMS.append("the + pill has no name")

        hist = RunHistoryDialog(win, db=db, script_id=sid, title="tool")
        close = hist.findChild(QDialogButtonBox).button(
            QDialogButtonBox.StandardButton.Close)
        if not close.isDefault() or hist.clear_button.autoDefault():
            PROBLEMS.append("Run history's default is not Close")
        hist.deleteLater()

        sched = ScheduleDialog(win, db=db, script_id=sid, title="tool")
        if not sched.enabled.isChecked():
            PROBLEMS.append("a new schedule starts off")
        sched.deleteLater()

        # Options shows labels, stores values, and reads either spelling of a
        # corner: "bottom-right" once fell to Off and was saved as off.
        from ryos.qtui.dialogs import OptionsDialog
        from ryos.qtui.smalldialogs import TempParamDialog
        opts = OptionsDialog({"snap_corner": "bottom-right"}, win)
        combo = opts._rows["snap_corner"].widget
        if combo.currentText() != "Bottom right" \
                or opts.values()["snap_corner"] != "bottom_right":
            PROBLEMS.append(f"snap corner shows {combo.currentText()!r}, "
                            f"saves {opts.values()['snap_corner']!r}")
        opts.deleteLater()
        # The ask-each-run prompt's button runs the script, and says so.
        temp = TempParamDialog(win, title="t")
        ok = temp.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        if ok.text() != "Run":
            PROBLEMS.append(f"the ask-each-run button reads {ok.text()!r}")
        temp.deleteLater()
        # Import: cancelling the Merge / Replace question imports nothing.
        warned: list = []
        win.warn = lambda title, text: warned.append(title)
        win.ask_open_path = lambda _title: str(tmp / "missing.json")
        win.ask_import_mode = lambda: None
        win.import_config()
        if warned:
            PROBLEMS.append("cancelling the import question still imported")
    finally:
        win.close()
        win.deleteLater()
    print("  [ok] review fixes: menu has Edit / Run with, buttons named, "
          "history defaults to Close, new schedules start on")


def check_focus_starts_in_search(app):
    """The window opens with focus in the search box, and a click leaves no
    button holding focus -- the stylesheet draws focus, so the first button
    in the chain looked pressed on every launch, and a clicked Run kept a
    ring. Tab still reaches the buttons."""
    import tempfile

    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from ryos.db import ScriptDB
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    tmp = Path(tempfile.mkdtemp())
    db = ScriptDB(tmp / "focus.db")
    db.create_group("G")
    db.add("tool", str(tmp / "t.py"), "", "", "G")
    win = MainWindow(REFERENCE["light"], settings={"quick_run_enabled": False})
    win.load_from_db(db)
    win.show()
    win.activateWindow()
    app.processEvents()
    try:
        if QApplication.focusWidget() is not win.search_box:
            PROBLEMS.append(f"the window opened with focus on "
                            f"{QApplication.focusWidget()!r}, not the search box")
        card = win.card_lists["G"].section("scripts").cards[0]
        card.run_button.clicked.disconnect()
        QTest.mouseClick(card.run_button, Qt.MouseButton.LeftButton)
        app.processEvents()
        if QApplication.focusWidget() is card.run_button:
            PROBLEMS.append("clicking Run left it holding focus (drawn as a ring)")
        if not card.focusPolicy() & Qt.FocusPolicy.TabFocus \
                or not win.add_script_button.focusPolicy() & Qt.FocusPolicy.TabFocus \
                or not win.add_more_button.focusPolicy() & Qt.FocusPolicy.TabFocus:
            PROBLEMS.append("Tab no longer reaches the rows and header buttons")
    finally:
        win.close()
        win.deleteLater()
    print("  [ok] focus: starts in the search box; clicks leave no button focused; Tab reaches them")


def check_tray_round_trip(app):
    """Issues #21 and #22: minimising can stay on the taskbar, and a window
    hidden to the tray comes back as it went -- maximised if it was, at its
    own place -- whether from the tray icon or a second launch."""
    from types import SimpleNamespace

    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    def window(**settings):
        win = MainWindow(REFERENCE["light"], settings={
            "quick_run_enabled": False, "close_to_tray": True,
            "prompt_close_to_tray": False, "open_on_cursor_monitor": True, **settings})
        win._tray = SimpleNamespace(available=True)
        win.raise_ = lambda: None
        win.activateWindow = lambda: None
        win.set_geometry_string("600x500+40+40")
        win.show()
        app.processEvents()
        return win

    def settle():
        for _ in range(5):
            app.processEvents()

    # Maximised, closed to the tray, back from the tray icon: maximised.
    win = window()
    win.showMaximized()
    settle()
    win.close()
    settle()
    if not win.isHidden():
        PROBLEMS.append("close-to-tray did not hide the window")
    win.restore_from_tray()
    settle()
    if not win.isMaximized():
        PROBLEMS.append("a window maximised when hidden to the tray came back un-maximised (#22)")
    win._quitting = True
    win.close()

    # Normal, relaunched with the cursor on its own monitor: not moved at all.
    win = window()
    here = (0, 0, 1920, 1040)
    win.cursor_area = lambda: here
    win.area_at = lambda _x, _y: here
    moved: list = []
    win.set_geometry_string = lambda g: moved.append(g)
    win.close()
    settle()
    win.restore_from_tray(follow_cursor=True)
    settle()
    if moved or win.geometry_string() != "600x500+40+40":
        PROBLEMS.append(f"a relaunch on the same monitor moved the window: {moved}, "
                        f"now {win.geometry_string()} (#22)")
    win._quitting = True
    win.close()

    # Minimising: to the tray with the option on (the control), and left on
    # the taskbar with it off.
    import time as _time
    for on in (True, False):
        win = window(minimize_to_tray=on)
        win.showMinimized()
        end = _time.time() + 3
        while _time.time() < end and not win.hidden_to_tray:
            app.processEvents()
            _time.sleep(0.02)
        if win.hidden_to_tray != on:
            PROBLEMS.append(f"with Minimise to tray {'on' if on else 'off'}, minimising "
                            f"{'did not hide' if on else 'hid'} the window (#21)")
        win._quitting = True
        win.close()
    print("  [ok] tray: comes back maximised, not moved on its own monitor; "
          "minimise can stay on the taskbar")


def check_keyboard_through_the_list(app):
    """The list works from the keyboard: Down from the search box, arrows
    between rows (favourites, pipelines, scripts), Enter runs, F2 edits, the
    Menu key opens the row's menu, Space ticks it in select mode -- on normal
    rows, compact rows and the maximised list, where the pane follows."""
    import tempfile

    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QContextMenuEvent
    from PySide6.QtTest import QTest

    from ryos.db import ScriptDB
    from ryos.qtui.scriptdialog import ScriptDialog

    tmp = Path(tempfile.mkdtemp())
    db = ScriptDB(tmp / "keys.db")
    db.create_group("G")
    for name in ("alpha", "beta", "gamma"):
        db.add(name, str(tmp / f"{name}.py"), "", "", "G")
    db.create_pipeline("P", "G")
    focused = QApplication.focusWidget

    for surface in ("normal", "compact", "maximised"):
        win = _open_window(app, db, compact=surface == "compact",
                           workspace=surface == "maximised")
        win.activateWindow()
        app.processEvents()
        try:
            page = win.card_lists["G"]
            rows = page.rows()
            names = [r._name for r in rows]
            if names != ["P", "alpha", "beta", "gamma"]:
                PROBLEMS.append(f"{surface}: the keyboard walks the rows as {names}")
            QTest.keyClick(win.search_box, Qt.Key.Key_Down)
            app.processEvents()
            if focused() is not rows[0]:
                PROBLEMS.append(f"{surface}: Down in the search box did not "
                                "reach the first row")
            if not rows[0].property("kbfocus"):
                PROBLEMS.append(f"{surface}: the row the keyboard reached is not marked")
            if surface == "maximised" and win.detail.name.text() != "P":
                PROBLEMS.append("maximised: after Down from the search box the "
                                f"pane shows {win.detail.name.text()!r}, not the "
                                "focused row")
            QTest.keyClick(focused(), Qt.Key.Key_Down)
            QTest.keyClick(focused(), Qt.Key.Key_Down)
            if focused() is not rows[2]:
                PROBLEMS.append(f"{surface}: Down twice did not reach the third row")
            if rows[0].property("kbfocus"):
                PROBLEMS.append(f"{surface}: a row the keyboard left is still marked")
            if surface == "maximised" and win.detail.name.text() != "beta":
                PROBLEMS.append("maximised: the pane did not follow the arrows to "
                                f"beta: {win.detail.name.text()!r}")
            rows[1].setFocus(Qt.FocusReason.MouseFocusReason)
            if rows[1].property("kbfocus"):
                PROBLEMS.append(f"{surface}: a clicked row is marked as the keyboard's")
            rows[2].setFocus(Qt.FocusReason.TabFocusReason)
            QTest.keyClick(focused(), Qt.Key.Key_End)
            QTest.keyClick(focused(), Qt.Key.Key_Down)
            if focused() is not rows[-1]:
                PROBLEMS.append(f"{surface}: End / Down past the end moved off the "
                                "last row")
            ran: list = []
            rows[-1].run_button.clicked.disconnect()
            rows[-1].run_button.clicked.connect(lambda: ran.append(True))
            QTest.keyClick(focused(), Qt.Key.Key_Return)
            if ran != [True]:
                PROBLEMS.append(f"{surface}: Enter on a row did not run it")
            opened: list = []
            win.run_dialog = lambda dlg: (opened.append(type(dlg)), dlg.reject())
            QTest.keyClick(focused(), Qt.Key.Key_F2)
            if opened != [ScriptDialog]:
                PROBLEMS.append(f"{surface}: F2 on a row opened {opened}")
            menus: list = []
            win.popup = lambda menu, _pos: menus.append(menu)
            app.sendEvent(focused(), QContextMenuEvent(
                QContextMenuEvent.Reason.Keyboard, QPoint(4, 4), QPoint(4, 4)))
            if not menus:
                PROBLEMS.append(f"{surface}: the Menu key on a row opened no menu")
            if (not rows[-1].accessibleName().startswith("gamma")
                    or not rows[-1].accessibleDescription()):
                PROBLEMS.append(f"{surface}: a row has no name or key hint for a "
                                "screen reader")
            QTest.mouseClick(win.card_lists["G"].rows()[1], Qt.MouseButton.LeftButton,
                             pos=QPoint(40, 4))
            if win.card_lists["G"].rows()[1].checkbox.isChecked():
                PROBLEMS.append(f"{surface}: a row click ticked a hidden box outside "
                                "select mode")
            win.set_select_mode(True)
            app.processEvents()
            row = win.card_lists["G"].rows()[1]
            row.setFocus()
            QTest.keyClick(row, Qt.Key.Key_Space)
            if not row.checkbox.isChecked():
                PROBLEMS.append(f"{surface}: Space in select mode did not tick the row")
            first = win.card_lists["G"].rows()[0]
            first.setFocus()
            QTest.keyClick(first, Qt.Key.Key_Space)
            if not (hasattr(first, "pipeline_id") and first.checkbox.isChecked()):
                PROBLEMS.append(f"{surface}: Space in select mode did not tick the "
                                "pipeline row")
            win.set_select_mode(False)
        finally:
            _close_window(app, win)
    print("  [ok] keyboard (normal, compact and maximised rows): search -> rows "
          "(marked; a click is not; the pane follows), arrows / End stop at the "
          "end, Enter runs, F2 edits, Menu key opens the menu, Space ticks in "
          "select mode")


def check_search_empty_state(app):
    """A search with no match says so, hides empty sections, and survives a
    reload -- which used to bring every card back under the search."""
    import tempfile

    from ryos import sections
    from ryos.db import ScriptDB
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    tmp = Path(tempfile.mkdtemp())
    db = ScriptDB(tmp / "search.db")
    db.create_group("G")
    db.add("alpha", str(tmp / "a.py"), "", "", "G")
    db.add("beta", str(tmp / "b.py"), "", "", "G")
    win = MainWindow(REFERENCE["light"], settings={"quick_run_enabled": False})
    win.load_from_db(db)
    win.show()
    app.processEvents()
    page = win.card_lists["G"]
    try:
        win.search_box.setText("zzz")
        app.processEvents()
        if not page.no_match.isVisibleTo(win) \
                or page.no_match.text() != sections.no_match_text("zzz") \
                or any(s.isVisibleTo(win) for s in page.sections.values()):
            PROBLEMS.append("a search with no match did not say so, or left empty sections")
        win.search_box.setText("alp")
        app.processEvents()
        shown = [c._name for c in page.cards if c.isVisibleTo(win)]
        if shown != ["alpha"] or page.no_match.isVisibleTo(win):
            PROBLEMS.append(f"searching 'alp' showed {shown}")
        win.reload()
        app.processEvents()
        page = win.card_lists["G"]
        shown = [c._name for c in page.cards if c.isVisibleTo(win)]
        if shown != ["alpha"]:
            PROBLEMS.append(f"after a reload the search showed {shown}")
        win.search_box.setText("")
        app.processEvents()
        page = win.card_lists["G"]
        if len([c for c in page.cards if c.isVisibleTo(win)]) != 2 \
                or not page.sections[sections.SCRIPTS].isVisibleTo(win):
            PROBLEMS.append("clearing the search did not bring everything back")
    finally:
        win.close()
        win.deleteLater()
    print("  [ok] search: no match says so and hides empty sections; a reload keeps the filter")


def check_search_hint_links(app):
    """With no match in the open group, the page links to the groups that have
    one, in every layout, and a click opens that group with the search kept."""
    import tempfile

    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QPushButton

    from ryos.db import ScriptDB
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    tmp = Path(tempfile.mkdtemp())
    db = ScriptDB(tmp / "hint.db")
    for group in ("G", "B", "C"):
        db.create_group(group)
    db.add("alpha", str(tmp / "a.py"), "", "", "G")
    fav = db.add("deploy web", str(tmp / "d1.py"), "", "", "B")
    db.set_favorite_script(fav, True)
    db.add("Deploy db", str(tmp / "d2.py"), "", "", "B")
    db.add("other", str(tmp / "o.py"), "", "", "B")
    db.create_pipeline("deploy all", "B")
    db.add_pipeline_step(db.create_pipeline("nightly", "C"), fav)
    db.add("redeploy", str(tmp / "r.py"), "", "", "C")
    db.add("deploy loose", str(tmp / "l.py"), "", "", "")

    def links(win, group):
        page = win.card_lists.get(group)
        if page is None:
            return []
        return [b for b in page.findChildren(QPushButton)
                if b.objectName() == "groupHintLink" and b.isVisibleTo(win)]

    def any_links(win):
        return [b for b in win.findChildren(QPushButton)
                if b.objectName() == "groupHintLink" and b.isVisibleTo(win)]

    def visible_names(win, group):
        return sorted(c._name for c in win.card_lists[group].cards if c.isVisibleTo(win))

    for layout in ("normal", "compact", "maximised", "select"):
        win = MainWindow(REFERENCE["light"], settings={
            "quick_run_enabled": False, "compact_mode": layout == "compact"})
        win.load_from_db(db)
        win.resize(1200 if layout == "maximised" else 700, 600)
        win.show()
        app.processEvents()
        try:
            if layout == "maximised":
                win.set_workspace(True)
                app.processEvents()
                menus: list = []
                win.popup = lambda menu, _pos: menus.append(menu)
                win.group_picker.click()
                pick = [a for a in menus[-1].actions() if a.text() == "G"] if menus else []
                if not pick:
                    PROBLEMS.append(f"{layout}: the picker does not offer G")
                    continue
                pick[0].trigger()
            else:
                win.show_group("G")
            if layout == "select":
                win.set_select_mode(True)
            app.processEvents()
            win.search_box.setText("deploy")
            app.processEvents()
            shown = [b.text() for b in links(win, "G")]
            if shown != ["B (3)", "C (1)", "Ungrouped (1)"]:
                PROBLEMS.append(f"{layout}: on G with no match the hint offers {shown}")
                continue
            win.reload()
            app.processEvents()
            if [b.text() for b in links(win, "G")] != shown:
                PROBLEMS.append(f"{layout}: a reload lost the hint")
            next(b for b in links(win, "G") if b.text() == "B (3)").click()
            app.processEvents()
            if win.current_group() != "B" or win.search_box.text() != "deploy":
                PROBLEMS.append(f"{layout}: the link opened {win.current_group()!r} "
                                f"with {win.search_box.text()!r}")
            if visible_names(win, "B") != ["Deploy db", "deploy all", "deploy web"]:
                PROBLEMS.append(f"{layout}: B showed {visible_names(win, 'B')}")
            if layout == "maximised" and win.group_picker.text() != "B":
                PROBLEMS.append(f"maximised: the picker reads {win.group_picker.text()!r}")
            if links(win, "B"):
                PROBLEMS.append(f"{layout}: a group with a match showed the hint")
            win.show_group("G")
            app.processEvents()
            next(b for b in links(win, "G") if b.text().startswith("Ungrouped")).click()
            app.processEvents()
            if win.current_group() != "" or visible_names(win, "") != ["deploy loose"]:
                PROBLEMS.append(f"{layout}: the Ungrouped link opened {win.current_group()!r}")
            win.show_group(None)
            app.processEvents()
            if not win.showing_all() or any_links(win):
                PROBLEMS.append(f"{layout}: the All tab showed the hint")
            win.show_group("G")
            win.search_box.setText("zzz")
            app.processEvents()
            if links(win, "G"):
                PROBLEMS.append(f"{layout}: a query matching nowhere showed the hint")
            win.search_box.setText("")
            app.processEvents()
            if any_links(win):
                PROBLEMS.append(f"{layout}: the hint stayed with the search cleared")
            if layout == "normal":
                win.show_group("G")
                win.search_box.setText("deploy")
                app.processEvents()
                win.search_box.setFocus()
                QTest.keyClick(win.search_box, Qt.Key.Key_Down)
                app.processEvents()
                first = links(win, "G")[0]
                if not first.hasFocus():
                    PROBLEMS.append("Down from the search box did not focus the first link")
                QTest.keyClick(first, Qt.Key.Key_Return)
                app.processEvents()
                if win.current_group() != "B":
                    PROBLEMS.append(f"Return on the link opened {win.current_group()!r}")
                win.show_group("G")
                app.processEvents()
                bar = win.group_tab_bar

                def drag_tab(key, to):
                    bar.moveTab(bar.tab_keys().index(key), to)
                    QTest.mouseRelease(bar, Qt.MouseButton.LeftButton)
                    app.processEvents()

                home = bar.tab_keys().index("C")
                drag_tab("C", bar.tab_keys().index("B"))
                moved = [b.text() for b in links(win, "G")]
                if moved != ["C (1)", "B (3)", "Ungrouped (1)"]:
                    PROBLEMS.append(f"after dragging tab C before B the hint offers {moved}")
                drag_tab("C", home)
        finally:
            win.close()
            win.deleteLater()
    print("  [ok] search: no match links to the groups that have one, in every layout")


def check_one_icon_set(app):
    """No button or menu text carries an emoji or a symbol glyph.

    Icons come from qtui/icons.py, drawn in one style and tinted by the theme.
    Glyphs came from two fonts and emoji from the colour-emoji font, in its
    own colours. Kept as text on purpose: the + of "+ Script", the ● outcome
    dots, the ▾/▸ fold arrows, ∥ and → for a step that starts with the one
    above, and the ○/● marks of the highlight choices.
    """
    import tempfile
    import unicodedata

    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QAbstractButton

    from ryos.db import ScriptDB
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    allowed = set("+●○▾▸∥→…—·–")

    def bad(text: str) -> list:
        return [ch for ch in text if ch not in allowed and (
            ord(ch) >= 0x1F000 or unicodedata.category(ch) == "So")]

    tmp = Path(tempfile.mkdtemp())
    db = ScriptDB(tmp / "icons.db")
    db.create_group("G")
    sid = db.add("tool", str(tmp / "t.py"), "", "", "G")
    win = MainWindow(REFERENCE["light"], settings={"quick_run_enabled": False})
    win.load_from_db(db)
    found = []
    menus: list = []
    win.popup = lambda menu, _pos: menus.append(menu)
    win._show_card_menu("script", sid, QPoint(0, 0), "scripts")
    win._show_group_menu("G", QPoint(0, 0))
    for button in win.findChildren(QAbstractButton):
        found += [(type(button).__name__, button.text(), c) for c in bad(button.text())]
    for bar_action in win.menuBar().actions():
        menus.append(bar_action.menu())
    for menu in menus:
        for action in menu.actions():
            found += [("menu", action.text(), c) for c in bad(action.text())]
    if found:
        PROBLEMS.append(f"glyphs or emoji in button and menu text: {found[:6]}")
    win.close()
    win.deleteLater()
    print("  [ok] one icon set: no emoji or symbol glyphs in button or menu text")


def check_bug_report(app):
    """The status bar's bug button and Help -> Report a bug both open a new
    GitHub issue filled in with the versions -- and send nothing."""
    from urllib.parse import parse_qs, urlparse

    from ryos import __version__, bugreport
    from ryos.qtui.shell import MainWindow
    from ryos.qtui.smalldialogs import BugReportDialog
    from ryos.settings import LOG_DIR, LOG_PATH
    from ryos.themes import REFERENCE

    win = MainWindow(REFERENCE["light"], settings={"quick_run_enabled": False,
                                                   "theme": "dark"})
    # One ordered list: the browser must open before the dialog. run_dialog is
    # stubbed, or exec() would block the check.
    events: list = []
    dialogs: list = []
    win.open_url = lambda url: events.append(("url", url))
    win.open_folder = lambda path: events.append(("folder", path))

    def _show(dlg):
        events.append(("dialog", type(dlg)))
        dialogs.append(dlg)
    win.run_dialog = _show
    win.show()
    app.processEvents()
    try:
        if not win.bug_button.isVisible() or win.bug_button.width() < 24 \
                or not win.bug_button.accessibleName():
            PROBLEMS.append("the bug button is missing, too small or unnamed")
        win.bug_button.click()
        win.report_bug_action.trigger()
        opened = [e[1] for e in events if e[0] == "url"]
        if [e[0] for e in events] != ["url", "dialog", "url", "dialog"] \
                or events[1][1] is not BugReportDialog:
            PROBLEMS.append(f"the bug report did not open the link, then the log "
                            f"dialog, twice: {[e[0] for e in events]}")
        if len(opened) != 2:
            PROBLEMS.append(f"the bug button and menu opened {len(opened)} links, not 2")
        else:
            parts = urlparse(opened[0])
            body = parse_qs(parts.query).get("body", [""])[0]
            if not opened[0].startswith(bugreport.NEW_ISSUE) \
                    or f"- RYOS: {__version__}" not in body or "- Theme: dark" not in body:
                PROBLEMS.append(f"the bug report link is not filled in: {opened[0][:120]}")
        if bugreport.OPENED not in win.statusBar().currentMessage():
            PROBLEMS.append("reporting a bug did not say what happened")
        if dialogs:
            dlg = dialogs[0]
            if dlg.path_label.text() != str(LOG_PATH):
                PROBLEMS.append("the bug report dialog does not show the log's path")
            if "script paths and output" not in " ".join(
                    lab.text() for lab in dlg.findChildren(type(dlg.path_label))):
                PROBLEMS.append("the bug report dialog lost the look-first warning")
            events.clear()
            dlg.open_button.click()
            win.open_log_action.trigger()
            if events != [("folder", str(LOG_DIR))] * 2:
                PROBLEMS.append(f"Open log folder did not open the log folder "
                                f"twice: {events}")
            texts = [a.text() for a in win.menuBar().actions()[-1].menu().actions()]
            if texts.index(win.open_log_action.text()) != \
                    texts.index(win.report_bug_action.text()) + 1:
                PROBLEMS.append(f"Open log folder is not right after Report a bug: {texts}")
    finally:
        win.close()
        win.deleteLater()
    print("  [ok] bug report: status-bar button and Help menu open a filled-in issue")


def check_suggestion(app):
    """The status bar's lightbulb and Help -> Suggest a feature both open a
    new, titled, labelled GitHub issue -- no dialog, nothing sent."""
    from urllib.parse import parse_qs, urlparse

    from ryos import __version__, buildinfo, suggestion
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    win = MainWindow(REFERENCE["light"], settings={"quick_run_enabled": False})
    urls: list = []
    dialogs: list = []
    win.open_url = lambda url: urls.append(url)
    win.run_dialog = lambda dlg: dialogs.append(dlg)
    win.show()
    app.processEvents()
    try:
        btn, bug = win.suggest_button, win.bug_button
        if not btn.isVisible() or btn.width() < 24 or not btn.accessibleName():
            PROBLEMS.append("the suggestion button is missing, too small or unnamed")
        if btn.toolTip() != suggestion.TOOLTIP:
            PROBLEMS.append(f"the suggestion button's tooltip: {btn.toolTip()!r}")
        if not btn.x() < bug.x():
            PROBLEMS.append("the suggestion button is not left of the bug button")
        bar = win.statusBar()
        between = [w for w in bar.findChildren(type(btn))
                   if w.isVisible() and btn.x() < w.x() < bug.x()]
        if between:
            PROBLEMS.append("something sits between the suggestion and bug buttons")
        btn.click()
        win.suggest_action.trigger()
        if dialogs:
            PROBLEMS.append("suggesting a feature opened a dialog")
        if len(urls) != 2:
            PROBLEMS.append(f"the suggestion button and menu opened {len(urls)} "
                            f"links, not 2")
        for url in urls:
            query = parse_qs(urlparse(url).query)
            body = query.get("body", [""])[0]
            if query.get("labels") != ["enhancement"] \
                    or query.get("title") != ["Suggestion: "] \
                    or not body.endswith(f"RYOS {__version__} ({buildinfo.describe()})"):
                PROBLEMS.append(f"the suggestion link is not filled in: {url[:120]}")
        if bar.currentMessage() != suggestion.OPENED:
            PROBLEMS.append(f"suggesting did not say what happened: "
                            f"{bar.currentMessage()!r}")
        texts = [a.text() for a in win.menuBar().actions()[-1].menu().actions()]
        want = [win.update_action.text(), win.rollback_action.text(), suggestion.MENU_LABEL,
                win.report_bug_action.text(), win.open_log_action.text()]
        if texts != want:
            PROBLEMS.append(f"the Help menu order is {texts}, not {want}")
    finally:
        win.close()
        win.deleteLater()
    print("  [ok] suggestion: status-bar button and Help menu open a titled, "
          "labelled issue")


def check_newer_database_is_refused(app):
    """Data a newer RYOS reshaped: the window says why and stops, before it
    is built -- and the file is left as it was."""
    import tempfile
    from unittest import mock

    from ryos import db as dbmod
    from ryos.qtui import main as qtmain

    path = Path(tempfile.mkdtemp()) / "newer.db"
    dbmod.ScriptDB(path)
    import sqlite3
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE meta SET value=? WHERE key='compatible_from'",
                     (str(dbmod.COMPATIBLE_FROM + 1),))
    before = path.read_bytes()
    said: list = []
    real = dbmod.ScriptDB
    with mock.patch.object(dbmod, "ScriptDB", side_effect=lambda: real(path)), \
            mock.patch("PySide6.QtWidgets.QMessageBox.critical",
                       side_effect=lambda parent, title, text: said.append((title, text))):
        code = qtmain.run(settings={"auto_check_update": False, "quick_run_enabled": False})
    if code != 1 or not said or "newer RYOS" not in said[0][1]:
        PROBLEMS.append(f"a newer database did not stop the window clearly: {code} {said}")
    if path.read_bytes() != before:
        PROBLEMS.append("the window changed a database a newer RYOS reshaped")
    print("  [ok] newer data: the window says to update, stops, and leaves the file alone")


def check_cli_run_reaches_the_window(app):
    """A run from the command line reaches a running window's row (RELOAD on
    the instance socket) -- without bringing the window forward."""
    import io
    import queue
    import sys as _sys
    import tempfile

    from ryos import cli
    from ryos.db import ScriptDB
    from ryos.qtui.shell import MainWindow
    from ryos.single_instance import RELOAD
    from ryos.themes import REFERENCE

    tmp = Path(tempfile.mkdtemp())
    bad = tmp / "bad.py"
    bad.write_text("import sys\nsys.exit(2)\n", encoding="utf-8")
    db = ScriptDB(tmp / "cli.db")
    db.create_group("G")
    sid = db.add("bad", str(bad), "", _sys.executable, "G")

    win = MainWindow(REFERENCE["light"], settings={"quick_run_enabled": False})
    win.load_from_db(db)
    win.show_group("G")

    class Lock:                     # stands in for the instance lock
        signals: "queue.Queue" = queue.Queue()

        def release(self):
            pass
    win.attach_instance(Lock(), interval_ms=60_000)    # drained by hand below
    restored: list = []
    win.restore_from_tray = lambda **kw: restored.append(kw)

    def row():
        cards = win.card_lists["G"].section("scripts").cards
        return next(c for c in cards if c.script_id == sid)

    try:
        before = row().run_button.property("runState")
        code = cli.main(["run", "bad"], db=db, settings={}, out=io.StringIO(),
                        err=io.StringIO(),
                        notify_window=lambda: Lock.signals.put(RELOAD))
        win._poll_instance()
        app.processEvents()
        if code != 2:
            PROBLEMS.append(f"the CLI run exited {code}, not the script's 2")
        if before == "retry" or row().run_button.property("runState") != "retry":
            PROBLEMS.append("a failed CLI run did not turn the window's row to Retry")
        if restored:
            PROBLEMS.append("RELOAD brought the window forward")
        # A script added from the command line appears in the open window.
        from ryos.single_instance import REBUILD
        added = tmp / "added.py"
        added.write_text("print('added')\n", encoding="utf-8")
        code = cli.main(["add", str(added), "--group", "G", "--name", "from the cli"],
                        db=db, settings={}, out=io.StringIO(), err=io.StringIO(),
                        rebuild_window=lambda: Lock.signals.put(REBUILD))
        win._poll_instance()
        for _ in range(10):
            app.processEvents()
        names = [c.name_label.text() for c in win.card_lists["G"].section("scripts").cards]
        if code != 0 or "from the cli" not in names:
            PROBLEMS.append(f"a script added from the CLI did not appear: {names}")
        if restored:
            PROBLEMS.append("REBUILD brought the window forward")
    finally:
        win.close()
        win.deleteLater()
    print("  [ok] CLI run: a running window's row shows how it went, and stays put; "
          "a script added from the CLI appears")


def check_cli_runs_show_in_the_window(app):
    """A real `ryos pipeline` process shows in the Running list while it runs
    (normal, compact, maximised): read-only, with its step and its output, on
    the cards and the tray; it leaves when it ends or its process is killed."""
    import os
    import subprocess
    import sys as _sys
    import tempfile
    from datetime import datetime, timedelta

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon, QPixmap
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from ryos import activity
    from ryos.db import ScriptDB
    from ryos.qtui.jobs import JobBridge
    from ryos.qtui.tray import Tray
    from ryos.runner import terminate_tree

    data = Path(tempfile.mkdtemp())
    folder = data / "RYOS"
    folder.mkdir()
    db = ScriptDB(folder / "scripts.db")
    db.runs_dir = folder / "runs"
    db.create_group("G")
    gates = [data / "one.go", data / "two.go"]
    steps = []
    for name, gate in zip(("one", "two"), gates):
        path = data / f"{name}.py"
        path.write_text(
            "import pathlib, time\n"
            f"print('from {name}', flush=True)\n"
            "end = time.monotonic() + 60\n"
            f"while not pathlib.Path({str(gate)!r}).exists() and time.monotonic() < end:\n"
            "    time.sleep(0.02)\n", encoding="utf-8")
        steps.append(db.add(name, str(path), "", _sys.executable, "G"))
    long_name = ("a long pipeline name " * 10)[:200].strip()
    ship, long_id = (db.create_pipeline(n, "G") for n in ("ship", long_name))
    for pid in (ship, long_id):
        for sid in steps:
            db.add_pipeline_step(pid, sid)
    db.set_favorite_pipeline(ship, True)
    env = {**os.environ, "APPDATA": str(data), "LOCALAPPDATA": str(data / "local"),
           "RYOS_NO_REGISTRY": "1", "RYOS_NO_TOASTS": "1", "PYTHONIOENCODING": "utf-8"}
    root = Path(__file__).resolve().parents[1]
    pix = QPixmap(16, 16)
    pix.fill()
    started: list = []

    def start(name):
        started.append(subprocess.Popen(
            [_sys.executable, "-m", "ryos", "pipeline", name], cwd=root, env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        return started[-1]

    def run_in(mode, **window):
        def problem(text):
            PROBLEMS.append(f"CLI runs ({mode}): {text}")

        for gate in gates:
            gate.unlink(missing_ok=True)
        bridge = JobBridge(db, {"max_parallel_jobs": 4})
        win = _open_window(app, db, bridge=bridge, **window)
        restored: list = []
        win.restore_from_tray = lambda **kw: restored.append(kw)
        tray = Tray(QIcon(pix), title="RYOS test")
        win.attach_tray(tray)
        win.attach_live_runs(folder / "live", interval_ms=50)

        def row():
            return next((r for r in win.running._rows.values() if r.elsewhere), None)

        def output():
            pane = win.active_output_pane()
            return pane.plain_text() if pane is not None else ""

        def cards():
            pages = [*win.card_lists.values(), *win.all_pages.values()]
            return [c for page in pages for c in [*page.cards, *page.favorite_cards]
                    if getattr(c, "pipeline_id", None) == ship]

        proc = start("ship")
        try:
            if not _pump_until(app, lambda: row() is not None
                               and "Step 1/2: one" in row().job.name, 30):
                problem("the run never appeared at step 1/2")
                return
            r = row()
            r.tick()
            if r.stop_button is not None or not r.output_button.isVisibleTo(win):
                problem("the row has a Stop, or no Output button")
            if "Step 1/2: one" not in r.name_label.full_text():
                problem(f"the row reads {r.name_label.full_text()!r}")
            if not r.estimate_label.isVisibleTo(win) or r.estimate_label.full_text() != "CLI":
                problem(f"the note reads {r.estimate_label.full_text()!r}")
            r.job.last_output_at = datetime.now() - timedelta(minutes=3, seconds=5)
            r.tick()
            if r.estimate_label.full_text() != "CLI  \u00b7  quiet for 3 min":
                problem(f"three quiet minutes read {r.estimate_label.full_text()!r}")
            if r.output_button.height() < 24 or r.output_button.width() < 24:
                problem(f"the Output button is {r.output_button.size()}")
            if not r.output_button.accessibleName().startswith("Show output of ship"):
                problem(f"the button is named {r.output_button.accessibleName()!r}")
            shown = cards()
            if len(shown) < 4 or {c._last_status for c in shown} != {"running"}:
                problem(f"the cards say {[c._last_status for c in shown]}")
            if any(c.run_button.property("runState") == "stop" for c in shown):
                problem("a card offers Stop for a run of the command line")
            labels = [a.text() for a in tray.menu.actions()]
            if not labels[0].startswith("CLI: ship"):
                problem(f"the tray lists {labels}")
            if window.get("workspace"):
                win.select_item("pipeline", ship)
                if "CLI" not in win.detail.live.full_text():
                    problem(f"the pane reads {win.detail.live.full_text()!r}")
                if not win.activity_status.text().startswith("1 running"):
                    problem(f"the status bar reads {win.activity_status.text()!r}")

            if not _pump_until(app, lambda: any(
                    "from one" in p.read_text(encoding="utf-8")
                    for p in (folder / "runs").glob(f"{r.job.output_key}.txt")), 20):
                problem("the run's output never reached its file")
            QApplication.setActiveWindow(win)
            (win.detail.run if window.get("workspace") else win.search_box).setFocus()
            app.processEvents()
            for _ in range(120):
                if app.focusWidget() is r.output_button:
                    break
                QTest.keyClick(app.focusWidget() or win, Qt.Key.Key_Tab)
            else:
                problem("Tab never reaches the Output button")
                r.output_button.setFocus()
            QTest.keyClick(r.output_button, Qt.Key.Key_Space)
            if "from one" not in output():
                problem(f"right after the press the output reads {output()!r}")
            if app.focusWidget() is not r.output_button:
                problem("opening the output moved the focus")
            if not win.active_output_pane().isVisibleTo(win):
                problem("the output did not come into view")
            if "from one" in win._output_tabs["all"].plain_text():
                problem("a CLI run's output reached the All tab")
            tab = win._output_tabs[r.job.tab_key]

            gates[0].write_text("", encoding="utf-8")
            if not _pump_until(app, lambda: "Step 2/2: two" in r.job.name, 20):
                problem(f"the row never reached step 2/2: {r.job.name!r}")
            if not _pump_until(app, lambda: "from two" in tab.plain_text(), 20):
                problem("the open output did not grow")
            gates[1].write_text("", encoding="utf-8")
            if not _pump_until(app, lambda: win.running.count == 0, 20):
                problem("the ended run kept its row")
            if not _pump_until(app, lambda: "Pipeline complete" in tab.plain_text(), 5):
                problem("the end of the output is missing from its tab")
            if {c._last_status for c in cards()} != {"ok"}:
                problem(f"after the end the cards say {[c._last_status for c in cards()]}")
            if any(a.text().startswith("CLI") for a in tray.menu.actions()):
                problem("the tray kept the ended run")
            if restored:
                problem("the run brought the window forward")
            proc.wait(20)

            gates[0].unlink()
            gates[1].unlink()
            proc = start(long_name)
            if not _pump_until(app, lambda: row() is not None
                               and "Step 1/2" in row().job.name, 30):
                problem("the second run never appeared")
                return
            if window.get("workspace"):
                r = row()
                segoe_width = 81
                wider = max(1.0, r.name_label.fontMetrics().horizontalAdvance(
                    "Step 1/2: one") / segoe_width)
                for width, step in ((activity.WIDTH, "Step 1/2: one"), (220, "1/2: one")):
                    win.outer.setSizes([380, 1160 - width, width])
                    _pump_until(app, lambda: win.activity.width() == width, 2)
                    for _ in range(3):
                        app.processEvents()
                    box = r.output_button.geometry()
                    if win.activity.width() != width or not r.rect().contains(box):
                        problem(f"at {win.activity.width()} px the button is at {box}")
                    if (r.time_label.isVisibleTo(win) or not r.time_line.isVisibleTo(win)
                            or r.time_line.y() < r.name_label.geometry().bottom()
                            or r.name_label.width() < r.time_line.width() + box.width()):
                        problem(f"at {width} px the name does not have a line to itself")
                    beside = width - r.name_label.width()
                    scaled = beside + round(wider * r.name_label.width())
                    win.outer.setSizes([380, 1160 - scaled, scaled])
                    _pump_until(app, lambda: win.activity.width() == scaled, 2)
                    for _ in range(3):
                        app.processEvents()
                    if step not in r.name_label.text():
                        problem(f"at {width} px (drawn at {scaled}) a long name reads "
                                f"{r.name_label.text()!r}, without {step!r}")
                    if r.time_line.text() != r.time_line.full_text():
                        problem(f"at {width} px (drawn at {scaled}) the time is cut: "
                                f"{r.time_line.text()!r}")
                if "Step 1/2" not in r.name_label.toolTip():
                    problem("a cut name does not give its step in the tooltip")
            if window.get("compact"):
                asked: list = []
                win.ask_yes_no = lambda *a: bool(asked.append(a))
                if not win.quit_app() or asked:
                    problem(f"quitting asked about a run of the command line: {asked}")
                if proc.poll() is not None or win._live_timer.isActive():
                    problem("quitting stopped the run, or left the window looking")
                return
            terminate_tree(proc)
            if not _pump_until(app, lambda: win.running.count == 0, 20):
                problem("a killed run kept its row")
            if any((folder / "live").iterdir()):
                problem("a killed run left its record behind")
        finally:
            terminate_tree(proc)
            proc.wait(20)
            win._live_timer.stop()
            tray.stop()
            bridge.stop()
            _close_window(app, win)

    try:
        run_in("normal")
        run_in("compact", compact=True)
        run_in("maximised", workspace=True)
        _many_cli_runs(app)
        _rows_never_flash_a_window(app)
        _open_cli_output(app)
        for workspace in (False, True):
            _cli_run_ends_while_the_database_is_locked(app, workspace)
    finally:
        for proc in started:
            terminate_tree(proc)
    print("  [ok] CLI runs: a real one shows with its step, note and output (normal, "
          "compact, Activity bar), on its cards and in the tray; it leaves when it "
          "ends or is killed")


def _rows_never_flash_a_window(app) -> None:
    from PySide6.QtCore import QEvent, QObject

    from ryos.jobs import Job
    from ryos.qtui.running import RunningRow
    from ryos.themes import REFERENCE

    shown: list = []

    class Watch(QObject):
        def eventFilter(self, obj, event):
            if event.type() == QEvent.Type.Show and obj.isWidgetType() and obj.isWindow():
                shown.append(f"{type(obj).__name__} {obj.objectName()}")
            return False

    watch = Watch()
    app.installEventFilter(watch)
    try:
        for elsewhere in (False, True):
            job = Job(1, "script", 1, None, "a", "t", "G", trigger="cli", usual_seconds=5)
            job.elsewhere, job.last_output_at = elsewhere, job.start_time
            row = RunningRow(job, REFERENCE["light"])
            for narrow in (True, False):
                row.set_narrow(narrow)
            row.deleteLater()
    finally:
        app.removeEventFilter(watch)
    if shown:
        PROBLEMS.append(f"building a running row showed windows of its own: {shown}")


def _open_cli_output(app) -> None:
    """An open tab of a command-line run: Find is left alone while nothing
    comes, a file that stops being readable is said once, and the folded bar
    counts a run that failed, not one that was stopped. A history that cannot
    be read keeps no ended run in the list."""
    import sqlite3
    import sys as _sys
    import tempfile

    from ryos import outputpanel, runoutput
    from ryos.db import ScriptDB
    from ryos.headless import SCRIPT, HeadlessRunner, resolve
    from ryos.qtui.jobs import JobBridge

    tmp = Path(tempfile.mkdtemp())
    db = ScriptDB(tmp / "open.db")
    db.runs_dir = tmp / "runs"
    db.create_group("G")
    gate = tmp / "go"
    path = tmp / "bad.py"
    path.write_text(
        "import pathlib, sys, time\nprint('needle', flush=True)\n"
        "end = time.monotonic() + 60\n"
        f"while not pathlib.Path({str(gate)!r}).exists() and time.monotonic() < end:\n"
        "    time.sleep(0.02)\nsys.exit(3)\n", encoding="utf-8")
    db.add("bad", str(path), "", _sys.executable, "G")
    runner = HeadlessRunner(db, {}, live_dir=tmp / "live")
    bridge = JobBridge(db, {"max_parallel_jobs": 4})
    win = _open_window(app, db, bridge=bridge)
    win.attach_live_runs(tmp / "live", interval_ms=60_000)
    said: list = []
    win.statusBar().messageChanged.connect(said.append)

    def step_until(predicate):
        def stepped():
            runner.step()
            return predicate()
        return _pump_until(app, stepped, 20)

    def open_one():
        run = runner.start_script(resolve(db, SCRIPT, "bad"))
        step_until(lambda: "needle" in run.lines)
        win._poll_live_runs()
        live = win._live.all()[0]
        win._show_live_output(live)
        return run, live.tab_key

    try:
        run, key = open_one()
        out = win._live_outputs[key]
        if "needle" not in win._output_tabs[key].plain_text():
            PROBLEMS.append("open CLI output: the tab is empty")
        timer = win._output_search_timer
        win.output_find.setText("needle")
        timer.stop()
        win._poll_live_runs()
        if timer.isActive():
            PROBLEMS.append("open CLI output: a poll with nothing new searched again")
        with open(out.tail.path, "ab") as file:
            file.write(b"needle again\n")
        win.output_tabs.setCurrentWidget(win._output_tabs["all"])
        win.output_find.setText("other")
        timer.stop()
        win._poll_live_runs()
        if timer.isActive():
            PROBLEMS.append("open CLI output: new text searched the tab in front")
        win.output_tabs.setCurrentWidget(win._output_tabs[key])
        with open(out.tail.path, "ab") as file:
            file.write(b"needle more\n")
        timer.stop()
        win._poll_live_runs()
        if not timer.isActive():
            PROBLEMS.append("open CLI output: new text did not search its own tab again")

        real = out.tail
        out.tail = runoutput.Tail(tmp)
        for _ in range(3):
            win._poll_live_runs()
            win.statusBar().clearMessage()
        told = [m for m in said if m.startswith(outputpanel.OUTPUT_UNREADABLE)]
        if told != [f"{outputpanel.OUTPUT_UNREADABLE} {tmp}"]:
            PROBLEMS.append(f"open CLI output: an unreadable file said {told}")
        if "needle" not in win._output_tabs[key].plain_text():
            PROBLEMS.append("open CLI output: an unreadable file emptied the tab")
        out.tail = real
        win._poll_live_runs()

        win.set_output_expanded(False)
        gate.write_text("", encoding="utf-8")
        step_until(lambda: run.done)
        win._poll_live_runs()
        want = outputpanel.folded_summary(1, 1)
        if win.output_title.text() != want:
            PROBLEMS.append(f"open CLI output: after a failed run the folded bar reads "
                            f"{win.output_title.text()!r}, not {want!r}")
        gate.unlink()
        run, _key = open_one()
        win.set_output_expanded(False)
        runner.stop(run)
        step_until(lambda: run.done)
        win._poll_live_runs()
        want = outputpanel.folded_summary(2, 1)
        if win.output_title.text() != want:
            PROBLEMS.append(f"open CLI output: after a stopped run the folded bar reads "
                            f"{win.output_title.text()!r}, not {want!r}")

        run, _key = open_one()
        runner.stop(run)
        step_until(lambda: run.done)
        refreshed: list = []

        def locked(*_args, **_kwargs):
            raise sqlite3.OperationalError("database is locked")

        db.list_runs = locked
        win._refresh_card_statuses = lambda: refreshed.append("cards")
        win._sync_tray = lambda: refreshed.append("tray")
        try:
            win._poll_live_runs()
        except sqlite3.OperationalError as e:
            PROBLEMS.append(f"open CLI output: a failed history read raised: {e}")
        finally:
            del db.list_runs, win._refresh_card_statuses, win._sync_tray
        if win.running.count:
            PROBLEMS.append("open CLI output: after a failed history read the ended "
                            "run is still listed")
        if refreshed != ["cards", "tray"]:
            PROBLEMS.append(f"open CLI output: after a failed history read only "
                            f"{refreshed} were refreshed")
    finally:
        runner.stop_all()
        win._live_timer.stop()
        bridge.stop()
        _close_window(app, win)


def _cli_run_ends_while_the_database_is_locked(app, workspace: bool) -> None:
    """The row goes at once; the tray, the card and the folded bar follow at
    the first poll that can read the database again."""
    import sqlite3
    import sys as _sys
    import tempfile
    from types import SimpleNamespace

    from ryos import outputpanel
    from ryos.db import ScriptDB
    from ryos.headless import SCRIPT, HeadlessRunner, resolve
    from ryos.qtui.jobs import JobBridge

    where = "maximised" if workspace else "normal"

    def problem(text):
        PROBLEMS.append(f"CLI run ends, database locked ({where}): {text}")

    tmp = Path(tempfile.mkdtemp())
    db = ScriptDB(tmp / "locked.db")
    db.runs_dir = tmp / "runs"
    db.create_group("G")
    gate = tmp / "go"
    path = tmp / "bad.py"
    path.write_text(
        "import pathlib, sys, time\nprint('up', flush=True)\n"
        "end = time.monotonic() + 60\n"
        f"while not pathlib.Path({str(gate)!r}).exists() and time.monotonic() < end:\n"
        "    time.sleep(0.02)\nsys.exit(3)\n", encoding="utf-8")
    sid = db.add("bad", str(path), "", _sys.executable, "G")
    runner = HeadlessRunner(db, {}, live_dir=tmp / "live")
    bridge = JobBridge(db, {"max_parallel_jobs": 4})
    win = _open_window(app, db, bridge=bridge, workspace=workspace)
    listed: list = []
    win._tray = SimpleNamespace(
        available=True, set_jobs=lambda jobs, notes: listed.__setitem__(slice(None), jobs))
    win.attach_live_runs(tmp / "live", interval_ms=60_000)

    def step_until(predicate):
        def stepped():
            runner.step()
            return predicate()
        return _pump_until(app, stepped, 20)

    def said_by_cards():
        pages = [*win.card_lists.values(), *win.all_pages.values()]
        return {c._last_status for page in pages for c in [*page.cards, *page.favorite_cards]
                if getattr(c, "script_id", None) == sid}

    refused: list = []

    def locked():
        refused.append(1)
        raise sqlite3.OperationalError("database is locked")

    def poll():
        try:
            win._poll_live_runs()
        except sqlite3.Error as e:
            problem(f"the poll raised: {e}")

    hook = _sys.excepthook
    _sys.excepthook = lambda _kind, error, _trace: problem(f"a slot raised: {error}")
    try:
        run = runner.start_script(resolve(db, SCRIPT, "bad"))
        step_until(lambda: "up" in run.lines)
        poll()
        win._show_live_output(win._live.all()[0])
        win.set_output_expanded(False)
        if [name for _id, name in listed] != ["CLI: bad"] or said_by_cards() != {"running"}:
            problem(f"before it ends the tray lists {listed}, the cards say "
                    f"{said_by_cards()}")
        gate.write_text("", encoding="utf-8")
        step_until(lambda: run.done)
        db._connect = locked
        try:
            for _ in range(2):
                before = len(refused)
                poll()
                if win.running.count:
                    problem("the ended run kept its row")
                if len(refused) == before:
                    problem("a poll did not try the owed refresh")
        finally:
            del db._connect
        poll()
        if listed:
            problem(f"the tray still lists {listed}")
        if said_by_cards() != {"error"}:
            problem(f"the cards say {said_by_cards()}")
        want = outputpanel.folded_summary(1, 1)
        if win.output_title.text() != want:
            problem(f"the folded bar reads {win.output_title.text()!r}, not {want!r}")
        db._connect = locked
        try:
            before = len(refused)
            poll()
            if len(refused) != before:
                problem("a refresh that was done is done again")
        finally:
            del db._connect
    finally:
        runner.stop_all()
        win._live_timer.stop()
        _sys.excepthook = hook
        win._tray = None
        bridge.stop()
        _close_window(app, win)


def _many_cli_runs(app) -> None:
    import tempfile
    from datetime import datetime

    from ryos.jobs import Job
    from ryos.liveruns import SHOWN, LiveRecord, LiveRuns
    from ryos.qtui.running import RunningSection
    from ryos.themes import REFERENCE

    folder = Path(tempfile.mkdtemp()) / "live"
    records = []
    for i in range(SHOWN + 2):
        job = Job(1, "script", i, None, f"run {i}", "t", "G", trigger="cli")
        job.start_time = datetime(2026, 1, 1, 10, 0, i)
        records.append(LiveRecord(folder, job))
    runs = LiveRuns(folder)
    section = RunningSection(REFERENCE["light"])
    section.add(Job(1, "script", 99, None, "own", "own", "G"))

    def drawn():
        rows = [section._col.itemAt(i).widget() for i in range(section._col.count())]
        return [w.job.name for w in rows if hasattr(w, "job")]

    def look():
        runs.poll()
        section.show_elsewhere(runs.all())

    look()
    if (drawn(), section.count) != (["own"] + [f"run {i}" for i in range(2, 7)], 8):
        PROBLEMS.append(f"many CLI runs: {section.count} counted, drawn {drawn()}")
    if section.more_label.full_text() != "and 2 more from the command line" \
            or not section.more_label.isVisibleTo(section):
        PROBLEMS.append(f"many CLI runs: the last line reads "
                        f"{section.more_label.full_text()!r}")
    records.pop().close()
    look()
    if (drawn(), section.count) != (["own"] + [f"run {i}" for i in range(1, 6)], 7):
        PROBLEMS.append(f"many CLI runs, one ended: {section.count} counted, "
                        f"drawn {drawn()}")
    for record in records:
        record.close()
    look()
    if (drawn(), section.count) != (["own"], 1) or section.more_label.isVisibleTo(section):
        PROBLEMS.append(f"many CLI runs, all ended: {section.count} counted, "
                        f"drawn {drawn()}")
    section.clear()
    section.deleteLater()


def check_run_becomes_stop(app):
    """While a row's own run is going, its Run is Stop -- pressed again it
    only started a second copy. A script running only as a pipeline's step
    keeps Run: stopping it from its row would stop the pipeline."""
    import sys as _sys
    import tempfile
    import time as _time

    from ryos.db import ScriptDB
    from ryos.qtui.jobs import JobBridge
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    tmp = Path(tempfile.mkdtemp())
    slow = tmp / "slow.py"
    slow.write_text("import time\nprint('working', flush=True)\ntime.sleep(20)\n",
                    encoding="utf-8")
    db = ScriptDB(tmp / "stop.db")
    db.create_group("G")
    sid = db.add("slow", str(slow), "", _sys.executable, "G")
    other = db.add("step", str(slow), "", _sys.executable, "G")
    pid = db.create_pipeline("P", "G")
    db.add_pipeline_step(pid, other)

    win = MainWindow(REFERENCE["light"], settings={"quick_run_enabled": False})
    bridge = JobBridge(db, {"max_parallel_jobs": 4})
    win.attach_jobs(bridge)
    bridge.start()
    win.load_from_db(db)
    win.show_group("G")

    def pump_until(predicate, timeout=10.0):
        end = _time.time() + timeout
        while _time.time() < end and not predicate():
            app.processEvents()
            _time.sleep(0.02)
        return predicate()

    def row(kind, item_id):
        page = win.card_lists["G"]
        cards = page.section("pipelines" if kind == "pipeline" else "scripts").cards
        return next(c for c in cards if getattr(c, f"{kind}_id") == item_id)

    try:
        row("script", sid).run_button.click()
        if not pump_until(lambda: row("script", sid).run_button.property("runState") == "stop"):
            PROBLEMS.append("a running script's Run did not become Stop")
        row("pipeline", pid).run_button.click()
        pump_until(lambda: row("pipeline", pid).run_button.property("runState") == "stop")
        step_row = row("script", other)
        if step_row.run_button.property("runState") == "stop":
            PROBLEMS.append("a script running only as a pipeline's step showed Stop")
        # Pressing Stop stops that run -- and starts no second copy.
        jobs_before = len(bridge.registry)
        row("script", sid).run_button.click()
        if len(bridge.registry) > jobs_before:
            PROBLEMS.append("Stop on a row started another copy")
        if not pump_until(lambda: not any(
                j.script_id == sid and j.kind == "script" for j in bridge.registry.all())):
            PROBLEMS.append("Stop on a row did not stop its run")
        if not pump_until(lambda: row("script", sid).run_button.property("runState") != "stop"):
            PROBLEMS.append("after its run stopped, the row still showed Stop")
        if row("pipeline", pid).run_button.property("runState") != "stop":
            PROBLEMS.append("stopping one row's run touched the pipeline's")
    finally:
        for job in list(bridge.registry.all()):
            win._stop_job(job)
        pump_until(lambda: len(bridge.registry) == 0, 10)
        bridge.stop()
        win.close()
        win.deleteLater()
    print("  [ok] run becomes stop: a row's own run shows Stop and stops just it; "
          "a pipeline's step keeps Run")


def check_row_clicks_on_chip_and_pane(app):
    """Real clicks on a favourite chip, a maximised row and the detail pane:
    Run starts, turns to Retry after a failure and to Stop while running, a
    second press stops and starts nothing, and the star adds and removes the
    favourite -- each click first checked to land on the button."""
    import sys as _sys
    import tempfile

    from PySide6.QtCore import QPoint

    from ryos import detail
    from ryos.db import ScriptDB
    from ryos.qtui.jobs import JobBridge

    tmp = Path(tempfile.mkdtemp())
    (tmp / "fail.py").write_text(
        "import sys\nprint('failing', flush=True)\nsys.exit(3)\n", encoding="utf-8")
    (tmp / "slow.py").write_text(
        "import time\nprint('working', flush=True)\ntime.sleep(20)\n",
        encoding="utf-8")
    db = ScriptDB(tmp / "clicks.db")
    db.create_group("G")
    fid = db.add("fail", str(tmp / "fail.py"), "", _sys.executable, "G")
    sid = db.add("slow", str(tmp / "slow.py"), "", _sys.executable, "G")
    db.set_favorite_script(fid, True)
    db.set_favorite_script(sid, True)

    bridge = JobBridge(db, {"max_parallel_jobs": 4})
    win = _open_window(app, db, bridge=bridge)

    def runs(item_id):
        return len(db.list_runs(script_id=item_id))

    def running(item_id):
        return any(j.script_id == item_id and j.kind == "script"
                   for j in bridge.registry.all())

    def chip(name):
        return next((c for c in win.card_lists["G"].favorite_cards
                     if c._name == name), None)

    def row(name):
        return next(c for c in win.card_lists["G"].section("scripts").cards
                    if c._name == name)

    def state(card):
        return card.run_button.property("runState")

    def chip_names():
        return [c._name for c in win.card_lists["G"].favorite_cards]

    def stored(item_id):
        return bool(next(r for r in db.list_all() if r[0] == item_id)[10])

    def settled(predicate, what, timeout=8.0):
        if not _pump_until(app, predicate, timeout):
            PROBLEMS.append(what)
            return False
        return True

    try:
        if _click_like_a_person(app, win, chip("fail").run_button,
                                where="F: the fail chip's Run"):
            settled(lambda: runs(fid) == 1 and state(chip("fail")) == "retry",
                    "F: a click on a chip's Run did not run the script once and "
                    "turn the chip to Retry")
            if state(row("fail")) != "retry":
                PROBLEMS.append("F: the chip failed but its row did not show Retry")
            if _click_like_a_person(app, win, chip("fail").run_button,
                                    where="F: the fail chip's Retry"):
                settled(lambda: runs(fid) == 2,
                        "F: a click on a chip's Retry did not run the script again")

        if _click_like_a_person(app, win, chip("slow").run_button,
                                where="F: the slow chip's Run"):
            if settled(lambda: state(chip("slow")) == "stop"
                       and state(row("slow")) == "stop",
                       "F: a running script's chip and row did not both show Stop"):
                held = len(bridge.registry)
                _click_like_a_person(app, win, chip("slow").run_button,
                                     where="F: the slow chip's Stop")
                if len(bridge.registry) > held:
                    PROBLEMS.append("F: Stop on a chip started another copy")
                settled(lambda: not running(sid),
                        "F: Stop on a chip did not end the run")
                settled(lambda: state(chip("slow")) != "stop"
                        and state(row("slow")) != "stop",
                        "F: after its run stopped, the chip or row still showed Stop")

        if _click_like_a_person(app, win, row("slow").fav_button,
                                where="F: the slow row's star"):
            settled(lambda: chip("slow") is None and not stored(sid),
                    "F: unstarring from the row left a chip in Favorites")
            row("slow").set_hovered(True)
            if _click_like_a_person(app, win, row("slow").fav_button,
                                    where="F: the slow row's star, to star again"):
                settled(lambda: chip("slow") is not None and stored(sid),
                        "F: starring from the row did not bring its chip back")

        win.set_workspace(True)
        for _ in range(3):
            app.processEvents()
        if not win.workspace:
            PROBLEMS.append("D: the maximised layout did not turn on")
            return
        if _click_like_a_person(app, win, row("fail"),
                                pos=QPoint(row("fail").width() // 2, 4),
                                where="D: the fail row's body"):
            if win.detail.name.text() != "fail":
                PROBLEMS.append("D: clicking a row's body showed "
                                f"{win.detail.name.text()!r} in the pane")
            if win.detail.run.text() != detail.run_label("error"):
                PROBLEMS.append("D: after a failure the pane's Run reads "
                                f"{win.detail.run.text()!r}")
            before = runs(fid)
            if _click_like_a_person(app, win, win.detail.run,
                                    where="D: the pane's Retry"):
                settled(lambda: runs(fid) == before + 1,
                        "D: a click on the pane's Retry did not run the script")

        if _click_like_a_person(app, win, row("slow"),
                                pos=QPoint(row("slow").width() // 2, 4),
                                where="D: the slow row's body"):
            if _click_like_a_person(app, win, win.detail.run,
                                    where="D: the pane's Run"):
                if settled(lambda: win.detail.run.property("runState") == "stop"
                           and state(row("slow")) == "stop",
                           "D: the pane and the row did not both show Stop"):
                    held = len(bridge.registry)
                    _click_like_a_person(app, win, win.detail.run,
                                         where="D: the pane's Stop")
                    if len(bridge.registry) > held:
                        PROBLEMS.append("D: Stop on the pane started another copy")
                    settled(lambda: not running(sid),
                            "D: Stop on the pane did not end the run")
                    settled(lambda: win.detail.run.property("runState") != "stop"
                            and state(row("slow")) != "stop",
                            "D: after its run stopped, the pane or row still "
                            "showed Stop")

        if _click_like_a_person(app, win, row("slow").run_button,
                                where="D: the slow row's own Run"):
            if settled(lambda: state(row("slow")) == "stop",
                       "D: the row's own Run did not become Stop"):
                held = len(bridge.registry)
                _click_like_a_person(app, win, row("slow").run_button,
                                     where="D: the slow row's own Stop")
                if len(bridge.registry) > held:
                    PROBLEMS.append("D: Stop on a row started another copy")
                settled(lambda: not running(sid),
                        "D: Stop on the row did not end the run")

        if _click_like_a_person(app, win, row("slow").fav_button,
                                where="D: the slow row's star"):
            settled(lambda: chip("slow") is None and not stored(sid),
                    "D: unstarring from the row left the chip in the strip")
            if win.detail.star.property("on"):
                PROBLEMS.append("D: after the row's star was removed the pane's "
                                "star is still on")
            if _click_like_a_person(app, win, win.detail.star,
                                    where="D: the pane's star"):
                settled(lambda: chip("slow") is not None and stored(sid),
                        "D: the pane's star did not bring the chip back")
    finally:
        for job in list(bridge.registry.all()):
            win._stop_job(job)
        _pump_until(app, lambda: len(bridge.registry) == 0, 10)
        bridge.stop()
        _close_window(app, win)
    print("  [ok] clicks (favourite chip, maximised row and pane): Run, Retry "
          "and Stop by a real click on the button, Stop starts no second run, "
          "the star adds and removes the chip")


def check_maximised_layout(app):
    """Maximised: the list beside the chosen item, acting through its row.

    Switched on as maximising does, then off: the output panel moves into the
    detail pane and back, the rows turn compact and back, a click on a row
    fills the pane, a preset chip chooses what Run passes, and the pane's Run
    runs the row's script -- checked by what the script received.
    """
    from ryos import outputpanel
    import sys as _sys
    import tempfile
    import time as _time

    from PySide6.QtWidgets import QFrame, QPushButton

    from ryos import cardmenu, detail
    from ryos.db import ScriptDB
    from ryos.qtui.jobs import JobBridge
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    tmp = Path(tempfile.mkdtemp())
    echo = tmp / "echo.py"
    echo.write_text("import sys\nprint('ARGS=' + '|'.join(sys.argv[1:]))\n"
                    "sys.exit(3 if '--fail' in sys.argv else 0)\n", encoding="utf-8")
    db = ScriptDB(tmp / "max.db")
    db.create_group("G")
    sid = db.add("plain", str(echo), "--base", _sys.executable, "G")
    db.replace_param_presets(sid, [("fast", "--fast"), ("fail", "--fail")])
    pid = db.create_pipeline("P", "G")
    db.add_pipeline_step(pid, sid)

    win = MainWindow(REFERENCE["light"], settings={"quick_run_enabled": False})
    bridge = JobBridge(db, {"max_parallel_jobs": 4})
    lines: list = []
    bridge.output.connect(lambda key, text, tag, *_step: lines.append(text))
    win.attach_jobs(bridge)
    bridge.start()
    win.load_from_db(db)
    win.show_group("G")
    win.resize(1200, 720)
    win.show()
    app.processEvents()

    def pump_until(predicate, timeout=20.0):
        end = _time.time() + timeout
        while _time.time() < end and not predicate():
            app.processEvents()
            _time.sleep(0.02)
        return predicate()

    def row(kind):
        page = win.card_lists["G"]
        return page.section("pipelines" if kind == "pipeline" else "scripts").cards[0]

    try:
        if win.workspace or win.detail.isVisible() or row("script").property("compact"):
            PROBLEMS.append("the window started in the maximised layout")
        # What maximising does, without a window manager to maximise it.
        win.set_workspace(True)
        app.processEvents()
        if win.output_panel.parentWidget() is win.splitter \
                or not win.detail.isVisible() or not win.output_expanded:
            PROBLEMS.append("maximised: the output panel did not move to the detail")
        if not row("script").property("compact"):
            PROBLEMS.append("maximised: the list's rows are not compact")
        if win.detail.body.isVisible() or not win.detail.empty.isVisible():
            PROBLEMS.append("maximised: the pane did not start empty")
        # The frame: the rail of places, the picker in the pills' place, the
        # tabs over the pane -- and the output is one of them, chosen or not.
        if not win.rail.isVisible() or not win.group_picker.isVisible() \
                or win.group_tab_bar.isVisible():
            PROBLEMS.append("maximised: the rail / picker / pills are not as they should be")
        if win.group_picker.text() != "G":
            PROBLEMS.append(f"the picker reads {win.group_picker.text()!r}")
        if not win.detail.tabs.isVisible() or win.detail.current_tab() != detail.OVERVIEW_TAB:
            PROBLEMS.append("maximised: the pane's tabs are missing or not on Overview")
        if not win.detail.isAncestorOf(win.output_panel):
            PROBLEMS.append("maximised: the output is not in the pane's Output tab")
        menus: list = []
        win.popup = lambda menu, _pos: menus.append(menu)
        win.group_picker.click()
        entries = [a.text() for a in menus[-1].actions() if a.text()] if menus else []
        if entries[:2] != ["All", "G"] or detail.NEW_GROUP not in entries:
            PROBLEMS.append(f"the group picker offers {entries}")
        win.go_to("search")
        app.processEvents()
        if QApplication.focusWidget() is not win.search_box:
            PROBLEMS.append("the rail's Search did not put the keyboard in the search box")
        # The Activity bar, with the running list lent to it.
        if not win.activity.isVisible() or not win.activity.isAncestorOf(win.running):
            PROBLEMS.append("maximised: no Activity bar, or the running list is not in it")
        if win.activity.up_entries or not win.activity.nothing_running.isVisible():
            PROBLEMS.append("the Activity bar did not start with nothing running or due")

        # A click on the row chooses it; its presets are chips.
        row("script").activated.emit()
        app.processEvents()
        if win.detail.name.text() != "plain" or not row("script").property("selected"):
            PROBLEMS.append(f"clicking a row showed {win.detail.name.text()!r}")
        chips = [w for w in win.detail.findChildren(QPushButton)
                 if w.objectName() == "paramChip"]
        if [c.text() for c in chips][1:] != ["--base", "--fast", "--fail"]:
            PROBLEMS.append(f"chips read {[c.text() for c in chips]}")
        else:
            next(c for c in chips if c.text() == "--fast").click()
            app.processEvents()
            win.detail.run.click()
            if not pump_until(lambda: any("ARGS=--fast" in ln for ln in lines)):
                PROBLEMS.append(f"the pane's Run did not pass the chosen chip: {lines}")
            pump_until(lambda: len(bridge.registry) == 0)
            if win.detail.current_tab() != detail.OUTPUT_TAB:
                PROBLEMS.append("running the chosen item did not open its Output tab")
            win.detail.show_tab(detail.OVERVIEW_TAB)
            # A failure turns the pane's Run into Retry, as it does the row's.
            chips = [w for w in win.detail.findChildren(QPushButton)
                     if w.objectName() == "paramChip" and w.text() == "--fail"]
            chips[0].click()
            app.processEvents()
            fast_pane = win._output_of("script", sid)
            win._settings["auto_clear_output"] = True
            try:
                win.detail.run.click()
                pump_until(lambda: len(bridge.registry) == 0)
            finally:
                win._settings["auto_clear_output"] = False
            if "ARGS=--fast" in win._output_tabs[outputpanel.ALL].plain_text():
                PROBLEMS.append("maximised: All still holds the earlier run with "
                                "'Clear output between runs' on")
            if fast_pane is None or "ARGS=--fast" not in fast_pane.plain_text():
                PROBLEMS.append("maximised: clearing All wiped the earlier run's own pane")
            pump_until(lambda: win.detail.run.text() == detail.run_label("error"), 5)
            if win.detail.run.text() != detail.run_label("error"):
                PROBLEMS.append(f"after a failure the pane's Run read "
                                f"{win.detail.run.text()!r}")
            # The last-run box says it failed, and opens that run's output.
            if win.detail.last_title.text() != "Last run  ·  Failed" \
                    or win.detail.last_button.text() != detail.OPEN_OUTPUT:
                PROBLEMS.append(f"the last-run box reads {win.detail.last_title.text()!r} "
                                f"with {win.detail.last_button.text()!r}")
            else:
                win.detail.last_button.click()
                app.processEvents()
                if win.detail.current_tab() != detail.OUTPUT_TAB \
                        or win.output_tabs.currentWidget() is not win._output_of("script", sid):
                    PROBLEMS.append("Open output did not show the run's own output")
                win.detail.show_tab(detail.OVERVIEW_TAB)
                app.processEvents()
            # A preset's own play button runs with it, in one click.
            before = sum("ARGS=--fast" in ln for ln in lines)
            fast = next((card for card in win.detail.findChildren(QFrame, "presetCard")
                         if card.isVisible() and any(
                             b.objectName() == "paramChip" and b.text() == "--fast"
                             for b in card.findChildren(QPushButton))), None)
            if fast is None:
                PROBLEMS.append("no preset card for --fast")
            else:
                next(b for b in fast.findChildren(QPushButton)
                     if b.objectName() == "presetRun").click()
                if not pump_until(lambda: sum("ARGS=--fast" in ln for ln in lines) > before):
                    PROBLEMS.append("a preset's play button did not run with it")
                pump_until(lambda: len(bridge.registry) == 0)
            # Its History tab lists all three runs, newest first.
            win.detail.show_tab(detail.HISTORY_TAB)
            app.processEvents()
            view = win.detail.history_view
            if view is None or len(view.rows()) != 3:
                PROBLEMS.append(f"the History tab shows "
                                f"{None if view is None else len(view.rows())} runs, not 3")

        # A pipeline lists its steps; History follows the choice.
        row("pipeline").activated.emit()
        app.processEvents()
        view = win.detail.history_view
        if view is None or view._pipeline_id is None:
            PROBLEMS.append("the History tab did not follow the choice to the pipeline")
        win.detail.show_tab(detail.OVERVIEW_TAB)
        steps = [w for w in win.detail.steps_panel.findChildren(QFrame)
                 if w.objectName() == "stepCard" and w.isVisible()]
        if win.detail.kind != cardmenu.PIPELINE or len(steps) != 1 \
                or win.detail.run_with.isVisible():
            PROBLEMS.append(f"the pipeline's pane: kind {win.detail.kind!r}, "
                            f"{len(steps)} step rows")

        # Recent lists the runs above; a line shows its item's History.
        names = [e.name for e in win.activity.recent_entries]
        if "plain" not in names:
            PROBLEMS.append(f"the Activity bar's Recent lists {names}")
        else:
            rows_ = [b for b in win.activity.findChildren(QPushButton, "activityRow")
                     if b.isVisible() and b.accessibleName().startswith("plain,")]
            rows_[0].click()
            app.processEvents()
            if win.detail.name.text() != "plain" \
                    or win.detail.current_tab() != detail.HISTORY_TAB:
                PROBLEMS.append("a Recent line did not show its item's History")
            win.detail.show_tab(detail.OVERVIEW_TAB)
        # A schedule shows under Up next, and in the status bar.
        import json as _json
        from datetime import datetime as _dt, timedelta as _td
        db.add_schedule("pipeline", pipeline_id=pid, spec_type="daily",
                        spec=_json.dumps({"at": "08:00"}), enabled=True,
                        next_run_at=(_dt.now() + _td(days=1)).replace(
                            hour=8, minute=0, second=0, microsecond=0).isoformat())
        win.refresh_activity()
        app.processEvents()
        up = win.activity.up_entries
        if [e.name for e in up] != ["P"] or "Daily at 08:00" not in up[0].meta \
                or "next: P, Tomorrow 08:00" not in win.activity_status.text():
            PROBLEMS.append(f"Up next: {[(e.name, e.meta) for e in up]}; status "
                            f"{win.activity_status.text()!r}")
        if not win.suggest_button.isVisible():
            PROBLEMS.append("the suggestion button is not visible when maximised")
        # The rail hides and shows it.
        saved: list = []
        win._save_settings = lambda s: saved.append(dict(s))
        win.go_to("activity")
        app.processEvents()
        if win.activity.isVisible() or win.rail.buttons["activity"].property("on"):
            PROBLEMS.append("the rail's Activity did not hide the bar")
        if not saved or saved[-1].get("activity_shown") is not False:
            PROBLEMS.append("hiding the Activity bar was not remembered")
        later = MainWindow(REFERENCE["light"], settings={"activity_shown": False,
                                                         "quick_run_enabled": False})
        if later.activity_shown or later.rail.buttons["activity"].property("on"):
            PROBLEMS.append("a new window did not start with the bar as it was left")
        later.deleteLater()
        win.go_to("activity")
        app.processEvents()
        if not win.activity.isVisible():
            PROBLEMS.append("the rail's Activity did not bring the bar back")

        # Restored: the panel goes back under the list, the rows full size.
        win.set_workspace(False)
        app.processEvents()
        if win.output_panel.parentWidget() is not win.splitter or win.detail.isVisible():
            PROBLEMS.append("restored: the output panel did not come back")
        if win.rail.isVisible() or win.group_picker.isVisible() \
                or not win.group_tab_bar.isVisible():
            PROBLEMS.append("restored: the rail or picker stayed, or the pills did not return")
        if win.activity.isVisible() or win.activity.isAncestorOf(win.running) \
                or win.activity_status.isVisible():
            PROBLEMS.append("restored: the Activity bar stayed, or kept the running list")
        if row("script").property("compact") or row("script").property("selected"):
            PROBLEMS.append("restored: the rows are still compact, or marked")
        # And the option turns it off.
        win._settings["workspace_when_maximized"] = False
        win.sync_layout()
        if win.workspace:
            PROBLEMS.append("the maximised layout ignored its option")
    finally:
        bridge.stop()
        win.close()
        win.deleteLater()
    print("  [ok] maximised: rail, group picker, tabs (Output opens on a run, History "
          "follows the choice), Activity (recent, up next, status, toggle), "
          "Overview (preset cards run, last run opens its output, step cards), "
          "rows compact, Retry; restored")


def check_ampersands_show(app):
    """A "&" in a group name shows in its tab and its menus.

    Qt reads "&" in tab and menu text as a shortcut marker and hides it:
    Options' "Startup & Window" tab read "Startup  Window". Found by looking.
    """
    import sys as _sys
    import tempfile

    from ryos import cardmenu
    from ryos.db import ScriptDB
    from ryos.qtui.menus import build_menu
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    tmp = Path(tempfile.mkdtemp())
    db = ScriptDB(tmp / "amp.db")
    db.create_group("R&D")
    db.add("Build & test", str(tmp / "x.py"), "", _sys.executable, "R&D")
    win = MainWindow(REFERENCE["dark"])
    win.load_from_db(db)
    shown = [win.group_tabs.tabText(i) for i in range(win.group_tabs.count())]
    if "R&&D" not in shown:
        PROBLEMS.append(f"a group named R&D has tabs {shown}; its '&' would be hidden")
    # A menu naming a group, as "Move to" does.
    items = [cardmenu.MenuItem("move", "Move to", children=(
        cardmenu.MenuItem("move:R&D", "R&D"),))]
    menu = build_menu(win, items, lambda _k: None, REFERENCE["dark"])
    texts = [a.text() for a in menu.actions()[0].menu().actions()]
    if texts != ["R&&D"]:
        PROBLEMS.append(f"a menu entry for R&D reads {texts}; its '&' would be hidden")
    win.deleteLater()
    print("  [ok] ampersands: a group named R&D keeps its '&' in its tab and menus")


def check_startup_and_log_options(app):
    """TW-16 and ST-13: Start with Windows goes through the injected startup
    object only, and saved options reach the injected logging setup."""
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    class FakeStartup:
        def __init__(self, refuse=False):
            self.on, self.calls, self.refuse = False, [], refuse

        def enabled(self):
            return self.on

        def set(self, on):
            self.calls.append(on)
            if self.refuse:
                raise OSError("registry says no")
            self.on = on

    startup = FakeStartup()
    configured: list = []
    win = MainWindow(REFERENCE["light"], settings={"quick_run_enabled": False},
                     startup=startup)
    win.warn = lambda title, text: None
    if win.startup_action.isChecked():
        PROBLEMS.append("Start with Windows showed ticked while the entry was off")
    win.startup_action.setChecked(True)
    if startup.calls != [True] or not startup.on or not win.startup_action.isChecked():
        PROBLEMS.append(f"ticking Start with Windows gave calls {startup.calls}, "
                        f"entry {startup.on}")
    win.startup_action.setChecked(False)
    if startup.calls != [True, False] or startup.on or win.startup_action.isChecked():
        PROBLEMS.append(f"unticking Start with Windows gave calls {startup.calls}, "
                        f"entry {startup.on}")
    win.deleteLater()

    refusing = FakeStartup(refuse=True)
    win = MainWindow(REFERENCE["light"], settings={"quick_run_enabled": False},
                     startup=refusing)
    warned = []
    win.warn = lambda title, text: warned.append(title)
    win.startup_action.setChecked(True)
    if warned != ["Could not change startup"] or win.startup_action.isChecked():
        PROBLEMS.append(f"a registry that refused left warned={warned}, ticked="
                        f"{win.startup_action.isChecked()}")
    win.deleteLater()

    win = MainWindow(REFERENCE["light"], settings={"quick_run_enabled": False},
                     configure_logging=lambda on, level: configured.append((on, level)))
    win.apply_settings({"logging_enabled": False, "log_level": "DEBUG"})
    win.apply_settings({"logging_enabled": True, "log_level": "ERROR"})
    if configured != [(False, "DEBUG"), (True, "ERROR")]:
        PROBLEMS.append(f"saved log options reached the logging setup as {configured}")
    win.deleteLater()
    print("  [ok] start with Windows and the log options go through the injected objects")


def _real_log_state():
    """The user's own log file, as (size, mtime) -- None when there is none.

    A check that reached the real setup_logging (Options' Save did, through
    apply_settings) sent every later job's lines into the user's log.
    """
    from ryos.settings import LOG_PATH
    try:
        st = Path(LOG_PATH).stat()
    except OSError:
        return None
    return (st.st_size, st.st_mtime_ns)


def check_quiet_run_and_kind_tile(app):
    """A full row leads with its kind as a tile, ends its first line with the
    outcome in a slot that lines up down the list, and keeps Run quiet until
    the pointer or the keyboard is on it. Retry and a chip's Run stay filled."""
    from PySide6.QtCore import QPoint

    from ryos.qtui.cards import KIND_TILE, PipelineCard, ScriptCard
    from ryos.qtui.stylesheet import stylesheet as _sheet
    from ryos.themes import REFERENCE

    pal = REFERENCE["light"]
    sheet = _sheet(pal)
    ok = ScriptCard(script_id=1, name="ok", path="C:/x/ok.py", palette=pal,
                    last_status="ok")
    failed = ScriptCard(script_id=2, name="failed", path="C:/x/f.bat", palette=pal,
                        last_status="error")
    never = PipelineCard(pipeline_id=3, name="never", step_count=2, palette=pal)
    compact = ScriptCard(script_id=4, name="compact", path="C:/x/c.py", palette=pal,
                         compact=True)
    chip = ScriptCard(script_id=5, name="chip", path="C:/x/c.py", palette=pal,
                      chip=True, is_favorite=True)
    cards = (ok, failed, never, compact, chip)
    for c in cards:
        c.setStyleSheet(sheet)
        c.resize(520, 60)
        c.show()
    app.processEvents()

    for c, kind in ((ok, "Python"), (failed, "Batch"), (never, "Pipeline")):
        tile = c.kind_tile
        if tile is None or not tile.isVisible():
            PROBLEMS.append(f"{c._name}: a full row has no kind tile")
        elif tile.width() != KIND_TILE or tile.accessibleName() != kind:
            PROBLEMS.append(f"{c._name}: kind tile {tile.width()}px named "
                            f"{tile.accessibleName()!r}, want {KIND_TILE}px {kind!r}")
    if compact.kind_tile is not None:
        PROBLEMS.append("a compact row grew a kind tile")

    slots = {c._name: c._result_slot.mapTo(c, QPoint(c._result_slot.width(), 0)).x()
             for c in (ok, failed, never)}
    if len(set(slots.values())) != 1:
        PROBLEMS.append(f"the outcome slots end at different x: {slots}")

    if not ok.run_button.property("quiet") or not never.run_button.property("quiet"):
        PROBLEMS.append("an idle row's Run is filled before the pointer came")
    if not compact.run_button.property("quiet"):
        PROBLEMS.append("an idle compact row's Run is filled")
    if failed.run_button.property("quiet"):
        PROBLEMS.append("Retry went quiet: a failed row must keep it filled")
    if chip.run_button.property("quiet"):
        PROBLEMS.append("a favourite chip's Run went quiet")
    ok.set_hovered(True)
    app.processEvents()
    if ok.run_button.property("quiet"):
        PROBLEMS.append("Run stayed quiet under the pointer")
    ok.set_hovered(False)
    ok._set_keyboard_focus(True)
    app.processEvents()
    if ok.run_button.property("quiet"):
        PROBLEMS.append("Run stayed quiet on the keyboard's row")
    ok._set_keyboard_focus(False)
    app.processEvents()
    if not ok.run_button.property("quiet"):
        PROBLEMS.append("Run stayed filled after the pointer and keyboard left")
    for c in cards:
        c.hide()
        c.deleteLater()


def check_pill_corners(app):
    """#11: every tab pill keeps its rounded corners. Qt draws a square box,
    not a clamped curve, when border-radius is more than half the pill's
    height -- so a small font made the selected group tab a square block.
    Drawn with a deliberately small font, the corner of each selected pill
    must still be background, not the pill's fill."""
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QTabBar, QTabWidget, QVBoxLayout, QWidget
    from ryos.qtui.dragdrop import GroupTabBar
    from ryos.themes import REFERENCE

    pal = REFERENCE["dark"]
    app.setStyleSheet(stylesheet(pal))
    old_font = app.font()
    small = QFont(old_font)
    small.setPointSize(7)
    app.setFont(small)
    host = QWidget()
    col = QVBoxLayout(host)
    bars = {}
    for name, obj, bar_cls in (("group", "groupTabs", GroupTabBar),
                               ("output", "outputTabs", None),
                               ("options", "", None)):
        tabs = QTabWidget()
        tabs.setObjectName(obj)
        if bar_cls is not None:
            bar = bar_cls()
            bar.setObjectName("groupTabBar")
            bar.setDrawBase(False)
            tabs.setTabBar(bar)
        for text in ("Asphalt", "Tools"):
            tabs.addTab(QWidget(), text)
        tabs.setCurrentIndex(0)
        col.addWidget(tabs)
        bars[name] = tabs.findChild(QTabBar)
    host.resize(400, 300)
    host.show()
    app.processEvents()
    fill = pal["name_fg"].lower()
    for name, bar in bars.items():
        bar.clearFocus()            # no focus outline over the pill
    app.processEvents()
    for name, bar in bars.items():
        rect = bar.tabRect(0)
        img = host.grab(bar.geometry().translated(
            bar.mapTo(host, bar.rect().topLeft()) - bar.pos())).toImage()
        img = img.copy(rect)
        # The pill's box: every pixel of its fill. A rounded pill leaves the
        # box's corners unfilled; a square one fills them.
        pts = [(x, y) for y in range(img.height()) for x in range(img.width())
               if img.pixelColor(x, y).name() == fill]
        if not pts:
            PROBLEMS.append(f"{name} tabs: no pixel of the selected fill {fill} "
                            "-- the check is not looking at the pill")
            continue
        left = min(x for x, _ in pts)
        top = min(y for _, y in pts)
        if img.pixelColor(left, top).name() == fill:
            PROBLEMS.append(f"{name} tabs: the selected pill has square corners "
                            f"({rect.height()} px tab) (#11)")
    host.hide()
    host.deleteLater()
    app.setFont(old_font)
    print("  [ok] tab pills keep round corners at a small font (#11)")


def check_maximised_edit_returns(app):
    """Maximised, Edit opens the editor from every way in, and Save and Cancel
    both leave a window that takes input (#33, #35).

    For a pipeline and a script, with normal and compact rows: the row's menu,
    its pencil, F2, and the pane's Edit and three dots. The editor is shown
    modal without a blocking exec; while it is up the pointer rests on a row,
    and nothing else may open over it. Afterwards there is no modal, popup or
    stray window, a click reaches the window, and the layout is still on. A
    second launch while maximised keeps the window maximised.
    """
    import queue
    import sys as _sys
    import tempfile
    import time as _time
    from types import SimpleNamespace

    from PySide6.QtCore import QEvent, QPoint, Qt
    from PySide6.QtGui import QContextMenuEvent
    from PySide6.QtTest import QTest

    from ryos import cardmenu, cardstyle
    from ryos.db import ScriptDB
    from ryos.qtui.menus import actions_by_key
    from ryos.qtui.pipeline import PipelineEditorDialog
    from ryos.qtui.scriptdialog import ScriptDialog
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    def pump(seconds):
        end = _time.monotonic() + seconds
        while _time.monotonic() < end:
            app.processEvents()
            _time.sleep(0.01)

    earlier = [w for w in app.topLevelWidgets() if w.isVisible()]
    tmp = Path(tempfile.mkdtemp())
    script = tmp / "s.py"
    script.write_text("print('hi')\n", encoding="utf-8")
    db = ScriptDB(tmp / "edit.db")
    db.create_group("G", base_dir=str(tmp))
    sid = db.add("plain", str(script), "", _sys.executable, "G")
    pid = db.create_pipeline("P", "G")
    db.add_pipeline_step(pid, sid)

    for compact in (False, True):
        mode = "compact" if compact else "normal"
        win = MainWindow(REFERENCE["dark"],
                         settings={"quick_run_enabled": False, "compact_mode": compact})
        win.load_from_db(db)
        win.show_group("G")
        win.show()
        app.processEvents()
        win.showMaximized()
        pump(0.2)
        if not win.workspace:
            PROBLEMS.append(f"{mode}: maximising did not turn the layout on")
            win._quitting = True
            win.close()
            win.deleteLater()
            continue
        with_preview = [c for c in win._cards if getattr(c, "preview", None) is not None]
        if with_preview:
            PROBLEMS.append(f"{mode}: {len(with_preview)} rows beside the detail pane "
                            "still open a hover preview")

        lock = SimpleNamespace(signals=queue.Queue(), release=lambda: None)
        win.attach_instance(lock, interval_ms=50)
        lock.signals.put("RESTORE")
        pump(0.3)
        if not (win.isMaximized() and win.workspace):
            PROBLEMS.append(f"{mode}: a second launch un-maximised the window")

        def row(kind):
            return win.card_lists["G"].section(
                "pipelines" if kind == cardmenu.PIPELINE else "scripts").cards[0]

        menus: list = []
        picker: list = []

        def popup(menu, _pos):
            if any(a.text() == "All" for a in menu.actions()):
                picker.append(menu)
                return
            menus.append(menu)
            acts = actions_by_key(menu)
            if cardmenu.EDIT in acts:
                acts[cardmenu.EDIT].trigger()
        win.popup = popup

        def via_menu(kind):
            card = row(kind)
            app.sendEvent(card, QContextMenuEvent(
                QContextMenuEvent.Reason.Mouse, QPoint(30, 10),
                card.mapToGlobal(QPoint(30, 10))))

        def via_pencil(kind):
            row(kind).edit_button.click()

        def via_f2(kind):
            QTest.keyClick(row(kind), Qt.Key.Key_F2)

        def via_pane(kind):
            row(kind).activated.emit()
            app.processEvents()
            win.detail.edit.click()

        def via_dots(kind):
            row(kind).activated.emit()
            app.processEvents()
            win.detail.more.click()

        routes = {"menu": via_menu, "pencil": via_pencil, "F2": via_f2,
                  "pane Edit": via_pane, "pane dots": via_dots}
        expect = {cardmenu.PIPELINE: PipelineEditorDialog, cardmenu.SCRIPT: ScriptDialog}
        for kind in (cardmenu.PIPELINE, cardmenu.SCRIPT):
            for name, route in routes.items():
                for how in ("save", "cancel"):
                    where = f"{mode}, {kind}, {name}, {how}"
                    opened: list = []
                    stray: list = []

                    def run_dialog(dlg, how=how, opened=opened, stray=stray, kind=kind,
                                   linger=(name == "menu")):
                        opened.append(dlg)
                        dlg.setWindowModality(Qt.WindowModality.ApplicationModal)
                        dlg.show()
                        app.sendEvent(row(kind), QEvent(QEvent.Type.Enter))
                        pump(cardstyle.PREVIEW_DELAY_MS / 1000 + 0.3 if linger else 0.05)
                        stray.extend(w.objectName() or type(w).__name__
                                     for w in app.topLevelWidgets()
                                     if w.isVisible() and w not in earlier
                                     and w not in (win, dlg))
                        if how == "save":
                            dlg.save()
                        else:
                            dlg.reject()
                    win.run_dialog = run_dialog
                    route(kind)
                    pump(0.1)
                    if [type(d) for d in opened] != [expect[kind]]:
                        PROBLEMS.append(f"{where}: opened {[type(d).__name__ for d in opened]}")
                        continue
                    if stray:
                        PROBLEMS.append(f"{where}: {stray} opened over the editor")
                    left = [w.objectName() or type(w).__name__
                            for w in app.topLevelWidgets()
                            if w.isVisible() and w not in earlier and w is not win]
                    if app.activeModalWidget() is not None or app.activePopupWidget() is not None \
                            or left:
                        PROBLEMS.append(f"{where}: after the editor closed, still up: "
                                        f"modal {app.activeModalWidget()}, popup "
                                        f"{app.activePopupWidget()}, windows {left}")
                    picker.clear()
                    QTest.mouseClick(win.group_picker, Qt.MouseButton.LeftButton)
                    if not picker:
                        PROBLEMS.append(f"{where}: the window did not take a click afterwards")
                    if not (win.isMaximized() and win.workspace):
                        PROBLEMS.append(f"{where}: the window left the maximised layout")
        win._quitting = True
        win.close()
        win.deleteLater()
        app.processEvents()
    print("  [ok] maximised, Edit from every way in opens the editor and Save and "
          "Cancel return to a window that takes input; a second launch keeps it maximised")


def check_preview_never_over_modal(app):
    """A compact row's hover preview does not open over an application-modal
    dialog or an open menu (#33)."""
    import shutil
    import tempfile
    import time as _time

    from PySide6.QtCore import QEvent, QPoint, Qt
    from PySide6.QtWidgets import QDialog, QMenu

    from ryos import cardstyle
    from ryos.db import ScriptDB
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    def pump(seconds):
        end = _time.monotonic() + seconds
        while _time.monotonic() < end:
            app.processEvents()
            _time.sleep(0.01)

    def previews():
        return [w for w in app.topLevelWidgets()
                if w.isVisible() and w.objectName() == "hoverPreview"]

    before = len(PROBLEMS)
    tmp = Path(tempfile.mkdtemp())
    script = tmp / "s.py"
    script.write_text("print('hi')\n", encoding="utf-8")
    db = ScriptDB(tmp / "modal.db")
    db.create_group("G", base_dir=str(tmp))
    db.add("plain", str(script), "", sys.executable, "G")
    win = MainWindow(REFERENCE["dark"],
                     settings={"quick_run_enabled": False, "compact_mode": True})
    win.load_from_db(db)
    win.show_group("G")
    win.show()
    app.processEvents()
    row = win.card_lists["G"].section("scripts").cards[0]

    app.sendEvent(row, QEvent(QEvent.Type.Enter))
    pump(cardstyle.PREVIEW_DELAY_MS / 1000 + 0.3)
    if not previews():
        PROBLEMS.append("preview over modal: a compact row opened no preview at all")
    app.sendEvent(row, QEvent(QEvent.Type.Leave))
    pump(0.2)

    dlg = QDialog(win)
    dlg.setWindowModality(Qt.WindowModality.ApplicationModal)
    dlg.show()
    app.sendEvent(row, QEvent(QEvent.Type.Enter))
    pump(cardstyle.PREVIEW_DELAY_MS / 1000 + 0.3)
    if previews():
        PROBLEMS.append("preview over modal: a hover preview opened over a modal dialog")
    app.sendEvent(row, QEvent(QEvent.Type.Leave))
    dlg.close()
    dlg.deleteLater()
    pump(0.2)

    menu = QMenu(win)
    menu.addAction("x")
    menu.popup(win.mapToGlobal(QPoint(10, 10)))
    app.processEvents()
    app.sendEvent(row, QEvent(QEvent.Type.Enter))
    pump(cardstyle.PREVIEW_DELAY_MS / 1000 + 0.3)
    if previews():
        PROBLEMS.append("preview over modal: a hover preview opened over an open menu")
    menu.close()
    menu.deleteLater()
    win._quitting = True
    win.close()
    win.deleteLater()
    app.processEvents()
    shutil.rmtree(tmp, ignore_errors=True)
    if len(PROBLEMS) == before:
        print("  [ok] a compact row's hover preview never opens over a modal dialog "
              "or an open menu")


def check_heavy_output_stays_responsive(app):
    for maximised in (True, False):
        _chatty_pipeline_run(app, maximised)


def _chatty_pipeline_run(app, maximised):
    """Issue #29a: maximised, a pipeline printing faster than the window
    could draw froze it -- one drain of the output queue ran until the step
    stopped printing. Run a real chatty two-step pipeline, choose its row as
    the user did, and the window must keep getting turns while it runs and
    after, with every line still delivered."""
    import sys as _sys
    import tempfile
    import time as _time
    from PySide6.QtCore import Qt
    from ryos import detail, outputpanel as op
    from ryos.db import ScriptDB
    from ryos.qtui.jobs import JobBridge
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    lines_per_step = 12000
    tmp = Path(tempfile.mkdtemp(prefix="ryos-chatty-"))
    chatty = tmp / "chatty.py"
    chatty.write_text(
        f"for i in range({lines_per_step}):\n"
        "    print(f'chatty {i:05} build output with a path D:/work/data/file_{i}.bin and more text')\n",
        encoding="utf-8")
    db = ScriptDB(tmp / "chatty.db")
    db.create_group("G")
    sid = db.add("chatty", str(chatty), "", _sys.executable, "G")
    pid = db.create_pipeline("Chatty", "G")
    db.add_pipeline_step(pid, sid)
    db.add_pipeline_step(pid, sid)

    win = MainWindow(REFERENCE["light"], settings={"quick_run_enabled": False})
    bridge = JobBridge(db, {"max_parallel_jobs": 4})
    win.attach_jobs(bridge)
    bridge.start()
    win.load_from_db(db)
    win.show_group("G")
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    win.resize(1600, 900)
    win.show()
    win.set_workspace(maximised)
    if not maximised:
        win.set_output_expanded(True)
    app.processEvents()
    layout = "maximised" if maximised else "normal"

    def row():
        return win.card_lists["G"].section("pipelines").cards[0]

    def turns_until(predicate, timeout):
        """The longest single event-loop turn while waiting for predicate."""
        worst, end = 0.0, _time.monotonic() + timeout
        while _time.monotonic() < end and not predicate():
            t = _time.monotonic()
            app.processEvents()
            worst = max(worst, _time.monotonic() - t)
            _time.sleep(0.01)
        return worst, predicate()

    if maximised:
        row().activated.emit()
        app.processEvents()
        win.detail.run.click()
        row().activated.emit()
        win.detail.show_tab(detail.OUTPUT_TAB)
    else:
        row().run_button.click()
    running, finished = turns_until(lambda: win.running.count == 0, 90)
    after, _ = turns_until(lambda: False, 1.0)
    if maximised:
        row().activated.emit()
    after2, _ = turns_until(lambda: False, 0.5)
    after = max(after, after2)
    pane = next((p for k, p in win._output_tabs.items() if k != op.ALL), None)
    text = pane.plain_text() if pane is not None else ""
    print(f"    {layout}: worst turn running {running:.2f}s, after {after:.2f}s")
    if not finished:
        PROBLEMS.append(f"{layout}: the chatty pipeline did not finish")
    if running > 1.0:
        PROBLEMS.append(f"{layout}, a chatty pipeline held the window for {running:.1f} s in one turn")
    if after > 0.5:
        PROBLEMS.append(f"{layout}: after the chatty pipeline, a turn took {after:.1f} s")
    if f"chatty {lines_per_step - 1:05}" not in text or "Pipeline complete" not in text:
        PROBLEMS.append(f"{layout}: the chatty pipeline's last line or its completion is missing")
    bridge.stop()
    win.hide()
    win.deleteLater()
    print(f"  [ok] heavy output ({layout}): the window keeps its turns while a chatty pipeline runs")


def check_parallel_step_output(app):
    """Steps running side by side: their lines were interleaved in one tab
    behind a short, uncoloured "[name]", so it was hard to follow one step or
    see which failed. A real pipeline of two parallel steps -- one passes, one
    fails -- must give its tab a chip per step with its result, colour each
    step's prefix, and narrow the tab to one step's lines on a click."""
    import sys as _sys
    import tempfile
    import time as _time
    from PySide6.QtGui import QColor
    from ryos import outputpanel as op
    from ryos.db import ScriptDB, TRIGGER_WITH
    from ryos.qtui.jobs import JobBridge
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE, step_colour

    tmp = Path(tempfile.mkdtemp(prefix="ryos-steps-"))
    good = tmp / "good.py"
    good.write_text("import time\nfor i in range(3):\n    print('good', i, flush=True)\n"
                    "    time.sleep(0.05)\n")
    bad = tmp / "bad.py"
    bad.write_text("import sys, time\nfor i in range(3):\n    print('bad', i, flush=True)\n"
                   "    time.sleep(0.05)\nsys.exit(2)\n")
    db = ScriptDB(tmp / "steps.db")
    db.create_group("G")
    good_id = db.add("good", str(good), "", _sys.executable, "G")
    bad_id = db.add("bad", str(bad), "", _sys.executable, "G")
    pid = db.create_pipeline("Both", "G")
    db.add_pipeline_step(pid, good_id)
    second = db.add_pipeline_step(pid, bad_id)
    db.set_step_trigger_mode(second, TRIGGER_WITH)

    pal = REFERENCE["dark"]
    win = MainWindow(pal, settings={"max_parallel_jobs": 4})
    bridge = JobBridge(db, {"max_parallel_jobs": 4})
    win.attach_jobs(bridge)
    bridge.start()
    win.show()
    app.processEvents()
    if not bridge.run_pipeline(pid, "Both", active_group="G"):
        PROBLEMS.append("the two-step parallel pipeline did not start")
        return
    end = _time.time() + 30
    while _time.time() < end and win.running.count:
        app.processEvents()
        _time.sleep(0.02)
    app.processEvents()
    pane = next((p for k, p in win._output_tabs.items() if k != op.ALL), None)
    if pane is None:
        PROBLEMS.append("the parallel pipeline got no output tab")
        return
    chips = {t: c.text() for t, c in pane.step_chips.items() if t is not None}
    # isHidden, not isVisibleTo: the output panel itself starts collapsed.
    if pane.step_bar.isHidden() or chips != {1: "1. good ✓", 2: "2. bad ✗"}:
        PROBLEMS.append(f"parallel step chips read {chips}, "
                        "expected 1. good ✓ and 2. bad ✗")
    # The prefix is drawn in the step's colour.
    doc = pane.text.document()
    want = QColor(step_colour(2, pal["out_bg"])).name()
    found = False
    block = doc.begin()
    while block.isValid():
        if block.text().startswith(op.step_prefix("bad")):
            fmt = block.begin().fragment().charFormat()
            found = fmt.foreground().color().name() == want
            break
        block = block.next()
    if not found:
        PROBLEMS.append("the failing step's [bad] prefix is not in its step colour")
    # Narrowing to the failed step shows its lines and nothing else.
    pane.step_chips[2].click()
    app.processEvents()
    # Blank lines (the step's exit footer opens with one) carry no prefix.
    shown = [line for line in pane.text.toPlainText().splitlines() if line.strip()]
    if not shown or not all(line.startswith(op.step_prefix("bad")) for line in shown):
        PROBLEMS.append(f"filtered to step 2, the tab shows {shown[:4]}")
    pane.step_chips[None].click()
    app.processEvents()
    if "good 0" not in pane.text.toPlainText():
        PROBLEMS.append("All steps did not bring every line back")
    bridge.stop()
    win.hide()
    win.deleteLater()
    # Compact: a short, narrow output panel squeezed the chip row to a
    # sliver; the chips must keep their height and must not widen the tab.
    from ryos.qtui.shell import OutputPane
    small = OutputPane(pal)
    for token, name in ((1, "build"), (2, "test-integration"), (3, "lint"),
                        (4, "package-installer")):
        small.set_step_state(token, name, op.STEP_RUNNING)
    small.resize(300, 90)
    small.show()
    app.processEvents()
    chip = small.step_chips[1]
    if chip.height() < chip.sizeHint().height():
        PROBLEMS.append(f"in a short panel the step chips are {chip.height()} px "
                        f"tall, not {chip.sizeHint().height()}")
    if small.minimumSizeHint().width() > 300 or small.width() > 300:
        PROBLEMS.append("a row of step chips widened a narrow output tab")
    small.hide()
    small.deleteLater()
    print("  [ok] parallel steps: a chip per step with its result, coloured "
          "prefixes, and a click shows one step's lines")


def check_launcher_leaves_running(app):
    """A script marked Launcher ("don't keep in Running"), run on its own,
    stayed in Running for as long as what it opened was up: the release only
    applied to pipeline steps. Run a real launcher that keeps going, and its
    row must go after the grace period while its process is still alive."""
    import sys as _sys
    import tempfile
    import time as _time
    from ryos.db import ScriptDB
    from ryos.qtui.jobs import JobBridge
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    tmp = Path(tempfile.mkdtemp(prefix="ryos-launcher-"))
    server = tmp / "server.py"
    server.write_text("import time\nprint('listening', flush=True)\ntime.sleep(60)\n")
    db = ScriptDB(tmp / "launcher.db")
    db.create_group("G")
    sid = db.add("server", str(server), "", _sys.executable, "G", detached=1)
    settings = {"max_parallel_jobs": 4, "launcher_release_seconds": 0}
    win = MainWindow(REFERENCE["dark"], settings=settings)
    bridge = JobBridge(db, settings)
    win.attach_jobs(bridge)
    bridge.start()
    win.show()
    bridge.run_script(sid, "server", str(server), "", _sys.executable, active_group="G")

    def pump_until(predicate, timeout=15.0):
        end = _time.time() + timeout
        while _time.time() < end and not predicate():
            app.processEvents()
            _time.sleep(0.02)
        return predicate()

    jobs = list(bridge.registry.all())
    proc_of = (lambda: next(iter(jobs[0].processes.values()), None)) if jobs else (lambda: None)
    pump_until(lambda: proc_of() is not None, 5)
    proc = proc_of()
    if not pump_until(lambda: win.running.count == 0):
        PROBLEMS.append("a launcher run on its own stayed in Running")
    elif proc is None or proc.poll() is not None:
        PROBLEMS.append("the launcher's process was not still running when its row went")
    if proc is not None and proc.poll() is None:
        proc.terminate()
        proc.wait(5)
    bridge.stop()
    win.hide()
    win.deleteLater()
    print("  [ok] launcher: run on its own, it leaves Running while what it opened runs on")


def check_copy_paste_between_groups(app):
    """Copy a script with Ctrl+C on its row and paste it from another group's
    tab menu; copy a pipeline with Copy to; both through the real window."""
    import sys as _sys
    import tempfile

    from PySide6.QtCore import QEvent, QPoint, Qt
    from PySide6.QtGui import QKeyEvent

    from ryos import cardmenu
    from ryos.db import ScriptDB
    from ryos.qtui.menus import actions_by_key
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    tmp = Path(tempfile.mkdtemp())
    db = ScriptDB(tmp / "copy.db")
    db.create_group("A")
    db.create_group("B")
    build = db.add("build", str(tmp / "build.py"), "--fast", _sys.executable, "A")
    pid = db.create_pipeline("ship", "A")
    db.add_pipeline_step(pid, build)
    win = MainWindow(REFERENCE["dark"], settings={"quick_run_enabled": False})
    win.resize(700, 600)
    win.show()
    win.load_from_db(db)
    shown: list = []
    win.popup = lambda menu, pos: shown.append(menu)

    def settle():
        for _ in range(3):
            app.processEvents()

    def card(kind, item_id):
        for page in win.card_lists.values():
            for c in page.cards:
                if (c.drag_payload.kind, c.drag_payload.item_id) == (kind, item_id):
                    return c
        return None

    def in_group(group):
        return sorted(r[1] for r in db.list_all() if (r[8] or "") == group)

    settle()
    row = card("script", build)
    row.setFocus()
    app.sendEvent(row, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_C,
                                 Qt.KeyboardModifier.ControlModifier))
    if win.copied_name() != "build":
        PROBLEMS.append(f"Ctrl+C on a row held {win.copied_name()!r}, not 'build'")
    win._show_group_menu("B", QPoint(0, 0))
    acts = actions_by_key(shown[-1]) if shown else {}
    paste = acts.get(cardmenu.PASTE)
    if paste is None or not paste.isEnabled() or "build" not in paste.text():
        PROBLEMS.append("B's tab menu had no enabled Paste \"build\"")
    else:
        paste.trigger()
        settle()
    if in_group("B") != ["build"]:
        PROBLEMS.append(f"after Paste, group B holds {in_group('B')}")
    # Copy to: the pipeline, with its script found already in B.
    shown.clear()
    win._show_card_menu("pipeline", pid, QPoint(0, 0))
    acts = actions_by_key(shown[-1]) if shown else {}
    target = acts.get(cardmenu.copy_to_key("B"))
    if target is None:
        PROBLEMS.append(f"the pipeline menu offered no Copy to \u25b8 B: {sorted(acts)}")
    else:
        target.trigger()
        settle()
    pipes = [r[1] for r in db.list_pipelines("B")]
    b_build = [r[0] for r in db.list_all() if (r[8] or "") == "B"]
    if pipes != ["ship"] or len(b_build) != 1:
        PROBLEMS.append(f"Copy to B made pipelines {pipes} and scripts {in_group('B')}")
    else:
        new_pid = db.list_pipelines("B")[0][0]
        steps = [r[1] for r in db.list_pipeline_steps(new_pid)]
        if steps != b_build:
            PROBLEMS.append(f"the copied pipeline runs {steps}, not B's build {b_build}")
    win.hide()
    win.deleteLater()
    print("  [ok] copy / paste: Ctrl+C on a row, Paste on another group's tab, "
          "Copy to for a pipeline that reuses the script already there")


def close_down(app) -> list[str]:
    import shiboken6
    from PySide6.QtCore import QCoreApplication, QEvent, QObject
    from ryos.qtui.jobs import JobBridge

    keeper = getattr(app, "_smoke_keeper", None)
    if keeper is not None:
        app.removeEventFilter(keeper.filter)
        keeper.filter.deleteLater()
        app._smoke_keeper = None

    def deliver_deletes():
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()

    for _ in range(5):
        tops = app.topLevelWidgets()
        if not tops:
            break
        for widget in tops:
            bridge = getattr(widget, "_bridge", None)
            if isinstance(bridge, JobBridge):
                bridge.stop()
            widget.hide()
            widget.deleteLater()
        deliver_deletes()
    for obj in shiboken6.getAllValidWrappers():
        if (isinstance(obj, QObject) and obj is not app
                and shiboken6.ownedByPython(obj) and obj.parent() is None):
            if isinstance(obj, JobBridge):
                obj.stop()
            obj.deleteLater()
    deliver_deletes()
    left = [type(w).__name__ for w in app.topLevelWidgets()]
    left += [type(o).__name__ for o in shiboken6.getAllValidWrappers()
             if isinstance(o, QObject) and o is not app
             and shiboken6.ownedByPython(o) and o.parent() is None]
    return left


def check_pane_star_and_schedule(app):
    import sys as _sys
    import tempfile
    import time as _time

    from ryos import cardmenu
    from ryos.db import ScriptDB
    from ryos.qtui.shell import MainWindow
    from ryos.qtui.smalldialogs import ScheduleDialog
    from ryos.themes import REFERENCE

    def pump(seconds):
        end = _time.monotonic() + seconds
        while _time.monotonic() < end:
            app.processEvents()
            _time.sleep(0.01)

    tmp = Path(tempfile.mkdtemp())
    script = tmp / "s.py"
    script.write_text("print('hi')\n", encoding="utf-8")
    db = ScriptDB(tmp / "pane.db")
    db.create_group("G", base_dir=str(tmp))
    sid = db.add("plain", str(script), "", _sys.executable, "G")
    pid = db.create_pipeline("P", "G")
    db.add_pipeline_step(pid, sid)

    def stored(kind):
        if kind == cardmenu.SCRIPT:
            return bool(next(r for r in db.list_all() if r[0] == sid)[10])
        return bool(next(r for r in db.list_pipelines("G") if r[0] == pid)[2])

    for compact in (False, True):
        mode = "compact" if compact else "normal"
        win = MainWindow(REFERENCE["dark"],
                         settings={"quick_run_enabled": False, "compact_mode": compact})
        win.load_from_db(db)
        win.show_group("G")
        win.show()
        win.set_workspace(True)
        pump(0.2)
        if not win.workspace:
            PROBLEMS.append(f"{mode}: the maximised layout did not turn on")
            win.deleteLater()
            continue

        def row(kind):
            return win.card_lists["G"].section(
                "pipelines" if kind == cardmenu.PIPELINE else "scripts").cards[0]

        for kind in (cardmenu.SCRIPT, cardmenu.PIPELINE):
            where = f"{mode}, {kind}"
            row(kind).activated.emit()
            pump(0.1)
            if win.detail.star.property("on"):
                PROBLEMS.append(f"{where}: the pane's star starts on for a plain item")
            win.detail.star.click()
            pump(0.3)
            if not stored(kind):
                PROBLEMS.append(f"{where}: the pane's star did not store the favourite")
            if not win.detail.star.property("on") or not win.detail.rec.get("favorite"):
                PROBLEMS.append(f"{where}: after the reload the pane's star is not on")
            row(kind).activated.emit()
            pump(0.1)
            if not win.detail.star.property("on"):
                PROBLEMS.append(f"{where}: choosing the row again shows the star off")
            win.detail.star.click()
            pump(0.3)
            if stored(kind):
                PROBLEMS.append(f"{where}: the pane's star did not remove the favourite")
            if win.detail.star.property("on"):
                PROBLEMS.append(f"{where}: after the reload the pane's star is still on")

            row(kind).fav_button.click()
            pump(0.3)
            if not stored(kind):
                PROBLEMS.append(f"{where}: the row's own star did not store the favourite")
            row(kind).activated.emit()
            pump(0.1)
            if not win.detail.star.property("on"):
                PROBLEMS.append(f"{where}: the pane does not show the row's star as on")
            win.detail.star.click()
            pump(0.3)
            if stored(kind):
                PROBLEMS.append(f"{where}: the pane's star did not undo the row's star")

            opened: list = []

            def run_dialog(dlg, opened=opened):
                opened.append(dlg)
                dlg.reject()
            win.run_dialog = run_dialog
            row(kind).activated.emit()
            pump(0.1)
            win.detail.schedule.click()
            pump(0.1)
            if [type(d) for d in opened] != [ScheduleDialog]:
                PROBLEMS.append(f"{where}: the pane's Schedule opened "
                                f"{[type(d).__name__ for d in opened]}")
                continue
            dlg = opened[0]
            want = (sid, None) if kind == cardmenu.SCRIPT else (None, pid)
            if (dlg._script_id, dlg._pipeline_id) != want:
                PROBLEMS.append(f"{where}: the pane's Schedule is for "
                                f"{(dlg._script_id, dlg._pipeline_id)}, not {want}")
            if dlg.windowTitle() and ("plain" if kind == cardmenu.SCRIPT else "P") \
                    not in dlg.windowTitle():
                PROBLEMS.append(f"{where}: the schedule dialog is titled "
                                f"{dlg.windowTitle()!r}")
        win._quitting = True
        win.close()
        win.deleteLater()
        app.processEvents()
    print("  [ok] maximised pane: the star adds and removes the favourite for scripts and "
          "pipelines and the pane shows it after the reload; Schedule opens the dialog "
          "for the chosen item")


def check_quick_run_options(app):
    import tempfile
    import time as _time

    from PySide6.QtTest import QTest

    from ryos import quickrun as qr
    from ryos.db import ScriptDB
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    def pump(seconds):
        end = _time.monotonic() + seconds
        while _time.monotonic() < end:
            app.processEvents()
            _time.sleep(0.01)

    def make():
        tmp = Path(tempfile.mkdtemp())
        for name in ("alpha_tool.py", "alpine.py", "alpha_notes.txt", "alpha_doc.md"):
            (tmp / name).write_text("print(1)\n", encoding="utf-8")
        db = ScriptDB(Path(tempfile.mkdtemp()) / "qr.db")
        db.create_group("G", base_dir=str(tmp))
        return tmp, db

    def window(db, compact, **options):
        settings = {"quick_run_enabled": True, "compact_mode": compact,
                    "quick_run_autocomplete": True, "quick_run_max_suggestions": 10,
                    "quick_run_index_extensions": [], "quick_run_index_max_files": 5000,
                    "max_parallel_jobs": 4, **options}
        win = MainWindow(REFERENCE["dark"], settings=settings)
        win.load_from_db(db)
        win.show_group("G")
        win.show()
        app.processEvents()
        return win

    def offered(win, wait_for_index=True):
        bar = win.quick_run_bars["G"]
        bar.open()
        if wait_for_index:
            end = _time.monotonic() + 20
            while _time.monotonic() < end and \
                    win._qr_index.cached(bar.base_dir) is None:
                app.processEvents()
                _time.sleep(0.02)
        QTest.keyClicks(bar.entry, "alp")
        pump(qr.SUGGEST_DEBOUNCE_MS / 1000 + 0.3)
        names = ([bar.suggestions.item(i).text() for i in range(bar.suggestions.count())]
                 if bar.suggestions_open else [])
        bar.close_bar()
        return names

    def finish(win):
        win._quitting = True
        win.close()
        win.deleteLater()
        app.processEvents()

    for compact in (False, True):
        mode = "compact" if compact else "normal"
        tmp, db = make()
        win = window(db, compact)
        names = offered(win)
        if len(names) != 4:
            PROBLEMS.append(f"{mode}: the bar offered {names} for 'alp', not the 4 files")

        win.apply_settings({"quick_run_autocomplete": False})
        pump(0.3)
        names = offered(win, wait_for_index=False)
        if names:
            PROBLEMS.append(f"{mode}: with Suggest as you type off the bar offered {names}")
        win.apply_settings({"quick_run_autocomplete": True})
        pump(0.3)
        names = offered(win)
        if len(names) != 4:
            PROBLEMS.append(f"{mode}: turning Suggest as you type back on offered {names}")

        win.apply_settings({"quick_run_max_suggestions": 2})
        pump(0.3)
        names = offered(win)
        if len(names) != 2:
            PROBLEMS.append(f"{mode}: with 2 suggestions allowed the bar offered {names}")
        finish(win)

        tmp, db = make()
        win = window(db, compact, quick_run_autocomplete=False)
        if offered(win, wait_for_index=False) or win._qr_index.cached(str(tmp)) is not None:
            PROBLEMS.append(f"{mode}: a window started with Suggest as you type off "
                            "still built or showed suggestions")
        finish(win)

        for exts, want in (([".txt"], ["alpha_notes.txt"]),
                           ([".py"], ["alpha_tool.py", "alpine.py"]),
                           ([".md", ".txt"], ["alpha_doc.md", "alpha_notes.txt"])):
            tmp, db = make()
            win = window(db, compact, quick_run_index_extensions=exts)
            names = offered(win)
            if sorted(names) != sorted(want):
                PROBLEMS.append(f"{mode}: indexing {exts} offered {names}, not {want}")
            finish(win)

        tmp, db = make()
        win = window(db, compact, quick_run_index_max_files=1)
        names = offered(win)
        if len(names) != 1:
            PROBLEMS.append(f"{mode}: with 1 file indexed the bar offered {names}")
        finish(win)
    print("  [ok] quick run options: Suggest as you type off offers nothing (live and at "
          "start-up), the count, the indexed extensions and the file cap change the offers")


def check_options_menu_entries(app):
    from ryos import selection
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    win = MainWindow(REFERENCE["dark"], settings={"quick_run_enabled": False})
    win.show()
    app.processEvents()
    menus = {a.text(): [x.text() for x in a.menu().actions() if x.text()]
             for a in win.menuBar().actions() if a.menu()}
    want = ["&Options…", "&Appearance…", "Start with &Windows",
            selection.ENTER_LABEL, "Delete All…"]
    if menus.get("&Options") != want:
        PROBLEMS.append(f"the Options menu holds {menus.get('&Options')}, not {want}")
    win.deleteLater()
    print("  [ok] the Options menu holds Options, Appearance, Start with Windows, "
          "Select and Delete All, in that order")


def check_output_tab_order_maximised(app):
    from types import SimpleNamespace

    from PySide6.QtWidgets import QTabBar

    from ryos import detail, outputpanel
    from ryos.qtui.shell import MainWindow
    from ryos.themes import REFERENCE

    win = MainWindow(REFERENCE["dark"], settings={"quick_run_enabled": False})
    win.resize(1400, 800)
    win.show()
    win.set_workspace(True)
    app.processEvents()
    if not win.workspace:
        PROBLEMS.append("output tabs, maximised: the layout did not turn on")
        win.deleteLater()
        return
    win.detail.show_tab(detail.OUTPUT_TAB)
    win.running.add = lambda job: None
    tabs = win.output_tabs
    bar = tabs.tabBar()
    if not win.detail.isAncestorOf(tabs):
        PROBLEMS.append("output tabs, maximised: the tabs are not in the detail pane")
    win._on_job_started(SimpleNamespace(tab_key="job:1", name="one"))
    tabs.setCurrentWidget(win._output_tabs["job:1"])
    reading = tabs.currentWidget()
    win._on_job_started(SimpleNamespace(tab_key="job:2", name="two"))
    win._on_job_started(SimpleNamespace(tab_key="job:3", name="one"))
    app.processEvents()
    order = win._output_keys()
    if order != [outputpanel.ALL, "job:3", "job:2", "job:1"]:
        PROBLEMS.append(f"output tabs, maximised: read {order}, not newest first after All")
    texts = [tabs.tabText(i) for i in range(tabs.count())]
    if texts[1:] != ["one", "two", "one"]:
        PROBLEMS.append(f"output tabs, maximised: a re-run's tab reads {texts}")
    if tabs.currentWidget() is not reading:
        PROBLEMS.append("output tabs, maximised: a new run's tab changed the tab being read")
    if not tabs.isVisibleTo(win) or not bar.rect().intersects(bar.tabRect(1)):
        PROBLEMS.append("output tabs, maximised: the newest run's tab is not in view")
    if bar.tabButton(0, QTabBar.ButtonPosition.RightSide) is not None:
        PROBLEMS.append("output tabs, maximised: the All tab has a close button")
    win.deleteLater()
    print("  [ok] output tabs, maximised: the newest run's tab is right after All, in the "
          "detail pane and in view; the tab being read stays chosen; a re-run gets its "
          "own tab in front")


def check_pattern_failure(app):
    """A script that exits 0 but prints a line its failure patterns match is
    failed through the real JobBridge, with the rule in its footer and under
    its row in History."""
    import sys as _sys
    import tempfile
    import time as _time

    from ryos.db import ScriptDB
    from ryos.qtui.jobs import JobBridge
    from ryos.qtui.smalldialogs import RunHistoryView

    tmp = Path(tempfile.mkdtemp())
    script = tmp / "gcc.py"
    script.write_text("print('compiling')\nprint('error: x')\n", encoding="utf-8")
    db = ScriptDB(tmp / "qt.db")
    db.create_group("G")
    sid = db.add("gcc", str(script), "", _sys.executable, "G")
    db.set_failure_rules(sid, [], True)

    bridge = JobBridge(db, {"max_parallel_jobs": 4})
    lines: list = []
    finished: list = []
    bridge.output.connect(lambda key, text, tag, *_step: lines.append(text))
    bridge.finished.connect(finished.append)
    bridge.start()
    bridge.run_script(sid, "gcc", str(script), "", _sys.executable)
    end = _time.time() + 25
    while _time.time() < end and not finished:
        app.processEvents()
        _time.sleep(0.02)
    bridge.stop()
    if not finished:
        PROBLEMS.append("pattern failure: the run never finished")
        return
    runs = db.list_runs(script_id=sid)
    if not runs or (runs[0][7], runs[0][8]) != ("error", 0):
        PROBLEMS.append(f"pattern failure: recorded {runs[:1]!r}, expected error with exit 0")
    body = "".join(lines)
    if 'matched "error:" (common pattern) on line 2: error: x' not in body:
        PROBLEMS.append(f"pattern failure: the footer does not say why: {body[-200:]!r}")
    view = RunHistoryView(db=db, script_id=sid)
    text = view.table.toPlainText()
    if "↳ matched" not in text:
        PROBLEMS.append(f"pattern failure: History shows no reason: {text!r}")
    view.deleteLater()
    print("  [ok] failure patterns: a zero exit with a matching line failed, footer and "
          "History say which rule and line")


def check_failure_highlights(app):
    import sys as _sys
    import tempfile
    import time as _time

    from ryos.db import ScriptDB
    from ryos.failurepatterns import ERROR_LINE, WARNING_LINE
    from ryos.qtui.jobs import JobBridge
    from ryos.qtui.shell import MainWindow
    from ryos.qtui.stylesheet import output_line_colors
    from ryos.themes import REFERENCE

    def drawn(pane):
        doc = pane.text.document()
        out = []
        for i in range(doc.blockCount()):
            block = doc.findBlockByNumber(i)
            fmt = block.begin().fragment().charFormat()
            wash = fmt.background()
            out.append((block.text(),
                        wash.color().name() if wash.style().value else None,
                        fmt.fontWeight()))
        return out

    def expected(palette):
        colors = output_line_colors(palette)
        return [("plain", None), ("boom", colors["line_error_bg"].lower()),
                ("careful", colors["line_warn_bg"].lower())]

    win = MainWindow(REFERENCE["dark"], settings={"quick_run_enabled": False,
                                                  "max_output_lines": 4})
    win.add_output_tab("job:1", "job")
    for text, tag in (("plain", None), ("boom", ERROR_LINE), ("careful", WARNING_LINE)):
        win.append_output(text + "\n", tab_key="job:1", tag=tag)
    pane = win._output_tabs["job:1"]
    win.output_tabs.setCurrentWidget(pane)
    for name in ("dark", "light"):
        win.apply_palette(REFERENCE[name])
        got = drawn(pane)
        if [(text, wash) for text, wash, _w in got] != expected(REFERENCE[name]):
            PROBLEMS.append(f"failure highlights, {name}: drawn {got}")
        if [w >= 700 for _t, _b, w in got] != [False, True, False]:
            PROBLEMS.append(f"failure highlights, {name}: weights {got}")
    win.output_errors.setChecked(True)
    if pane.text.toPlainText() != "boom":
        PROBLEMS.append(f"failure highlights: errors only showed {pane.text.toPlainText()!r}")
    for i in range(3):
        win.append_output(f"late {i}\n", tab_key="job:1", tag=ERROR_LINE)
        win.append_output(f"warn {i}\n", tab_key="job:1", tag=WARNING_LINE)
    if pane.text.toPlainText().splitlines() != ["late 1", "late 2"]:
        PROBLEMS.append("failure highlights: errors only after the cap showed "
                        f"{pane.text.toPlainText()!r}")
    win.output_errors.setChecked(False)
    if pane.text.toPlainText().splitlines() != ["late 1", "warn 1", "late 2", "warn 2"]:
        PROBLEMS.append(f"failure highlights: all lines after the cap "
                        f"{pane.text.toPlainText()!r}")
    win.deleteLater()

    tmp = Path(tempfile.mkdtemp())
    script = tmp / "noisy.py"
    script.write_text("print('ok')\nprint('warning: x')\nprint('error: y')\n",
                      encoding="utf-8")
    db = ScriptDB(tmp / "qt.db")
    db.create_group("G")
    sid = db.add("noisy", str(script), "", _sys.executable, "G")
    db.set_failure_rules(sid, [], True)
    bridge = JobBridge(db, {"max_parallel_jobs": 4})
    seen: list = []
    finished: list = []
    bridge.output.connect(lambda key, text, tag, *_step: seen.append((tag, text)))
    bridge.finished.connect(finished.append)
    bridge.start()
    bridge.run_script(sid, "noisy", str(script), "", _sys.executable)
    end = _time.time() + 25
    while _time.time() < end and not finished:
        app.processEvents()
        _time.sleep(0.02)
    bridge.stop()
    for tag, line in ((ERROR_LINE, "error: y"), (WARNING_LINE, "warning: x")):
        if not any(t == tag and line in text for t, text in seen):
            PROBLEMS.append(f"failure highlights: {line!r} did not arrive as {tag}: {seen}")
    print("  [ok] failure highlights: error and warning lines washed in two themes, "
          "kept right by Errors only and the cap, and tagged from a real run")


class _DictStore:
    def __init__(self):
        self._held, self.fails = {}, set()

    def _check(self, call):
        from ryos.credentials import CredentialError
        if call in self.fails:
            raise CredentialError("Access is denied.")

    def read(self, key):
        self._check("read")
        return self._held.get(key)

    def write(self, key, value, label):
        self._check("write")
        self._held[key] = value

    def delete(self, key):
        self._check("delete")
        return self._held.pop(key, None) is not None

    def keys(self):
        return list(self._held)


def _texts_of(widget) -> list[str]:
    from PySide6.QtGui import QAccessible
    from PySide6.QtWidgets import QListWidget

    texts = []
    for part in (widget, *widget.findChildren(QWidget)):
        texts += [part.toolTip(), part.accessibleName(), part.accessibleDescription(),
                  part.windowTitle(), part.objectName(), repr(part)]
        for name in ("text", "displayText", "placeholderText", "toPlainText"):
            if hasattr(part, name):
                texts.append(getattr(part, name)())
        spoken = QAccessible.queryAccessibleInterface(part)
        if spoken is not None:
            texts += [spoken.text(kind) for kind in (
                QAccessible.Text.Name, QAccessible.Text.Description,
                QAccessible.Text.Value)]
        if isinstance(part, QListWidget):
            for row in range(part.count()):
                item = part.item(row)
                texts += [item.text(), item.toolTip(), str(item.data(0x0100))]
    return texts


def check_secrets_in_the_script_dialog(app):
    import sys as _sys
    import tempfile
    from unittest import mock

    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QDialog, QLineEdit

    from ryos import cardmenu, scriptform
    from ryos.db import ScriptDB
    from ryos.qtui.scriptdialog import ScriptDialog, SecretDialog

    before = len(PROBLEMS)
    first, second = "smoke-first-value", "smoke-second-value"
    lines = "smoke-line-one\nsmoke-line-two"
    values = (first, second, lines, "smoke-line-one", "smoke-line-two")
    tmp = Path(tempfile.mkdtemp())
    script = tmp / "tool.py"
    script.write_text("print(1)\n", encoding="utf-8")
    db, store = ScriptDB(tmp / "scripts.db"), _DictStore()
    db.create_group("G")
    sid = db.add("tool", str(script), "", _sys.executable, "G")

    def settle():
        for _ in range(3):
            app.processEvents()

    def expect(right, problem):
        if not right:
            PROBLEMS.append(f"secrets dialog: {problem}")

    def shows_a_value(widget):
        texts = _texts_of(widget)
        return any(value in text for value in values for text in texts)

    def shown(script_id=None, secrets=store):
        dlg = ScriptDialog(db=db, script_id=script_id, default_group="G", secrets=secrets)
        warned: list = []
        dlg.warned = warned
        dlg.warn = lambda title, text: warned.append(text)
        dlg.ask_yes_no = lambda title, text: True
        dlg.show()
        dlg.set_advanced(True)
        settle()
        return dlg

    def chips(dlg):
        return [dlg.secrets.item(i).text() for i in range(dlg.secrets.count())]

    seen: list = []

    def answer(name, value, *, cancel=False):
        def fill(asked):
            refused: list = []
            asked.warn = lambda title, text: refused.append(text)
            asked.show()
            settle()
            labels = [w.text() for w in asked.findChildren(QLabel)]
            expect(asked.e_value.text() == ""
                   and asked.e_value.echoMode() == QLineEdit.EchoMode.Password,
                   "the value box did not open empty and masked")
            if asked.e_name is not None:
                asked.e_name.setText(name)
            asked.e_value.insert(value)
            expect(not value or all(value not in text for text in (
                asked.e_value.displayText(), *_texts_of(asked.keep_button))),
                "the typed value is drawn")
            (asked.reject if cancel else asked.keep_button.click)()
            settle()
            focus = asked.focusWidget()
            kept = asked.result() == QDialog.DialogCode.Accepted
            still = asked.e_value.text() == value
            seen.append((asked, labels, refused, focus, still))
            if not kept:
                asked.reject()
            expect(asked.e_value.text() == "" and not asked.e_value.isUndoAvailable(),
                   "a closed value box still holds what was typed")
            return asked.result()
        return mock.patch.object(SecretDialog, "exec", fill)

    dlg = shown(sid)
    expect(not dlg.secrets.isVisible() and dlg.add_secret_button.isVisible()
           and dlg.add_secret_button.isEnabled()
           and not dlg.replace_secret_button.isEnabled()
           and not dlg.remove_secret_button.isEnabled(),
           "a script with none shows chips, or the wrong buttons are on")
    with answer("TOKEN", first, cancel=True):
        dlg.add_secret_button.click()
    expect(chips(dlg) == [], "Cancel in Add Secret added one")
    with answer("TOKEN", first):
        dlg.add_secret_button.click()
    settle()
    expect(chips(dlg) == ["TOKEN (new value)"] and dlg.secrets.isVisible()
           and dlg.replace_secret_button.isEnabled(), f"after Add the chips are {chips(dlg)}")
    expect(not shows_a_value(dlg), "a widget holds the value after Add")
    expect(not store.keys() and not db.script_secrets(sid), "Add wrote before Save")
    dlg.set_advanced(False)
    expect("1 secret" in dlg.advanced_note.full_text(),
           f"the closed fold reads {dlg.advanced_note.full_text()!r}")
    dlg.reject()
    expect(not store.keys() and not db.script_secrets(sid) and not dlg._edits.pending,
           "Cancel wrote the secret, or kept its value")

    dlg = shown(sid)
    for name, value, words, on_value in (
            ("", first, "The name is missing.", False),
            ("1BAD", first, "1BAD", False),
            ("TOKEN", "", "The value is missing.", True),
            ("TOKEN", "abc", "too short", True)):
        with answer(name, value):
            dlg.add_secret_button.click()
        asked, _labels, refused, focus, still = seen[-1]
        expect(len(refused) == 1 and words in refused[0],
               f"{name!r} was refused {len(refused)} times, not with {words!r}")
        expect(focus is (asked.e_value if on_value else asked.e_name) and still,
               f"after {words!r} the focus is elsewhere, or the input was lost")
    expect(chips(dlg) == [], "a refused secret was added")
    with answer(" TOKEN ", first):
        dlg.add_secret_button.click()
    with answer("token", second):
        dlg.add_secret_button.click()
    expect(len(seen[-1][2]) == 1 and "Use Replace" in seen[-1][2][0],
           "a second secret of one name was not sent to Replace")
    with answer("MANY", lines):
        dlg.add_secret_button.click()
    order = [dlg.t_env]
    dlg.t_env.setFocus()
    for _ in range(5):
        dlg.focusNextChild()
        order.append(dlg.focusWidget())
    expect(order[1:] == [dlg.secrets, dlg.add_secret_button, dlg.replace_secret_button,
                         dlg.remove_secret_button, dlg.launcher],
           f"Tab after Environment goes {[type(w).__name__ for w in order]}")
    expect(dlg.save(), f"Save failed: {len(dlg.warned)} warnings")
    held = db.script_secrets(sid)
    expect(sorted(held) == ["MANY", "TOKEN"], f"Save stored {sorted(held)}")
    expect(store.read(held.get("TOKEN")) == first and store.read(held.get("MANY")) == lines,
           "a stored value is not the one typed, line breaks included")

    dlg = shown(sid)
    expect(sorted(chips(dlg)) == ["MANY", "TOKEN"] and not dlg.advanced.isHidden(),
           f"reopening shows {chips(dlg)}")
    expect(not shows_a_value(dlg), "reopening shows a value")
    expect(dlg.form() == scriptform.load_form(db, sid), "reopening lost a field")
    dlg.close()

    twin = cardmenu.clone(db, cardmenu.SCRIPT, sid)
    key = held["TOKEN"]
    dlg = shown(sid)
    row = chips(dlg).index("TOKEN")
    at = dlg.secrets.visualItemRect(dlg.secrets.item(row)).center()
    with answer("", second):
        QTest.mouseClick(dlg.secrets.viewport(), Qt.MouseButton.LeftButton, pos=at)
        QTest.mouseDClick(dlg.secrets.viewport(), Qt.MouseButton.LeftButton, pos=at)
    settle()
    expect(seen[-1][0].windowTitle() == "Replace Secret"
           and any("Also used by 'tool (copy)'" in text for text in seen[-1][1]),
           "a double click did not open Replace naming the clone")
    expect("TOKEN (new value)" in chips(dlg) and store.read(key) == first,
           "Replace did not wait for Save")
    dlg.save()
    expect(db.script_secrets(sid)["TOKEN"] == key and store.read(key) == second,
           "Replace did not change the shared value")

    for script_id, left in ((sid, True), (twin, False)):
        dlg = shown(script_id)
        dlg.secrets.setCurrentRow(chips(dlg).index("TOKEN"))
        dlg.remove_secret_button.click()
        settle()
        expect("TOKEN" not in chips(dlg) and key in store.keys(), "Remove did not wait for Save")
        dlg.save()
        expect("TOKEN" not in db.script_secrets(script_id) and (key in store.keys()) == left,
               "Remove deleted a shared value, or left one nothing uses")

    before_add = len(db.list_all())
    dlg = shown()
    saved: list = []
    dlg._on_save = lambda: saved.append(1)
    dlg.e_name.setText("late")
    dlg.e_path.setText(str(script))
    dlg.e_interp.setCurrentText(_sys.executable)
    with answer("LATE", first):
        dlg.add_secret_button.click()
    store.fails = {"write"}
    refused = dlg.save()
    expect(not refused and dlg.isVisible() and dlg.script_id is not None and saved == [1]
           and len(dlg.warned) == 1 and "the secret LATE was not" in dlg.warned[0]
           and dlg.focusWidget() is dlg.secrets and chips(dlg) == ["LATE (new value)"],
           f"a store that fails on Save: {len(dlg.warned)} warnings, chips {chips(dlg)}")
    store.fails = set()
    late = dlg.script_id
    expect(dlg.save() and dlg.script_id == late and len(db.list_all()) == before_add + 1
           and store.read(db.script_secrets(late).get("LATE")) == first,
           "a second Save did not store the secret on the same script")

    store.delete(db.script_secrets(late)["LATE"])
    dlg = shown(late)
    expect(chips(dlg) == ["LATE (missing)"], f"a missing value reads {chips(dlg)}")
    dlg.close()
    store.fails = {"read"}
    dlg = shown(late)
    expect(chips(dlg) == ["LATE (cannot be read)"], f"an unreadable value reads {chips(dlg)}")
    dlg.close()
    store.fails = set()

    from ryos.credentials import NoStore
    dlg = shown(secrets=NoStore())
    expect(not dlg.add_secret_button.isEnabled()
           and "Secrets need Windows Credential Manager."
           in [w.text() for w in dlg.advanced.findChildren(QLabel)],
           "without Credential Manager, Add is on or nothing says why")
    dlg.close()

    dlg = shown(late)
    dlg.ask_secret = lambda keep, name, note: keep(name, second) or True
    dlg.secrets.setCurrentRow(0)
    dlg.replace_secret()
    dlg.save()
    asked: list = []
    for reply, script_left, value_left in ((None, True, True), (True, False, False)):
        dlg = shown(late)
        dlg.ask_delete = lambda *words, reply=reply: asked.append(words) or reply
        dlg.delete()
        expect((db.get(late) is not None) == script_left
               and any(store.read(k) == second for k in store.keys()) == value_left,
               f"the dialog's Delete answered {reply} left the wrong things")
    expect(asked[0][2] == "Also delete the secret LATE, which nothing else uses",
           "the dialog's Delete did not offer the secret")

    if len(PROBLEMS) == before:
        print("  [ok] secrets in the script dialog: added, replaced (naming who shares), "
              "removed, only on Save; never shown back; refusals keep the input; a store "
              "that fails keeps the dialog; Delete offers what nothing else uses")


def check_secret_delete_offers(app):
    import sys as _sys
    import tempfile
    from unittest import mock

    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QContextMenuEvent
    from PySide6.QtWidgets import QMessageBox

    from ryos import cardmenu, credentials, sections
    from ryos.db import ScriptDB
    from ryos.qtui.menus import actions_by_key

    before = len(PROBLEMS)
    offer = "Also delete the secret TOKEN, which nothing else uses"
    own_value, shared_value = "smoke-own-value", "smoke-shared-value"

    def make():
        tmp = Path(tempfile.mkdtemp())
        db, store = ScriptDB(tmp / "offers.db"), _DictStore()
        db.create_group("G")
        ids = [db.add(n, str(tmp / f"{n}.py"), "", _sys.executable, "G")
               for n in ("one", "two", "three")]
        credentials.set_secret(db, store, ids[0], "TOKEN", own_value)
        credentials.set_secret(db, store, ids[0], "SHARED", shared_value)
        db.set_script_secret(ids[1], "SHARED", db.script_secrets(ids[0])["SHARED"])
        db.set_favorite_script(ids[0], True)
        return tmp, db, store, ids

    def settle():
        for _ in range(3):
            app.processEvents()

    def held(store):
        return sorted(["own", "shared"][store.read(k) == shared_value] for k in store.keys())

    def expect(right, problem):
        if not right:
            PROBLEMS.append(f"secret delete offer: {problem}")

    def window(db, store, **layout):
        win = _open_window(app, db, bridge=_RecordingBridge(db), secrets=store, **layout)
        win.asked, win.offered, win.told, win.warned = [], [], [], []
        win.ask_yes_no = lambda title, q: win.asked.append(q) or True
        win.inform = lambda title, text: win.told.append((title, text))
        win.warn = lambda title, text: win.warned.append(text)
        return win

    def menu_delete(win, script_id, via):
        shown: list = []
        win.popup = lambda menu, _pos: shown.append(menu)
        if via == "pane":
            win.select_item(cardmenu.SCRIPT, script_id, sections.SCRIPTS)
            settle()
            _click_like_a_person(app, win, win.detail.more, where="the pane's three dots")
        else:
            page = win.card_lists["G"]
            pool = (page.favorite_cards if via == "chip"
                    else page.section(sections.SCRIPTS).cards)
            card = next((c for c in pool if c.drag_payload.item_id == script_id), None)
            if card is None:
                PROBLEMS.append(f"secret delete offer: no {via} for {script_id}")
                return
            app.sendEvent(card, QContextMenuEvent(
                QContextMenuEvent.Reason.Mouse, QPoint(30, 10),
                card.mapToGlobal(QPoint(30, 10))))
        actions_by_key(shown[-1])[cardmenu.DELETE].trigger()
        settle()

    for surface, via, layout in (
            ("normal row", "row", {}), ("compact row", "row", {"compact": True}),
            ("favourite chip", "chip", {}), ("maximised row", "row", {"workspace": True}),
            ("maximised pane", "pane", {"workspace": True})):
        for reply, script_left, values in (
                (None, True, ["own", "shared"]), (False, False, ["own", "shared"]),
                (True, False, ["shared"])):
            _tmp, db, store, ids = make()
            win = window(db, store, **layout)
            try:
                win.ask_delete = lambda t, q, o, reply=reply: \
                    win.offered.append((q, o)) or reply
                menu_delete(win, ids[0], via)
                expect(len(win.offered) == 1 and "one" in win.offered[0][0]
                       and win.offered[0][1] == offer and not win.asked,
                       f"{surface}: asked {win.offered} {win.asked}")
                expect((db.get(ids[0]) is not None) == script_left
                       and held(store) == values,
                       f"{surface}: answering {reply} left {held(store)}")
                win.offered.clear()
                if reply:
                    menu_delete(win, ids[2], via if via != "chip" else "row")
                    expect(len(win.asked) == 1 and not win.offered and not db.get(ids[2]),
                           f"{surface}: a script with no secret asked "
                           f"{win.offered} {win.asked}")
            finally:
                _close_window(app, win)

    _tmp, db, store, ids = make()
    win = window(db, store)
    boxes: list = []

    def press(button, tick):
        def answer(box):
            also = box.checkBox()
            boxes.append((also.text(), also.isChecked(), box.text()))
            also.setChecked(tick)
            return button
        return mock.patch.object(QMessageBox, "exec", answer)

    try:
        yes, no = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No
        for button, tick, got in ((no, True, None), (yes, False, False), (yes, True, True)):
            with press(button, tick):
                expect(win.ask_delete("Delete", "Delete <b>one</b>?", offer) is got,
                       f"the real box answered wrongly for ticked={tick}")
        expect(boxes[0] == (offer, True, "Delete <b>one</b>?"),
               f"the real box shows {boxes[0]}")

        win.ask_delete = lambda t, q, o: win.offered.append((q, o)) or True
        credentials.set_secret(db, store, ids[2], "THIRD", own_value)
        win.set_select_mode(True)
        for card in win.selectable_cards():
            card.checkbox.setChecked(win._card_item(card)[1] in (ids[0], ids[2]))
        win.delete_selected_button.click()
        settle()
        expect(len(win.offered) == 1 and win.offered[0][1]
               == "Also delete the 2 secrets nothing else uses: THIRD, TOKEN",
               f"select mode offered {win.offered}")
        expect(held(store) == ["shared"] and [r[0] for r in db.list_all()] == [ids[1]],
               f"select mode left {held(store)}")

        store.fails = {"delete"}
        win.offered.clear()
        win.delete_all_action.trigger()
        settle()
        expect(len(win.offered) == 1 and "SHARED" in win.offered[0][1]
               and not db.list_all() and len(win.warned) == 1
               and "SHARED could not be deleted" in win.warned[0],
               f"Delete All offered {win.offered}, warned {win.warned}")
    finally:
        _close_window(app, win)

    if len(PROBLEMS) == before:
        print("  [ok] secret delete offers: rows, compact, chip, maximised row and pane, "
              "select mode and Delete All offer only what nothing else uses")


def check_import_says_which_secrets_are_missing(app):
    import json
    import sys as _sys
    import tempfile

    from ryos import credentials
    from ryos.db import ScriptDB

    before = len(PROBLEMS)
    value = "smoke-export-value"
    tmp = Path(tempfile.mkdtemp())
    db, store = ScriptDB(tmp / "from.db"), _DictStore()
    db.create_group("G")
    sid = db.add("tool", str(tmp / "tool.py"), "", _sys.executable, "G")
    credentials.set_secret(db, store, sid, "TOKEN", value)
    out = tmp / "all.json"

    def expect(right, problem):
        if not right:
            PROBLEMS.append(f"import and secrets: {problem}")

    def settle():
        for _ in range(3):
            app.processEvents()

    def window(db, store):
        win = _open_window(app, db, secrets=store)
        win.told, win.asked, win.yes = [], [], False
        win.inform = lambda title, text: win.told.append((title, text))
        win.ask_yes_no = lambda title, q: win.asked.append(q) or win.yes
        win.ask_save_path = lambda title, initial: str(out)
        win.ask_open_path = lambda title: str(out)
        return win

    win = window(db, store)
    try:
        win.export_all()
        expect(value not in out.read_text(encoding="utf-8")
               and store.keys()[0] not in out.read_text(encoding="utf-8"),
               "the export holds the value or its key")
        other_db = ScriptDB(tmp / "to.db")
        other = window(other_db, _DictStore())
        try:
            other.ask_import_mode = lambda: "merge"
            other.import_config()
            settle()
            expect(len(other.told) == 1 and other.told[0][0] == "Secrets to Set"
                   and "tool: TOKEN" in other.told[0][1] and not other.asked,
                   f"importing elsewhere told {other.told}")
            other.import_config()
            settle()
            expect(len(other.told) == 1, "an import that added nothing told again")
        finally:
            _close_window(app, other)

        win.ask_import_mode = lambda: "replace"
        win.import_config()
        settle()
        expect(not win.told and not win.asked and len(store.keys()) == 1,
               f"replacing with the same file told {win.told}, asked {win.asked}")
        data = json.loads(out.read_text(encoding="utf-8"))
        data["scripts"][0]["secrets"] = []
        out.write_text(json.dumps(data), encoding="utf-8")
        win.import_config()
        settle()
        expect(len(win.asked) == 1 and "TOKEN" in win.asked[0] and len(store.keys()) == 1,
               f"a secret Replace left unused asked {win.asked}")
        new = db.list_all()[0][0]
        credentials.set_secret(db, store, new, "OTHER", value)
        win.yes = True
        win.import_config()
        settle()
        expect(len(win.asked) == 2 and "OTHER" in win.asked[1] and len(store.keys()) == 1,
               f"agreeing left {len(store.keys())} values, asked {win.asked}")
    finally:
        _close_window(app, win)

    if len(PROBLEMS) == before:
        print("  [ok] import: names the secrets to set, keeps a returning script's, and "
              "asks before deleting the ones nothing uses any more")


def check_runs_on_fusion(app):
    """ST-14: the app runs on Fusion, and qt_app puts it back on an
    application that already exists. Offscreen Qt starts on Fusion anyway, so
    the check first moves the app to another style."""
    from ryos.qtui.main import qt_app
    before = len(PROBLEMS)
    if app.style().name() != "fusion":
        PROBLEMS.append(f"style: the app runs on {app.style().name()!r}, not Fusion")
    QApplication.setStyle("Windows")
    if app.style().name() != "windows":
        PROBLEMS.append("style: the check could not move the app off Fusion, "
                        f"it is on {app.style().name()!r}")
    again = qt_app()
    if again is not app:
        PROBLEMS.append("style: qt_app() made a second application")
    if app.style().name() != "fusion":
        PROBLEMS.append("style: qt_app() did not put an existing app back on "
                        f"Fusion, it is on {app.style().name()!r}")
    if len(PROBLEMS) == before:
        print("  [ok] style: Fusion, re-applied to an existing app")


def main() -> int:
    print("RYOS Qt smoke starting...")
    import os
    import tempfile
    os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="ryos-local-")
    from ryos import quickrun_index
    quickrun_index.QR_INDEX_DIR = Path(tempfile.mkdtemp(prefix="ryos-qr-"))
    real_log = _real_log_state()
    from ryos.qtui.main import qt_app
    app = qt_app(sys.argv)
    global SMOKE_ORIGIN
    home = _smoke_screen(app).availableGeometry()
    SMOKE_ORIGIN = (home.x(), home.y())
    app._smoke_keeper = _KeepOnSmokeScreen(app, home)   # held for the run
    print(f"  (windows on the screen at {SMOKE_ORIGIN}, {home.width()}x{home.height()})")
    check_runs_on_fusion(app)
    seeds = _all_seeds()
    check_every_theme_generates(seeds)
    check_a_short_palette_is_refused()
    check_stylesheet_reaches_real_widgets(app, seeds)
    check_disabled_button_differs(app, seeds)
    check_scrolling_label(app)
    check_tooltip_is_native(app)
    check_cards(app)
    check_quiet_run_and_kind_tile(app)
    check_pill_corners(app)
    check_options_form(app)
    check_script_dialog(app)
    check_pipeline_editor(app)
    check_shell(app)
    check_jobs_run(app)
    check_running_section(app)
    check_time_left(app)
    check_run_stats(app)
    check_launcher_leaves_running(app)
    check_parallel_step_output(app)
    check_small_dialogs(app)
    check_quick_run(app)
    check_quick_run_shows_new_row(app)
    check_drag_and_drop(app)
    check_drag_on_compact_chip_and_maximised(app)
    check_schedules(app)
    check_context_menus(app)
    check_row_menu_on_chip_compact_and_pane(app)
    check_copy_paste_between_groups(app)
    check_select_mode(app)
    check_select_on_compact_and_maximised(app)
    check_select_with_a_search(app)
    check_select_bar_fits(app)
    check_group_management(app)
    check_tray_and_close(app)
    check_updates_and_notify(app)
    check_restart_to_update(app)
    check_window_placement(app)
    check_mixed_dpi_placement(app)
    check_sections_and_favorites(app)
    check_theme_editor_and_appearance(app)
    check_all_tab(app)
    check_run_with_params_and_new_pipeline(app)
    check_pipeline_params_ask(app)
    check_output_panel(app)
    check_file_drop(app)
    check_badges_banner_previews(app)
    check_header_and_pills(app)
    check_quick_run_from_search(app)
    check_outside_warning(app)
    check_long_text_fits(app)
    check_ticks_are_drawn(app)
    check_strip_and_preset(app)
    check_review_fixes(app)
    check_one_icon_set(app)
    check_search_empty_state(app)
    check_search_hint_links(app)
    check_focus_starts_in_search(app)
    check_keyboard_through_the_list(app)
    check_tray_round_trip(app)
    check_run_becomes_stop(app)
    check_row_clicks_on_chip_and_pane(app)
    check_cli_run_reaches_the_window(app)
    check_cli_runs_show_in_the_window(app)
    check_newer_database_is_refused(app)
    check_bug_report(app)
    check_suggestion(app)
    check_maximised_layout(app)
    check_maximised_edit_returns(app)
    check_preview_never_over_modal(app)
    check_heavy_output_stays_responsive(app)
    check_pane_star_and_schedule(app)
    check_quick_run_options(app)
    check_options_menu_entries(app)
    check_output_tab_order_maximised(app)
    check_ampersands_show(app)
    check_startup_and_log_options(app)
    check_pattern_failure(app)
    check_failure_highlights(app)
    check_secrets_in_the_script_dialog(app)
    check_secret_delete_offers(app)
    check_import_says_which_secrets_are_missing(app)
    left = close_down(app)
    if left:
        PROBLEMS.append(f"still alive after closing down: {sorted(set(left))}")
    if _real_log_state() != real_log:
        PROBLEMS.append("the user's own RYOS log was written during the smoke")
    print(flush=True)
    if PROBLEMS:
        for p in PROBLEMS:
            print("  PROBLEM:", p, flush=True)
        return 1
    for bug in KNOWN_BUGS:
        print("  known app bug (not failed):", bug, flush=True)
    print("RYOS Qt smoke PASSED", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
