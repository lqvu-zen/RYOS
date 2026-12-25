# RYOS v2.4.0 (working name): self-update, smarter runs, agents and pipelines, automation

_Created 2026-10-14 by the planner from `docs/plans/release-2.4.0-brief.md` (the secretary, 2026-10-13, from Vũ's decisions), after v2.3.1 shipped. Approved by Vũ 2026-10-14 ("all good": every planner recommendation accepted). Steps 31–36 added and step 29 amended 2026-10-19 from the improvement plan, approved by Vũ ("approve all the recommendations"). Step 37 added 2026-10-19 from Vũ's decision (red CI). Step 38 added 2026-10-19 from Vũ's decision (claim a step). This is the only plan after 2.3.1. The version number is Vũ's: "2.4.0" is a working name. Each code step goes through the `ryos-*` agent team via its skill, in a fresh conversation._

## Goals

1. Fix what the behaviour map found first: **OP-15** ("Clear output between runs" does nothing), **GR-33** (a scheduled outside run gets the note) and **SM-16** (starring or maximising leaves select mode).
2. **A. Self-update.** Staged and still zip-based: download, verify the hash and an Ed25519 signature, ask, swap folders, keep one `.previous` for rollback. The install path never changes. `release_check.py` covers it over each of the four downloads.
3. Close the behaviour map's **untested backlog**, so B, C and D are built with every surface guarded.
4. **B. Smarter runs:** failure patterns, time left, stats.
5. **C. Runs and pipelines:** each run's output is kept, and the window shows runs started by the CLI (#32). Pipeline parameters, and values passed between steps. MCP and the agent downloads are removed (step 50, 2026-12-24).
6. **D. Automation:** secrets in Windows Credential Manager, then file triggers.
7. **Harden how the team works** (steps 31–36, 38, 40): enforce the safety rules in the harness, give the step loop a stop rule, make the plan an explicit graph, have each session claim its step, refuse a publish without a passing `release_check`, and check frozen builds and the window code in CI.
8. **UI refresh** (steps 45–49, added 2026-12-15; brief `release-2.4.0-ui-brief.md`, U2 already in `57ed4b7`): quieter rows, one primary action in the header, an output summary when folded, a shorter script dialog, all on Qt's Fusion style.
9. Ship **2.4** through the test phase: `release_check.py` hard gate, RC pre-release, `ryos-tester`, Vũ's checklist with no minimum time, then promote the same commit.

## Decisions

Fixed by Vũ (brief, 2026-10-13): **U1** no Windows code signing in 2.4 (leave room for a signing step); **U2** ask before applying ("Update ready — Restart to update", *Later*); **U3** an option turns automatic downloading off, the check stays; **U4** keep one old version (`.previous`); **U5** only Vũ holds the private key, with a backup, and a lost key means one manual update for everyone.

Accepted by Vũ 2026-10-14 (all planner recommendations, P1–P22):

| # | Question | Decision | Why |
|---|---|---|---|
| P1 | Ed25519 in the no-MCP `windows` build | A small pure-Python, verify-only Ed25519 in **every** download, tested against the RFC 8032 vectors. The designer confirms the Windows CNG point before ruling it out | `cryptography` comes only with the MCP SDK; CNG appears to have no Ed25519 signatures; one code path, adds kilobytes |
| P2 | Who signs, and what is signed | Vũ runs the signing tool himself; the session never sees the key. A new asset `SHA256SUMS.txt.sig` signs the SUMS **plus the version**. `SHA256SUMS.txt` stays byte-for-byte `sha256sum -c` compatible | Binding the version stops an old signed release being served as "latest". Zip names stay frozen |
| P3 | What runs the helper | The **new** build's `ryos-cli.exe apply-update`, from its verified, extracted copy in the updates folder. Rollback runs from a fresh copy of the installed build's folder. Never from a folder being swapped | A cx_Freeze exe can't start without its `lib/`; no toolchain for a tiny exe; one more unsigned binary for antivirus |
| P4 | Antivirus during the swap | No exclusions. Check the extracted tree against the zip's file list and sizes. Retry renames with backoff (~60 s). Keep a journal so a crash mid-swap is finished or undone at the next start. Any failure restores the old folder and the message names antivirus as a likely cause | Never leave half of each version |
| P5 | Where updates are staged | `%LOCALAPPDATA%\RYOS\updates\<version>\`, defined once in `settings.py`. Every harness redirects `LOCALAPPDATA` as it does `APPDATA` | Nothing redirects `LOCALAPPDATA` today |
| P6 | Testing self-update without the private key in a session | In the RC flow Vũ signs **before** `release_check`. While step 11 is built, **amended by Vũ 2026-10-19:** `release_check` copies each shipped build and swaps only `lib/ryos/_build_info.pyc` to carry the test key and a `TEST_UPDATES` mark (no build option, no extra builds); a marked build alone reads `RYOS_TEST_RELEASES_API`, only for `http://127.0.0.1`; the local source serves `v99.0.0`, so no version override. `build_release.py` and the release review refuse any zip that lacks Vũ's key or carries the mark | A runtime switch that adds trusted keys would be a hole |
| P7 | Pre-release channel | Options → "Offer release candidates (for testing)", off by default; reads `/releases` instead of `/releases/latest` | The only way rcN → rcN+1 goes through self-update for real on Vũ's PC |
| P8 | Early candidate after part A | Yes, step 12: a `-rc1` with A and the fixes, never promoted itself | Real use of the riskiest part for weeks |
| P9 | Failure patterns: where, and the common set | Per script. "Also use the common patterns (`error:`, `FAILED`, `Traceback`)" is a tick box, off by default | Existing scripts behave exactly as before |
| P10 | Where failure patterns and masking are matched | In the run's output reader thread (`runner.py`), before lines are logged or queued. The result travels on the done item or Job state; the window only draws | `runner.py` logs lines in the worker; a pump-side mask would leak to `ryos.log` |
| P11 | Time left | Median of the last 10 successful runs, shown from 3. Shown in the Running list, detail pane, Activity bar, tray tooltip and MCP `get_run`. Rows unchanged | Rows have no room (RC-14); agents need it for #32 |
| P12 | Where stats show | History dialog summary, detail pane, `ryos-cli history <item> --stats`. Not on rows | Reads existing history only |
| P13 | Keep each run's output | On by default for every run, capped per run (designer picks, ~10k lines), pruned with history retention (HI-05), Options switch. Secrets masked (step 25) | C1 can't answer "why did last night's run fail?" without it |
| P14 | #32 in the window | CLI and agent runs show while they run, in the Running list and Activity bar: who started them, step i/n, "quiet for 20 min", output viewable. Read-only (no Stop from the window) | The window hears of them only when they finish |
| P15 | C2's "on-failure step" | **Dropped: it exists** since v1.11.0 (`run_when='on_failure'`, PL-04, PL-06) | Don't rebuild a shipped feature |
| P16 | Pipeline parameters for unattended runs | Each parameter has a default. The window asks once (prefilled). The CLI takes `--param name=value`. Agents, schedules and triggers use the defaults; agents never pass free text | MCP-03 stays true |
| P17 | Passing a value between steps | A marked output line (designer picks the marker) becomes an environment variable for later steps. No text substitution into commands in 2.4 | Keeps step output out of command lines |
| P18 | Secrets: namespace, copies, export | Credential Manager target names namespaced by the data folder. A copy or clone refers to the same secret. Delete offers to remove only secrets nothing else uses. Exports carry variable **names**, never values. Set in the script dialog and `ryos-cli secret set` (hidden prompt), **never over MCP** | Credential Manager is per Windows user, not per data folder |
| P19 | File triggers: watcher and rules | A polling sweep in a toolkit-free module (like `schedule_runner.py`), driven by a timer in the window. "Settled" = size and mtime unchanged for 5 s. Rules: skip (default) or queue one. **"Run another" dropped** | It would be the first way to run one script twice at once (RC-10, SC-06) |
| P20 | What a trigger gives the script | `RYOS_TRIGGER_FILE` in the environment. Triggers are not exported (like schedules). A trigger never asks | Unattended, like a schedule |
| P21 | OP-15, GR-33, SM-16 | 2.4, steps 1–3 | A 2.3.2 costs a full test phase |
| P22 | Migration numbers with parallel worktrees | Numbered when the step merges. Every 2.4 migration is add-only, so `COMPATIBLE_FROM` stays 1 | `_MIGRATIONS` is one dict |

**2026-12-24, the maintainer: MCP is dropped in 2.4** (step 50). Where a decision above or a finished step names MCP, agents or the `windows-ai` and `agent` downloads, this replaces it; goal 2's four downloads become two.

## Who does what

| Step | Who | How |
|---|---|---|
| 1 Fix OP-15 clear output between runs | coding session | `/fix-ryos-bug` |
| 2 Fix GR-33 scheduled outside run gets the note | coding session | `/fix-ryos-bug` |
| 3 Fix SM-16 starring or maximising leaves select mode | coding session | `/fix-ryos-bug` |
| 4 A1 Find and download the update | coding session (Opus, threading) | `/add-ryos-feature` |
| 5 A1 Background download and the setting | coding session | `/add-ryos-feature` |
| 6 A2 Signature check and signing tool | coding session (Opus) | `/add-ryos-feature` |
| 7 Vũ makes the signing key | Vũ | with step 6's tool, off the repo, with a backup |
| 8 A2 Signing in the release process | coding session (Opus) | `/add-ryos-feature`; skill and agent edits by hand |
| 9 A3 Apply and roll back: the helper | coding session (Opus) | `/add-ryos-feature` |
| 10 A3/A4 Restart to update, roll back, edge cases | coding session (Opus) | `/add-ryos-feature` |
| 11 A Self-update in release_check, and the docs | coding session (Opus, packaging) | `/add-ryos-feature` |
| 12 Early candidate after part A | coding session (High) + Vũ | `/release-ryos` part A only; Vũ names the version |
| 13 Backlog: checks without a window | coding session | `/add-ryos-feature` (tests and map); a failing check → `/fix-ryos-bug` |
| 14 Backlog: the pane, dialogs and menus | coding session | as 13 |
| 15 Backlog: every row surface | coding session | as 13 |
| 16 B1 Failure patterns: rules, outcome, history | coding session (Opus, DB) | `/add-ryos-feature` |
| 17 B1 Failure patterns: editor, highlights, CLI | coding session | `/devflow:add-feature` |
| 18 B2 Time left | coding session | `/devflow:add-feature` |
| 19 B3 Stats | coding session | `/devflow:add-feature` |
| 20 C1 Keep each run's output | coding session (Opus, DB) | `/devflow:add-feature` |
| 21 C1 + #32 Agents read history and logs, and see progress | coding session | `/devflow:add-feature` |
| 22 #32 CLI and agent runs show in the window | coding session (Opus, cross-process) | `/devflow:add-feature` |
| 23 C2 Pipeline parameters | coding session (Opus, DB) | `/devflow:add-feature` |
| 24 C2 Passing a value between steps | coding session (Opus, DB) | `/devflow:add-feature` |
| 25 D1 Secrets: store, inject, mask | coding session (Opus, security) | `/devflow:add-feature` |
| 26 D1 Secrets: dialog, CLI, delete, export | coding session (Opus, security) | `/devflow:add-feature` |
| 27 D2 File triggers: rules, storage, firing | coding session (Opus, DB + threading) | `/devflow:add-feature` |
| 28 D2 File triggers: dialog, badge, Up next | coding session | `/devflow:add-feature` |
| 29 The 2.4 release test phase | coding session (High) | `/devflow:add-feature` for `release_check.py`; tester and checklist by hand |
| 30 Release 2.4 | coding session (High) + Vũ | `/devflow-release:release` (was `/release-ryos`, retired 2026-12-04); Vũ names the version |
| 31 Harness: permissions, hooks and checks | coding session (Opus, security) + Vũ | `/add-ryos-feature`; Vũ approves the ask and deny lists |
| 32 Loop rules | coding session | `/add-ryos-feature`; skill and agent edits |
| 33 The plan as a graph | secretary + `ryos-planner` + Vũ | `/ryos-secretary`; docs only |
| 34 Frozen builds in CI | coding session (Opus, packaging) | `/add-ryos-feature` |
| 35 Tech-debt review of the Qt app | coding session (Opus, High) | the "Tech debt check-in" prompt; no code |
| 36 Type checks over the window, extract what you touch | the B, C and D coding sessions | inside their own steps |
| 37 Fix the qt-smoke crash on CI | coding session (Opus if the cause is in threads or Qt object lifetime) | `/fix-ryos-bug` |
| 38 Claim a step when you start | coding session | `/add-ryos-feature`; skill, hook and eval edits |
| 39 A Offer release candidates (P7) | coding session | `/add-ryos-feature` |
| 40 No publish without a passing release_check; a reproducible portable zip | coding session (Opus, packaging + harness) + Vũ | `/fix-ryos-bug`; Vũ approves the `guard.py` change |
| 41 Fix the maximised-layout hang (#33, #35) | coding session (Opus if threads or the single-instance handoff) | `/devflow:fix-bug` |
| 42 Fix #36 Close all clears running output | coding session | `/devflow:fix-bug` |
| 43 Fix TW-13 the no-match hint's group links | coding session | `/devflow:fix-bug` |
| 44 Fix SM-13 Select All with a search | coding session | `/devflow:fix-bug` |
| 45 UI U1 Fusion and the radius | coding session | `/devflow:add-feature` |
| 46 UI U3 Header, pills, base folder, Quick Run | coding session | `/devflow:add-feature` |
| 47 UI U4 Output summary when folded | coding session | `/devflow:add-feature` |
| 48 UI U5 Script dialog | coding session | `/devflow:add-feature` |
| 49 UI U6 Docs and screenshots | coding session | `/devflow:add-feature`; screenshots with `ryos-tutorial-generator` |
| 50 Remove MCP | coding session (Opus, packaging and self-update) | `/devflow:add-feature` |

Every session is Sonnet 5.5 Medium unless marked. "Opus" means the implementer is escalated to Opus at medium effort (A2, A3, D1, every DB migration, packaging, cross-process and threading work). Each step that adds a top-level module adds its row to `CLAUDE.md`'s Architecture table and `docs/ARCHITECTURE.md`.

## Steps

### 1 — Fix OP-15: "Clear output between runs" does nothing
_Found by the behaviour map (2.3.1 step 13); 2.4 by decision (P21)._ `auto_clear_output` is defined (`settings.py:64`, `settings_schema.py:131`) and read nowhere. Since #31 each run gets its own tab (OP-21), so "clear" needs a meaning. `session_smoke::step_output_options` already expects that, with the option on, the **All** tab holds only the newest run. The designer confirms that and says what happens to finished run tabs.
**Touches:** OP-15, OP-08, OP-12, OP-16 (the detail pane's Output tab), OP-21; surfaces W D.
**Done when:**
- `step_output_options` asserts the clearing instead of reporting a known bug, in both layouts;
- a unit test in `test_ryos::TestOutputRouting` covers the rule (option on and off, a run already going in another tab is not wiped);
- the maximised pane's Output tab behaves the same;
- OP-15 is updated, and § Escapes gets "OP-15 (v2.3.1): should have been caught by …; added …".

**Needs:** —

### 2 — Fix GR-33: a scheduled run of an outside script gets the outside note
_Found by the behaviour map._ The note is decided per controller, not per run: `JobController._base_notes` (`job_controller.py:216`, `:442`) is set once for the window (`qtui/jobs.py:62`), so a schedule launched through the window's host gets it. Make it depend on what started the run: window clicks note; schedule and startup runs (and step 27's triggers) don't.
**Touches:** GR-32, GR-33, GR-30, SC-05, SC-11, PL-05 (step notes); surfaces N C F D · Sc P, and the schedule path.
**Done when:**
- `session_smoke::step_scheduled_outside` asserts no note instead of a known bug, in both layouts;
- `test_ryos::TestBaseFolderNotes` covers schedule, startup and manual for a script and a pipeline step;
- a window-started outside run still notes (GR-32 green);
- GR-33 is updated, with its escape line.

**Needs:** —

### 3 — Fix SM-16: starring, or maximising with full rows, leaves select mode
_Backlog row marked "-> 2.4" (known since 2.3.0)._ The chain is `_set_favorite` → `_defer_reload` → `load_from_db` → `set_select_mode(False)`, and `set_workspace` reloads when rows are not compact. Keep the mode and the ticked (kind, id) across a reload. The exception is Delete selected, which still leaves the mode (SM-09).
**Touches:** SM-01–SM-10, SM-13, SM-16, FV-05, TW-20; surfaces S N C D · Sc P.
**Done when:**
- a `qt_smoke` check stars and unstars a ticked row, and maximises with full rows, and the mode and ticks survive, on N, C and D;
- Delete selected still leaves the mode;
- SM-16 is no longer "untested (known)", with an escape line "SM-16 (v2.3.0)".

**Needs:** —

### 4 — A1: find and download this download's update
_Brief, part A1._ Add a toolkit-free updates module that:
- picks this variant's asset (`buildinfo.DOWNLOADS`; `portable` never self-updates);
- downloads it and `SHA256SUMS.txt` into the updates folder (P5);
- resumes or restarts cleanly after an interruption;
- verifies the hash, and deletes a mismatch.

The network is passed in. Build on `notifications._fetch_latest_release`, but **don't widen its `(tag, url)` result**: it is unpacked at `notifications.py:101` and injected at `cli.py:503` and `qtui/main.py:118`. Add a fetch that also returns the assets. The pre-release channel (P7) is a parameter here.
**Touches:** TW-17, CLI-13; a new map area **17. Updates** (UP-01…).
**Done when:**
- tests against a local HTTP server on 127.0.0.1 (never GitHub) show the right asset for each of `windows`, `windows-ai` and `agent`, and none for `portable`;
- a wrong hash is rejected and the file deleted;
- a cut-off download resumes or restarts and ends verified;
- a missing asset or missing SUMS is refused with words;
- every test redirects `LOCALAPPDATA`;
- UP entries are added.

**Needs:** —
**Escalation:** background network work with files on disk: Opus at medium.

### 5 — A1: downloaded in the background, and the setting
_Brief, A1 and U3._ The window's update check (`MainWindow.check_for_updates`, off the UI thread through `MainThreadInvoker`, `qtui/shell.py:1737`) starts the download when the new setting allows it. `ryos-cli version --check` says whether an update is downloaded. The banner keeps its Download button until step 10 adds Restart.
**Touches:** TW-17, ST-01 (the new setting appears in the generated Options), ST-03, CLI-13, UP; surfaces W D, CLI.
**Done when:**
- with the setting off nothing downloads and the check still runs;
- the worker never touches a widget (`qt_smoke::check_updates_and_notify` extended, banner in normal, compact and maximised);
- the portable build shows today's notice;
- `test_cli::TestVersion` covers the new wording;
- UP and TW-17 are updated.

**Needs:** 4

### 6 — A2: the signature check and the signing tool
_Brief, part A2; P1, P2._ Add:
- a pure-Python, verify-only Ed25519 in a toolkit-free module, with the trusted public key **passed in**, so tests use a test key;
- the update's verification: SUMS signature, version bound in the signed message, then the zip's hash;
- `ryos-cli verify <zip>` for a zip downloaded by hand.

Add a signing tool under `tools/` (`new` / `sign`) that reads the private key from a path Vũ gives, never from the repo. Add a `.gitignore` guard.
**Touches:** UP, CLI-13, MCP-08 (the `windows` build still holds no MCP SDK and no `cryptography`: `build_release.problems_in` gains that check).
**Done when:**
- the RFC 8032 vectors pass;
- a tampered zip, a tampered SUMS, a missing signature, a wrong key and a signed **older** version are each refused with a clear message (unit tests, and `test_cli` for `verify`);
- UP entries are added.

**Needs:** —
**Escalation:** security: Opus at medium.

### 7 — Vũ makes the signing key
_Brief: needed before A2._ Vũ runs step 6's `new` on his own machine and keeps the private key off the repo and off CI, with a backup in a second place. He hands over only the public key.
**Done when:** the public key is in a message to the next session, and Vũ has read the key-lost note: a new key pair means one manual update for everyone.
**Needs:** 6

### 8 — A2: signing in the release process
_Brief, part A2._
- Embed Vũ's public key in the builds (`buildinfo` or `_build_info.py`, P6).
- `release-ryos` gets a **"Vũ signs"** step after the build and **before** `release_check` (P2, P6). Vũ runs the tool himself. `SHA256SUMS.txt.sig` joins both `gh release create` commands.
- `ryos-reviewer`'s lineup check verifies the signature with the build's own `ryos-cli verify`.
- "Check your download" (README, tutorial install page, the release-notes template) gains `ryos-cli verify`.
- The key-lost note goes in `docs/CONTRIBUTING.md` and `release-ryos`.

**Touches:** UP, CLI-13, TW-27 (lineup).
**Done when:**
- a `release_check::signature` case verifies all three frozen zips with each build's own `ryos-cli verify`, and fails on a planted wrong signature and on a zip carrying the test key;
- the skill and agent describe the step;
- the docs are updated.

**Needs:** 6, 7
**Escalation:** security and packaging: Opus at medium.

### 9 — A3: apply and roll back (the helper)
_Brief, part A3; P3, P4._ Add a toolkit-free swap plan with every file-system and process effect passed in. Wait for RYOS to exit, then extract beside the install, check the tree, rename to `<folder>.previous`, rename the new one into place, and restart. Keep a journal, so a crash at any step is finished or undone at the next start. Rollback swaps back. The hidden `ryos-cli apply-update` runs it (P3).
Traps:
- renaming the install folder needs write access to its **parent**;
- Windows refuses to rename a folder while a file inside it is open, so the helper never runs from either folder;
- the single-instance socket (TW-06) must be released before the restart.

**Touches:** UP, TW-06, TW-16 (the run-at-login path is unchanged), CLI-11 (no lock or registry from the CLI).
**Done when:**
- tests on real temporary folders show an update and a rollback, with the exe path unchanged;
- a failure injected at **each** step (extract, check, either rename, restart; a locked file; a missing extracted file) leaves a working RYOS, old or new, never half of each;
- a journal left by a crash is finished or undone;
- UP entries are added.

**Needs:** 4, 6
**Escalation:** file swap, process control: Opus at medium.

### 10 — A3/A4: Restart to update, roll back, and the edge cases
_Brief, A3 and A4; U2, U4._ In the window, the banner reads "Update ready — Restart to update" with *Later*, plus a Help entry to roll back. The command line gets `ryos-cli update` and `update --rollback`, which serves RYOS Agent. Edge cases, each in the toolkit-free rules:
- runs active or due → ask, or wait for the end;
- `ryos-cli.exe mcp` held open → say so, and offer to apply at the next start;
- `portable` → never; today's notice;
- the folder or its parent not writable → say so and open the release page;
- rollback across a raised `compatible_from` → warn, never silently.

**Touches:** TW-05 (quit with jobs), TW-15 (the Help menu list changes), TW-17, TW-19, CLI-13, CLI-14, MCP-07/08, UP; surfaces W D T CLI.
**Done when:**
- each edge case has a unit test;
- the banner states and the Help entry are checked by `qt_smoke` in normal, compact and maximised;
- `test_cli` covers `update` and `--rollback` refusals;
- TW-15 is updated, with UP entries for each case.

**Needs:** 5, 9
**Escalation:** Opus at medium.

### 11 — A: self-update in release_check, and the docs
_Brief: a release_check case over each of the four downloads._ Cases on throwaway data, served from a local signed source (P6):
- `windows`, `windows-ai` and `agent` each update and roll back, with the exe path unchanged, and scripts, history and agent exposure intact;
- `ryos-cli` and MCP still answer after the swap;
- a forced failure (a locked file) leaves the old build working;
- `portable` refuses and keeps the notice.

Docs: the tutorial gets "Updating and rolling back"; README; a release-notes line saying 2.3.x users need one manual update to reach 2.4.
**Touches:** UP, DB-07 (mixed installs), TW-19; `release_check` cases.
**Done when:**
- the cases pass on a fresh `build_release.py` build and fail on a planted fault (an unsigned zip; a helper that dies mid-swap);
- the docs are in.

**Needs:** 8, 10
**Escalation:** packaging: Opus at medium.

### 12 — Early candidate after part A (P8)
_Planner proposal, accepted by Vũ._ `/release-ryos` part A (A1–A8) only, for the commit after steps 1–11. Vũ names the version and installs it by hand (the last manual update). With "Offer release candidates" on (P7), every later candidate reaches him through self-update. It is never promoted itself; step 30 promotes the final candidate.
**Done when:**
- `release_check` passed, including step 11's cases;
- the RC is published as a pre-release, signed;
- `ryos-tester` PASS on the update flow;
- Vũ runs it.

**Needs:** 1–11, 37 (green CI), 38, 39
**Gate:** Vũ names the version, installs the candidate by hand and runs it.

### 13 — Backlog: checks without a window
_Behaviour map backlog._
- GR-24: Copy to leaves the schedule behind (`TestCopyBetweenGroups`).
- PL-16: a released launcher's output still reaches its tab (`follow_leftovers`).
- ST-13: the log options.
- TW-16: Start with Windows, through the injected startup object.
- CLI-05: Ctrl+C exits 130 (a real console interrupt on Windows).
- TW-27: the built exe's version resource, read by a `release_check` case.

**Done when:**
- each entry names its test and leaves the backlog table;
- a check that finds a bug is reported as a `/fix-ryos-bug`, not hidden.

**Needs:** —

### 14 — Backlog: the pane, dialogs and menus
_Behaviour map backlog._
- FV-13: the pane's star.
- SC-14: the pane's Schedule…
- RC-35: the pane's Edit, star, three dots and Schedule.
- QR-13: the bar's reaction to its options.
- IE-05: Replace through the window.
- TW-13: the hint's links.
- TW-15: the Options menu.
- OP-21 on D.
- OP-05 on N.

**Done when:**
- each has a `qt_smoke` or `session_smoke` check, in both layouts where it applies;
- the backlog rows are removed.

**Needs:** 3

### 15 — Backlog: every row surface
_Behaviour map, "guarded on some surfaces only"._
- Real clicks on Run and star on F and D (RC-03, RC-09, RC-10, FV-05).
- Select mode on C and D with a search active, and SM-14 on All and D (SM-13).
- The keyboard on C and D (RC-29).
- Menu actions on C, F and D (RC-20–25).
- Drag on C and D (GR-14, GR-15).
- GR-30 from a chip and from the pane.

**Done when:**
- `session_smoke` or `qt_smoke` covers each listed surface;
- the "Guarded on some surfaces only" table is empty or says why a row stays.

**Needs:** 3

### 16 — B1: failure patterns: rules, outcome, history
_Brief, part B1; P9, P10._ Per-script regex rules in a new table (`_MIGRATIONS`, add-only). Matching happens in the reader thread (`runner.py` `_forward_output`). Status there is decided by the return code alone (`runner.py:156`), and the done item's tuple shape is pinned by exact-equality tests (`runner.py:105–107`). A run failed by a rule records which rule and which line, in a new `runs` column read through a **new** accessor. `list_runs` is pinned at 11 (`TestRowWidthsArePinned`). A pipeline's step policy treats it as a failure, and MCP `get_run` reports the reason.
**Touches:** HI-01, HI-03, PL-04, PL-06, PL-18, MCP-04, CLI-04, DB-01, DB-02; surfaces N C F D CLI MCP · Sc P.
**Done when:**
- a script that exits 0 but prints a matching line is recorded as failed with the line shown, from the window, the CLI and MCP;
- a pipeline stops or continues by its policy;
- the migration upgrades every fixture (`TestFixtureUpgrades`) and changes no existing outcome;
- HI and PL entries are updated.

**Needs:** 14, 15 (rows, the pane or the Running list; added 2026-10-19)
**Escalation:** DB and threading: Opus at medium.

### 17 — B1: failure patterns: editor, highlights, CLI
_Brief, part B1._ The script dialog edits the rules and the common-set tick box. The output panel highlights error and warning lines in every theme. `ryos-cli edit <script> --fail-on REGEX` (and removal) for RYOS Agent users. A bad regex is refused in words.
**Touches:** PR-05/PR-08 (the script dialog), OP-09, OP-10, ST-06, CLI-10, RC-24 and GR-18 (clone and copy carry the rules), IE-02 (export round-trip).
**Done when:**
- the dialog round-trips the rules (`qt_smoke::check_script_dialog`);
- highlights are legible in every shipped theme (`TestQtStylesheet`);
- clone, copy and export keep the rules;
- `test_cli` covers `--fail-on`.

**Needs:** 16, 14, 15 (rows, the pane or the Running list; added 2026-10-19)

### 18 — B2: time left
_Brief, part B2; P11._ A toolkit-free estimate from history: median of the last 10 successful runs, shown from 3, with "taking longer than usual" past it. Surfaces: the Running list and status bar, the detail pane, the Activity bar, the tray tooltip, MCP `get_run`.
**Touches:** OP-01, TW-23, TW-03, RC-12 (rows unchanged), MCP-04.
**Done when:**
- unit tests show it appears after enough runs and not before, stays sensible past the median, and ignores failed and stopped runs;
- it is drawn in normal, compact and maximised, and in the tray tooltip;
- new OP and TW entries are added.

**Needs:** 14, 15 (rows, the pane or the Running list; added 2026-10-19)

### 19 — B3: stats
_Brief, part B3; P12._ A toolkit-free module over existing history: success rate, duration trend, and the pipeline step that fails most. Shown in the History dialog's summary (HI-03), the detail pane, and `ryos-cli history <item> --stats`.
**Touches:** HI-03, HI-08, HI-09, TW-22.
**Done when:**
- the numbers match a hand count on fixture history (unit test);
- shown in normal, compact and maximised;
- `test_cli` covers `--stats`;
- HI entries are added.

**Needs:** 14, 15 (rows, the pane or the Running list; added 2026-10-19)

**Tried:** (2026-12-25) the approved design built as planned (new `ryos/stats.py`): pytest 1694 passed, 1 failed (`TestMypyScopeIsCurrent::test_every_module_is_checked_or_excluded`, needs `"ryos/stats.py"` in `pyproject.toml`), ruff, mypy, `qt_smoke` and `session_smoke` passed; (2026-12-25) with that line added, review 1 found the maximised pane keeping figures after Clear history, fixed by a `cleared` signal (pytest 1695 passed, 1 skipped, `qt_smoke` passed); review 2 confirmed the fix and blocked on the HI-04 row only.

### 20 — C1: keep each run's output
_Needed by C1 and #32; P13._ Every run's output is written to `%APPDATA%\RYOS\runs\` as it arrives, capped and pruned with history retention. A history row links to it by a key known **at start**: `runs` rows are written only at completion (`db.py:115`), so this goes through a migration and a new accessor. The window and CLI share the writer through `JobHost`. Off in Options stops writing.
**Touches:** HI-05, HI-06, HI-07 (a failing write never breaks the run), OP-06, CLI-15, ST-01, DB-01, DB-02.
**Done when:**
- a run from each source leaves its output on disk, up to the cap;
- pruning removes it with its row;
- a failing disk write doesn't break the run;
- the migration upgrades every fixture;
- HI entries are added.

**Needs:** —
**Escalation:** DB and threading: Opus at medium.

**Tried:** (2026-12-25) the approved design built as planned (new `ryos/runoutput.py`, migration 12): pytest 1725 passed, 1 failed (`TestDocsMatchTheCode::test_every_public_scriptdb_method_is_documented`), ruff, mypy, `qt_smoke`, `launch_smoke`, `session_smoke` and `real_data_smoke` passed.

### 21 — C1 + #32: agents read history and logs, and see a run's progress
**Dropped 2026-12-24:** MCP is removed in 2.4 (step 50). Don't build this step.
_Brief, part C1; issue #32 (a long pipeline looked hung to Claude)._ Read-only MCP tools:
- list past runs, filtered by script or pipeline, result and time;
- read a past run's output in pages, like `get_run`.

Both are limited to items **Available to agents**, and MCP still never changes the allow-list. For #32, `get_run` adds each step's state, the current step i/n and name, seconds since the last output, and the usual duration (step 18). Past runs use the history id. `get_run`'s `run_id` is the in-process job id, forgotten after `KEEP_RUNS` (`agenttools.py:38`, `:126`), so keep the two id spaces distinct and named. Update the pinned tool lists (`test_mcpserver.py:84`, `release_check.py:60`).
**Touches:** MCP-01, MCP-04, MCP-05, MCP-07 (no longer six tools), HI-02, PL-08.
**Done when:**
- `test_agenttools` and `test_mcpserver` show "why did last night's run of X fail?" answered from the stored output;
- a run of an unavailable item is refused as "not found";
- a pipeline in progress reports its steps and quiet time;
- the MCP entries are updated.

**Needs:** 20 (18 for the usual duration)

### 22 — #32: CLI and agent runs show in the window
_Issue #32, owner's comment "can we have anything to show in the RYOS app?"; P14._ Runs started by `ryos-cli` appear in the window's Running list and Activity bar while they run. Each shows CLI, step i/n, elapsed and "quiet for N min", and its output can be read from the store (step 20). Read-only. Today the window hears only at the end (`cli.py:467` sends RELOAD). The designer picks how the window learns of a start (a new single-instance verb plus a live record), and a run whose process died must not show forever.
**Touches:** OP-01, TW-23, TW-03 (tray), RC-12, CLI-12; surfaces R D T W N C.
**Done when:**
- a `qt_smoke` check runs a real CLI script beside the window and sees it listed, with progress, in normal, compact and maximised;
- they leave the list when they end, or when their process dies;
- new OP and TW entries are added.

**Needs:** 20, 14, 15 (rows, the pane or the Running list; added 2026-10-19)
**Escalation:** cross-process and threading: Opus at medium.
**Tried:** 2026-12-25: a locked live record per CLI run in `<data>\live\`, polled once a second, narrow CLI row with the time on its own line (approved by Vũ); built, uncommitted in the working tree of `d:\Projects\RYOS`, stopped at the second review with two small blockers: a failed history read in `_poll_live_runs` leaves an ended run's row listed (`ryos/qtui/shell.py`, call `show_elsewhere` before taking outcomes), and OP-07's new wording is untrue (a CLI run counts while it goes even with no tab open); diff `.git/devflow-review/20261225-121317-29816.diff`. 2026-12-25: third round (approved by Vũ) fixed both blockers, then stopped still red: the step's own new `TestLiveRuns::test_a_killed_process_takes_its_run_with_it` fails intermittently (`sys.executable` under uv is a launcher, so the lock outlives `kill()` by up to about 16 ms); proposed: poll until true or 10 s, in that test only. 2026-12-25: that test fixed, third review found one blocker: swapping the order in `_poll_live_runs` was not enough, since `_refresh_card_statuses` also reads the database and, raising, skips `_sync_tray`, leaving an ended run in the tray; proposed: keep a needs-refresh flag and retry at the next poll until it succeeds; diff `.git/devflow-review/20261225-131528-4128.diff`.

### 23 — C2: pipeline parameters
_Brief, part C2; P16._ Named parameters with defaults on a pipeline (`_MIGRATIONS`, new accessor; `list_pipeline_steps` is pinned at 14). The editor declares them, the window asks once at start (prefilled), and the steps receive them. CLI: `pipeline --param name=value`. Schedules and triggers use the defaults.
**Touches:** PL-01, PL-02, PL-05, PL-20, PL-24, CLI-08, IE-02, GR-19, RC-24 (clone and copy carry them), DB-01, DB-02.
**Done when:**
- unit tests cover the defaults and the once-only ask;
- `qt_smoke::check_pipeline_editor` covers the editor;
- `test_headless` and `test_cli` cover `--param`;
- an unattended run uses the defaults;
- every existing pipeline runs exactly as before (fixture upgrade plus `TestJobController`);
- PL entries are added.

**Needs:** 14, 15 (rows, the pane or the Running list; added 2026-10-19)
**Escalation:** DB: Opus at medium.

### 24 — C2: passing a value between steps
_Brief, part C2; P17._ A marked line in a step's output sets a value, and later steps receive it as an environment variable. The editor shows which steps set and use what. Parallel steps (PL-03, PL-09) must have a defined order: the last one to finish wins, or the designer says otherwise.
**Touches:** PL-03, PL-05, PL-08, PL-09, PL-20, CLI-08.
**Done when:**
- a three-step pipeline passes a path from step 1 to step 3 in the window and the CLI;
- the marker line still shows in the output;
- an unset value is empty, not an error;
- PL entries are added.

**Needs:** 23
**Escalation:** if it adds a column: Opus at medium.

### 25 — D1: secrets: store, inject, mask
_Brief, part D1; P10, P18._ A toolkit-free module over Credential Manager (ctypes `CredRead/Write/Delete/EnumerateW`, passed in; no new dependency). Name it `credentials.py`, not `secrets.py`, to stay clear of the stdlib module. Target names are namespaced by the data folder. Script references go in a new table (`_MIGRATIONS`). Values reach the process environment at launch (`build_run_spec`). Printed values are masked in the reader thread **before** `runner.py` logs a line (`runner.py:167`, `:207`) and before the output store (step 20) and the queue.
**Touches:** PR-10, PL-20, OP-09, HI-01, ST-13, CLI-04, RC-26, DB-01.
**Done when:**
- a secret reaches a script from the window and the CLI;
- tests grep the parameters, `runs`, `ryos.log` (with "Log script output too" on), the output store and the CLI output, and never find the value;
- tests use a fake store, or a namespaced throwaway target that they remove;
- SE entries are added in a new map area **18. Secrets**.

**Needs:** 20
**Escalation:** security: Opus at medium.

### 26 — D1: secrets: dialog, CLI, delete, export
_Brief, part D1; P18._
- The script dialog sets, replaces and removes a secret, and never shows a value back.
- Deleting a script offers to delete the secrets nothing else uses.
- Clone and copy refer to the same secret.
- An export carries names, never values; an import shows what is missing.
- `ryos-cli secret set|remove|list <script>`, with the value read at a hidden prompt, never as an argument.

**Touches:** PR-05, PR-08, RC-24, RC-25, GR-05, GR-18, IE-02, IE-03, CLI-09, CLI-10, SE.
**Done when:**
- an export file is grepped and holds no value;
- the delete prompt is unit-tested and smoke-checked in both layouts;
- `test_cli` covers `secret`.

**Needs:** 25, 14, 15 (rows, the pane or the Running list; added 2026-10-19)
**Escalation:** security: Opus at medium.

### 27 — D2: file triggers: rules, storage, firing
_Brief, part D2; P19, P20._ A toolkit-free rules module covers settling, a burst, and skip or queue-one, with the clock and the folder lister passed in. A sweep module copies `schedule_runner.run_due`'s shape (`schedule_runner.py:53`). A `triggers` table goes in `_MIGRATIONS`. Add a `SOURCE_TRIGGER` source and the word "Trigger" in `history.py`'s `_SOURCE_WORD`. Deletes cascade (`db._forget_scripts`). There is no outside note (step 2's rule) and no question. Triggers run only while the window or tray runs, with a timer in `qtui`.
**Touches:** HI-02, SC-06 (never stack), RC-26, SC-12, OP-02, GR-33, DB-01; a new map area **19. Triggers**.
**Done when:**
- unit tests show a dropped file fires once, a slow copy fires once at the end, and a burst follows the rule;
- triggers survive a restart (`session_smoke::step_restart`);
- a run is recorded as Trigger;
- the migration upgrades every fixture;
- TR entries are added.

**Needs:** 2, 25 (secrets before triggers)
**Escalation:** DB and threading: Opus at medium.

### 28 — D2: file triggers: dialog, badge, Up next
_Brief, part D2._ A dialog to add, edit and remove a trigger. Where it is reached is the designer's call: a new row-menu entry changes RC-20's pinned order (`TestCardMenu::test_script_menu_order`), so the schedule dialog is an alternative. A TRIGGER badge goes on full rows (RC-16), and the Activity bar says what is watched.
**Touches:** RC-16, RC-20, SC-10, SC-13, TW-23, GR-24 (a copy leaves its trigger), TR.
**Done when:**
- `qt_smoke` covers the dialog;
- the badge shows on full rows and not on compact rows;
- `session_smoke` drops a file and sees the run, in both layouts;
- RC and TR entries are updated.

**Needs:** 27, 14, 15 (rows, the pane or the Running list; added 2026-10-19)

### 29 — The 2.4 release test phase
_Standing rule: every release goes through the test phase._ New `release_check.py` cases on each built download:
- B1, a rule fails a run through `ryos-cli`;
- the CLI-run listing in `windows`;
- D1, a masked secret through the CLI, in a namespaced target that is removed afterwards;
- `session_smoke` with a trigger in both layouts.

The release tester's brief covers the update flow. Vũ's checklist adds:
- two real updates in a row from GitHub through the app, RC to RC (for example rc1 → rc2 → rc3), in the window and with `ryos-cli update` (amended 2026-10-19: once 2.4 ships, a bug in its downloader or signature check can only be fixed by a manual update);
- a rollback;
- the swap with Defender's real-time protection on;
- the secret in the Windows Credential Manager UI, gone after delete;
- a slow copy from USB or a network share into a watched folder.

**Done when:** `release_check.py` passes on a fresh build of both zips and fails on a planted fault for each new case, and the checklist, including the two RC-to-RC updates, is in the Status table.
**Needs:** 11, 13–20, 22–28, 37, 38, 39, 40, 41, 45–50
**Gate:** Vũ ticks the checklist.

### 30 — Release 2.4
**Needs:** 29, green CI.
**Gate:** Vũ names the version and confirms each "needs a human" item before publishing.
`/devflow-release:release` (amended 2026-12-04: `release-ryos`, `ryos-tester` and `ryos-reviewer` retired; the release profile is `.claude/devflow.md` § Release, Try it and Checklist), and **Vũ names the version**. The order: build, Vũ signs, `release_check`, an RC pre-release, the release tester PASS, Vũ's checklist ticked, then promote the same commit with the release review printing `READY TO PUBLISH`. The release notes say 2.3.x users update by hand once, say MCP and the two agent downloads are gone and what their users download instead (step 50), and name #32.
**Done when:**
- the release is published with the two zips, `SHA256SUMS.txt` and `SHA256SUMS.txt.sig`;
- #32 is closed with a link;
- the new schema's fixture is added (`make_fixtures.py`; `.claude/devflow.md` § Release, After);
- `dist/` is cleared;
- `release-2.4.0.md` and `release-2.4.0-brief.md` are moved to `docs/archive/` with their links fixed.

### 31 — Harness: permissions, hooks and checks
_Added 2026-10-19 from Vũ's decision (the improvement plan, "Harness")._ The rules that protect a release, Vũ's data and the secretary's edits live only in skills and `CLAUDE.md`, and two have already been broken: a test wrote into the real `%APPDATA%\RYOS` on 10-09, and a secretary edit was reverted on 10-13. `.claude/settings.json` holds 162 allow rules, saved one click at a time: 23 point at scratch folders of finished sessions and 11 are one-off `sed -i` edits. It has no `ask` or `deny` rules, no `env` block and no hooks. Some allows are wider than the skills permit: `gh release *`, `uv run *`, `xargs -r git checkout --`, `Read(//c/Users/Admin/.claude/**)` (Claude's own sign-in files) and `Read(//c/Users/Admin/Downloads/**)`.

Fixed by Vũ:
- `ask` for `gh release create`, `edit` and `delete`, and for `git push --force`;
- `deny` for `git checkout --`, `git restore` and `git reset --hard` on `docs/STATUS.md` and `docs/plans/`, and for reading or writing the signing-key folder and `*.pem`, `*.key`, `*.p8` files;
- an `env` block for `PYTHONIOENCODING=utf-8`, `RYOS_NO_TOASTS=1` and `RYOS_NO_REGISTRY=1`;
- a `PreToolUse` hook that refuses a command writing into the real `%APPDATA%\RYOS`;
- a `SessionStart` hook that prints the branch, uncommitted files, CI on HEAD and the next open step of the current plan;
- two CI checks instead of hooks, because CI also sees commits made outside Claude: `__version__` changes only in a commit titled `Release candidate …` or `Release …`, and no new comment lines in changed code under `ryos/`.

The hooks run on Vũ's Windows setup; the designer picks their language (Python through `uv` is already everywhere).
**Files:** `.claude/settings.json`, `.claude/hooks/` (new), `.github/workflows/ci.yml`, `tools/` (the two checks), `docs/BEHAVIOUR.md` (§ Harness escapes), `CLAUDE.md` (one paragraph on the harness).
**Done when:**
- the allow list holds only stable patterns (tests, smokes, ruff, mypy, the `run-ryos` and audit drivers, `uv run python tests/*`), with no scratch paths, one-off edits, `.claude` reads beyond the skills folder, or Downloads read;
- every command `add-ryos-feature`, `fix-ryos-bug`, `run-ryos`, `review-ryos-ui`, `ryos-tutorial-generator` and the `ryos-*` agents run still runs without a prompt, and `release-ryos`'s `gh release` calls ask;
- the hook script is tested with a refused command (a write into the real data folder, a read of the key folder) and an allowed one (a throwaway `APPDATA`);
- each CI check fails a planted commit and passes a clean one;
- `docs/BEHAVIOUR.md` has a **Harness escapes** list with the 10-09 and 10-13 incidents, and the rule: a session that breaks a process rule adds the hook or deny rule that would have stopped it.

**Needs:** —
**Gate:** Vũ approves the final `ask` and `deny` lists before the commit; they change what every session may do.
**Escalation:** security: Opus at medium.

### 32 — Loop rules: a stop rule, CI in the loop, one continue prompt
_Added 2026-10-19 from Vũ's decision (the improvement plan, "Loops")._ The implementer fixes "until clean" with no limit, only `release-ryos` checks CI, and the continue prompt in `docs/STATUS.md` still names `release-2.3.1.md`. Only `add-ryos-feature` has behaviour evals.
**Files:** `.claude/skills/add-ryos-feature/SKILL.md`, `.claude/skills/fix-ryos-bug/SKILL.md`, `.claude/agents/ryos-implementer.md`, `.claude/skills/*/evals/`, `docs/PROMPTS.md`, `docs/MCP_CLEAN_TEST.md` (staged uncommitted by the secretary on 2026-10-19).
**Done when:**
- the implementer stops after two fix rounds following the first run and reports what is still red; a reviewer BLOCKERS verdict gets one more round, then the skill stops and reports to Vũ;
- both coding skills stop at a step's `**Gate:**` line and say what Vũ has to do;
- both coding skills check CI on HEAD before starting, and after pushing watch the run (`gh run watch --exit-status`); a red run makes the fix the next step;
- `docs/PROMPTS.md`'s continue prompt is the one below, and names no plan file;
- `docs/MCP_CLEAN_TEST.md` is committed as the manual check against real Claude Desktop and Claude Code (what `release_check`'s plain JSON-RPC can't show), brought up to date (its title and the `--version` line name the current release), and `docs/PROMPTS.md` points at it instead of the claude.ai project;
- `fix-ryos-bug` gains behaviour evals; `release-ryos` gains at least three (stops on a failed `release_check`, waits for the version number, waits for Vũ's signature); `ryos-secretary` gains at least two (never edits code, never pushes).

> Read docs/STATUS.md to find the current plan, then continue with its next open step in Order. Update the Status table when it's done.

**Needs:** 31 (the `SessionStart` hook and the `ask` rules).

### 33 — The plan as a graph: Files lines and the parallel lanes
_Added 2026-10-19 from Vũ's decision (the improvement plan, "Graphs")._ The secretary added the `**Gate:**` lines (12, 29, 30, 31), the 13–15 Needs on the steps that change rows, the pane or the Running list, and the merge rules ("Parallel lanes and merging", below). What remains needs the code: a `**Files:**` line for each open step, so the lanes' collisions are visible before B and C start. Known hot spots: `ryos/db.py` `_MIGRATIONS` (16, 20, 23, 24, 27), `ryos/qtui/shell.py` (3,475 lines at `ef7600d`), `docs/BEHAVIOUR.md` and this plan's Status table.
**Who:** the secretary with `ryos-planner`; docs only.
**Done when:**
- steps 11 and 13–30 each have a `**Files:**` line checked against the code;
- "Parallel lanes and merging" lists which B and C steps share files, and proposes which may run in parallel;
- Vũ decides parallel or in sequence, and the Order says which.

**Needs:** —
**Gate:** Vũ decides parallel or in sequence.

### 34 — Frozen builds in CI
_Added 2026-10-19 from Vũ's decision (the improvement plan, "Code and test health")._ The four downloads are built and checked only on Vũ's PC, by `release-ryos`. A Windows CI job that runs `build_release.py` and `release_check.py` finds packaging faults before a candidate. The signature case needs Vũ's key, so the designer proposes either a build carrying the test key (`tests/ed25519_signer.py`) or skipping that one case in CI with the reason printed. `release_check` on Vũ's PC stays the release gate.
**Files:** `.github/workflows/` (a new job or workflow), `tests/release_check.py` (a CI mode, if needed), `build_release.py` (only if the test-key build needs it).
**Done when:**
- a `workflow_dispatch` and nightly Windows job builds all four zips and runs `release_check.py`;
- the signature case is handled as the designer proposed, and the job says so;
- a planted packaging fault (a missing exe, or the MCP SDK in `RYOS-windows.zip`) fails the job;
- `session_smoke` also runs on `windows-latest`, or the step records why it can't headless there.

**Needs:** 11
**Escalation:** packaging: Opus at medium.

### 35 — A tech-debt review of the Qt app
_Added 2026-10-19 from Vũ's decision (the improvement plan, "Code and test health")._ `docs/tech-debt-2026-09-21.md` describes the Tk app at 1.11.2 (`app.py`, `dialogs.py`). Since the Qt port the biggest file is `ryos/qtui/shell.py` (3,475 lines at `ef7600d`); `ryos/` is 78 modules and 23,647 lines, and `mypy` covers 61% of them. Use the "Tech debt check-in" prompt in `docs/PROMPTS.md`. No code changes.
**Files:** `docs/tech-debt-2026-MM-DD.md` (new), `docs/tech-debt-2026-09-21.md` (marked superseded), links to it.
**Done when:**
- the new review uses the same scoring (priority = (Impact + Risk) × (6 − Effort));
- it names extraction candidates in the files steps 16–28 change;
- the old review is marked superseded and every link to it is fixed.

**Needs:** —

### 36 — Type checks over the window, and extract what you touch
_Added 2026-10-19 from Vũ's decision (the improvement plan, "Code and test health")._ A rolling step that rides along with B, C and D. The typecheck job leaves `ryos/qtui/` out because it doesn't install PySide6. No big refactor in 2.4: a step that changes `shell.py` moves the part it touches into its own module, where step 35 names it as a candidate.
**Files:** `.github/workflows/ci.yml` (typecheck job), `pyproject.toml` (`[tool.mypy] files`), `ryos/qtui/*`, the Architecture tables in `CLAUDE.md` and `docs/ARCHITECTURE.md`.
**Done when:**
- the typecheck job installs PySide6, and every `qtui` file a B, C or D step changed is in `[tool.mypy] files` and clean on Linux;
- `shell.py` is shorter at step 29 than its 3,475 lines at `ef7600d`;
- each new module has its Architecture rows.

**Needs:** 35

### 37 — Fix the qt-smoke crash on CI
_Added 2026-10-19 from Vũ's decision (red CI on `afa32f5`)._ CI's `qt-smoke (ubuntu, offscreen)` job (`uv run --no-project --with PySide6 python tests/qt_smoke.py`) ends with exit code 139, a segfault, in about half its runs since 2026-10-13: 10 of the last 20 runs on `main`, among them `754568b`, `a6deea9`, `e853e87`, `d900395` and `afa32f5`. It has also passed on the same code (`96405b6` passed, `afa32f5` failed with no change under `ryos/` or `tests/`). Every crash comes right after the last check prints (`check_ampersands_show`, `tests/qt_smoke.py:5964`), so it happens after all the checks have finished, between `main()`'s summary and process exit. "RYOS Qt smoke PASSED" never appears in those logs. The Windows test jobs and the unit tests pass. It is not yet known whether the cause is in the smoke's own teardown or in RYOS shutting down (window, `QTimer`, worker threads, `MainThreadInvoker`). If it's RYOS, a user on Linux could hit it at quit. Step 32 makes every coding session fix a red CI run first, so until this is fixed each session stops here.
**Files:** `tests/qt_smoke.py` (`main`, teardown), possibly `ryos/qtui/*` shutdown paths, `.github/workflows/ci.yml` only if the job needs a debug aid.
**Done when:**
- the cause is named, and a check that crashed before the fix passes after it (or the crash is reproduced locally with offscreen Qt on Linux or WSL and fixed);
- `qt-smoke (ubuntu, offscreen)` passes 10 runs in a row on the fix commit (re-runs or a repeat matrix), with "RYOS Qt smoke PASSED" in each log;
- if the cause is in RYOS, its `docs/BEHAVIOUR.md` row (quit/tray, TW-*) names the test; if it's in the harness, a line in BEHAVIOUR § Harness escapes. Either way, a line in § Escapes per the escape rule, since it reached `main`.

**Needs:** —

### 38 — Claim a step when you start
_Added 2026-10-19 from Vũ's decision ("other sessions should tell us which task is in progress")._ Since 2026-10-19 several tabs work at once (37 and 35 beside the secretary's 33). A coding session writes to the Status table only when it finishes, so nothing shows a step is taken, and two tabs given the continue prompt both pick the same step. `.claude/hooks/session_start.py` already prints "Also started" for rows whose state begins `started` or `in progress` (`started()`), but `next_open()` still counts those rows as open, so the "Next open step" it prints can be a step another tab holds.
**Files:** `.claude/skills/add-ryos-feature/SKILL.md`, `.claude/skills/fix-ryos-bug/SKILL.md`, `.claude/skills/release-ryos/SKILL.md`, `.claude/hooks/session_start.py` (`next_open`, `plan_lines`), `tests/test_harness.py` (`TestSessionStart`), `docs/PROMPTS.md`, `.claude/skills/*/evals/`.
**Done when:**
- the three coding skills, before any other work, set their step's Status row to `in progress (YYYY-MM-DD HH:MM)`, and commit and push that one line on its own, by path;
- the continue prompt's "next open step in Order" skips a step already in progress, and the session-start hook prints the steps in progress and a next step that isn't one of them (`TestSessionStart` cases: one claimed, all claimed, a `started` row);
- a session that stops without finishing (Still red, a `**Gate:**`, a second BLOCKERS) writes why in its row, so no claim goes stale;
- a tab given a named step that is already claimed says so and stops;
- each coding skill gains an eval for claiming, and `fix-ryos-bug` one for refusing a claimed step;
- `docs/PROMPTS.md` says how to start a second tab beside another.

**Needs:** 37 (green CI).

### 39 — A: Offer release candidates (P7)
_Added 2026-10-21 from Vũ's decision (P7 was in no step, and step 12 relies on it)._ Decision P7: Options → "Offer release candidates (for testing)", off by default, reads `/releases` instead of `/releases/latest`. It is the only way rcN → rcN+1 goes through self-update for real on Vũ's PC, which step 12 and step 29's two RC-to-RC updates count on. Step 4 built the channel as a parameter, `updates.fetch_release(prereleases=…)` (`ryos/updates.py:101`), but nothing sets it: there is no setting and no checkbox, so the window's check (`ryos/qtui/shell.py`, beside the `auto_download_update` read) and `ryos-cli version --check` / `update` always ask for `/releases/latest`. "Download updates in the background" lives on the Logging tab (`settings.py`, `settings_schema.py`). RYOS Agent has no Options dialog, so the designer decides how the command line follows the setting.
**Touches:** TW-17 ("a pre-release is never offered" holds with the option off), UP-01, UP-07, UP-08, CLI-13; surfaces W CLI.
**Files:** `ryos/settings.py`, `ryos/settings_schema.py`, `ryos/qtui/shell.py` (the update check), `ryos/cli.py` (`version --check`, `update`), possibly `ryos/updates.py` / `ryos/selfupdate.py`; `tests/test_updates.py`, `tests/test_cli.py`, `tests/test_ryos.py` (`TestSettingsSchema`), `tests/qt_smoke.py`.
**Done when:**
- the option is in Options, off by default, and with it off nothing changes (TW-17's tests still pass);
- with it on, the window and the command line offer a newer pre-release of this download, downloaded, signature-checked and applied exactly like a release, tested against a 127.0.0.1 server (rcN → rcN+1, rcN → its final, a final → the next rc1);
- a pre-release is never offered to a build with the option off, and a release is never replaced by an older pre-release;
- `qt_smoke` checks the checkbox; TW-17 and a new UP entry name the tests.

**Needs:** 11

### 40 — No publish without a passing release_check; a reproducible portable zip
_Added 2026-10-21 from Vũ's decision (the v2.4.0-rc1 harness escape, `baf0245`)._ v2.4.0-rc1 was published at 20:38 with no `release_check` run on record before it, and the step 12 row said "PASSED (29/0/0)" without one (corrected in `5f9f1a4`). The rule "release_check is a hard gate" lives only in the `release-ryos` skill; `gh release create` is an `ask` in `.claude/settings.json`, which stops nothing once Vũ is used to approving it. BEHAVIOUR § Harness escapes (2026-10-21) proposes: `release_check` writes a pass stamp (e.g. `dist/release_check.passed`) holding HEAD, the hash of `dist/SHA256SUMS.txt` and the case count, and `.claude/hooks/guard.py` refuses `gh release create vX.Y.Z[-rcN]` (and its wrapped forms) unless the stamp names the current HEAD and the current `SHA256SUMS.txt` hash. A failed run must leave no stamp.

The re-run at `6b9d12e` also failed `release_check::portable`: `build_release.zip_portable` zips `ryos/` from the working tree, which has mixed line endings (57 files CRLF, 29 LF; `core.autocrlf=true`, no `.gitattributes` rule for `ryos/`), so the zip doesn't byte-match a clean checkout, though every file is equal once CRLF is normalised. The same run needed Python 3.13: under 3.14 the three `self_update_*` cases fail. Which side changes (the zip, the check, `.gitattributes`) is the designer's call.
**Touches:** BEHAVIOUR § Harness escapes (the 2026-10-21 line: "proposed" becomes the check in place), § Escapes (the portable mismatch), `release-ryos` (where the stamp is made and checked).
**Files:** `tests/release_check.py`, `.claude/hooks/guard.py`, `tests/test_harness.py`, `build_release.py` (`zip_portable`), possibly `.gitattributes`, `.claude/skills/release-ryos/SKILL.md`, `docs/BEHAVIOUR.md`.
**Done when:**
- `test_harness` shows `gh release create` refused with no stamp, a stamp for another HEAD, a stamp for another `SHA256SUMS.txt`, and after a failed run; allowed with a matching stamp; the wrapped forms the guard already knows are covered too;
- `release_check` writes the stamp only when every case passes;
- `release_check::portable` passes on a fresh `build_release.py` build from this checkout and from a clean worktree, and `release_check` says which Python it needs (or refuses another) instead of failing the `self_update_*` cases;
- `release-ryos` names the stamp; BEHAVIOUR § Harness escapes and § Escapes say what was added.

**Needs:** 12 (rc1 published).
**Gate:** Vũ approves the `guard.py` change (`.claude/hooks/` edits are `ask`). **Approved 2026-11-05**, with the designer's open questions answered:
1. With a matching stamp the guard returns `ask` (Vũ still sees every publish, wrapped forms included).
2. `gh api` POST to `…/releases` goes through the same stamp gate, and so does `gh release upload --clobber` (a replaced zip after the check would get past it otherwise).
3. The guard denies Write/Edit and shell redirects to `dist/release_check.passed`.
4. The stamp also records the hash of `SHA256SUMS.txt.sig`, and the guard checks it.
5. A stamp for an earlier commit is not accepted, even when only `docs/` commits followed.
6. (The `.python-version` question is overtaken: `5a0512c` builds on 3.14 through `BUILD_PYTHON`.)

### 41 — Fix the window hanging in the maximised layout (#33, #35)
_Added 2026-11-03 from issues #33 and #35 (Vũ's decision)._ Two reports from Vũ of the window hanging in the maximised ("fullscreen") layout with compact rows, theme Tech Innovation, the windows-ai build:
- **#33** (2.3.1, `ae8c470`): the window hangs after right-click > Edit on a pipeline in the maximised layout.
- **#35** (2.4.0-rc1, `6b9d12e`): the window hangs in the maximised layout; Task Manager shows six "RYOS - Run Your Own Scripts" processes (one with the window, 194 MB, others at 50, 48, 1.4 and 0.7 MB). No steps given; whether it also started from Edit on a pipeline is not known yet.

Both attached logs end with ordinary `Done:` lines and the start-up "Window asked for 400x600, got 480x600" warnings, with no error or traceback at the hang. The pipeline editor is opened by `MainWindow._edit_pipeline` (`ryos/qtui/shell.py:2801`), reached from the row menu (`shell.py:1194`, `:2760`) and the pane, and runs `PipelineEditorDialog` (`ryos/qtui/pipeline.py:26`) through `self.run_dialog` (`dlg.exec()`), then `_defer_reload`. The map lists the maximised right-click menus (RC-20 to RC-25 on D) and the pane's Edit button (RC-35) as **untested**, due in step 14; this bug got past v2.3.1, so the escape rule applies. Whether the extra processes are later launches waiting on the single-instance handoff, or something else, is the designer's finding.
**Touches:** RC-20, RC-35, PL-01/PL-02 (the editor), the single-instance handoff rows in § Window, tray and start-up; § Escapes.
**Files:** `ryos/qtui/shell.py` (`_edit_pipeline`), `ryos/qtui/pipeline.py`, `tests/qt_smoke.py`, `docs/BEHAVIOUR.md`, possibly `ryos/qtui/detail.py`, `ryos/qtui/placement.py`, `ryos/single_instance.py`, `tests/test_ryos.py`.
**Done when:**
- a test reproduces the hang first (red), then passes: Edit on a pipeline from the right-click menu and from the pane's Edit button in the maximised layout, with normal and compact rows, opens the editor, and Save and Cancel both return to a responsive window;
- the same holds for a script's Edit in the maximised layout;
- if the extra processes come from the hang, a second launch while the window is hung says so or exits instead of piling up (or the designer shows they are unrelated, and the step says so);
- RC-20 and RC-35 name the new test for D; § Escapes gets "#33 (v2.3.1): should have been caught by …; added …".

**Tried:** 2026-11-03, locator and designer, nothing edited. Off screen (maximised + compact, normal rows, Tech Innovation theme, 33 scripts and 9 pipelines, sizes 1280x680 to 3840x2050), Edit from the row menu, the pencil, F2, the pane's Edit and three dots, for pipelines and scripts, Save and Cancel, with REBUILD/RELOAD/RESTORE and run-done events arriving while the editor is open: `exec()` always returned and the window stayed responsive. The attached logs and the #35 screenshot show the hung window idle (0% CPU, not "Not responding"), killed by hand, so a modal or grab the user cannot see, not a layout loop or a UI deadlock. The extra processes in #35 are most likely `ryos-cli.exe mcp` servers (same description text), not launches. Found, not proven to be the hang: (A) with Compact cards on, `set_workspace` does not rebuild rows, so rows keep their `HoverPreview` in the maximised layout and a `hoverPreview` tooltip opens over the modal editor; (B) a second launch or tray Show un-maximises a window that was never hidden to the tray (`restore_from_tray` reads `_restore_maximized`, set only by `hide_to_tray`). Designer's red test `qt_smoke::check_maximised_edit_returns` fails only for A. Needs from Vũ: a py-spy or Task Manager dump of the hung RYOS.exe, Esc/Alt+Tab to look for a hidden window, the extra processes' command lines, `settings.json` values, what he did just before, and whether to add diagnostic logging around `run_dialog`/`popup`/drag and fix A and B here or separately.

Use `/devflow:fix-bug`. Opus for the implementer if the cause is in threads, the output queue or the single-instance handoff (**Escalate**).

**Needs:** —

### 42 — Fix #36: Close all clears the output of running runs
_Added 2026-11-05 from issue #36 (Vũ, 2.4.0-rc1, windows-ai, compact rows) and Vũ's decision._ OP-12 says Close all "closes finished tabs but keeps All and running ones". `MainWindow.close_all_output` (`ryos/qtui/shell.py:850`) keeps running tabs (`outputpanel.closable`, `ryos/outputpanel.py:140`) but always clears the All tab (`:856`), and All mirrors every run's lines (`outputpanel.target_tabs`), the running ones too. All's lines are `(text, tag, step)` with no run key (`OutputPane.lines`), so the window can't yet tell a finished run's lines in All from a running one's. A running run whose own tab was closed earlier writes only to All (OP-08), so Close all loses its output entirely. The clearing dates from the Qt output panel (`5f9e78f`, v2.0.0), and `qt_smoke::check_output_panel` asserts it (`tests/qt_smoke.py:4991–4996`), so the test enshrines the bug. "Clear output between runs" (OP-15) also empties All when a run starts; the designer says what Close all does to All while runs go, consistent with OP-15. The maximised layout hosts the same panel in the pane's Output tab (`detail.attach_output`).
**Touches:** OP-12, OP-08, OP-15, OP-16, OP-21; § Escapes; surfaces W N C D.
**Files:** `ryos/qtui/shell.py` (`close_all_output`, possibly `OutputPane`), `ryos/outputpanel.py` (`closable` or a new rule), `tests/test_ryos.py` (`TestOutputPanelRules`), `tests/qt_smoke.py` (`check_output_panel`, possibly `check_maximised_layout`), `docs/BEHAVIOUR.md`.
**Done when:**
- a test fails before the fix: with a run going, Close all leaves that run's output readable in its tab and wherever the designer's rule keeps it in All;
- `TestOutputPanelRules` covers the rule: a run going, nothing going, a running run whose tab was closed earlier;
- `qt_smoke::check_output_panel` asserts the new rule instead of "All emptied", with normal rows, compact rows and the maximised pane's Output tab;
- with "Clear output between runs" on, OP-15's tests still pass;
- OP-12 names #36 and the tests; § Escapes gets "#36 (v2.4.0-rc1, since v2.0.0, `5f9e78f`): should have been caught by …; added …".

Use `/devflow:fix-bug`.

**Needs:** —

### 43 — Fix TW-13: the no-match hint's links to other groups
_Added 2026-11-05 from the behaviour map (found at step 14, `3c0e0a5`) and Vũ's decision._ TW-13: "When the open group has no match, the hint links to other groups that do." The Tk window drew it (`_update_search_hint`, removed in `eb312c3`, v2.0.0): "No matches in "G". Found in:", one link per group with its count that switched groups and kept the query, and a ✕ that hid the hint until the text changed. Since then `search.compute_hint` (`ryos/search.py:42`) and its tested model (`HintLink`, `SearchHint`) have had no caller; the Qt window shows only "N of M" in `search_hint` (`ryos/qtui/shell.py:617`, set in `_apply_search` at `:3046`) and the empty-group line (`GroupPage.no_match`, `ryos/qtui/sections.py:94`). What exists:
- `ScriptDB.group_match_counts` (`ryos/db.py:1418`) counts by SQL `LIKE` on names, while the window filters with `search.matches` on `card._name` (`shell.py:3037`); the designer makes the two agree or counts from the cards;
- `MainWindow.show_group` (`:1470`) switches groups; maximised, the pills give way to `group_picker` (TW-21);
- `compute_hint` returns no hint on the All tab, where `all_no_match` already speaks;
- `HintLink.target` is `None` for the unnamed group; the designer confirms whether the Qt window has one.
**Touches:** TW-13, TW-12, TW-14, TW-21, FV-12; § Escapes; surfaces W N C D.
**Files:** `ryos/qtui/shell.py` (`_build_top`, `_apply_search`), possibly `ryos/qtui/sections.py` (`GroupPage`), `ryos/search.py`, possibly `ryos/db.py` (`group_match_counts`, read only), possibly `ryos/qtui/stylesheet.py`; `tests/qt_smoke.py` (`check_shell`, `check_search_empty_state`), `tests/test_ryos.py` (`TestComputeHint`), `docs/BEHAVIOUR.md` (TW-13, its backlog row, § Escapes).
**Done when:**
- a `qt_smoke` check fails before the fix: on a group with no match while two others match, the hint lists both with their counts, and a click opens that group with the search kept and its rows filtered;
- it passes with normal rows, compact rows and maximised (through the group picker);
- no hint shows on the All tab or when the open group has a match;
- if the ✕ is kept, a dismissed hint stays hidden until the text changes;
- `compute_hint` has a caller and `TestComputeHint` still passes;
- TW-13 names the check, its backlog row is removed, and § Escapes gets "TW-13 (v2.0.0 to v2.4.0-rc1, lost in `eb312c3`): should have been caught by a window check of the hint; added …".

Use `/devflow:fix-bug`.

**Needs:** 42 (same tab; `shell.py`)

### 44 — Fix SM-13: Select All with a search active ticks the rows it hides
_Added 2026-11-05 from the behaviour map (found at step 15, `2d9175e`) and Vũ's decision._ `MainWindow.selectable_cards` (`ryos/qtui/shell.py:2576`) returns every card on the tab, or every group's cards on All, whether the search shows them or not. `toggle_select_all` (`:2629`), `selected_cards` (`:2595`), `_update_select_bar` (`:2622`), `run_selected` (`:2636`), `expose_selected` (`:2659`) and `delete_selected` (`:2684`) build on it, so with a search Select All ticks hidden rows, the bar counts them, and Run, Delete and Make available act on them. `_apply_search` (`:3030`) hides a row with `card.setVisible(False)` and, on All, a whole group with `page.setVisible(False)`; a card in a hidden page is not `isHidden()`, so the fix follows the search rule, not widget visibility. Select mode has been in the Qt window since v2.0.0 (`962cd9c`). `qt_smoke::check_select_on_compact_and_maximised` records the bug in `KNOWN_BUGS` and unticks hidden rows itself. The designer decides what happens to a row ticked before a search hides it.
**Touches:** SM-05, SM-06, SM-09, SM-10, SM-13, SM-14, TW-12, FV-12; § Escapes; surfaces S N C A D · Sc P.
**Files:** `ryos/qtui/shell.py` (`selectable_cards`, `toggle_select_all`, `_update_select_bar`, possibly `_apply_search`), possibly `ryos/selection.py`; `tests/qt_smoke.py` (`check_select_on_compact_and_maximised`, `check_select_mode`, `check_all_tab`), possibly `tests/test_ryos.py` (`TestSelection`), `docs/BEHAVIOUR.md` (SM-05, SM-13, the backlog rows, § Escapes).
**Done when:**
- the `KNOWN_BUGS` branch becomes a problem and fails before the fix;
- with a search active, Select All ticks only the rows the search shows, and the bar's count and Select All label count only those;
- Run selected, Delete selected and Make available / unavailable act only on them, for scripts and pipelines;
- this holds with normal rows, compact rows, maximised and on the All tab (a group hidden whole);
- the designer's rule for a row ticked before the search is tested; clearing the search brings back the full set (SM-05);
- `KNOWN_BUGS` is empty; SM-13 names the tests, the backlog rows are removed, and § Escapes gets "SM-13 (v2.0.0 to v2.4.0-rc1): should have been caught by a select-mode check with a search active; added …".

Use `/devflow:fix-bug`.

**Needs:** 43 (same tab; both may change `_apply_search`); 47 (the UI refresh goes first, Vũ 2026-12-15; 46 and 47 change `shell.py` too)

**Tried:** 2026-12-24, design approved by Vũ; nothing failed. **Widened 2026-12-24 by Vũ:** `docs/tutorial/12-tips.md` is added to the step's files.

### 45 — UI refresh U1: Fusion style and a 6 px radius
_Added 2026-12-15 from Vũ's decision (the UI refresh joins 2.4, ahead of the rest)._ The brief is `docs/plans/release-2.4.0-ui-brief.md` (decisions R1–R12, step U1); U2 (rows, R1–R5) already landed in `57ed4b7`. Today no `QApplication.setStyle` call exists: the stylesheet is drawn over the native Windows style, and `ryos/qtui/main.py:91` makes the app. The stylesheet still has 3 px and 4 px structure radii beside U2's 6 px panels (`ryos/qtui/stylesheet.py`: `:293`, `:327`, `:335`, `:349`, `:363`, `:453`); pills (14 px, 16 px) stay. `tests/qt_smoke.py` and `tests/session_smoke.py` make their own `QApplication` and set the stylesheet themselves (`qt_smoke.py:206`, `:250`, `:355`, `:7298`, `:8412`; `session_smoke.py:1284`), so the style must reach them through one shared call, not only `main.py`.
**Touches:** GR-08, RC-37, the theme rows in § 15 (contrast on every theme); surfaces W N C D.
**Files:** `ryos/qtui/main.py`, `ryos/qtui/stylesheet.py`, possibly a shared app-setup helper in `ryos/qtui/`; `tests/qt_smoke.py`, `tests/session_smoke.py`; `docs/DESIGN.md`, `design-system/project/README.md`, `design-system/project/tokens.json`, `design-system/build.py`; `docs/BEHAVIOUR.md`.
**Gate:** Vũ approves R6–R12 of the brief as drafted, or changes them, before this step starts. Cleared 2026-12-15 14:53: R6–R12 approved as drafted.
**Done when:**
- the window, `qt_smoke` and `session_smoke` all run on Fusion, and a check fails if a window is built without it;
- structure radii are 6 px, pills unchanged; `design-system/build.py --check` passes;
- every theme still meets its contrast checks; GR-08 (pill corners) and RC-37 still pass;
- a map row names the Fusion check.

Use `/devflow:add-feature`.

**Needs:** —

### 46 — UI refresh U3: one primary action in the header, pill order, base folder in the status bar, Quick Run from the search box
_Added 2026-12-15 from Vũ's decision (the UI refresh joins 2.4, ahead of the rest)._ Brief R7–R10. Today the header has `+ Script` filled as the main action beside other make buttons (`MainWindow._build_top`, `ryos/qtui/shell.py:633`; the comment at `:600`), the dashed + pill is `newGroupPill` (`:688`), each group page has a base-folder banner sharing its row with the Quick Run toggle (`:1050`–`:1067`, `:1312`–`:1317`; GR-11, QR-01), the search box's placeholder is `SEARCH_PLACEHOLDER` (`:641`), and the status bar holds Ready, Activity, Suggest a feature and Report a bug (`:528`–`:543`; TW-18, TW-26). Maximised, the rail and group picker replace the pills (TW-20, TW-21).
**Touches:** GR-01, GR-07, GR-08, GR-11, QR-01, QR-04, QR-08, TW-11, TW-14, TW-18, TW-20, TW-21, TW-26, OP-17, PR-07; surfaces W N C D.
**Files:** `ryos/qtui/shell.py` (`_build_top`, the group banners, the Quick Run toggle, the status bar), possibly `ryos/qtui/quickrun.py`, `ryos/qtui/rail.py`, `ryos/sections.py`, `ryos/qtui/stylesheet.py`, `ryos/qtui/dragdrop.py`; `tests/qt_smoke.py` (`check_group_management`, `check_quick_run`, the focus checks), `tests/session_smoke.py` (where it clicks + Script, + Pipeline, a pill or Quick Run), `tests/test_ryos.py`, `docs/BEHAVIOUR.md`.
**Done when:**
- `+ Script` is a split button: the main part adds a script, the arrow offers + Pipeline and + Group; each works by mouse and keyboard;
- pills read All, the groups, then +; dragging still reorders only the groups (GR-07);
- the open group's base folder shows at the right of the status bar, still opens the base-folder dialog on click and still hints when unset (GR-11), and goes away on Ungrouped;
- the search box offers Quick Run when the group has a base folder (the placeholder and `Ctrl+K`), and the old toggle is gone; QR-01, QR-04 and QR-08 still pass;
- it holds with normal rows, compact rows and maximised, and at the window's minimum width (OP-17);
- `session_smoke` passes; the rows above name their checks.

Use `/devflow:add-feature`.

**Needs:** 45

**Tried:** 2026-12-23, designer (Opus) plan for step 46, not built: it puts All first among the pills (`insertTab(0)`), so `GroupTabBar._place_trailing` and `sizeHint` in `ryos/qtui/dragdrop.py` must change, and it adds one test to `tests/test_ryos.py`; neither file is on the Files line, and deciding without asking never widens it. The design also corrects GR-07 (Ungrouped snaps back to the end, it is not draggable) and moves the search box's placeholder to `ryos/sections.py`. Maintainer: add `ryos/qtui/dragdrop.py` and `tests/test_ryos.py` to the Files line (or say to keep All last), then rerun the step; the design is to be redone by a new designer, it was not saved. **Widened 2026-12-23 by Vũ:** both files are on the Files line, so All goes first. 2026-12-23, implementation of `docs/plans/designs/release-2.4.0-step-46.md`: paused by Vũ before the implementer reported, nothing failed; its partial changes are uncommitted in the `develop` working tree (nine files), with no verify, screenshots or review yet. Resume from those changes and that design; no new designer.

### 47 — UI refresh U4: an output summary when the panel is folded
_Added 2026-12-15 from Vũ's decision (the UI refresh joins 2.4, ahead of the rest)._ Brief R11. The panel starts folded with a Show output toggle (`MainWindow._build_output`, `ryos/qtui/shell.py:697`; `set_output_expanded` `:784`; OP-07); the wording lives in `ryos/outputpanel.py` (`SHOW_OUTPUT`, `HIDE_OUTPUT`). The folded bar says nothing about what ran.
**Touches:** OP-07, OP-12, OP-17; surfaces W N C D.
**Files:** `ryos/outputpanel.py` (the summary wording), `ryos/qtui/shell.py` (`_build_output`, `set_output_expanded`), possibly `ryos/qtui/jobs.py`; `tests/test_ryos.py` (the outputpanel rules), `tests/qt_smoke.py` (the output panel checks), `docs/BEHAVIOUR.md`.
**Done when:**
- folded, the bar reads Output, how many runs and how many failed, then Show; the counts follow runs starting, ending, failing and Close all (OP-12);
- the wording is a pure function in `outputpanel.py` with unit tests (none, one, several, all failed);
- it holds in every layout and at the minimum width; OP-07 still passes and names the new check.

Use `/devflow:add-feature`.

**Needs:** 46 (same file, `shell.py`)
**Tried:** 2026-12-24: built the designed `run_counts` / `folded_summary` and the `shell.py` summary in the working tree (uncommitted); stopped before verify because the shell refused the pytest and `qt_smoke.py` runs that set `QT_QPA_PLATFORM`, so only ruff and mypy ran (green).

### 48 — UI refresh U5: the script dialog, four fields and an Advanced fold
_Added 2026-12-15 from Vũ's decision (the UI refresh joins 2.4, ahead of the rest)._ Brief R12: labels above the fields in one column (Name, Script file with Browse, Parameters with presets as chips under it, Group, Ask each run); interpreter, working folder, environment, agent access and failure patterns fold into Advanced, with a one-line summary when closed. The dialog is `ScriptDialog` (`ryos/qtui/scriptdialog.py:34`); its rules are in `ryos/scriptform.py` (`validate`, `param_options`, `bad_failure_line`, the relative-path helpers). Step 17 just added the failure-patterns box (PR-13). `tests/session_smoke.py` drives the dialog field by field.
**Touches:** PR-02, PR-03, PR-05, PR-06, PR-07, PR-08, PR-11, PR-13, GR-26, IE-02; surfaces W · Sc.
**Files:** `ryos/qtui/scriptdialog.py`, `ryos/scriptform.py` (the Advanced summary wording), possibly `ryos/qtui/widgets.py`, `ryos/qtui/stylesheet.py`; `tests/test_ryos.py` (the scriptform rules), `tests/qt_smoke.py` (`check_script_dialog`), `tests/session_smoke.py`, `docs/BEHAVIOUR.md`.
**Done when:**
- a new script needs only the four visible fields; Advanced opens on a field that holds an error, and on an existing script whose advanced fields are set;
- the closed Advanced line summarises what is set (a pure function in `scriptform.py`, unit-tested);
- presets show as chips under Parameters and are added, used, edited and removed as before (PR-05);
- Cancel writes nothing and reopening shows exactly what was saved, advanced fields included (PR-08); `session_smoke` passes;
- the PR rows name their checks.

Use `/devflow:add-feature`.

**Needs:** 45

### 49 — UI refresh U6: docs and screenshots
_Added 2026-12-15 from Vũ's decision (the UI refresh joins 2.4, ahead of the rest)._ After 45–48 the tutorial's screenshots, the README image and the design system describe the old look.
**Files:** `docs/DESIGN.md`, `design-system/build.py`, `design-system/project/README.md`, `design-system/project/tokens.json`, the tutorial pages and their screenshots (through the `ryos-tutorial-generator` skill), `README.md` (its image), `.claude/devflow.md` (§ Where things live, the skill's path).
The skill was moved to `.claude/skills-disabled/ryos-tutorial-generator/` on 2026-12-21 (`166cb4c`), so it no longer loads: move it back under `.claude/skills/`, or run its scripts from where it is, and make `.claude/devflow.md` name the path that results.
**Done when:**
- every tutorial screenshot is retaken from the real window and the steps match the new header, Quick Run and script dialog;
- `design-system/build.py --check` passes; `DESIGN.md` names the split button, the folded output bar and the Advanced fold;
- no doc still names the rail, the Quick Run toggle or the old dialog layout.

Use `/devflow:add-feature`.

**Needs:** 46, 47, 48

### 50 — Remove MCP: the server, the agent downloads and "Available to agents"
_Added 2026-12-24 from the maintainer's decision (MCP is not really useful; drop it in 2.4)._ 2.4 ships `RYOS-windows.zip` and `RYOS-portable.zip` only. `RYOS-windows-ai.zip` and `RYOS-agent.zip` (the `windows-ai` and `agent` variants) are no longer built. The command line `ryos-cli` stays. This overrides the "variant IDs and zip names are fixed" rule for the two dropped variants; `windows` and `portable` keep their names. It goes in before 2.4 ships self-update: no published final release updates itself, so there is no in-app migration. A 2.3.x or 2.4.0-rc1 copy of a dropped variant moves by downloading `RYOS-windows.zip` by hand (its data stays in `%APPDATA%\RYOS`), and the docs and release notes say so.
The `agent_exposed` column and its migration (`ryos/db.py`, `_migrate_agent_exposed`) stay: migrations are add-only, and a rolled-back build still reads the ticks.
**Touches:** the map's MCP entries, CLI-11/13, UP (the variants and self-update cases), TW-15, the group and script menu rows, the select-mode rows; § Escapes and § Harness escapes keep their history.
**Files:** `ryos/mcpserver.py` and `ryos/agenttools.py` (deleted), `ryos/buildinfo.py`, `ryos/cli.py`, `ryos/manage.py`, `ryos/cardmenu.py`, `ryos/selection.py`, `ryos/headless.py`, `ryos/bugreport.py`, `ryos/scriptform.py`, `ryos/selfupdate.py`, `ryos/swap.py`, `ryos/qtui/shell.py`, `ryos/qtui/scriptdialog.py`, `ryos/qtui/pipeline.py`, possibly `ryos/qtui/smalldialogs.py`, `ryos/qtui/icons.py`, `ryos/db.py`, `ryos/settings.py`, `ryos/updates.py`, `ryos/notifications.py`; `setup_cxfreeze.py`, `build_release.py`, `build_cxfreeze.bat`, `pyproject.toml`, `uv.lock`, `.github/workflows/ci.yml`, `.github/workflows/frozen.yml`; `tests/test_agenttools.py` and `tests/test_mcpserver.py` (deleted), `tests/test_cli.py`, `tests/test_ryos.py`, `tests/test_updates.py`, `tests/test_selfupdate.py`, `tests/test_swap.py`, `tests/release_check.py`, `tests/launch_smoke.py`, `tests/qt_smoke.py`, `tests/session_smoke.py`, possibly `tests/test_harness.py`; `CLAUDE.md`, `README.md`, `TUTORIAL.md`, `docs/BEHAVIOUR.md`, `docs/ARCHITECTURE.md`, `docs/API_REFERENCE.md`, `docs/CONTRIBUTING.md`, `docs/README.md`, `docs/architecture/`, `docs/tutorial/`, `docs/MCP_CLEAN_TEST.md` (removed), `docs/PROMPTS.md`, `.claude/devflow.md`, `.claude/skills/run-ryos/`, possibly `.claude/settings.json`, `design-system/`.
**Done when:**
- no module, dependency or CI job needs the `mcp` package, and the verify commands run without `--with "mcp>=2.3,<3"`;
- `ryos-cli mcp` exits 125 and says MCP was removed, so an agent's old configuration fails with a reason;
- nothing offers "Available to agents": the script dialog, the pipeline editor, the group and row menus and select mode, with normal rows, compact rows and maximised, and `ryos-cli expose` and `add --expose` are gone;
- a database from every fixture still upgrades, and ticks already stored are left as they are;
- `build_release.py` builds `windows` and `portable`, and `release_check.py` passes on those two zips, including self-update and rollback of `windows`, and fails on a planted leftover (an `mcp` package in the zip);
- the docs, tutorial screenshots and `.claude/devflow.md` § Release (Lineup, Notes text, Checklist, Try it) name two downloads, and the notes text tells `windows-ai` and `agent` users what to download;
- the map's MCP entries are removed or rewritten, and `test_ryos` and the smokes name what guards the removed controls.

Use `/devflow:add-feature`.

**Needs:** 44 (both change `shell.py` and select mode)
**Escalation:** packaging and the self-update code: Opus at medium.

## Order

1. **Fixes** 1, 2, 3 (small, independent). Done.
   - **41** (the maximised-layout hang, #33 and #35; added 2026-11-03) comes next, before 40 part 2 and the backlog. Closed 2026-11-05 as CNR (Vũ).
   - **The UI refresh:** 45 → 46 → 47 → 48 → 49 (added 2026-12-15): by Vũ's decision these go **first**, ahead of the last fix and of every B, C and D step not yet started. Steps 46 and 47 share `shell.py`, so one tab runs them in order; step 48 may run in a second tab once 45 is done; step 49 comes last.
   - **#36, TW-13, SM-13:** 42 → 43 → 44 (added 2026-11-05) in one tab, in that order (all change `shell.py`), before the B and C lanes; 44 after the UI refresh.
   - **50** (remove MCP, added 2026-12-24) comes right after 44 and before every B, C and D step not yet started (19 onwards), so none of them builds an MCP surface.
   - **37** (the qt-smoke crash, added 2026-10-19) comes next (CI must be green before a candidate).
   - **38** (claim a step, added 2026-10-19) right after it (parallel tabs need it).
2. **Harness and loop rules, before step 11** (added 2026-10-19): 31, then 32. 33 runs alongside (docs only).
3. **Part A**, the riskiest and the one that changes the release process:
   1. 4 and 6 can run in parallel;
   2. then 5, 7, 8, 9, 10, 11;
   3. then **39** ("Offer release candidates", P7; added 2026-10-21; step 12 relies on it);
   4. then **12**, the early candidate, so A gets real use for the rest of 2.4.
   5. then **40** (added 2026-10-21), before any later candidate is published.
4. **Backlog** 13, 14, 15, before B and C touch rows, the pane and the Running list. Step 13 may run beside part A in its own worktree. 34 (frozen builds in CI, after 11) and 35 (the tech-debt review) run beside the backlog.
5. **B and C**, in parallel worktrees where step 33 shows their files don't overlap, otherwise in sequence:
   - B: 16 → 17, 18, 19;
   - C: 20 → 21 → 22, and 23 → 24. Step 21 is dropped with MCP.

   Steps with migrations (16, 20, 23, 24) take their `_MIGRATIONS` number when they merge (P22). Step 36 rides along with every B, C and D step that changes `ryos/qtui/`. Two lanes cross: 25 needs 20.
6. **Part D:** 25 → 26 → 27 → 28 (secrets before triggers).
7. **Release:** 29, the test phase, then 30.

## Parallel lanes and merging

_Added 2026-10-19 from Vũ's decision (the improvement plan, "Graphs")._ Until now every commit went straight onto `main`, one after another. When two lanes run at once:

1. One worktree and branch per lane (`lane/b`, `lane/c`), each made from `main`.
2. A lane edits only its own rows of the Status table, and only its own new `docs/BEHAVIOUR.md` entries.
3. To merge, the lane rebases on `main` and takes the next `_MIGRATIONS` number (P22). It runs the full suite and `session_smoke`, pushes the branch and waits for green CI.
4. Vũ approves each merge. Merges are fast-forward only, one lane at a time.
5. After a merge, the other lane rebases before its next step.

Run at most two lanes, and only where step 33's Files lines don't overlap: one maintainer reviews every merge.

The UI refresh (45–49) runs on `main`, not in lanes: 46 and 47 share `shell.py`, and 48 (`scriptdialog.py`, `scriptform.py`) shares no file with 46 or 47 but needs 45, so it may run in a second tab after 45. 46 and 47 also share `shell.py` with 44, which waits until they are done.

Step 50 (remove MCP) touches files across both lanes, so it runs alone, after 44 and before the lanes start.

## Risks in the code the plan works around

- **The update fetch's result can't be widened.** `notifications.py:101` unpacks `(tag, url)`, and `cli.py:503` and `qtui/main.py:118` inject the fetch. Step 4 adds a separate fetch with the assets.
- **Nothing redirects `LOCALAPPDATA` today.** `settings.py:14` uses `APPDATA` only (P5).
- **A cx_Freeze exe needs its `lib/`** (`setup_cxfreeze.py:108–142`), so a lone temp copy can't run (P3). Renaming the install folder needs write access to its parent and fails while anything inside is open.
- **`SHA256SUMS.txt` carries no version** (`build_release.py:120–124`); the signature binds it (P2).
- **The worker thread logs output lines** when "Log script output too" is on (`runner.py:167`, `:207`). Masking (25) and failure patterns (16) happen in the reader, before those lines. Status comes from the return code only (`runner.py:156`); the done tuple's shape is pinned (`runner.py:105–107`).
- **The outside note is decided per controller, not per run** (`job_controller.py:216`, `:442`; `qtui/jobs.py:62`): the root of GR-33, and a trap for triggers.
- **`auto_clear_output` is read nowhere**; `session_smoke.py:437–458` expects the All tab to hold only the newest run.
- **Agent run ids are in-process** (`agenttools.py:38`, `:126`; `headless.py:219`); history rows are written only at completion (`db.py:115–116`), hence step 20.
- **Accessor rows are pinned** (`test_ryos.py:5026–5035`: `list_runs` 11, `list_pipeline_steps` 14). Steps 16, 20, 23, 24 add accessors, not columns to old rows.
- **The MCP tool list is pinned to six names** (`test_mcpserver.py:84`, `release_check.py:60`). Step 21 updates both and MCP-07.
- **The window learns of CLI and agent runs only when they end** (`mcpserver.py:154`, `cli.py:467`).
- **`_MIGRATIONS` is one dict** (`db.py:263`); `COMPATIBLE_FROM` (`db.py:281`) must stay 1.
- **The row menu's order is pinned** (RC-20, `TestCardMenu::test_script_menu_order`).
- **Credential Manager is per Windows user, not per data folder**; tests namespace their targets (P18).

## Status

| Step | State |
| --- | --- |
| 1 Fix OP-15 | done: All tab emptied when a run starts with the option on; finished and running run tabs kept; `test_ryos::TestOutputRouting` (clearing, option off, running tab kept), `session_smoke::step_output_options`, `qt_smoke::check_maximised_layout` |
| 2 Fix GR-33 | done: the outside note is decided by the run's trigger (`basefolder.notes_for`, only the window's manual runs note; script and pipeline-step paths); `test_ryos::TestBaseFolderNotes` (script and pipeline step by trigger, `test_only_a_window_run_notes`), `session_smoke::step_scheduled_outside` asserts no note |
| 3 Fix SM-16 | done: `load_from_db` keeps select mode and the ticked (kind, id) across a reload; Delete selected leaves the mode itself; `qt_smoke::check_select_mode` stars, unstars, maximises and restores with a tick |
| 4 A1 Find and download | done: `ryos/updates.py` (`fetch_release` with the pre-release channel, `pick_asset`, `download` with resume and SHA-256 check; `_fetch_latest_release` unchanged), `settings.updates_dir`; `tests/test_updates.py` against a 127.0.0.1 server; UP-01…UP-06. Not run against real GitHub. Left for step 5: test the cut-off with the real streaming opener, catch `OSError` from the hash check and rename, send `LOCALAPPDATA` to the harnesses |
| 5 A1 Background download and setting | done: the window fetches with `updates.fetch_release` and, on a newer release of its own zip with "Download updates in the background" on (`auto_download_update`, default on, Logging tab), downloads on a second worker through `MainThreadInvoker` (`updates.wants_download`, `check_of`, `downloaded`; `download()` now catches `OSError` from the hash check and rename); `ryos-cli version --check` says "Not downloaded yet." or "is downloaded and checked: <path>" (UP-08); portable keeps today's notice; every harness redirects `LOCALAPPDATA`; `test_updates::TestWhenToDownload`/`TestDownloaded`, `test_cli::TestVersion`, `qt_smoke::check_update_downloads_in_the_background` (normal, compact, maximised); UP-07, UP-08. Not run against real GitHub or a frozen build. P7 "Offer release candidates" not added: still to place before step 12 |
| 6 A2 Signature check and signing tool | done: `ryos/ed25519.py` (pure-Python verify-only Ed25519, RFC 8032 §5.1.7 cofactorless, about 2.5 ms a check) and `ryos/signature.py` (`SHA256SUMS.txt.sig` format; `check`: missing, malformed, different key, changed, another version, older than this RYOS); `updates.download` needs `buildinfo.release_key()` and checks SUMS + `.sig` in memory before staging either or fetching the zip; `downloaded` re-checks the staged signature; `updates.verify_zip` and `ryos-cli verify <zip>` (0, or 125 with words; no database or settings); `build_release.problems_in` refuses `lib/cryptography/` in `RYOS-windows.zip`; `tools/sign_release.py new / sign` (key outside the repository, passphrase-protected PKCS8 PEM, `uv run --with cryptography`); `.gitignore` guards `*.pem`, `*.key`, `*.p8`; `tests/ed25519_signer.py` signs with the RFC 8032 test keys; `test_updates::TestEd25519`/`TestReleaseSignature`/`TestVerifyZip`/`TestSigningTool` and the new `TestDownloading`/`TestDownloaded` cases, `test_cli::TestVerify`, `test_ryos::TestBuildInfo::test_release_key_comes_only_from_the_build`, `TestReleaseZipChecks::test_the_build_without_agents_carries_no_cryptography`; UP-09…UP-13, UP-03/05/08, CLI-13, MCP-08. Step 8 embeds the key (`RELEASE_KEY` in `_build_info.py`); until then every build says it "carries no release key" and downloads nothing. Not run against real GitHub or a frozen build; no real release key made |
| 7 Vũ makes the signing key | done 2026-10-15: key made with `tools/sign_release.py new`, kept outside the repo (`%USERPROFILE%\ryos-keys\ryos-release.pem`); public key `3448252042d2cd24b977ba0688acf6c3d4ca914aaf4f7df80cbac399008006a8` for step 8. Still for Vũ: a backup of the key file in a second place, and the passphrase in a password manager |
| 8 A2 Signing in the release process | done: the build embeds `buildinfo.RELEASE_PUBLIC_KEY` (`build_info_source(..., release_key)`, passed by `setup_cxfreeze.py`), so a build now downloads and verifies; `release_check::signature` (each frozen build's own `ryos-cli verify` accepts its zip with dist's `SHA256SUMS.txt.sig`; planted: signed with the test key, changed SUMS, both refused with 125); `release-ryos` A3b "Vũ signs" between build and check (and again in B3), `.sig` joins both `gh release create`, the lineup and notes template; `ryos-reviewer` item 5a; README, TUTORIAL "Check your download" gain `ryos-cli verify`; key-lost note in `docs/CONTRIBUTING.md` and `release-ryos`; UP-20. Not run: `release_check` needs a build and Vũ's signature, first at step 11/12 |
| 9 A3 Apply and roll back | done: `ryos/swap.py` (`apply_update`, `roll_back`, `recover`, `settle_at_start`, `rollback_available`, `stage_helper`, `stage_rollback_helper`, `helper_argv`; journal `swap.json`, `swap.lock`, `previous.json` in the updates folder), hidden `ryos-cli apply-update` (argv v1); `tests/test_swap.py` (update and rollback on real folders, a failure at each step, real locked files on Windows, a crash at every effect call recovered, unsafe zips) and `test_cli::TestApplyUpdate`, `TestTheRealEntryPoint`; UP-14…UP-19, CLI-11/TW-06/TW-16 notes. Rollback settles `.outgoing` into `.previous` after the restart, not before verify. `ryos/swap.py` is in `[tool.mypy] files`. Left for step 10: `previous.json` and the journal are one per updates folder, not per install (mixed installs share them); `--recover` ignores `--install`; `settle_at_start` is not wired and accepts an unverified build after an interrupted unswap; refuse an update already installed; compare with `realpath`. Not tried: a frozen build, real antivirus (step 11) |
| 10 A3/A4 Restart to update, edge cases | done: `ryos/selfupdate.py` (pure `decide`: from source, nothing, not writable, blocked, busy, due, go, with the window's and the CLI's words and the `compatible_from` rollback warning; `running_from` (Windows process list), `write_problem` (probe folder beside the install, probe file in it), `due_soon` (5 minutes), `Updater`/`real()`, `prepare`, `at_start` with `at-start.json`); window banner states Available / Ready ("Update ready — RYOS X (you have vY)", Restart to update, Later) / Staging / Waiting (Cancel) / At next start, Help → Roll back to RYOS X…, `quit_app` split into `_shut_down`, helper staged off the UI thread through `MainThreadInvoker`; `ryos-cli update [--rollback] [--yes]` (no lock, no Qt, no database; 0 started or up to date, 1 unreachable/download/prepare failed, 125 refused); `__main__` runs `at_start` after the instance lock and before Qt; swap: journal per install (`journal_dir_for`), `--from-compatible` kept in `previous.json`, `previous_build`, the start-up settle accepts a new build only when its files are the zip's, `recover` needs its journal folder (`--recover` uses the install's), apply-update refuses an update already installed, logs its result and starts RYOS again after a refusal (not while another swap runs); `db.read_compatible_from` (read only). Tests: `tests/test_selfupdate.py`, `test_swap::TestPerInstall`, `test_cli::TestUpdate`, `TestApplyUpdate` additions, `TestTheRealEntryPoint::test_update_…`, `test_ryos::TestCompatibleFrom::test_read_compatible_from_reads_without_writing`, `qt_smoke::check_restart_to_update` (normal, compact, maximised). Decisions applied: no "stop runs and restart" (wait or not now); a dismissed Available banner does not come back as Ready that session; Later in the at-next-start state keeps the request; RYOS Agent with its MCP server open is refused 125 with no at-start request; `--yes` accepts the rollback warning, printed to stderr; with background download off the banner stays Available. Not tried: a frozen build end to end, real antivirus, a real agent holding `ryos-cli.exe mcp` open (the probe is unit-tested on this process only). Deferred: no Repair button (9), `folders_for` stays on `abspath` (10), the last update's result is not in `version` (11); no on-demand download when background download is off (8). |
| 11 A Self-update in release_check, docs | done 2026-10-19: `release_check` cases `self_update_windows`/`_windows_ai`/`_agent` (update and roll back from a signed source on 127.0.0.1: exe path unchanged, data, pipeline and exposure intact, `ryos-cli`, MCP and the window answer; planted unsigned and other-key releases refused; helper killed mid-swap and a held file leave the old build whole), `self_update_newer_database`, `self_update_portable`, `shipped_builds_ignore_the_test_source`; P6 amended (pyc swap in a copy, see P6); `buildinfo.test_updates`/`test_releases_api`, `build_release.release_key_problems` (also in `zips` and the reviewer); `swap._save_json` retries a refused journal replace (found by the cases; `test_swap::TestJournal`); UP-28…UP-30; tutorial page 15, README, TUTORIAL, release-notes "Updating". Planted-fault runs were made before the `_save_json` fix. `signature` and `build_commit` fail until step 12 (no `.sig`, dirty tree). Not run: a real release, real Defender |
| 12 Early candidate after part A | done 2026-11-05 (Vũ's checklist all ticked; row closed 2026-12-05 on Vũ's yes): v2.4.0-rc1 published 2026-10-21 20:38 (pre-release, 6b9d12e); release_check run at HEAD 053d8b9 after publishing: 28 passed, 1 failed, 0 skipped, the one failure `build_commit` only because HEAD is two docs-only commits past the build (the exes say 6b9d12e), every other case passed including `zips`, `signature` and the three `self_update_*` cases; no run before the 20:38 publish is on record, and the "29/0/0" first written here was never a recorded run. Re-run 2026-10-21 from a git worktree at 6b9d12e against the published `dist/` (its four zips' SHA-256 equal the release's): 28 passed, 1 failed, 0 skipped; `build_commit` passed (the exes say 6b9d12e), as did `zips`, `signature` and the three `self_update_*` cases; the one failure is `portable`, whose byte compare finds the zip's `ryos/` (built from the dev tree: 57 files CRLF, 29 LF) unlike any one checkout's line endings, while every file is equal once CRLF is normalised. The worktree needs `--python 3.13` (the builds' Python; 3.14 fails the three `self_update_*` cases) and a short path; tester TESTER: PASS on the update flow (no FAIL: `ryos-cli verify` with the real key on all three frozen zips and its refusals, `version --check`, `update` rc1 → rc2, `--rollback` and rc1 → final from a local signed source with the test key, "Offer release candidates" off and on, the window's Ready/Staging/Waiting/agent-blocking/not-writable/Roll back/Options flows in normal, compact and maximised from source; the built `RYOS.exe` window was only started, never driven through a real update). Vũ's checklist, all ticked 2026-11-05 on Vũ's word (no minimum time): [x] Claude Desktop connects to the windows-ai build's `ryos-cli.exe mcp` and runs an exposed script. [x] Claude Code connects to the agent build and runs an exposed script. [x] `uv run python tests/real_data_smoke.py` on real data (and `--db <backup>`): no count dropped. [x] Real data looks right after the upgrade (scripts, groups, pipelines, schedules, history). [x] Fresh download from the release page: SmartScreen flow and "Check your download" hash. [x] Properties -> Details on `RYOS.exe` and `ryos-cli.exe` shows the publisher (TW-27). [x] A real Restart to update through the window from a real newer release, and Help > Roll back after it. [x] The rc channel against real GitHub with a newer rc present (today rc1 is newest: only "Up to date" seen). [x] Maximised list in select mode at real DPI, with and without agents: sideways scrollbar and Run buttons under the vertical scrollbar (SM-15, RC-14). [x] Antivirus during the helper swap; a real MCP server holding the install (UP-23). [x] Portable `run.bat` / `install_uv.bat` with uv. |
| 13 Backlog: no window | done 2026-11-04: GR-24 `TestCopyBetweenGroups::test_a_copy_leaves_the_schedule_with_the_original`; PL-16 two `TestRunSubprocess` cases (follow to end of pipe, other steps stop after the drain); ST-13 `TestLogOptions` and `qt_smoke::check_startup_and_log_options`; TW-16 the same smoke check with a fake startup object; CLI-05 `test_cli::TestCtrlC` (real CTRL_BREAK_EVENT into a wrapper that maps it to KeyboardInterrupt, exit 130; CTRL_C_EVENT itself not sent); TW-27 `buildinfo.publisher_problems` (unit-tested) and a `release_check` `publisher` case. Backlog rows removed. No bug found. pytest 1602 passed, ruff, mypy, qt_smoke green. Not run: the `publisher` case against a built exe, `session_smoke` |
| 14 Backlog: pane, dialogs, menus | done 2026-11-05: `qt_smoke::check_pane_star_and_schedule` (FV-13, SC-14, RC-35 star and Schedule; scripts and pipelines, N C rows), `check_quick_run_options` (QR-13), `check_options_menu_entries` (TW-15), `check_output_tab_order_maximised` (OP-21 on D), `check_heavy_output_stays_responsive` in both layouts (OP-05 on N), `session_smoke::step_import_replace` (IE-05, both layouts); `qt_smoke` now sends the Quick Run index folder to a throwaway one (the smoke was leaking index files into the real data folder's qr_index). Backlog rows removed. **TW-13 not tested: found a bug**, the hint's links to other groups have not been in the Qt window since the Tk removal (eb312c3, v2.0.0); `compute_hint` has no caller. Needs a `/fix-ryos-bug` and a GitHub issue. pytest 1602 passed, ruff, mypy, qt_smoke, session_smoke (both layouts) green |
| 15 Backlog: every row surface | done 2026-11-05: `qt_smoke::check_row_clicks_on_chip_and_pane` (RC-09, RC-10, FV-05: real clicks on the chip's, the maximised row's and the pane's Run, Retry, Stop and star), `check_row_menu_on_chip_compact_and_pane` (RC-20 to RC-25 on C, F, D row and three dots; RC-21 on C), `check_select_on_compact_and_maximised` (SM-13, SM-14 on C, D and All), `check_keyboard_through_the_list` now on N, C, D (RC-29), `check_drag_on_compact_chip_and_maximised` (GR-14 on C and F, GR-15 on C and D; D has no pills, nothing to drag onto), `check_outside_warning` extended to chips and the pane (GR-30); helpers `_RecordingBridge`, `_click_like_a_person`, `_send_drag`, `KNOWN_BUGS`. Found: with a search active, Select All ticks the rows the search hides, and Run selected / Delete selected act on them (`MainWindow.selectable_cards` ignores the search): reported as a known app bug, not fixed here, a bug for fix-bug. Disagreement to settle: a chip has no star button (`cards.py`, since 24be351) while FV-05 says "the star"; the F star check uses the chip's menu Favorite entry and the row's star. Backlog rows removed except Select mode (a search active) |
| 16 B1 Failure patterns: rules, outcome | done 2026-11-05: `ryos/failurepatterns.py` (rules, `Watch` in the reader thread, wording); schema v11 (`failure_rules`, `scripts.fail_on_common`, `runs.failed_by`); `JobHost._launch` passes `fail_on` (none for a launcher), the controller records the hit on the history row and `job.failed_by`; footer, History, `ryos-cli history`, `run --json` and MCP `get_run` say why; PR-12 added, HI-01/03/09, PL-04/06/18, CLI-04, MCP-04, DB-01/02, RC-26 updated. Dialog editor, clone/copy/export: step 17. |
| 17 B1 Failure patterns: editor, highlights | done 2026-12-05 (74a085e, CI green): script dialog box and common-set tick (a bad or empty-line-matching regex refused with its line); matched lines highlighted (`error_line` / `warning_line` from the reader thread), kept by Errors only; `ryos-cli edit --fail-on / --no-fail-on / --fail-on-common`; clone, copy and export (version 7) carry the rules; PR-13, `test_cli::TestEditRemoveExpose`, `qt_smoke::check_failure_highlights`. Reviewer suggestions not done: `--fail-on` accepts a blank or multi-line pattern; import does not check patterns from a file. Highlights seen off screen only. Not run: a frozen build |
| 18 B2 Time left | done (d518218): time left from the median of the last 10 ok runs (from 3) on the Running list, Activity bar, status bar, detail pane, tray tooltip and MCP get_run; OP-22, TW-29, TW-28 added; retrying-step state not seen |
| 19 B3 Stats | done (c0fd259, CI green): success rate, usual time with trend and the step that fails most, in the History dialog and tab, the maximised pane and `history --stats`; HI-10 added; `pyproject.toml` mypy line allowed by Vũ; not seen on a real screen; `CLAUDE.md`, API reference and tutorial not updated; models as the board says |
| 20 C1 Keep each run's output | done (2d2fd3a, CI green): `runs\<key>.txt` per run (newest 1 MB, 1 GB in all), schema v12, "Keep each run's output" option, `history --json` `output_file`; HI-11, HI-12 added; `pyproject.toml` and API reference lines allowed by Vũ; no viewer in the window (needs its own step); tutorial and `CLAUDE.md` not updated; secrets unmasked until step 25; schema fixture due at release; models as the board says |
| 21 C1 + #32 Agents read history, progress | not needed: MCP is removed (step 50), maintainer's decision 2026-12-24 |
| 22 #32 CLI and agent runs in the window | done (0541103): command-line runs show in the Running list, Activity bar, cards, tray and status bar while they run, with step, quiet time and output; models all as the board says |
| 23 C2 Pipeline parameters | — |
| 24 C2 Passing a value between steps | — |
| 25 D1 Secrets: store, inject, mask | — |
| 26 D1 Secrets: dialog, CLI, export | — |
| 27 D2 Triggers: rules, storage, firing | — |
| 28 D2 Triggers: dialog, badge | — |
| 29 2.4 release test phase | — |
| 30 Release 2.4 | — |
| 31 Harness: permissions, hooks, checks | done 2026-10-19: `.claude/settings.json` rewritten (89 stable allow rules, no scratch-session paths or one-off edits, `.claude` reads only `~/.claude/skills/**`, no Downloads; 26 `ask`: `gh release create/edit/delete/upload`, `gh api *releases*`, forced and mirror `git push`, edits to `.claude/settings.json` and `.claude/hooks/`; 27 `deny`: `git checkout`/`git restore` on `docs/STATUS.md` and `docs/plans`, `git reset --hard`, `xargs … git checkout/restore`, the key folder and `*.pem`/`*.key`/`*.p8`, `~/.claude/.credentials.json`; `env` block; `C:\Users\Admin\.claude` dropped from `additionalDirectories`); `.claude/hooks/guard.py` (PreToolUse on Bash, PowerShell and the file tools: refuses writes into the real `%APPDATA%\RYOS` / `%LOCALAPPDATA%\RYOS` in any spelling, alias, wrapper or after a `cd`, starting RYOS (`uv run`, `uvx`, `python -m`, the exes, `start`, `Invoke-Item`) without `APPDATA` pointed elsewhere in the same command, `set APPDATA=` outside `cmd /c`, the key folder or a `*.pem`/`*.key`/`*.p8` file argument (not attribute access such as `item.key`, not git or gh text), `tools/sign_release.py sign/new`, reverting secretary files (also after `cd docs`), and `git stash` / `git clean -f` / `git checkout -f` / `git switch -f` / whole-tree, glob or bare-name discards while they are dirty; asks for wrapped release and forced-push forms; a crash fails open with a message); `.claude/hooks/session_start.py` (branch, uncommitted, secretary edits, CI on HEAD, the plan's next open step); `tools/harness_checks.py version` / `comments` and CI's `harness` job; `tests/test_harness.py` (`TestGuardRefuses`/`Allows`/`Asks`/`SkillCommands`/`Main`, `TestSessionStart`, `TestVersionCheck`, `TestCommentCheck`); BEHAVIOUR § Harness escapes (10-09, 10-13, PR #14); CLAUDE.md § Harness. Both checks pass on `5c76e95..HEAD` and on the 2.3.1 release commits, and fail `92f9eac` (PR #14) and a `Revert "Release …"` that changes the version. Known gap: a scratch `.py` importing `ryos` without redirecting `APPDATA` is not visible on the command line. Needs a human: a session with only the project settings runs one command from each skill without a prompt; the `gh release create` ask seen at the next candidate; the live CI `harness` job green on push; confirm auto-memory still works without `C:\Users\Admin\.claude` in `additionalDirectories` |
| 32 Loop rules | done 2026-10-19: `ryos-implementer` has a stop rule (two fix rounds after the first run, then a "Still red" report, no workarounds; a reviewer's BLOCKERS are one more round counted on their own); `add-ryos-feature` and `fix-ryos-bug` gain "Before you start, and where you stop" (CI on HEAD checked first, a red run's fix comes next; stop at a `**Gate:**` line and say what Vũ does; the loop's stop rules), a second BLOCKERS verdict stops and reports to Vũ, and after `git push` they watch the run with `gh run watch <id> --exit-status`; `docs/PROMPTS.md`'s continue prompt is the one-line STATUS prompt and names no plan; `docs/MCP_CLEAN_TEST.md` committed (title and `--version` line updated to 2.3.1, framed as the manual check against real Claude Desktop and Claude Code) and `docs/PROMPTS.md` points at it; new evals: `fix-ryos-bug` 5, `release-ryos` 4 (failed `release_check`, waits for the version, waits for Vũ's signature, red CI), `ryos-secretary` 4 (no code, no push, no version pick, no claim without evidence). The evals are written, not run. Not changed: the stale Tk-era `add-ryos-feature` evals |
| 33 The plan as a graph | started 2026-10-19: Gate lines, 14–15 Needs and the merge rules added by the secretary; Files lines to do |
| 34 Frozen builds in CI | done 2026-11-05 (`1f52ecb`, then a `frozen.yml` TEMP fix): `.github/workflows/frozen.yml` (`workflow_dispatch` with a `plant` input, nightly 01:23 UTC, `windows-latest`, Python 3.14) builds the four zips with `build_release.py` and runs `release_check.py --ci`; `--ci` runs a test-key refusal on each frozen build's `verify`, then skips the release-key half of `signature` with its reason (copied into the run summary), and ends `CI CHECK PASSED` without writing the pass stamp; `build_release.stamp_for` also never stamps a skipped `signature`; the failure artifact holds the log and `SHA256SUMS.txt`, no zips. `plant=missing-exe` / `mcp-in-windows` plants the fault in `RYOS-windows.zip` after the build so the run fails at `zips`. `session_smoke` runs on windows through `release_check`'s `session_normal` and `session_compact`. UP-33 amended, UP-34 added, header reworded; `test_ryos::TestReleaseStamp::test_a_skipped_signature_never_stamps`. pytest 1610, ruff, mypy green; reviewed READY TO COMMIT. Real `windows-latest` runs: the first failed 6 cases (`session_*`, `self_update_*`) only because the runner's TEMP is `C:\Users\RUNNER~1\...`, a short name those cases compare with its long form, so the workflow now sets TEMP and TMP to `$RUNNER_TEMP`; the rerun passed 28, skipped 2 (`signature`'s release-key half, `launch_visible` one monitor) in about 7 minutes, `CI CHECK PASSED`; `plant=missing-exe` failed at `[FAIL] zips: RYOS-windows.zip: no ryos-cli.exe` and `plant=mcp-in-windows` at `[FAIL] zips: ... the MCP SDK is in the build without AI agents`. Not fixed: `session_smoke` and `swap` treat a path's 8.3 short and long forms as different (found only through the runner; not a plan step). Left for Vũ: the optional sentences in `CLAUDE.md` ("The release gate") and `release-ryos` A1 about the nightly run |
| 35 Tech-debt review of the Qt app | done 2026-10-19: `docs/tech-debt-2026-10-19.md` (11 items scored by (Impact + Risk) × (6 − Effort), the old register's six items accounted for, top three, remediation by step). Top three: split `handle_step_done` (190 lines, was 156) before step 23; extract the card/group menu dispatch from `shell.py` at step 14 and put the `qtui` files steps 16–28 change into `mypy` at step 36; settle the jobs/Activity boundary at step 22's design. Extraction candidates named for steps 14, 15, 18, 22, 23, 24, 26, 28. `tech-debt-2026-09-21.md` marked superseded; links fixed in `README.md`, `docs/README.md`, `docs/PROMPTS.md`. Not changed: the docstring in `ryos/scriptform.py` that cites the old review (no code changes; the old file stays). No code, no tests run |
| 36 Type checks over the window | — |
| 37 Fix the qt-smoke crash on CI | done 2026-10-21: cause was the smoke leaving ~800 widgets and ~130 Python-owned objects alive (`deleteLater` never ran without an event loop), which PySide6 6.12.0 (unpinned in CI) crashed tearing down at exit after PASSED (exit 139); fixed in 895f077 (`close_down` in `tests/qt_smoke.py`, fails if any survive; the job gets faulthandler and unbuffered output); BEHAVIOUR rows added in the same commit. Evidence: CI run 39281059401 on 895f077, `qt-smoke (ubuntu, offscreen)` re-run to attempts 1-10, all 10 green with "RYOS Qt smoke PASSED" in each log (checked per attempt through the jobs API) |
| 38 Claim a step when you start | done 2026-10-19: the three coding skills (`add-ryos-feature`, `fix-ryos-bug`, `release-ryos`) start with "Claim your step before anything else" (a row `in progress` or `started` is held, stop; otherwise set `in progress (YYYY-MM-DD HH:MM)`, commit and push that line alone by path; a session that stops writes why in the row); `session_start.py` `next_open` skips claimed rows and `plan_lines` prints "In progress (claimed by another tab, don't take)" (`is_claimed`, `started` without `skip`); `tests/test_harness.py::TestSessionStart` (one claimed, a `started` row, every open step claimed); `docs/PROMPTS.md` continue prompt says "not already in progress" and has a second-tab prompt; evals: claim in all three skills, `fix-ryos-bug` refuses a claimed step (written, not run). Not changed: the continue prompt quoted in `docs/STATUS.md` (secretary file) |
| 39 A Offer release candidates (P7) | done 2026-10-21: Options > Logging "Offer release candidates (for testing)" (`offer_release_candidates`, off by default); the window and `ryos-cli version --check` / `update` pass it to `updates.fetch_release`; `version --check` no longer has its own fetch (`notifications._fetch_latest_release` deleted); UP-31 added, TW-17, UP-06, CLI-13 updated. Tests: `test_updates::TestReleaseCandidates`, `test_cli` apply and default-fetch cases, `qt_smoke` options row and rc block. Not run: a real rc to rc update from GitHub (steps 12, 29). |
| 40 No publish without a passing release_check | done 2026-11-05 in 723302a (part 2; reviewed READY TO COMMIT after one fix round, `-R` after `release`; pytest 1694, ruff, mypy, qt_smoke green): `guard.py` refuses `gh release create/new/upload`, a publishing `edit` and `gh api` POST/PUT/PATCH to releases, wrapped forms included, unless the stamp names the exact HEAD, `passed` > 0 and the current hashes of `SHA256SUMS.txt` and its `.sig` (a match still asks Vũ); stamp writes refused; the stamp holds `sha256sums_sig`; `test_harness::TestPublishGate/TestStampWrites/TestStampReader/TestGitHead/TestPublishGateMain`, UP-35, UP-33, § Harness escapes, `release-ryos` A4/A5/B5. Not run (needs Vũ): a fresh `build_release.py` plus `release_check` from this checkout and a clean worktree, and a real `gh release create` refused then asked. `.claude/devflow.md` § Release > Stamp still describes the stamp without `sha256sums_sig` (outside the step's Files line; needs a follow-up). Earlier: part 1 done in 299cd5a (reviewed READY TO COMMIT; suite 1598 passed): `zip_portable` writes HEAD's blobs with the commit time (`TestPortableZip`, UP-32); `release_check` refuses another Python up front, clears `dist/release_check.passed` at start and writes it only when every case passed and HEAD and `SHA256SUMS.txt` did not move (`TestReleaseStamp`, `TestReleaseChecksPython`, UP-33); `release-ryos` A3/A4, BEHAVIOUR § Escapes and § Harness escapes (partly in place). Not run: a fresh `build_release.py` plus `release_check` (`--python 3.13`) from this checkout and from a clean worktree. Left: part 2, the `.claude/hooks/guard.py` refusal of `gh release create` without a matching stamp, its `test_harness` cases (`TestPublishGate`, `TestGuardMain`), the SKILL A5/B5 sentence and the final § Harness escapes line; waits for Vũ's approval of the `guard.py` change and his answers to the designer's open questions |
| 41 Maximised-layout hang (#33, #35) | done 2026-11-05: closed as CNR by Vũ, the hang itself not fixed. Before that, partly done 2026-11-04 in a5f5547 (reviewed READY TO COMMIT; pytest 1600, ruff, mypy, qt_smoke, session_smoke green): INFO log of every `run_dialog`, `popup`, card drag and layout switch; defect A (compact rows kept hover previews beside the pane and over a modal: `set_workspace` always reloads, `HoverPreview._show` skips while a modal or popup is up); defect B (a second launch un-maximised a window: `traypolicy.restore_maximized`); `qt_smoke::check_maximised_edit_returns` (49 problems red, 0 green) and `check_preview_never_over_modal`, `test_ryos::TestTrayPolicy`; RC-17/20/35, PL-01/02, TW-06/08/20, § Escapes. **The hang itself is not reproduced and the step stays open:** needs Vũ's dump of the hung RYOS.exe and the extra processes' command lines, then a fix from the log or dump; see Tried. **Closed 2026-11-05 by Vũ: CNR** (cannot reproduce; no dump to come). Defects A and B and the logging stand; a new hang becomes a new step from the new log lines |
| 42 Fix #36 Close all clears running output | done 2026-11-05: `outputpanel.kept_on_close_all` and `OutputPane.sources`/`keep_runs`: with runs going, Close all takes only finished runs' lines out of All (a running run keeps its lines in All, also when its tab was closed earlier); nothing going empties All as before; `test_ryos::TestOutputPanelRules` (four cases), `qt_smoke::check_output_panel` in N, C and maximised (red on the old code: All was `[]`); OP-12, § Escapes. pytest 1621, ruff, mypy, qt_smoke, session_smoke green. Not driven: a pipeline or a schedule through Close all (same `tab_key` path). Left open: OP-15 with a closed-tab running run still loses its All lines when another run starts |
| 43 Fix TW-13 hint links to other groups | done 2026-12-05 in `f14a33f` (stopped tab's work taken over; no fresh design pass): each group page with no match lists the groups that have one (`GroupPage.show_found_in`, `search.match_counts`/`compute_hint`), a click opens that group with the search kept; no ✕ (`compute_hint`'s `dismissed` has no app caller); after review: accent focus edge and pressed state, links follow a tab drag, `search.link_text` used. `qt_smoke::check_search_hint_links` (normal, compact, maximised, select; red on the old code and without `show_found_in`), `TestSearchMatchCounts`, `TestHintWords`; TW-13, TW-14, § Escapes. Second review READY TO COMMIT. pytest 1667 + 1 skipped, ruff, mypy, qt_smoke, launch_smoke, session_smoke green. Step 42's misplaced tests repaired in `b9b6aad`. Not checked: pressed look, gallery themes, native Windows style |
| 44 Fix SM-13 Select All with a search | done (`6492402`, on `develop`, not pushed, no CI run): select mode takes only the rows the search shows, a hidden tick is kept; pytest 1727 + 1 skipped, ruff, mypy, qt_smoke, session_smoke, launch_smoke green; reviewed READY TO COMMIT; models as on the board; needs a human: a try on a real window; follow-ups: rows in a collapsed section are still ticked and acted on, tutorial sentence could read better with no search |
| 45 UI U1 Fusion and the radius | done (`12755d7`): Fusion through `qt_app`, structure corners 6 px; needs a human: hover, focus, dialogs and a real window |
| 46 UI U3 Header, pills, base folder, Quick Run | done (`4759c1e`, on `develop`, not pushed, no CI run): + Script split button, All-first pills, base folder in the status bar, Quick Run from the search box; pytest 1713 + 1 skipped, ruff, mypy, qt_smoke, session_smoke, launch_smoke green; reviewed READY TO COMMIT after one fix round; models as on the board; needs a human: Ctrl+K and hover on a real window; follow-ups: opening Quick Run shifts the list 6 px, a pending suggestion timer can refill a closed bar, step 49's Files line misses the AppHeader README; decided without asking: (1) design stop → design approved as returned; (2) clickable Ctrl+K hint → yes; (3) Enter in search starts Quick Run → no; (4) Ctrl+K where not offered → nothing; (5) Escapes line for the + pill → yes; (6) DESIGN.md DPI and locale → step 49; (7) shorter status message at 480 px → accepted; (8) code commit → yes |
| 47 UI U4 Output summary when folded | done (`6543757`, on `develop`, not pushed, no CI run): folded bar reads Output, runs and failures; two lines for wide fonts at the minimum width; pytest 1720 + 1 skipped, ruff, mypy, qt_smoke, session_smoke, launch_smoke green; reviewed READY TO COMMIT after one fix round; models as on the board; needs a human: a look at the folded bar on a real window; decided without asking: (1) runs counted → runs still in the panel; (2) "0 failed" → left out; (3) failed in error colour → no; (4) overflow at 480 px → measure, then a second line for wide fonts; (5) summary when open → no; (6) code commit → yes |
| 48 UI U5 Script dialog | done (`25f6f90`, on `develop`, not pushed, no CI run): one-column script dialog, preset chips, Advanced fold with a one-line summary, scrolling fields over pinned buttons, wheel no longer changes Group or Interpreter; pytest 1727 + 1 skipped, ruff, mypy, qt_smoke, session_smoke, launch_smoke, real_data_smoke green; reviewed READY TO COMMIT after one fix round (scroll to the missing field; 1 px accent focus border on the Advanced header, Vũ's choice); Tab now leaves the Environment box; built in a separate worktree; models as on the board; needs a human on a real window: wheel over Group, hover, 100% scaling, drag taller and stays on screen, chip double-click and arrows, screen reader; follow-ups: Enter in Parameters also saves the dialog, step 49 also updates `FormControls/README.md` and `docs/tutorial/02-adding-a-script.md` |
| 50 Remove MCP | done (`17d242f`, on `develop`, pushed, CI green): MCP, the `windows-ai` and `agent` builds and "Available to agents" removed, two downloads left; `ryos-cli mcp` and `expose` exit 125; pytest 1687 + 1 skipped, ruff, mypy, qt_smoke, session_smoke, launch_smoke green; reviewed READY TO COMMIT after one fix round; design approved by Vũ, Files line widened to `ryos/dragdrop.py`, `.gitignore` and the recaptured screenshots, five dead allow entries removed from `.claude/settings.json` with Vũ's yes; models as on the board (three parts; the model check's two part mismatches come from the folded-bar fix's implementer call falling between them); needs a human: build the two zips, sign, `release_check.py`; Frozen builds with `plant=mcp-in-windows`; approve the release notes text |
| 49 UI U6 Docs and screenshots | done (`43b2904`, on `develop`, not pushed, no CI run): tutorial pages and all 32 screenshots, README rows, DESIGN.md and the design system match the refreshed UI; skill moved back under `.claude/skills/` with `disable-model-invocation`; Files line widened by Vũ to the component docs and previews, accessibility.md, three README rows and the skill's SKILL.md; pytest 1727 + 1 skipped, ruff, mypy, qt_smoke, build.py --check green; reviewed READY TO COMMIT after one fix round; models as on the board; needs a human: a look at the new screenshots, the design previews were not rendered; follow-ups: README.md:21 "green play button", BEHAVIOUR.md:41 puts the rail on the right, tutorial Help menu lists one entry of five, KindTag and StatusBar docs and other previews partly stale, light patches in the maximised status bar, verify.py cannot run `VAR=x cmd` lines on Windows |
