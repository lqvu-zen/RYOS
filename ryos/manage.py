"""Managing scripts without the window: what `ryos-cli add`, `edit`,
`remove`, `preset` and `secret` do, toolkit-free.

The script dialog's own rules decide: `scriptform.validate` and
`scriptform.name_from_path`, the interpreter left blank for detection at run
time, groups created on first use. On top of them, what a command line needs
and a dialog does not:

* **A name is unique in its group** (`add`, `edit`). The database allows a
  second "backup" in Tools, which could then be named only by its #id.
* **A question becomes a refusal** unless the caller says yes: `validate`
  asks about a missing file or a path outside the group's base folder, and
  a command line has no one to ask. `confirmed=True` is `--yes`.

Everything that refuses raises `ManageError`, in words for the person at
the terminal.
"""

from __future__ import annotations

import os
from typing import Mapping

from . import credentials, scriptform
from .db import ScriptDB
from .failurepatterns import bad_pattern
from .headless import PIPELINE, SCRIPT, Target


class ManageError(Exception):
    """A change refused, in words for the person at the terminal."""


def _names_in(db: ScriptDB, group: str, *, but: int | None = None) -> set[str]:
    return {row[1] for row in db.list_all()
            if (row[8] or "") == group and row[0] != but}


def _check_name(db: ScriptDB, name: str, group: str, *, but: int | None = None) -> None:
    if not name.strip():
        raise ManageError("A script needs a name.")
    if name in _names_in(db, group, but=but):
        where = f"group {group!r}" if group else "Ungrouped"
        raise ManageError(f"{where} already has a script named {name!r}. "
                          "Give it another --name.")


def _check_form(*, name: str, path: str, group: str, base: str, confirmed: bool) -> None:
    verdict = scriptform.validate(name=name, path=path, interpreter="", base_dir=base,
                                  group_name=group, path_exists=os.path.exists(path))
    if verdict.kind == scriptform.REFUSE:
        raise ManageError(f"{verdict.title}: {verdict.message}".replace("\n", " "))
    if verdict.needs_confirmation and not confirmed:
        question = verdict.message.replace("\n", " ").rsplit("?", 1)[0]
        raise ManageError(f"{question}? Add --yes to do it anyway.")


def _work_dir(work_dir: str | None) -> str:
    if not work_dir:
        return ""
    folder = os.path.abspath(work_dir)
    if not os.path.isdir(folder):
        raise ManageError(f"No folder {folder}: give --workdir an existing folder.")
    return folder


def add_script(db: ScriptDB, file: str, *, name: str | None = None, group: str = "",
               work_dir: str | None = None, params: str = "",
               confirmed: bool = False) -> Target:
    """Add a script, as the dialog would. Its interpreter is detected when it
    runs."""
    path = os.path.abspath(file)
    name = (name if name is not None else scriptform.name_from_path(path)).strip()
    group = group.strip()
    base = db.get_group_base_dir(group) if group else ""
    _check_name(db, name, group)
    _check_form(name=name, path=path, group=group, base=base, confirmed=confirmed)
    folder = _work_dir(work_dir)
    if group and group not in db.list_groups():
        db.create_group(group)
    sid = db.add(name, path, params.strip(), "", group, env_vars=None, work_dir=folder)
    return Target(SCRIPT, sid, name, group)


def edit_script(db: ScriptDB, target: Target, *, name: str | None = None,
                group: str | None = None, work_dir: str | None = None,
                params: str | None = None, confirmed: bool = False,
                fail_on: list[str] | None = None, no_fail_on: list[str] | None = None,
                fail_on_common: bool | None = None) -> Target:
    """Change what was given and leave the rest -- environment, presets and
    launcher flag untouched."""
    rec = db.get(target.item_id)
    if not rec:
        raise ManageError(f"{target.ref!r} is gone.")
    _id, old_name, path, old_params, interp, old_group, _tmp, _env, old_wd = rec[:9]
    name = old_name if name is None else name.strip()
    group = (old_group or "") if group is None else group.strip()
    rules = _changed_rules(db, target, fail_on, no_fail_on, fail_on_common)
    if (name, group) != (old_name, old_group or ""):
        _check_name(db, name, group, but=target.item_id)
    if group != (old_group or ""):
        _check_form(name=name, path=path, group=group,
                    base=db.get_group_base_dir(group), confirmed=confirmed)
        if group and group not in db.list_groups():
            db.create_group(group)
    folder = (old_wd or "") if work_dir is None else _work_dir(work_dir)
    db.update(target.item_id, name, path,
              old_params if params is None else params.strip(), interp or "", group,
              work_dir=folder)
    if rules is not None:
        db.set_failure_rules(target.item_id, *rules)
    return Target(SCRIPT, target.item_id, name, group)


def _changed_rules(db: ScriptDB, target: Target, fail_on: list[str] | None,
                   no_fail_on: list[str] | None,
                   fail_on_common: bool | None) -> tuple[list[str], bool] | None:
    if not fail_on and not no_fail_on and fail_on_common is None:
        return None
    patterns, use_common = db.failure_rules(target.item_id)
    for pattern in fail_on or ():
        why = bad_pattern(pattern)
        if why:
            raise ManageError(why)
    for pattern in no_fail_on or ():
        if pattern not in patterns:
            have = ", ".join(repr(p) for p in patterns) or "none"
            raise ManageError(f"{target.ref!r} has no failure pattern {pattern!r} "
                              f"(it has: {have}).")
    patterns = [p for p in patterns if p not in (no_fail_on or ())]
    for pattern in fail_on or ():
        if pattern not in patterns:
            patterns.append(pattern)
    return patterns, use_common if fail_on_common is None else fail_on_common


def rules_summary(patterns, common: bool) -> str:
    listed = ", ".join(repr(p) for p in patterns)
    if common:
        listed = f"{listed} (and the common set)" if listed else "the common set"
    return f"Failure patterns: {listed or 'none'}."


def remove_script(db: ScriptDB, target: Target,
                  store: credentials.Store = credentials.NoStore(),
                  secrets: Mapping[str, str] | None = None) -> tuple[list[str], str | None]:
    """Delete a script, with its presets, schedule and pipeline steps (as the
    window's Delete does); its run history stays. Then the stored ``secrets``
    (key -> name) nothing uses any more: (the names deleted, the problem)."""
    if not db.get(target.item_id):
        raise ManageError(f"{target.ref!r} is gone.")
    db.delete(target.item_id)
    if not secrets:
        return [], None
    problem = credentials.discard_unused(db, store, secrets)
    used = {key for _sid, _script, _name, key in db.secret_references()}
    return ([] if problem else [name for key, name in secrets.items() if key not in used],
            problem)


def set_secret(db: ScriptDB, store: credentials.Store, target: Target, name: str,
               value: str) -> None:
    try:
        credentials.set_secret(db, store, target.item_id, name, value)
    except (ValueError, credentials.CredentialError) as e:
        raise ManageError(str(e)) from None


def require_secret(db: ScriptDB, target: Target, name: str) -> str:
    names = list(db.script_secrets(target.item_id))
    for own in names:
        if own.upper() == name.upper():
            return own
    raise ManageError(f"{target.ref!r} has no secret of that name "
                      f"(it has: {', '.join(names) or 'none'}).")


def remove_secret(db: ScriptDB, store: credentials.Store, target: Target,
                  name: str) -> tuple[list[str], str | None]:
    return credentials.remove_secret(db, store, target.item_id,
                                     require_secret(db, target, name))


def secret_rows(db: ScriptDB, store: credentials.Store,
                target: Target) -> list[tuple[str, str]]:
    return list(credentials.states(db, store, target.item_id).items())


def pipelines_using(db: ScriptDB, target: Target) -> list[str]:
    """The pipelines a script's removal takes a step out of: said before."""
    return db.pipelines_using([target.item_id]) if target.kind == SCRIPT else []


def require_group(db: ScriptDB, group: str) -> str:
    """``group`` itself when it exists (an exact match; Ungrouped is not a group
    here), otherwise a refusal naming the ones that do."""
    groups = db.list_groups()
    if group in groups:
        return group
    if not groups:
        raise ManageError(f"No group named {group!r}: there are no groups yet.")
    raise ManageError(f"No group named {group!r}. The groups are: {', '.join(groups)}.")


def empty_group(group: str) -> str:
    return f"{group} has no scripts or pipelines yet."


def add_preset(db: ScriptDB, target: Target, label: str, params: str) -> None:
    label = label.strip()
    if not label:
        raise ManageError("A preset needs a label.")
    presets = [(lbl, p) for _pid, lbl, p in db.list_param_presets(target.item_id)]
    if any(lbl == label for lbl, _p in presets):
        raise ManageError(f"{target.ref!r} already has a preset {label!r}: "
                          "remove it first to change it.")
    db.replace_param_presets(target.item_id, [*presets, (label, params.strip())])


def remove_preset(db: ScriptDB, target: Target, label: str) -> None:
    presets = [(lbl, p) for _pid, lbl, p in db.list_param_presets(target.item_id)]
    kept = [(lbl, p) for lbl, p in presets if lbl != label]
    if len(kept) == len(presets):
        have = ", ".join(repr(lbl) for lbl, _p in presets) or "none"
        raise ManageError(f"{target.ref!r} has no preset {label!r} (it has: {have}).")
    db.replace_param_presets(target.item_id, kept)


def history(db: ScriptDB, target: Target | None = None, limit: int = 20) -> list:
    """Run-history rows, newest first: everything, or one script's or
    pipeline's (a pipeline's whole runs and its steps)."""
    if target is None:
        return db.list_runs(limit=limit)
    if target.kind == PIPELINE:
        return db.list_runs(pipeline_id=target.item_id, limit=limit)
    return db.list_runs(script_id=target.item_id, limit=limit)
