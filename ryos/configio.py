"""Export, import and Delete All: the wording and decisions both UIs share.

The file work itself is `ScriptDB.export_to_file` / `import_from_file`; this
module is what the user is asked and told around it, so the Tk and Qt menus
say the same thing.
"""

from __future__ import annotations

from pathlib import Path

from .cardmenu import first_names

IMPORT_TITLE = "Import config"
#: The import question, asked with buttons that name the choice. It was a
#: Yes/No box -- "Yes = Replace, No = Merge" -- where closing it meant Merge.
IMPORT_MODE = (
    "Import config",
    "What should happen to groups that are already here?\n\n"
    "Merge adds what's new and skips anything already there "
    "(the same path, or the same pipeline name).\n"
    "Replace swaps the scripts and pipelines of those groups for the "
    "file's. Your other groups are left alone either way.")
MERGE = "merge"
REPLACE = "replace"
#: Button labels, in the order shown; Merge is the default: it never overwrites.
IMPORT_CHOICES = ((MERGE, "Merge"), (REPLACE, "Replace"))


def export_title(group: str | None) -> str:
    return f"Export Group: {group}" if group else "Export All Groups"


def export_filename(group: str | None) -> str:
    return f"ryos_{group}.json" if group else "ryos_all.json"


def export_status(scripts: int, pipelines: int, path: str) -> str:
    return (f"Exported {scripts} script(s), {pipelines} pipeline(s) "
            f"→ {Path(path).name}")


def import_status(added: int, skipped: int) -> str:
    return f"Import done — {added} script(s) added, {skipped} skipped."


MISSING_SECRETS_SHOWN = 10


def missing_secrets_notice(missing) -> "tuple[str, str] | None":
    rows = [f"{script}: {', '.join(names)}" for script, names in missing]
    if not rows:
        return None
    more = len(rows) - MISSING_SECRETS_SHOWN
    shown = rows[:MISSING_SECRETS_SHOWN] + ([f"and {more} more"] if more > 0 else [])
    return ("Secrets to Set",
            "An export never holds the value of a secret. These scripts need theirs set "
            "before they can run:\n\n" + "\n".join(shown)
            + "\n\nSet them in the script's dialog, under Advanced, or with "
              "`ryos-cli secret set`.")


def unused_after_import_prompt(names) -> tuple[str, str]:
    names = list(names)
    if len(names) == 1:
        return (IMPORT_TITLE, f"No script uses the secret {names[0]} any more.\n\n"
                              "Delete it from Windows Credential Manager?")
    return (IMPORT_TITLE, f"No script uses these {len(names)} secrets any more: "
                          f"{first_names(names)}.\n\n"
                          "Delete them from Windows Credential Manager?")


def delete_all_prompt(total: int, pipelines: int = 0) -> "tuple[str, str] | None":
    """(title, question) for Delete All, or None when there is nothing to delete.

    ``total`` must be every script in the database, because that is what
    `ScriptDB.delete_all` removes -- not the cards on screen. Counting the
    visible ones understated the loss whenever a group was selected.
    """
    if total <= 0:
        return None
    noun = "script" if total == 1 else "scripts"
    question = f"Delete all {total} {noun} in every group? This cannot be undone."
    if pipelines > 0:
        # Pipelines are kept, but every step runs a script, so none survive.
        which = "pipeline" if pipelines == 1 else f"{pipelines} pipelines"
        question += f"\n\nYour {which} will be kept, with no steps left."
    return ("Delete All", question)


def delete_all_prompt_from(db) -> "tuple[str, str] | None":
    """`delete_all_prompt`, counted from the database: every script, and the
    pipelines that will lose their steps with them."""
    ids = [row[0] for row in db.list_all()]
    return delete_all_prompt(len(ids), len(db.pipelines_using(ids)))
