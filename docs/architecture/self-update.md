# Self-update

How a frozen RYOS finds its own download's next release, downloads and checks it, swaps it into place and rolls it back, and how the build and the release gate make that trustworthy. It spans the core (`updates`, `signature`, `ed25519`, `swap`, `selfupdate`, `buildinfo`), the window's banner, the hidden `ryos-cli apply-update` helper, `__main__`'s start-up settle, the build and `tests/release_check.py`. Read this before touching any of them, or the release signature.

## Flow

1. **Which download, which key.** `buildinfo` names this download's zip ([`DOWNLOADS`](../../ryos/buildinfo.py)) and the trusted key ([`release_key`](../../ryos/buildinfo.py)), both written by `setup_cxfreeze.py` for the length of a build. From source there is no key, so nothing is downloaded or applied.
2. **Find.** [`fetch_release`](../../ryos/updates.py) reads GitHub's latest release (or every non-draft one when Offer release candidates is on); [`pick_asset`](../../ryos/updates.py) picks this download's zip. The network is passed in (`open_url`).
3. **Download and check.** [`download`](../../ryos/updates.py) fetches `SHA256SUMS.txt` and its `.sig` into memory and checks them with [`check`](../../ryos/signature.py), which verifies with [`verify`](../../ryos/ed25519.py) and binds the signed version to the tag and to "not older than this RYOS", before writing either or fetching the zip. Then it fetches the zip into the updates folder (resuming a `.part`), checks its hash and deletes a mismatch. [`downloaded`](../../ryos/updates.py) finds an already-staged zip and re-checks it.
4. **Decide.** [`decide`](../../ryos/selfupdate.py) is pure and returns one verdict, in a fixed order: from source, nothing to do, a folder that cannot be written ([`write_problem`](../../ryos/selfupdate.py)), another program running from the install ([`running_from`](../../ryos/selfupdate.py)), runs going, a schedule due soon, go. The window's banner and `ryos-cli update` only show it.
5. **Stage the helper.** [`prepare`](../../ryos/selfupdate.py) stages a helper outside the install ([`stage_helper`](../../ryos/swap.py) for an update, [`stage_rollback_helper`](../../ryos/swap.py) for a rollback) and returns its command line from [`helper_argv`](../../ryos/swap.py). RYOS quits; the helper runs the hidden `ryos-cli apply-update` ([`_apply_update`](../../ryos/cli.py)).
6. **Swap.** [`apply_update`](../../ryos/swap.py) checks the zip's names ([`zip_manifest`](../../ryos/swap.py)), waits for RYOS's pids, extracts to `<install>.incoming.part`, checks the tree against the zip, swaps with two renames (old build to `<install>.previous`), checks again, writes `previous.json` and starts the new `RYOS.exe`. Any failure puts the old build back. [`roll_back`](../../ryos/swap.py) is the reverse through `<install>.outgoing`.
7. **Settle at start.** `__main__` calls [`at_start`](../../ryos/selfupdate.py) before Qt: it waits for a helper still at work, finishes or undoes a crashed swap ([`settle_at_start`](../../ryos/swap.py), [`recover`](../../ryos/swap.py)), reports the last result once, and carries out an update asked for "the next time RYOS starts".

## Invariants

- **Nothing unsigned is ever staged.** The SUMS and `.sig` are checked in memory before anything is written or the zip fetched. The trusted key comes only from the build (`release_key`); the `.sig`'s `key` line only names a different key, and no setting, environment variable or flag can add one.
- **The signed version is bound.** [`check`](../../ryos/signature.py) refuses a version other than the tag and one older than the running RYOS, so an old signed release cannot be replayed as a downgrade.
- **The helper never runs from a folder being swapped.** It runs from `updates\<version>\helper\` or the install's `rollback-helper\`.
- **Every swap step is journalled before it is taken.** `swap.json` names each step, so [`recover`](../../ryos/swap.py) can finish or undo a crash by step and by which folders exist. Journal, lock and `previous.json` live per install in [`journal_dir_for`](../../ryos/swap.py).
- **Every file-system and process effect is a field of [`Effects`](../../ryos/swap.py).** That is what lets `tests/test_swap.py` inject a crash at every effect call; a direct `os.rename` or `subprocess` call in `swap.py` escapes those tests.
- **RYOS never stops a run to update.** `decide` returns BUSY while runs are going, and DUE when a schedule is due within its window.
- **Test builds are marked, shipped builds refuse the mark.** Only a build `release_check.py` makes from a copy carries `TEST_UPDATES` beside the RFC 8032 test key, and only there does [`test_releases_api`](../../ryos/buildinfo.py) read `RYOS_TEST_RELEASES_API` (127.0.0.1). `build_release.py` refuses a zip carrying the mark or lacking the release key.
- **Variant IDs and zip names are fixed.** Each build's update looks for its own zip by name; renaming one strands every installed copy. `windows` and `portable` keep theirs; `windows-ai` and `agent` were dropped with MCP in 2.4, so a copy of either finds no zip in a later release and its data moves by downloading `RYOS-windows.zip` by hand. Their IDs are never reused.
- **There is no signing code in RYOS.** Signing is `tools/sign_release.py`, run by the maintainer only; Claude never signs or reads the key.

## Recipe

**A new verdict in `decide`:** add the constant and its words beside [`decide`](../../ryos/selfupdate.py), place it in the order (the order is the behaviour), show it in the window's banner (`_show_update_state` in `ryos/qtui/shell.py`) and in `ryos-cli update`, and add cases to `tests/test_selfupdate.py`, `tests/test_cli.py::TestUpdate` and `qt_smoke::check_restart_to_update`, with a row in `docs/BEHAVIOUR.md` §17.

**A new download variant:** add it to `buildinfo` ([`DOWNLOADS`](../../ryos/buildinfo.py)), to `setup_cxfreeze.py`, `build_release.py` (`problems_in`, `release_key_problems`) and the lineup in `.claude/devflow.md`'s **Release**, and teach [`zip_manifest`](../../ryos/swap.py) which programs it must hold. Add its self-update case to `tests/release_check.py`.

## Gotchas

- **Every rebuild changes `SHA256SUMS.txt`**, so it is signed again, and the release stamp (`dist/release_check.passed`) binds that file's hash: a rebuild after the gate means the gate again.
- **Windows renames fail while a file is held open.** The swap retries a rename for about a minute; a test that holds a file open (`release_check`) proves the old build stays whole.
- **A `ryos-cli.exe` still running from the install** (a long `run` from a terminal or Task Scheduler) holds its files. `running_from` lists it as a blocker; forgetting it swaps a folder under a live process.
- **A rollback across a raised schema** (`compatible_from`) gives an old build a database it cannot read; `decide` warns rather than refuses.

## Flagged / unverified

- The exact order inside `signature.check`'s refusals and `swap.apply_update`'s steps past the extraction is taken from `docs/ARCHITECTURE.md`, which was written against the 2.4 steps 6-10 code; the symbols were checked, the step order was not traced line by line.
