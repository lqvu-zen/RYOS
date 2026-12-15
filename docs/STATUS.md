# RYOS: project status

Kept by the secretary (`/devflow:manage-project` in Claude Code; `/ryos-secretary` retired in `08a42a6`). **This file is the master;** the claude.ai project copy was retired on 2026-10-19. Coding sessions **read** it but don't edit it: plan progress goes in each plan's own Status table. Last updated 2026-12-15 14:35 (UTC+7).

## Roles

- **Vũ ("Zenitus", maintainer):** decides, merges, picks version numbers, uses each release candidate, runs the manual checks, reviews the behaviour map.
- **Planner:** an Opus session in Claude Code at high effort, for planning only, e.g. turning `docs/plans/release-2.4.0-brief.md` into a plan.
- **Coding sessions:** Claude Code in VS Code running `/devflow:next-step`, `/devflow:add-feature` / `/devflow:fix-bug` with the `devflow:*` agents, and `/devflow-release:release` with its tester for candidates and releases (RYOS's own release skill and agents retired 2026-12-04).
- **Secretary:** keeps this status, the decision log and the open items; checks GitHub issues and the repo; writes plan steps when Vũ decides something. Never writes code; commits only its own doc files and never pushes.

## Working practices

- **Coding sessions:** one fresh conversation per plan step (`Ctrl+Shift+Esc`, *Open in New Tab*), on **Sonnet 5.5, Medium**; **High** for the release test phase and the release. Planning sessions run on **Opus 5.5, High**. The agents' models come from the devflow model board (`.claude/devflow.json`), whatever the main thread uses. The prompt to continue, which names no plan file: `/devflow:next-step`, or the long form:
  > Read docs/STATUS.md to find the current plan, then continue with its next open step in Order that is not already in progress. Claim it first, and update the Status table when it's done.

  A second tab beside another uses the "second tab" prompt in `docs/PROMPTS.md`, which names its step.
- **The secretary:** run `/devflow:manage-project` at the start of each working day, so this file catches up with the plans' Status tables and the git log (decided 2026-10-19). Start a fresh secretary conversation when the current one gets long, or after a release.
- **Paste-ready prompts** for every kind of session are in `docs/PROMPTS.md`.
- **Secretary edits to repo files** (`docs/plans/*.md`, `docs/STATUS.md`) may arrive uncommitted. Coding sessions commit them with their next change and never revert them. One edit was reverted on 10-13; step 31 makes that a `deny` rule.

## Releases: only two plans

| Release | What | Plan |
|---|---|---|
| **2.3.1** (✅ published 2026-10-14) | #26, #27, #29, #30, #31 fixes; behaviour map; publisher details; expose a group; Suggest a feature; release test phase | `docs/archive/release-2.3.1.md` |
| **2.4** (in progress, 28 of 44 steps done or closed) | Fixes OP-15, GR-33, SM-16 · **A** self-update · backlog · **B** failure patterns, time left, stats · **C** agents read history and logs, more pipeline logic · **D** secrets, file triggers · steps 31–36: how the team works | `docs/plans/release-2.4.0.md` (steps 1–30 approved 2026-10-14; 31–36 added 2026-10-19) |

## Where we are (2026-12-15)

- **v2.3.1** is the latest release (2026-10-14). **v2.4.0-rc1** is published as a pre-release (2026-10-21 20:38, commit `6b9d12e`): the four zips, `SHA256SUMS.txt` and `SHA256SUMS.txt.sig`, so the first signed release.
- **`main` = `origin/main` at `6b9d12e`** ("Release candidate 2.4.0-rc1", 2026-10-21 20:14), CI green. Up to `afa32f5` (2026-10-19 21:33), Since `2088a68`:
  - `7a125c9` the 2.4 plan written and approved;
  - `685d5aa` **OP-15:** "Clear output between runs" now empties the All tab (step 1);
  - `2e9867c` **GR-33:** a scheduled outside run no longer gets the outside note (step 2);
  - `2a9c973` **SM-16:** select mode and its ticks survive a reload (step 3);
  - `5c76e95`, `0ed73f1` test commands in `.claude/settings.json`; the no-comments code style in `CLAUDE.md`;
  - `e17f452`, `ebd986d`, `fee8d0c` the 2.3.1 plan archived; `release-ryos` archives a finished plan;
  - `754568b` find and download this download's update (step 4);
  - `984e300` download in the background, `version --check` (step 5);
  - `8cbebd7` Ed25519 signature check, `ryos-cli verify`, the signing tool (step 6);
  - `9620466` **Vũ made the release key** (step 7);
  - `e853e87` the release key embedded, signing in the release process, `release_check` signature case (step 8);
  - `a6deea9` apply and roll back an update (step 9);
  - `ef7600d` Restart to update, roll back, edge cases, `ryos-cli update` (step 10).
- `d900395` **self-update cases in `release_check`** over each frozen download; tutorial page 15 "Updating", README, release-notes line (step 11). It landed before 31 and 32, which the Order puts first. `signature` and `build_commit` fail until step 12 (no `.sig`, dirty tree).
- `96405b6` **the harness** (step 31): `ask` for release commands and forced pushes, `deny` for reverting STATUS/plans and for the key, `guard.py` and `session_start.py` hooks, `env` block, 89 stable allow rules, CI `harness` job (version bump, new comments). CI all green on `96405b6`, `harness` job included.
- `afa32f5` **loop rules** (step 32): the implementer stops after two fix rounds; skills check CI first and watch it after a push; one continue prompt; `docs/MCP_CLEAN_TEST.md` committed; new skill evals (written, not run).
- **CI is red on `afa32f5`: a recurring crash, not flaky noise.** `qt-smoke (ubuntu, offscreen)` exits 139 (segfault) right after its last check (`check_ampersands_show`, the last line before the summary), so at the end of the run or at exit. It has done this in 10 of the last ~20 runs since 2026-10-13 (`d900395`, `e853e87`, `a6deea9`, `754568b` among them), always at the same point; Windows and the unit tests pass. Under step 32's rule a coding session now fixes red CI first. Now **step 37** (Vũ, 22:05).
- `de6108a` **tech-debt review of the Qt app** (step 35): `docs/tech-debt-2026-10-19.md`, 11 items; top three: split `handle_step_done` before step 23, extract the card/group menu dispatch from `shell.py` at step 14, settle the jobs/Activity boundary at step 22. The 09-21 review is marked superseded.
- `e39e71a` **claim a step when you start** (step 38): the coding skills mark their Status row `in progress` and push it first, and stop on a claimed step; the session-start hook skips claimed steps and lists them; a second-tab prompt in `docs/PROMPTS.md`. CI green on `e39e71a`, but qt-smoke still fails about half the time, so one green run doesn't prove 37 fixed.
- `895f077` **the qt-smoke crash fixed** (step 37): the smoke left ~800 widgets and ~130 Python-owned objects alive, and the unpinned PySide6 6.12.0 crashed tearing them down at exit. `qt_smoke::close_down` deletes them and fails if any survive. **Proven:** 10 of 10 green qt-smoke attempts on `895f077` with "PASSED" in each log (row closed in `0dfb024`).
- `7b74e98` **Offer release candidates** (step 39, P7): Options > Logging, off by default; the window, `ryos-cli version --check` and `update` all follow it; `version --check` now uses the same fetch as the window (`notifications._fetch_latest_release` removed); UP-31, TW-17, UP-06, CLI-13. Not run: a real rc → rc update from GitHub (steps 12, 29).
- **In progress:** step 33 here: `ryos-planner`'s draft (Files lines, lanes cut by files, 8 questions) is back, Vũ answering.
- **Step 12 in progress** (claimed 20:13): rc1 built, signed, published. **`ryos-tester`: PASS** on the update flow (verify with the real key on the three frozen zips, `version --check`, `update` rc1 → rc2 and rc1 → final and `--rollback` from a local signed source, the option off and on, the window's update flows from source in all three layouts; the built `RYOS.exe` was only started, not driven through a real update). **`release_check`:** no run before the 20:38 publish is on record; the "PASSED (29/0/0)" in `3001f46` was never a recorded run (row corrected in `5f9f1a4`). Run after the publish at `053d8b9`: 28/1, `build_commit` failing only because HEAD was past the build. Re-run from a worktree at `6b9d12e` against the published zips (`baf0245`): 28/1 again; `build_commit`, `zips`, `signature` and the three `self_update_*` pass; the one failure is `portable`: its `ryos/` was zipped from the dev tree with mixed line endings (57 files CRLF, 29 LF) and doesn't byte-match the worktree's checkout, though every file is equal once CRLF is normalised. The worktree also needs Python 3.13 (3.14 fails the `self_update_*` cases). **Harness escape** logged in BEHAVIOUR (`baf0245`) with a proposed guard, **approved by Vũ as step 40**: `release_check` writes a pass stamp (HEAD, `SHA256SUMS.txt` hash, case count) and `guard.py` refuses `gh release create` without a stamp matching both. **Waiting on Vũ's checklist** (10 items in the step 12 row: Claude Desktop and Claude Code over MCP, `real_data_smoke` on real data and a backup, real data after the upgrade, SmartScreen and hash from a fresh download, Properties > Details, a real Restart to update and Roll back, the rc channel against real GitHub once rc2 exists, select mode at real DPI, antivirus during the swap, portable `run.bat` / `install_uv.bat`).
- `299cd5a` **step 40 part 1:** the portable zip is written from the commit's own files and time, so it's reproducible (UP-32); `release_check` refuses any Python but 3.13 up front, and writes its pass stamp `dist/release_check.passed` only when every case passed and HEAD and `SHA256SUMS.txt` didn't move (UP-33); `release-ryos` A3/A4 and BEHAVIOUR escapes updated. Reviewed READY TO COMMIT, suite 1598 passed, CI green. Not run: a fresh build plus `release_check` from this checkout and from a clean worktree.
- `c2c39e0` **frozen builds refuse any Python but 3.13:** `setup_cxfreeze.py` and `build_release.py` stop with a message naming `uv run --python 3.13`; `uv run ryos` and the 3.10 CI leg unchanged; build commands in CLAUDE.md, README, CONTRIBUTING and `build_cxfreeze.bat` updated. Not a plan step. CI green.
- **Step 40 part 2 waits for Vũ (Gate):** the `guard.py` refusal of `gh release create` without a matching stamp, its `test_harness` cases, the `release-ryos` A5/B5 sentence and the final § Harness escapes line. Needs Vũ's approval of the `guard.py` change and his answers to the designer's open questions (in the coding tab).
- `5a0512c` **frozen builds use Python 3.14, not 3.13** (10-21 22:38): `BUILD_PYTHON = (3, 14)` in `ryos/buildinfo.py`; build commands, CI matrix (3.10 and 3.14) and `release-ryos` follow. A throwaway-worktree build on 3.14.5 passed every `release_check` case but `build_commit` and `signature`, including the three `self_update_*` cases once recorded failing on 3.14. Not a plan step; it reverses the 3.13 pin of `c2c39e0` and step 40 part 1 (no decision logged). Not run: the signed release path on 3.14, due at the next candidate.
- `510d27e` **devflow adopted** (11-03 19:24): `.claude/devflow.md` profile, `.claude/devflow.json` guard config, `docs/DESIGN.md`, `tools/devflow_checks.py` with a CI job, an `ask` rule for editing the guard config. The `ryos-*` skills, agents, hooks and `harness_checks.py` stay until devflow is proven; retiring them is a separate commit. CI green on `510d27e`.
- `a5f5547` **step 41, partly done** (11-04; `c5216ee` records it; reviewed READY TO COMMIT, pytest 1600, ruff, mypy, qt_smoke, session_smoke green): INFO log of every `run_dialog`, `popup`, card drag and layout switch; **defect A** fixed (compact rows kept hover previews beside the pane and over a modal editor); **defect B** fixed (a second launch un-maximised a window that was never hidden to the tray); `qt_smoke::check_maximised_edit_returns` was red with 49 problems, now 0; `check_preview_never_over_modal`, `TestTrayPolicy`. **The hang itself did not reproduce, so the step stays open.** The hung window in the attached logs and screenshot is idle (0% CPU, not "Not responding"), so likely a modal or grab Vũ can't see; the six processes in #35 are most likely `ryos-cli.exe mcp` servers, not launches. **Closed 11-05 by Vũ as CNR** (cannot reproduce; no dump to come).
- **Three new issues, all from Vũ** (see Open GitHub issues): #33 and #35 the window hangs in the maximised layout (2.3.1 and rc1), #34 a script typed as text.
- `e040990` **backlog without a window** (step 13): tests for GR-24, PL-16, ST-13, TW-16, CLI-05 and a `release_check` `publisher` case (TW-27). No bug found.
- `3c0e0a5` **backlog: pane, dialogs, menus** (step 14): smoke checks for FV-13, SC-14, RC-35, QR-13, TW-15, OP-21, OP-05, IE-05; `qt_smoke` no longer leaks Quick Run index files into the real data folder. **Found a bug, TW-13:** the hint's links to other groups have been missing from the Qt window since v2.0.0 (`search.compute_hint` has no caller).
- `1f52ecb`, `ecdc290` **frozen builds in CI** (step 34): `.github/workflows/frozen.yml` (on demand and nightly, `windows-latest`) builds the four zips and runs `release_check.py --ci`; 28 passed, 2 skipped on the runner; both planted faults fail at `zips`. The nightly run of 11-05 was green. Not fixed: `session_smoke` and `swap` treat a path's 8.3 short and long forms as different.
- `2d9175e`, `73a61e1` **backlog: every row surface** (step 15): real clicks, menus, select mode, keyboard and drag on compact rows, chips, the maximised list and the pane. **Found a bug, SM-13:** with a search active, Select All ticks the hidden rows and Run selected / Delete selected act on them (`qt_smoke` KNOWN_BUGS). Open question: a chip has no star button while FV-05 says "the star".
- **CI went red on `73a61e1`** (qt-smoke); step 16 was claimed and released unstarted (`f8af45e`, `b6fe5d1`). `bb1c11b` fixes it in `tests/qt_smoke.py` (the Quick Run cap check scanned its own `qr.db` on ubuntu; the chatty-pipeline turn limit raised to 1 s). **CI on `bb1c11b` still running** at 20:05; not proven green yet.
- `dcd5309` **step 12: Vũ's checklist all ticked** (11-05, on Vũ's word). Every item of the rc1 checklist is done; the row isn't marked done yet.
- **New issue #36** (Vũ, rc1, compact): Close all deletes the output of running runs. Proposed as a fix-bug step (see Open GitHub issues).
- `e33f2c8` **red qt-smoke fixed** (11-05 20:15): a quitting window stops its Activity timer; two checks close their windows for real. Later nightly frozen-build runs green through 12-04.
- `44b91e0` **#36 fixed** (step 42, 11-05 21:25): Close all keeps a running run's output in the All tab; OP-12, § Escapes. Issue #36 closed.
- `49cd2ad` **failure patterns, rules and outcome** (step 16, 11-05 21:37): schema v11, footer, History, CLI, MCP `get_run` say why; the editor is step 17.
- `723302a` **step 40 done** (part 2, 11-05 22:00): `guard.py` refuses a publish without a stamp matching HEAD, `SHA256SUMS.txt` and its `.sig`. Not run: a real `gh release create` refused then asked.
- `53fba41` **step 43 (TW-13) claimed 11-05 21:54, never finished:** its work sits uncommitted in the tree, last touched 11-05 22:04 (`search.py`, `qtui/sections.py`, `qtui/shell.py`, `qtui/stylesheet.py`, `BEHAVIOUR.md`, `qt_smoke.py`, `test_ryos.py`; +290 −29). Waits for Vũ: resume or discard.
- `08a42a6` **devflow adopted for real** (12-04 22:49): profile and config refreshed, `docs/architecture/`, CI's `harness` job replaced by the devflow job; `add-ryos-feature`, `fix-ryos-bug`, `ryos-secretary`, four `ryos-*` agents, `session_start.py`, `harness_checks.py` retired; `release-ryos`, `ryos-tester`, `ryos-reviewer` and RYOS's `guard.py` kept until 2.4.0 ships. CI on it running at 23:00.
- **Not yet in the plan from the 11-05 step 33 answers:** the planner's refreshed Files lines and lanes, and the two new steps (split `handle_step_done` before 20; `shell.py` mypy-clean before the lanes). Step 33 stays open until they land.
- `a92f261`, `569bf43` **steps 41 and 12 rows marked done** (12-05). `4eea44e`: the open 2.4 steps name `/devflow:add-feature`.
- `f14a33f` **TW-13 fixed** (step 43, 12-05; the stopped tab's uncommitted work taken over, no fresh design pass): a group page with no match lists the groups that have one; `b9b6aad` moves step 42's close-all tests back into `TestOutputPanelRules`.
- `74a085e` **failure patterns: editor and highlights** (step 17, 12-05 12:01, CI green): the script dialog's patterns box and common-set tick, the CLI, matched lines highlighted.
- `57ed4b7` **UI refresh U2 merged** (PR #37, 12-11 13:41, branch `ui-refresh`; not a 2.4 step): full rows lead with a kind tile, the outcome sits in a fixed-width slot, Run is an outlined circle until hovered or focused (RC-37, `qt_smoke::check_quiet_run_and_kind_tile`). It also adds **`docs/plans/ui-refresh.md`**, a third plan, marked "not yet approved", whose own draft assumed it would land **after** 2.4.0 is promoted; its Status table still says U2 waits for Vũ's yes. **Waits for Vũ:** which release the UI refresh belongs to (see Releases: only two plans).
- **Next:** step 44 (SM-13, the last of 42 → 43 → 44, before the B and C lanes); step 33's refresh before the lanes go parallel; then 18.
- **Self-update is untested for real:** steps 4–10 each note "not run against real GitHub or a frozen build". Steps 11 and 12 are the first real tests.

## v2.4, by step

| Steps | What | State |
|---|---|---|
| 1–3 | OP-15, GR-33, SM-16 | ✅ `685d5aa`, `2e9867c`, `2a9c973` |
| 4–10 | A: find, download, verify, apply, roll back, Restart to update | ✅ `754568b` … `ef7600d` |
| 11 | A in `release_check`, docs | ✅ `d900395` |
| 31 | Harness | ✅ `96405b6` |
| 32 | Loop rules | ✅ `afa32f5` |
| 37 | Fix the qt-smoke crash on CI | ✅ `895f077` (10/10 green) |
| 33 | The plan as a graph | in progress: planner's draft back; Vũ's questions open |
| 35 | Tech-debt review of the Qt app | ✅ `de6108a` |
| 38 | Claim a step when you start | ✅ `e39e71a` |
| 39 | Offer release candidates (P7) | ✅ `7b74e98` |
| 12 | The early candidate (Vũ's gate) | rc1 published (`6b9d12e`), tester PASS, Vũ's checklist all ticked (`dcd5309`); done, row closed 2026-12-05 |
| 40 | No publish without a passing release_check; portable zip | ✅ `299cd5a`, `723302a` |
| 41 | Fix the maximised-layout hang (#33, #35) | closed as CNR (Vũ, 11-05): defects A and B and logging in `a5f5547`; the hang never reproduced |
| — | Python 3.14 for frozen builds; devflow adopted | ✅ `5a0512c`, `510d27e` (not plan steps) |
| 42–44 | Fix #36, TW-13, SM-13 (one tab, in order) | 42 ✅ `44b91e0`; 43 ✅ `f14a33f`; 44 — |
| 13–15 | Backlog | ✅ `e040990`, `3c0e0a5`, `2d9175e`; found TW-13 and SM-13 bugs |
| 34 | Frozen builds in CI | ✅ `1f52ecb`, `ecdc290` (nightly green) |
| — | Red CI on `73a61e1` | fixed `bb1c11b`, `e33f2c8` |
| 16–24, 36 | B and C (lanes decided at step 33); type checks alongside | 16 ✅ `49cd2ad`; 17 ✅ `74a085e`; rest — |
| — | UI refresh U2 (PR #37), outside the plans | merged `57ed4b7`; its plan `ui-refresh.md` not approved, release not decided |
| — | devflow adopted, RYOS's own skills retired | ✅ `08a42a6` (not a plan step) |
| 25–28 | D: secrets, then triggers | — |
| 29, 30 | Test phase (with two RC-to-RC updates); release | — |

## Vũ to do

- [ ] **Back up the release key** in a second place, and put its passphrase in a password manager (left over from step 7).
- [ ] Step 31 left checks for you: approve the `ask`/`deny` lists as committed in `96405b6`; confirm a fresh session runs one command from each skill without a prompt; confirm auto-memory still works now that `C:\Users\Admin\.claude` is out of `additionalDirectories`. (The `gh release create` ask is seen at the next candidate.)

## Secretary skill and planner agent

Since `08a42a6` (2026-12-04): devflow's `/devflow:manage-project` and `devflow:planner`; the `ryos-secretary` skill and `ryos-planner` agent (in place since `2e15204`) are retired. `docs/STATUS.md` in the repo is the master.

## Found by the behaviour map

- **OP-15:** "Clear output between runs" did nothing → fixed, 2.4 step 1 (`685d5aa`).
- **GR-33:** a scheduled run outside its group's base folder got the outside-folder note → fixed, 2.4 step 2 (`2e9867c`).
- **SM-16:** starring, or maximising with full rows, left select mode → fixed, 2.4 step 3 (`2a9c973`).
- **TW-13:** the no-match hint's links to other groups are missing from the Qt window since v2.0.0 → found at 2.4 step 14 (`3c0e0a5`), fixed at step 43 (`f14a33f`).
- **SM-13:** with a search active, Select All ticks the hidden rows and Run/Delete selected act on them → found at 2.4 step 15 (`2d9175e`), step 44.

## Open GitHub issues (checked 2026-12-15 14:35; nothing new since 11-05)

| # | Title | Where |
|---|---|---|
| 35 | App stuck in fullscreen (maximised) again; Task Manager shows six RYOS processes (2.4.0-rc1, windows-ai, compact). No steps; the log ends with normal runs, no error. | 2.4 step 41 closed as CNR (11-05); defects A and B fixed in `a5f5547`; issue still open on GitHub |
| 34 | Suggestion: create a script from text only, without a .bat or .ps1 file (2.4.0-rc1) | not decided; waits for Vũ (2.4 or later) |
| 33 | App stuck after right-click > Edit on a pipeline in the maximised layout (2.3.1, windows-ai, compact). Log has no error. | 2.4 step 41 closed as CNR (as #35); issue still open on GitHub |
| 32 | Suggestion: check a run's status from MCP (a long pipeline looked hung to Claude); owner adds "anything to show in the RYOS app?" | 2.4 steps 20 (keep run output), 21 (agents read history, progress) and 22 (CLI and agent runs show in the window) |

Issues 29, 30 and 31 closed 2026-10-14 with v2.3.1. #36 closed 2026-11-05 by step 42 (`44b91e0`).

## User feedback

- 2026-10-13: "Are you creating a design document? I keep seeing situations where working on A ends up breaking B." The answer is the behaviour map (step 13 ✅), plus the tester agent and the release check (step 15).

## Improvement plan (2026-10-19)

Vũ asked whether "prompts → agents → loops → graphs → harness" applies to RYOS. The review found the code and checks strong, and the rules around the agents weak. It is written up as the Claude Doc "RYOS improvement plan" (https://claude.ai/code/artifact/5bd1159f-9295-46b4-914d-d637c521a40a), and every recommendation was approved. In short:

- **Harness (31):** `ask` for release commands, `deny` for reverting secretary edits and for the key, hooks guarding the real data folder, an `env` block, a pruned allow list, CI checks for `__version__` and new comments.
- **Loops (32):** two fix rounds then stop, CI checked before and after each step, one continue prompt, more skill evals.
- **Graphs (33):** Gate lines, Files lines, the 14–15 Needs, and merge rules for parallel lanes.
- **Code health (34–36):** frozen builds in CI, a tech-debt review of the Qt app, type checks over `qtui`; step 29 proves two RC-to-RC updates.

## Next: v2.4

Steps 31 and 32, then part A's last two steps (11, 12). The early candidate (12) is the last manual install; every later candidate reaches Vũ through self-update. Then the backlog, B and C, D, and the test phase.

## Parked and dropped

- **Parked: a license.** Revisit if someone wants to contribute or reuse the code, or for code signing.
- **Parked: Windows code signing.** Needs an OSI license first. The cheapest fit is then Certum Open Source in the cloud, about €49 a year.
- **Dropped:** phone notifications, running RYOS from the phone, the `adb` "device plugged in" trigger, and a group-level "always exposed" flag.

## v2.3.0 lineup (released, frozen)

| Artifact | Variant ID | Contents |
|---|---|---|
| `RYOS-windows.zip` | `windows` | `RYOS.exe` + `ryos-cli.exe`, **no** MCP |
| `RYOS-windows-ai.zip` | `windows-ai` | `RYOS.exe` + `ryos-cli.exe` with MCP |
| `RYOS-agent.zip` | `agent` | `ryos-cli.exe` with MCP only, no window |
| `RYOS-portable.zip` | `portable` | Source + `uv`; MCP stays an optional extra |

## Test log: MCP builds (2026-10-09, Vũ's PC)

All checks passed: `windows-ai` MCP with no Python or `uv` on `PATH`; Claude Desktop and Claude Code list, run, poll and stop; history shows agent runs; `windows` refuses MCP with 125. One incident: a PowerShell `set APPDATA=...` doesn't set the environment, so test scripts landed in the real data (they were removed), and the real data was upgraded to schema v10.

## Decision log

- 2026-12-04 23:20: **RYOS's own `release-ryos`, `ryos-tester`, `ryos-reviewer` and `review-ryos-ui` are removed now, not after 2.4.0 ships** (Vũ; changes the keep-until-2.4.0 part of `08a42a6`). `devflow-release` and `devflow-ui` are installed and take over: step 30 and later candidates run `/devflow-release:release` from `.claude/devflow.md` § Release. `review-ryos-ui`'s Qt measuring script stays as `.claude/skills/run-ryos/scripts/audit.py`. RYOS's `guard.py` stays (UP-35). The project's unused global plugins (cloudflare, cowork-plugin-management) are already off in Claude Code but still synced from claude.ai: Vũ turns them off there.
- 2026-11-05 20:30: **Step 40 part 2 approved** (Vũ, the secretary's recommendations): the `guard.py` publish gate; `ask` with a matching stamp; `gh api` POST to releases and `gh release upload --clobber` gated too; writes to the stamp file denied; the stamp holds the `.sig` hash too; no ancestor stamps. The `.python-version` question is overtaken by `5a0512c`.
- 2026-11-05 20:30: **Step 33 answered** (Vũ, the secretary's recommendations): "files don't overlap" means no shared function (shared lists such as the Status table allowed); **B and C run in parallel** as the planner's four pairs (16/18, 17/19, 23/21, 24/22) in two lanes, at most two at once, after the planner refreshes the Files lines against today's code; splitting `handle_step_done` becomes its own step before 20 (engine lane); `shell.py` made mypy-clean once, as its own step before the lanes, with step 36's CI change; the menu-dispatch extraction lands at 26; step 18's designer settles the jobs/Activity boundary. Questions 3 and 4 (20 beside the backlog, 38 beside 37) are overtaken.
- 2026-11-05 20:30: **#36, TW-13 and SM-13 join 2.4 as `/devflow:fix-bug` steps, ahead of step 16** (the secretary's recommendation): Close all clearing running output, the missing group links in the no-match hint, Select All ticking rows a search hides.
- 2026-11-05 20:15: **Step 41 (the maximised-layout hang, #33 and #35) closed as CNR** (cannot reproduce; Vũ will send no dump). Defects A and B and the dialog/popup/drag logging from `a5f5547` stay; if the window hangs again, the new log lines start a new step.
- 2026-11-03 19:40: **#33 and #35 (the window hangs in the maximised layout) become 2.4 step 41, one `/devflow:fix-bug` step, next in Order** before step 40 part 2 and the backlog (the secretary's recommendation, taken by Vũ). It escaped v2.3.1, so it adds its § Escapes line and check. #34 not decided yet.
- 2026-10-21 22:10: **The rc1 publish-without-check escape becomes 2.4 step 40, before any later candidate** (the secretary's recommendation, taken by Vũ): a `release_check` pass stamp that `guard.py` requires for `gh release create`, plus the portable zip's line-ending mismatch and the Python 3.13 need. Vũ approves the `guard.py` change. `/fix-ryos-bug`, Opus.
- 2026-10-21 (before 20:13): **The early candidate is 2.4.0-rc1** (Vũ named it); published as a pre-release at 20:38.
- 2026-10-21: **P7 "Offer release candidates" becomes 2.4 step 39,** after 11 and before 12 (the secretary's recommendation, taken by Vũ). Steps 12 and 29 now need it. `/add-ryos-feature`, Sonnet Medium.
- 2026-10-19 23:00: **A coding session claims its step when it starts** (2.4 step 38, after 37, before 12): it marks the Status row `in progress` and pushes that alone; the continue prompt and the session-start hook skip claimed steps; a session that stops writes why. `/add-ryos-feature`.
- 2026-10-19 22:40: **Work runs in parallel where the files don't collide:** step 35 (docs only) starts now beside 37, earlier than the Order's "beside the backlog"; 33 continues in the secretary session. A tab working beside another names its step instead of using the continue prompt, and commits only its own files.
- 2026-10-19 22:05: **The CI qt-smoke crash becomes 2.4 step 37, done next,** before step 12, so CI is a trustworthy gate for the early candidate. `/fix-ryos-bug`.
- 2026-10-19 14:07: **The improvement plan is approved as drafted** (all recommendations):
  - steps 31–36 join the 2.4 plan; 31 and 32 come before step 11, 33 runs alongside;
  - release commands are `ask`, for every session;
  - B and C run in parallel only where step 33's Files lines don't overlap; Vũ decides at step 33;
  - steps that change rows, the pane or the Running list need 14 and 15 (16, 17, 18, 19, 22, 23, 26 and 28);
  - frozen-build CI: the step 34 designer proposes how to handle the signature case; `release_check` on Vũ's PC stays the gate;
  - STATUS stays current through a daily `/ryos-secretary` run; no scheduled task writes to the repo;
  - `MCP_CLEAN_TEST.md` moves into `docs/` as the manual check against real Claude clients (staged by the secretary, committed with step 32);
  - the product scope of 2.4 is unchanged;
  - the claude.ai project copies of STATUS and PROMPTS are deleted; `docs/STATUS.md` is the only master.
- 2026-10-14 21:45: **A finished plan and its brief are archived to `docs/archive/` once the release is published, not before.** The Status table is the live record until then; nothing is deleted. The `release-2.3.1.md` archive is a prompt for a coding session (the secretary doesn't move files outside `docs/plans/`); the 2.4 archive is now in step 30's "Done when".
- 2026-10-14 20:50: **The 2.4 plan is approved as drafted** (`docs/plans/release-2.4.0.md`, 30 steps). Vũ accepted every planner recommendation:
  - the C2 on-failure step is dropped, because it has existed since v1.11.0;
  - OP-15, GR-33 and SM-16 are 2.4 steps 1–3, not a 2.3.2;
  - #32 gets stored run output, richer `get_run`, and CLI and agent runs shown read-only in the window;
  - Ed25519 is pure Python in every download;
  - the helper is the new build's `ryos-cli.exe apply-update`;
  - Vũ signs each candidate himself, with an extra `SHA256SUMS.txt.sig` asset;
  - an "Offer release candidates" option, and an early candidate after part A;
  - file triggers drop "run another";
  - agents never pass free text to pipeline parameters;
  - exports carry secret names, never values.
- 2026-10-14 19:45: **No minimum time on a release candidate.** The 24 h of use is dropped for every release, not only waived for 2.3.1: an RC is promoted once `release_check` passes, `ryos-tester` passes and Vũ has ticked his checklist. The RC pre-release, the tester and the checklist stay. `release-ryos`, `ryos-reviewer` and `ryos-secretary` still say 24 h and need a coding session to change them.
- 2026-10-13 21:21: **The secretary and planner become repo assets:** the `ryos-secretary` skill (talks to Vũ, keeps STATUS and the plans, commits only its own doc files, never pushes or writes code) and the `ryos-planner` agent (read-only, Opus at high effort, returns drafts and open questions).
- 2026-10-13 21:15: **STATUS is mirrored into the repo as `docs/STATUS.md`** (the repo is public). The claude.ai project copy stays the master. *(Superseded: the repo copy became the master with `2e15204`, and the project copy was retired on 2026-10-19.)*
- 2026-10-13 21:06: **Coding sessions run on Sonnet 5.5 at Medium,** with High for steps 15 and 6, and Opus 5.5 at High for planning. One fresh conversation per plan step.
- 2026-10-13 20:04: **Docs cleanup:** superseded docs removed, finished plans archived, links fixed (done: `d7ca83a`, `df179db`).
- 2026-10-13 19:48: **A release test phase, from 2.3.1 on (step 15).**
  - `release_check.py` is a hard gate.
  - Releases go out first as `vX.Y.Z-rcN` pre-releases. `ryos-tester` drives the built app, and Vũ uses the RC for at least a day. Then the same commit is promoted. *(The one-day minimum was dropped on 2026-10-14, see above.)*
  - A pre-release compares as older than its final.
  - Every escaped bug adds its check.
- 2026-10-13 19:44: **"Suggest a feature…" next to "Report a bug…"** (step 14).
- 2026-10-13 19:43: **Behaviour map in 2.3.1 (step 13).**
- 2026-10-13 19:28–19:30: **All plans shipped to the team.** #29, #30 and #31 go into 2.3.1.
- 2026-10-13 16:42: **Expose a group = tick what's in the group now;** refresh = run the same command again. CLI and window only, never MCP.
- 2026-10-13 11:54: **All new features go into 2.4,** with self-update. **No more release plans** beyond 2.3.1 and 2.4.
- 2026-10-13 11:51: **Phone features dropped.**
- 2026-10-13 11:44: **Publisher details:** Company "Zenitus (Lê Quang Vũ)", Copyright "© 2026 Lê Quang Vũ (Zenitus)".
- 2026-10-13 11:40: **No license for now**, so **no code signing in 2.4**.
- 2026-10-13 10:32: **Keep v2.3.0 published.**
- 2026-10-13: **Self-update is staged and still zip-based.** It asks before applying, keeps one `.previous` folder for rollback, and the install path never changes.
- 2026-10-08: The four-zip lineup, the no-AI build, the release review gate, the agent team, the A3 "compatible from" guard, and a single portable zip.
