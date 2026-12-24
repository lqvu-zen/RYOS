# RYOS: project status

Kept by the secretary (`/devflow:manage-project`). **This file is the master.** It holds the current picture only; the history up to 2026-12-15 is in `git show e17273e:docs/STATUS.md`. Coding sessions **read** it but don't edit it: plan progress goes in each plan's own Status table. Last updated 2026-12-24 14:25 (UTC+7).

## Roles

- **Vũ ("Zenitus", maintainer):** decides, merges, picks version numbers, uses each release candidate, runs the manual checks, reviews the behaviour map.
- **Planner:** an Opus session in Claude Code at high effort, for planning only, e.g. turning `docs/plans/release-2.4.0-brief.md` into a plan.
- **Coding sessions:** Claude Code in VS Code running `/devflow:next-step`, `/devflow:add-feature` / `/devflow:fix-bug` with the `devflow:*` agents, and `/devflow-release:release` with its tester for candidates and releases (RYOS's own release skill and agents retired 2026-12-04).
- **Secretary:** keeps this status, the decision log and the open items; checks GitHub issues and the repo; writes plan steps when Vũ decides something. Never writes code; commits only its own doc files and never pushes.

## Working practices

- **Coding sessions:** one fresh conversation per plan step (`Ctrl+Shift+Esc`, *Open in New Tab*), on **Sonnet 5.5, Medium**; **High** for the release test phase and the release. The secretary's tab runs on Sonnet 5.5, Medium too (12-15); planning goes to the `devflow:planner` agent. The agents' models come from the devflow model board (`.claude/devflow.json`), whatever the main thread uses. The prompt to continue, which names no plan file: `/devflow:next-step`, or the long form:
  > Read docs/STATUS.md to find the current plan, then continue with its next open step in Order that is not already in progress. Claim it first, and update the Status table when it's done.

  A second tab beside another uses the "second tab" prompt in `docs/PROMPTS.md`, which names its step.
- **The secretary:** run `/devflow:manage-project` at the start of each working day, so this file catches up with the plans' Status tables and the git log (decided 2026-10-19). Start a fresh secretary conversation when the current one gets long, or after a release.
- **Paste-ready prompts** for every kind of session are in `docs/PROMPTS.md`.
- **Secretary edits to repo files** (`docs/plans/*.md`, `docs/STATUS.md`) may arrive uncommitted. Coding sessions commit them with their next change and never revert them. One edit was reverted on 10-13; step 31 makes that a `deny` rule.

## Releases: only two plans

| Release | What | Plan |
|---|---|---|
| **2.3.1** (✅ published 2026-10-14) | #26, #27, #29, #30, #31 fixes; behaviour map; publisher details; expose a group; Suggest a feature; release test phase | `docs/archive/release-2.3.1.md` |
| **2.4** (in progress, 36 of 50 steps done, closed or dropped) | Fixes OP-15, GR-33, SM-16 · **A** self-update · backlog · **B** failure patterns, time left, stats · **C** run output kept, CLI runs in the window, more pipeline logic · MCP removed (step 50) · **D** secrets, file triggers · steps 31–36: how the team works | `docs/plans/release-2.4.0.md` (steps 1–30 approved 2026-10-14; 31–36 added 2026-10-19) |

## Where we are (2026-12-24)

- **Releases:** v2.3.1 is the latest (2026-10-14). v2.4.0-rc1 is a pre-release (2026-10-21, `6b9d12e`), the first signed one; Vũ's checklist on it is all ticked.
- **`main`:** CI green on `166cb4c`; nightly frozen builds green (last 12-23).
- **`develop`:** 2.4 work now sits on a local `develop` branch, pushed 12-24 (`25b66da`); **its first CI run is red** ([run 51535900460](https://github.com/lqvu-zen/RYOS/actions/runs/51535900460)): only `qt-smoke (ubuntu, offscreen)` failed, the folded output bar is cut off (26 < 48) and its worst-case summary clipped (194 < 209) with normal and compact rows, likely from step 47; pytest, mypy and devflow are green; `.claude/devflow.md` still says commits go straight to `main`.
- **UI steps 46–49** landed 12-24 on `develop`: **46** (`4759c1e`), **47** (`6543757`), **48** (`25f6f90`), **49** (`43b2904`, tutorial skill moved back). **44** (SM-13, `6492402`) landed 12-24: Select All with a search ticks only the rows shown. **50** (remove MCP) is in progress in another tab; then **19** (stats).
- **2.4 up to 12-23:** 30 of 49 steps were done or closed. Landed since 12-15: **18** time left (`d518218`; the retrying-step state not seen) and **45** UI U1, Fusion and 6 px corners (`12755d7`). **33** (the plan as a graph) is still in progress: the refreshed Files lines and lanes, and the two new steps from Vũ's 11-05 answers (split `handle_step_done` before 20; `shell.py` mypy-clean before the lanes), are not in the plan yet, and B and C go parallel only after they land.
- **UI refresh:** U2 landed in `57ed4b7` (PR #37, 12-11); U1 and U3–U6 are 2.4 steps 45–49 (45 done), brief `docs/plans/release-2.4.0-ui-brief.md` (was `ui-refresh.md`). R6–R12 approved as drafted (12-15).
- **Known gaps:** self-update has not yet run rc → rc against real GitHub (step 29); `session_smoke` and `swap` treat a path's 8.3 short and long forms as different; the maximised-layout hang (#33, #35) closed as CNR, with logging in place if it returns.

## v2.4, by step

| Steps | What | State |
|---|---|---|
| 1–18, 31, 32, 34, 35, 37–49 | Fixes, part A self-update, rc1, harness, backlog, frozen CI, failure patterns, time left, UI refresh | ✅ (hashes in the plan's Status table) |
| 33 | The plan as a graph | in progress |
| 50 | Remove MCP, `RYOS-windows-ai.zip` and `RYOS-agent.zip` | in progress (claimed 12-24) |
| 19, 20, 22–24, 36 | B and C; type checks alongside | — (after 50) |
| 21 | Agents read history | dropped with MCP |
| 25–28 | D: secrets, then triggers | — |
| 29, 30 | Test phase (two RC-to-RC updates); release | — |

## Vũ to do

- [ ] Step 44 left a check for you: Select All with a search on a real window.
- [ ] Step 45 left checks for you: hover, focus, the dialogs and a real window under Fusion.
- [ ] **Back up the release key** in a second place, and put its passphrase in a password manager (left over from step 7).
- [ ] Step 31 left checks for you: approve the `ask`/`deny` lists as committed in `96405b6`; confirm a fresh session runs one command from each skill without a prompt; confirm auto-memory still works now that `C:\Users\Admin\.claude` is out of `additionalDirectories`. (The `gh release create` ask is seen at the next candidate.)

## Found by the behaviour map

- **Open, in no plan yet (from step 44, 12-24):** rows in a collapsed section are still ticked, counted and acted on by select mode, though SM-05 had said "on screen".
- **Open, minor (from step 44):** the tutorial's "Select All ticks all that the search shows" reads oddly with no search.
- Fixed: OP-15 (`685d5aa`), GR-33 (`2e9867c`), SM-16 (`2a9c973`), TW-13 (`f14a33f`), SM-13 (`6492402`).

## Open GitHub issues (checked 2026-12-23 22:16; nothing new since 11-05)

| # | Title | Where |
|---|---|---|
| 35 | App stuck in fullscreen (maximised) again; Task Manager shows six RYOS processes (2.4.0-rc1, windows-ai, compact). No steps; the log ends with normal runs, no error. | 2.4 step 41 closed as CNR (11-05); defects A and B fixed in `a5f5547`; issue still open on GitHub |
| 34 | Suggestion: create a script from text only, without a .bat or .ps1 file (2.4.0-rc1) | after 2.4 (12-23); in no plan yet; issue open |
| 33 | App stuck after right-click > Edit on a pipeline in the maximised layout (2.3.1, windows-ai, compact). Log has no error. | 2.4 step 41 closed as CNR (as #35); issue still open on GitHub |
| 32 | Suggestion: check a run's status from MCP (a long pipeline looked hung to Claude); owner adds "anything to show in the RYOS app?" | 2.4 steps 20 (keep run output) and 22 (CLI runs show in the window); the MCP half goes with step 50 |

Issues 29, 30 and 31 closed 2026-10-14 with v2.3.1. #36 closed 2026-11-05 by step 42 (`44b91e0`).

## Parked and dropped

- **Parked: a license.** Revisit if someone wants to contribute or reuse the code, or for code signing.
- **Parked: Windows code signing.** Needs an OSI license first. The cheapest fit is then Certum Open Source in the cloud, about €49 a year.
- **Dropped:** phone notifications, running RYOS from the phone, the `adb` "device plugged in" trigger, and a group-level "always exposed" flag. MCP, with the `windows-ai` and `agent` downloads (2026-12-24, step 50).

## Decision log

- 2026-12-24 14:30: **`develop` is pushed to GitHub** (Vũ): the 2.4 work there had no CI run and was only on one PC. No merge to `main` is decided by this.
- 2026-12-24 14:00: **MCP is dropped in 2.4** (Vũ): not really useful. It is removed before 2.4 ships self-update (step 50, after 44 and before 19), with `RYOS-windows-ai.zip` and `RYOS-agent.zip`; `ryos-cli` stays; step 21 is dropped. This ends the four-zip lineup of 10-08 and the fixed-variant-ID rule for those two.
- 2026-12-23 22:16: **#34 (create a script from text only) goes after 2.4** (Vũ): not part of 2.4's scope; it waits for the next release plan.
- 2026-12-15 14:56: **A minimal model board** (Vũ): designer (features) Sonnet, medium; tester Sonnet, medium; project-manager readers Haiku; brainstorm voices Sonnet, medium; every tab's orchestrator Sonnet, medium (this one included). Unchanged: locator Haiku, implementer Sonnet, medium, and at their floors the diagnosis, escalated implementer, reviewer and planner on Opus, medium. The Opus reviewer is what keeps it effective; a risky step can still take Opus with a `**Model:**` line. The board lives in `.claude/devflow.json`, so a coding tab makes the change.
- 2026-12-15 14:53: **UI refresh decisions R6–R12 approved as drafted** (Vũ): 6 px radius, split `+ Script`, pills All–groups–+, base folder in the status bar, Quick Run from the search box, the folded output summary, the four-field script dialog with Advanced. Clears step 45's Gate.
- 2026-12-15 15:10: **The UI refresh joins 2.4, ahead of the rest** (Vũ): U1 and U3–U6 become steps 45–49, before 44 (SM-13) and every B, C and D step not yet started; `ui-refresh.md` becomes the 2.4 brief `release-2.4.0-ui-brief.md`. 2.4 grows by five steps.
- 2026-12-15 14:45: **Lighter devflow, same checks** (Vũ): (1) STATUS.md keeps only the current picture; history lives in git (`e17273e`); (2) fewer agents on small steps, with the reviewer and the verify commands kept on every step: a change to the devflow plugin, designed in its own session and approved by Vũ before RYOS uses it; (3) the UI refresh runs on that lighter track once its release is decided.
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
