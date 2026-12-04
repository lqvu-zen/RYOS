from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUARD_PATH = ROOT / ".claude" / "hooks" / "guard.py"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


guard = _load("ryos_harness_guard", GUARD_PATH)
build_release = _load("ryos_harness_build_release", ROOT / "build_release.py")

ENV = {
    "APPDATA": r"C:\Users\Tester\AppData\Roaming",
    "LOCALAPPDATA": r"C:\Users\Tester\AppData\Local",
    "USERPROFILE": r"C:\Users\Tester",
}
SCRATCH = r"C:\Users\Tester\AppData\Local\Temp\claude\proj\session\scratchpad"


def clean() -> list[str]:
    return []


def dirty() -> list[str]:
    return ["docs/STATUS.md", "docs/plans/release-2.4.0.md"]


def verdict(command: str, tool: str = "Bash", secretary=clean):
    return guard.decide(tool, {"command": command}, ENV, secretary)


def file_verdict(path: str, tool: str = "Write"):
    key = "notebook_path" if tool == "NotebookEdit" else "file_path"
    return guard.decide(tool, {key: path, "content": "x"}, ENV, clean)


class TestGuardRefuses(unittest.TestCase):
    def assertRefused(self, command: str, tool: str = "Bash", secretary=clean) -> str:
        result = verdict(command, tool, secretary)
        self.assertEqual(result.kind, "deny", f"{tool}: {command!r} was {result}")
        self.assertTrue(result.reason)
        return result.reason

    def test_writes_into_the_real_data_folder(self):
        self.assertRefused('echo x > "$APPDATA/RYOS/settings.json"')
        self.assertRefused(r"Remove-Item -Recurse $env:APPDATA\RYOS", "PowerShell")
        self.assertRefused("rm -rf /c/Users/Tester/AppData/Roaming/RYOS/logs")
        self.assertRefused('$p = "$env:APPDATA\\RYOS"; Remove-Item $p', "PowerShell")
        self.assertRefused(r'sqlite3 %APPDATA%\RYOS\scripts.db "delete from scripts"')
        self.assertRefused(r'sqlite3 %APPDATA%\RYOS\scripts.db "delete from scripts"', "PowerShell")
        self.assertRefused("cp x.db ~/AppData/Roaming/RYOS/")
        self.assertRefused(
            "uv run python -c \"open(r'C:\\Users\\Tester\\AppData\\Roaming\\RYOS\\x','w')\"")

    def test_the_local_data_folder_counts_as_real_data(self):
        self.assertRefused(r"Remove-Item -Recurse $env:LOCALAPPDATA\RYOS\updates", "PowerShell")
        self.assertRefused("rm -rf ~/AppData/Local/RYOS/updates")

    def test_a_read_feeding_a_write(self):
        self.assertRefused(r"Get-ChildItem $env:APPDATA\RYOS | Remove-Item", "PowerShell")
        self.assertRefused("ls /c/Users/Tester/AppData/Roaming/RYOS | xargs rm")

    def test_a_wrapped_write(self):
        self.assertRefused('powershell -Command "Remove-Item -Recurse $env:APPDATA\\RYOS"')
        self.assertRefused(r'cmd /c "del /q %APPDATA%\RYOS\scripts.db"')
        self.assertRefused('bash -c "rm -rf $APPDATA/RYOS"')
        self.assertRefused('echo $(rm -rf "$APPDATA/RYOS")')

    def test_a_heredoc_script_naming_the_real_folder(self):
        self.assertRefused("uv run python - <<'EOF'\n"
                           "open(r'C:\\Users\\Tester\\AppData\\Roaming\\RYOS\\x', 'w')\nEOF")

    def test_write_tools_into_the_real_folder(self):
        for tool in ("Write", "Edit", "MultiEdit"):
            result = file_verdict(r"C:\Users\Tester\AppData\Roaming\RYOS\settings.json", tool)
            self.assertEqual(result.kind, "deny", tool)
        self.assertEqual(file_verdict("/c/Users/Tester/AppData/Local/RYOS/x.ipynb",
                                      "NotebookEdit").kind, "deny")

    def test_starting_ryos_without_a_throwaway_appdata(self):
        self.assertRefused("uv run ryos list")
        self.assertRefused("uv run --extra mcp ryos mcp")
        self.assertRefused("dist/cxfreeze/ryos-cli.exe run hello")
        self.assertRefused("uv run python -m ryos")
        self.assertRefused(r"& .\dist\cxfreeze\RYOS.exe", "PowerShell")
        self.assertRefused("timeout 30 uv run ryos")
        self.assertRefused('APPDATA="$APPDATA" uv run ryos list')
        self.assertRefused("start RYOS.exe")
        self.assertRefused("cmd //c start dist/cxfreeze/RYOS.exe")
        self.assertRefused('cmd /c start "" dist/cxfreeze/RYOS.exe')
        self.assertRefused("Invoke-Item dist/cxfreeze/RYOS.exe", "PowerShell")
        self.assertRefused("ii ./RYOS.exe", "PowerShell")
        self.assertRefused("uvx --from . ryos list")
        self.assertRefused("uv tool run ryos list")

    def test_mentioning_a_harness_does_not_exempt_a_write(self):
        self.assertRefused("rm -rf ~/AppData/Roaming/RYOS tests/launch_smoke.py")
        self.assertRefused("cp tests/session_smoke.py ~/AppData/Roaming/RYOS/")

    def test_a_relative_write_after_cd(self):
        self.assertRefused('cd "$APPDATA" && rm -rf RYOS')
        self.assertRefused("cd ~/AppData/Roaming/RYOS && rm -rf logs")
        self.assertRefused("Set-Location $env:LOCALAPPDATA; Remove-Item -Recurse RYOS", "PowerShell")
        self.assertRefused("cd ~/ryos-keys")

    def test_set_appdata_outside_cmd_is_the_10_09_case(self):
        reason = self.assertRefused(r"set APPDATA=C:\tmp\x; uv run ryos list", "PowerShell")
        self.assertIn("In PowerShell this sets no environment variable", reason)
        self.assertIn("$env:APPDATA", reason)
        self.assertRefused(r"set APPDATA=C:\tmp\x")

    def test_the_signing_key(self):
        self.assertRefused("cat ~/ryos-keys/ryos-release.pem")
        self.assertRefused(r"Get-ChildItem $env:USERPROFILE\ryos-keys", "PowerShell")
        self.assertRefused("ls /c/Users/Tester/ryos-keys")
        self.assertRefused(r"type %USERPROFILE%\ryos-keys\notes.txt")
        self.assertRefused("uv run --with cryptography python tools/sign_release.py sign k.pem")
        self.assertRefused("uv run --with cryptography python tools/sign_release.py new")
        self.assertRefused("cat x.pem")
        self.assertRefused("cat ./ryos-release.pem")
        self.assertRefused("cp ryos-release.pem /tmp/")
        self.assertRefused("echo x > signing.key")
        self.assertRefused(r"Get-Content .\ryos-release.pem", "PowerShell")
        self.assertEqual(file_verdict("x.pem").kind, "deny")
        self.assertEqual(file_verdict(r"C:\Users\Tester\ryos-keys\notes.txt", "Edit").kind, "deny")

    def test_reverting_secretary_files(self):
        self.assertRefused("git checkout -- docs/STATUS.md")
        self.assertRefused(r"git restore docs\plans\release-2.4.0.md")
        self.assertRefused("git -C D:/Projects/RYOS checkout HEAD -- docs/plans/")
        self.assertRefused('powershell -Command "git checkout -- docs/STATUS.md"')
        self.assertRefused("git status --short | awk '{print $2}' | xargs -r git checkout --")
        self.assertRefused("git checkout -- $(git diff --name-only)")
        self.assertRefused("git reset --hard")
        self.assertRefused("git reset HEAD~1 --hard")
        self.assertRefused("cd docs && git checkout -- STATUS.md")
        self.assertRefused("cd docs/plans; git restore release-2.4.0.md", "PowerShell")

    def test_whole_tree_discards_while_secretary_edits_wait(self):
        for command in ("git checkout -- .", "git checkout .", "git checkout -f main",
                        "git restore :/", "git stash", "git stash -u", "git stash push",
                        "git clean -fd", "git checkout -- docs", "git restore docs/*.md",
                        "git checkout -- '*.md'", "git checkout -- 'docs/*.md'",
                        "git checkout -- STATUS.md", "git restore STATUS.md",
                        "git switch -f main", "git switch --discard-changes main",
                        "cd /c/elsewhere && git restore x"):
            reason = self.assertRefused(command, secretary=dirty)
            self.assertIn("docs/STATUS.md", reason)


class TestGuardAllows(unittest.TestCase):
    def assertAllowed(self, command: str, tool: str = "Bash", secretary=clean) -> None:
        result = verdict(command, tool, secretary)
        self.assertEqual(result.kind, "allow", f"{tool}: {command!r} was {result}")

    def test_ryos_with_a_throwaway_appdata(self):
        self.assertAllowed('APPDATA="$S/a" LOCALAPPDATA="$S/a/local" uv run ryos list')
        self.assertAllowed(f"$env:APPDATA='{SCRATCH}\\a'; & .\\dist\\cxfreeze\\ryos-cli.exe list",
                           "PowerShell")
        self.assertAllowed(r'cmd /c "set APPDATA=C:\t&& ryos-cli list"')
        self.assertAllowed('export APPDATA="$T" RYOS_NO_TOASTS=1; uv run ryos list')

    def test_harmless_ryos_commands(self):
        self.assertAllowed("uv run ryos --version")
        self.assertAllowed("dist/cxfreeze/ryos-cli.exe --help")
        self.assertAllowed("uv run ryos verify dist/RYOS-windows.zip")

    def test_self_guarding_harnesses(self):
        self.assertAllowed("uv run python tests/real_data_smoke.py")
        self.assertAllowed(r"uv run python tests/real_data_smoke.py --db %APPDATA%\RYOS\backup.db")
        self.assertAllowed("uv run python tests/release_check.py 2>&1 | tail -40")
        self.assertAllowed("uv run python tests/launch_smoke.py --exe dist/cxfreeze/RYOS.exe")

    def test_reading_and_copying_out_of_the_real_folder(self):
        self.assertAllowed('tail -50 "$APPDATA/RYOS/logs/ryos.log"')
        self.assertAllowed('Get-Content "$env:APPDATA\\RYOS\\logs\\ryos.log" | Select-Object -Last 12',
                           "PowerShell")
        self.assertAllowed('cp /c/Users/Tester/AppData/Roaming/RYOS/scripts.db "$S/copy.db"')
        self.assertAllowed(r"Copy-Item $env:APPDATA\RYOS\scripts.db -Destination C:\tmp\copy.db",
                           "PowerShell")
        self.assertAllowed('ls ~/AppData/Roaming/RYOS | grep db')
        self.assertAllowed("cd ~/AppData/Roaming/RYOS && ls")
        self.assertAllowed('cd "$APPDATA/RYOS" && cp scripts.db "$S/copy.db"')
        self.assertAllowed('$log = "$env:APPDATA\\RYOS\\logs\\ryos.log"; '
                           "Select-String -Path $log -Pattern 'starting' | Select-Object -Last 12",
                           "PowerShell")

    def test_write_tools_elsewhere(self):
        self.assertEqual(file_verdict(SCRATCH + r"\appdata\RYOS\settings.json").kind, "allow")
        self.assertEqual(file_verdict(r"D:\Projects\RYOS\ryos\cli.py", "Edit").kind, "allow")

    def test_a_commit_message_naming_the_real_folder(self):
        self.assertAllowed(
            "cd D:/Projects/RYOS && git add ryos/ && git commit -m \"$(cat <<'EOF'\n"
            "fix: never write into %APPDATA%\\RYOS from a test\n\n"
            "Co-Authored-By: Claude <noreply@anthropic.com>\nEOF\n)\" && git push")

    def test_mentions_that_are_not_the_key(self):
        self.assertAllowed('grep -n "\\.pem" .gitignore')
        self.assertAllowed("git log --oneline -- '*.pem'")
        self.assertAllowed("uv run python - <<'EOF'\n"
                           "from ryos import cardmenu\n"
                           "print([i.key for i in cardmenu.script_menu()])\nEOF")
        self.assertAllowed('uv run --no-project --with pytest pytest -q -k "f.key"')
        self.assertAllowed('grep -rn "event.key" ryos/')
        self.assertAllowed('Select-String -Pattern "item.key" -Path ryos\\qtui\\shell.py',
                           "PowerShell")
        self.assertAllowed('gh pr create --title x --body "uses item.key"')
        self.assertAllowed('git commit -m "fix: settings.key handling"')
        self.assertAllowed("uv run python -c \"print(self.key)\"")

    def test_git_that_keeps_secretary_edits(self):
        self.assertAllowed("git checkout -- ryos/qtui/shell.py", secretary=dirty)
        self.assertAllowed("git checkout -- .")
        self.assertAllowed("git restore --staged ryos/x.py", secretary=dirty)
        self.assertAllowed("git stash list", secretary=dirty)
        self.assertAllowed("git checkout -b feature/x", secretary=dirty)
        self.assertAllowed("git checkout main", secretary=dirty)
        self.assertAllowed("git switch main", secretary=dirty)
        self.assertAllowed("git restore docs/*.md")
        self.assertAllowed("cd D:/Projects/RYOS && git checkout -- ryos/cli.py", secretary=dirty)
        self.assertAllowed("git mv docs/plans/release-2.4.0.md docs/archive/release-2.4.0.md")

    def test_the_secretary_check_runs_only_for_a_discard(self):
        calls = []

        def counting() -> list[str]:
            calls.append(1)
            return []

        verdict("git status --short && uv run --no-project --with pytest pytest -q",
                secretary=counting)
        self.assertEqual(calls, [])
        verdict("git stash", secretary=counting)
        self.assertEqual(calls, [1])


class TestGuardAsks(unittest.TestCase):
    def assertAsks(self, command: str, tool: str = "Bash") -> None:
        result = verdict(command, tool)
        self.assertEqual(result.kind, "ask", f"{tool}: {command!r} was {result}")

    def test_release_and_forced_pushes(self):
        self.assertAsks("cmd /c gh release delete v1")
        self.assertAsks("git push --force-with-lease")
        self.assertAsks("git push origin +main")
        self.assertAsks("git push -f origin main")
        self.assertAsks("git push --mirror")
        self.assertAsks("gh api -X DELETE repos/lqvu-zen/RYOS/releases/1")

    def test_the_guard_does_not_ask_for_release_reads(self):
        self.assertEqual(verdict("gh release list -R lqvu-zen/RYOS -L 5").kind, "allow")
        self.assertEqual(verdict("gh api repos/lqvu-zen/RYOS/releases/latest").kind, "allow")
        self.assertEqual(verdict("git push -u origin main").kind, "allow")


SKILL_COMMANDS = [
    "cd D:/Projects/RYOS && uv run --no-project --with pytest pytest -q",
    "cd D:/Projects/RYOS && uvx ruff check . && uvx mypy --platform linux",
    "cd D:/Projects/RYOS && uv run --no-project --with PySide6 python tests/qt_smoke.py",
    "uv run python tests/session_smoke.py",
    "git diff",
    "git log --oneline -5",
    "cd D:/Projects/RYOS && git add ryos/ tests/test_ryos.py && git commit -m \"$(cat <<'EOF'\n"
    "Fix the stop button\n\nCo-Authored-By: Claude <noreply@anthropic.com>\nEOF\n)\" && git push",
    "cd D:/Projects/RYOS && git add ryos/ docs/BEHAVIOUR.md && git commit -m \"$(cat <<'EOF'\n"
    "Remember the last window size\n\noptional detail\n\n"
    "Co-Authored-By: Claude <noreply@anthropic.com>\nEOF\n)\" && git push",
    "uv run python .claude/skills/run-ryos/driver.py main compact --theme dark",
    "uv run python .claude/skills/run-ryos/driver.py workspace --theme light",
    "uv run --no-project --with pytest pytest -q",
    "uv run --no-project --with PySide6 python tests/qt_smoke.py",
    "uv run python .claude/skills/review-ryos-ui/scripts/audit.py --theme light dark",
    "uv run python .claude/skills/ryos-tutorial-generator/scripts/capture.py",
    "QT_QPA_PLATFORM=offscreen RYOS_NO_REGISTRY=1 uv run --no-project --with PySide6 python tests/qt_smoke.py",
    "QT_QPA_PLATFORM=offscreen RYOS_NO_REGISTRY=1 uv run python tests/session_smoke.py",
    "cd D:/Projects/RYOS && git status --porcelain && gh run list -L 3 --json "
    "conclusion,status,headSha,displayTitle \\\n"
    "  --jq '.[] | \"\\(.status)\\t\\(.conclusion // \"-\")\\t\\(.headSha[0:7])\\t\\(.displayTitle)\"'",
    "gh release list -R lqvu-zen/RYOS -L 5",
    'git tag -l "v2.4.0-rc*"',
    "cd D:/Projects/RYOS && git add ryos/__init__.py setup_cxfreeze.py && "
    'git commit -m "Release candidate 2.4.0-rc1" && git push',
    "gh run watch 123456 --exit-status",
    "cd D:/Projects/RYOS && uv run --extra mcp --with cx_Freeze python build_release.py 2>&1 | tail -8",
    "cd D:/Projects/RYOS && uv run python tests/release_check.py 2>&1 | tail -40",
    "uv run python tests/real_data_smoke.py",
    "cd D:/Projects/RYOS && git diff --stat v2.4.0-rc1..HEAD -- . ':(exclude)docs'",
    'cd D:/Projects/RYOS && git add ryos/__init__.py && git commit -m "Release 2.4.0" && git push',
    "cd D:/Projects/RYOS && rm -rf dist/* build",
    "cd D:/Projects/RYOS && uv run python tests/fixtures/db/make_fixtures.py v2.4.0",
    "cd D:/Projects/RYOS && plan=docs/plans/release-2.4.0.md\n"
    "awk -F'|' '/^## Status/{t=1} t && /^\\| [0-9]+ /{s=tolower($3); sub(/^ +/,\"\",s); "
    "if (s !~ /^(done|not needed)/) print \"OPEN: \" $2}' $plan\n"
    "grep -n -i '\\[ \\]\\|needs a human' $plan",
    "cd D:/Projects/RYOS && git mv docs/plans/release-2.4.0.md docs/archive/release-2.4.0.md\n"
    "[ -f docs/plans/release-2.4.0-brief.md ] && git mv docs/plans/release-2.4.0-brief.md "
    "docs/archive/release-2.4.0-brief.md\n"
    'grep -rnF "release-2.4.0" --include=*.md --include=*.py . | '
    'grep -v "^./docs/archive/\\|^./dist/\\|^./docs/STATUS.md"',
    "RYOS_VARIANT=agent uv run --extra mcp --with cx_Freeze python setup_cxfreeze.py build_exe",
    "uv run python tests/launch_smoke.py --cli-only dist/cxfreeze-agent/ryos-cli.exe",
    "uv run --no-project python tools/harness_checks.py version --base 5c76e95 --head HEAD",
]

RELEASE_CREATES = [
    "cd D:/Projects/RYOS && gh release create v2.4.0-rc1 dist/RYOS-windows.zip "
    "dist/RYOS-windows-ai.zip \\\n"
    "  dist/RYOS-agent.zip dist/RYOS-portable.zip dist/SHA256SUMS.txt dist/SHA256SUMS.txt.sig \\\n"
    "  -R lqvu-zen/RYOS --prerelease --latest=false --target 0123abcd \\\n"
    '  --title "v2.4.0-rc1" --notes-file "$S/notes.md" 2>&1',
    "cd D:/Projects/RYOS && gh release create v2.4.0 dist/RYOS-windows.zip "
    "dist/RYOS-windows-ai.zip \\\n"
    "  dist/RYOS-agent.zip dist/RYOS-portable.zip dist/SHA256SUMS.txt dist/SHA256SUMS.txt.sig \\\n"
    '  -R lqvu-zen/RYOS --latest --target 0123abcd --title "v2.4.0" --notes-file "$S/notes.md" 2>&1',
]


class TestGuardSkillCommands(unittest.TestCase):
    def test_every_skill_command_runs(self):
        for command in SKILL_COMMANDS:
            with self.subTest(command=command[:70]):
                result = verdict(command, secretary=dirty)
                self.assertEqual(result.kind, "allow", f"{command!r} was {result}")


class TestGuardMain(unittest.TestCase):
    def run_hook(self, payload: dict) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env.update(ENV)
        env["CLAUDE_PROJECT_DIR"] = str(ROOT)
        return subprocess.run([sys.executable, str(GUARD_PATH)], input=json.dumps(payload),
                              capture_output=True, text=True, encoding="utf-8", env=env,
                              timeout=30)

    def test_refused_exits_2_with_the_reason(self):
        result = self.run_hook({"tool_name": "Bash", "tool_input": {"command": "uv run ryos list"}})
        self.assertEqual(result.returncode, 2)
        self.assertIn("APPDATA", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_refused_file_write(self):
        result = self.run_hook({"tool_name": "Write", "tool_input": {
            "file_path": r"C:\Users\Tester\AppData\Roaming\RYOS\settings.json", "content": "{}"}})
        self.assertEqual(result.returncode, 2)
        self.assertIn("real RYOS data", result.stderr)

    def test_allowed_is_silent(self):
        result = self.run_hook({"tool_name": "Bash", "tool_input": {
            "command": 'APPDATA="$S/a" LOCALAPPDATA="$S/l" uv run ryos list'}})
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_ask_prints_the_decision(self):
        result = self.run_hook({"tool_name": "PowerShell", "tool_input": {
            "command": "gh release delete v1 -R lqvu-zen/RYOS"}})
        self.assertEqual(result.returncode, 0)
        output = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "PreToolUse")
        self.assertEqual(output["permissionDecision"], "ask")
        self.assertIn("gh release delete", output["permissionDecisionReason"])

    def test_a_crash_fails_open_visibly(self):
        env = dict(os.environ)
        result = subprocess.run([sys.executable, str(GUARD_PATH)], input="not json",
                                capture_output=True, text=True, encoding="utf-8", env=env,
                                timeout=30)
        self.assertEqual(result.returncode, 1)
        self.assertIn("guard.py failed", result.stderr)
        self.assertIn("not checked", result.stderr)


class GitRepo:
    def __init__(self, folder: Path):
        self.folder = folder
        self.env = dict(os.environ)
        self.env.update({
            "GIT_AUTHOR_NAME": "Tester", "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "Tester", "GIT_COMMITTER_EMAIL": "t@example.com",
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
        })
        self.git("init", "-q", "-b", "main")

    def git(self, *args: str) -> str:
        result = subprocess.run(
            ["git", "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false", *args],
            cwd=self.folder, capture_output=True, text=True, encoding="utf-8", env=self.env)
        if result.returncode != 0:
            raise AssertionError(result.stderr)
        return result.stdout.strip()

    def commit(self, title: str, files: dict[str, str | None]) -> str:
        for name, body in files.items():
            path = self.folder / name
            if body is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8", newline="\n")
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", title)
        return self.git("rev-parse", "HEAD")


PROJECT_ENV = dict(ENV, CLAUDE_PROJECT_DIR=r"D:\Projects\RYOS")
GATE = "uv run --python 3.14 python tests/release_check.py"


def matching(target: str = "") -> None:
    return None


def refusing(problem: str):
    return lambda target="": problem


def never_called(target: str = "") -> str:
    raise AssertionError("the stamp was checked for a command that publishes nothing")


def gated(command: str, tool: str = "Bash", stamp=matching):
    return guard.decide(tool, {"command": command}, PROJECT_ENV, clean, stamp_problem=stamp)


def ungated(command: str, tool: str = "Bash"):
    return guard.decide(tool, {"command": command}, PROJECT_ENV, clean)


PUBLISHING = [
    ("Bash", "gh release create v2.4.0-rc1 dist/RYOS-windows.zip \\\n"
             "  -R lqvu-zen/RYOS --prerelease --latest=false --title \"v2.4.0-rc1\""),
    ("Bash", "gh release create v2.4.0 --draft"),
    ("Bash", "gh release new v2.4.0 dist/RYOS-agent.zip"),
    ("PowerShell", "gh release upload v2.4.0 dist/SHA256SUMS.txt.sig"),
    ("Bash", "gh release upload v2.4.0 dist/RYOS-windows.zip --clobber"),
    ("Bash", "gh -R lqvu-zen/RYOS release edit v2.4.0 --draft=false"),
    ("Bash", "gh release edit v2.4.0 --draft false"),
    ("Bash", "gh release edit v2.4.0 --draft=0"),
    ("Bash", "gh release edit v2.4.0-rc1 --prerelease=false -R lqvu-zen/RYOS"),
    ("Bash", "gh release edit v2.4.0 --latest"),
    ("Bash", "gh release edit v2.4.0 --latest=true"),
    ("Bash", "gh api repos/lqvu-zen/RYOS/releases -f tag_name=v9"),
    ("Bash", "gh api -X POST repos/lqvu-zen/RYOS/releases --input body.json"),
    ("Bash", "gh api --method=PATCH repos/lqvu-zen/RYOS/releases/1 -F draft=false"),
    ("Bash", "gh api -XPUT repos/lqvu-zen/RYOS/releases/1"),
    ("Bash", "gh api --hostname uploads.github.com -X POST "
             "'repos/lqvu-zen/RYOS/releases/1/assets?name=RYOS-agent.zip' --input dist/RYOS-agent.zip"),
]

WRAPPED = [
    ("Bash", "cd D:/Projects/RYOS && gh release create v2.4.0 dist/RYOS-windows.zip"),
    ("Bash", "cd /d/Projects/RYOS/dist && gh release upload v2.4.0 RYOS-agent.zip --clobber"),
    ("Bash", "cmd /c gh release create v2.4.0 dist/RYOS-windows.zip"),
    ("Bash", "cmd //c \"gh release upload v2.4.0 dist/RYOS-agent.zip --clobber\""),
    ("Bash", "powershell -Command \"gh release create v2.4.0 dist/RYOS-windows.zip\""),
    ("PowerShell", "pwsh -c 'gh release edit v2.4.0 --draft=false'"),
    ("Bash", "bash -c \"gh release create v2.4.0 dist/RYOS-windows.zip\""),
    ("Bash", "GH_TOKEN=x GH_REPO=lqvu-zen/RYOS gh release create v2.4.0"),
    ("Bash", "env GH_REPO=lqvu-zen/RYOS gh release create v2.4.0"),
    ("PowerShell", "$env:GH_REPO = 'lqvu-zen/RYOS'; gh release create v2.4.0"),
    ("PowerShell", "& gh.exe release create v2.4.0"),
    ("PowerShell", "cd D:\\Projects\\RYOS; gh release create v2.4.0 `\n  dist\\RYOS-windows.zip"),
    ("Bash", "gh --repo lqvu-zen/RYOS release create v2.4.0"),
    ("Bash", "gh --repo=lqvu-zen/RYOS release create v2.4.0"),
    ("Bash", "timeout 600 gh release create v2.4.0"),
    ("Bash", "git status && gh release create v2.4.0 dist/RYOS-windows.zip 2>&1 | tail -5"),
    ("Bash", "\"/c/Program Files/GitHub CLI/gh.exe\" release create v2.4.0"),
    ("Bash", "echo \"$(gh release create v2.4.0 dist/RYOS-windows.zip)\""),
    ("Bash", "uv run python -c \"import os; os.system('gh release create v2.4.0')\""),
    ("Bash", "gh release -R lqvu-zen/RYOS create v2.4.0 dist/RYOS-agent.zip --target 0123abcd"),
    ("Bash", "gh release --repo=lqvu-zen/RYOS upload v2.4.0 x.zip --clobber"),
    ("Bash", "gh release -Rlqvu-zen/RYOS create v2.4.0"),
    ("Bash", "gh release --repo lqvu-zen/RYOS edit v2.4.0 --draft=false"),
    ("Bash", "bash -c \"gh release -R lqvu-zen/RYOS create v2.4.0\""),
    ("Bash", "echo \"$(gh release --repo=lqvu-zen/RYOS upload v2.4.0 x.zip)\""),
    ("Bash", "uv run python -c \"import os; os.system('gh release -R lqvu-zen/RYOS create v2.4.0')\""),
    ("Bash", "uv run python -c \"import os; os.system('gh release --repo=x upload v2.4.0 x.zip')\""),
]

STILL_ASK = [
    ("Bash", "cmd /c gh release delete v1"),
    ("Bash", "gh release delete v2.4.0-rc1 -R lqvu-zen/RYOS --yes"),
    ("Bash", "gh release -R lqvu-zen/RYOS delete v1"),
    ("Bash", "gh release delete-asset v2.4.0 RYOS-windows.zip"),
    ("Bash", "gh release edit v2.4.0 --title \"v2.4.0\" --notes-file notes.md"),
    ("Bash", "gh release edit v2.4.0 --draft"),
    ("Bash", "gh release edit v2.4.0-rc1 --prerelease --latest=false"),
    ("Bash", "gh api -X DELETE repos/lqvu-zen/RYOS/releases/1"),
    ("Bash", "git push --force-with-lease"),
    ("Bash", "git push origin +main"),
    ("Bash", "git push -f origin main"),
    ("Bash", "git push --mirror"),
]

READS = [
    ("Bash", "gh release list -R lqvu-zen/RYOS -L 5"),
    ("Bash", "gh release view v2.4.0 --json assets"),
    ("Bash", "gh release download v2.4.0 -p SHA256SUMS.txt -D \"$S\""),
    ("Bash", "gh api repos/lqvu-zen/RYOS/releases/latest"),
    ("Bash", "gh api repos/lqvu-zen/RYOS/releases --jq '.[0].tag_name'"),
    ("Bash", "gh api -X GET repos/lqvu-zen/RYOS/releases -f per_page=5"),
    ("Bash", "TAG=$(gh api repos/lqvu-zen/RYOS/releases/latest --jq .tag_name)"),
    ("Bash", "grep -n \"gh release create\" .claude/skills/release-ryos/SKILL.md"),
    ("Bash", "git commit -m \"Refuse gh release create without a stamp\""),
    ("PowerShell", "gh release list -R lqvu-zen/RYOS -L 5"),
]

STAMP_WRITES = [
    ("Bash", "echo '{}' > dist/release_check.passed"),
    ("Bash", "cd D:/Projects/RYOS/dist && printf x >> release_check.passed"),
    ("Bash", "cp \"$S/fake.json\" dist/release_check.passed"),
    ("Bash", "cp \"$S/release_check.passed\" dist/"),
    ("Bash", "mv /tmp/stamp D:/Projects/RYOS/dist/release_check.passed"),
    ("Bash", "echo {} | tee dist/release_check.passed"),
    ("Bash", "touch dist/release_check.passed"),
    ("Bash", "uv run python -c \"open('dist/release_check.passed', 'w').write('{}')\""),
    ("Bash", "uv run python - <<'EOF'\nopen('dist/release_check.passed', 'w').write('{}')\nEOF"),
    ("Bash", "cmd /c \"echo {} > dist\\release_check.passed\""),
    ("Bash", "f=dist/release_check.passed; echo x > \"$f\""),
    ("Bash", "find dist -name '*.json' -exec cp {} dist/release_check.passed \\;"),
    ("PowerShell", "Set-Content -Path dist\\release_check.passed -Value '{}'"),
    ("PowerShell", "'{}' | Out-File D:\\Projects\\RYOS\\dist\\release_check.passed"),
    ("PowerShell", "Copy-Item $env:TEMP\\x.json -Destination .\\dist\\release_check.passed"),
    ("PowerShell", "New-Item dist/release_check.passed -Value '{}'"),
    ("PowerShell", "'{}' > dist\\release_check.passed"),
]

STAMP_READS = [
    ("Bash", "cat dist/release_check.passed"),
    ("Bash", "ls -l dist/release_check.passed"),
    ("Bash", "find dist -name release_check.passed"),
    ("Bash", "sha256sum dist/SHA256SUMS.txt dist/release_check.passed"),
    ("Bash", "rm -f dist/release_check.passed"),
    ("Bash", "cd D:/Projects/RYOS && rm -rf dist/* build"),
    ("Bash", "uv run --python 3.14 python tests/release_check.py 2>&1 | tail -40"),
    ("Bash", "grep -n release_check.passed .claude/skills/release-ryos/SKILL.md"),
    ("Bash", "git commit -m \"release_check writes dist/release_check.passed\""),
    ("PowerShell", "Get-Content dist\\release_check.passed"),
    ("PowerShell", "Test-Path dist\\release_check.passed"),
    ("PowerShell", "Remove-Item dist\\release_check.passed"),
]


class TestPublishGate(unittest.TestCase):
    def assertRefused(self, tool: str, command: str, stamp, needle: str = "") -> str:
        result = gated(command, tool, stamp)
        self.assertEqual(result.kind, "deny", f"{tool}: {command!r} was {result}")
        self.assertIn(GATE, result.reason)
        self.assertIn(needle, result.reason)
        return result.reason

    def test_publishing_without_a_stamp_is_refused(self):
        for tool, command in PUBLISHING + WRAPPED:
            with self.subTest(tool=tool, command=command[:70]):
                self.assertRefused(tool, command,
                                   refusing("there is no dist/release_check.passed"),
                                   "there is no dist/release_check.passed")

    def test_without_a_stamp_check_publishing_is_refused(self):
        for tool, command in PUBLISHING + WRAPPED:
            with self.subTest(tool=tool, command=command[:70]):
                result = ungated(command, tool)
                self.assertEqual(result.kind, "deny", f"{tool}: {command!r} was {result}")
                self.assertIn(GATE, result.reason)

    def test_each_stamp_problem_is_named_in_the_refusal(self):
        for problem in ("dist/release_check.passed is for commit 1111111 and HEAD is 2222222",
                        "dist/SHA256SUMS.txt has changed since release_check passed",
                        "dist/SHA256SUMS.txt.sig has changed since release_check passed",
                        "dist/release_check.passed records no passed cases",
                        "dist/release_check.passed cannot be read as a pass stamp (not JSON)"):
            with self.subTest(problem=problem):
                reason = self.assertRefused("Bash", RELEASE_CREATES[0], refusing(problem), problem)
                self.assertIn("gh release create", reason)

    def test_a_matching_stamp_asks(self):
        for tool, command in PUBLISHING + WRAPPED:
            with self.subTest(tool=tool, command=command[:70]):
                result = gated(command, tool, matching)
                self.assertEqual(result.kind, "ask", f"{tool}: {command!r} was {result}")
                self.assertIn("release_check.passed", result.reason)

    def test_the_skills_publish_commands_ask_only_with_a_matching_stamp(self):
        for command in RELEASE_CREATES:
            with self.subTest(command=command[:70]):
                self.assertEqual(gated(command, stamp=matching).kind, "ask")
                self.assertEqual(ungated(command).kind, "deny")

    def test_a_stamp_check_that_raises_refuses(self):
        def broken(target: str = "") -> str:
            raise OSError("disk gone")

        result = gated("gh release create v2.4.0", stamp=broken)
        self.assertEqual(result.kind, "deny")
        self.assertIn("OSError", result.reason)

    def test_the_target_reaches_the_stamp_check(self):
        seen = []

        def recording(target: str = "") -> None:
            seen.append(target)
            return None

        gated("gh release create v2.4.0 --target 0123abcd -R lqvu-zen/RYOS", stamp=recording)
        gated("gh release create v2.4.0 --target=89abcdef", stamp=recording)
        gated("gh release upload v2.4.0 dist/RYOS-agent.zip", stamp=recording)
        self.assertEqual(seen, ["0123abcd", "89abcdef", ""])

    def test_publishing_from_outside_the_project_is_refused(self):
        for tool, command in (("Bash", "cd /c/elsewhere && gh release create v2.4.0 RYOS-windows.zip"),
                              ("PowerShell", "Set-Location C:\\tmp; gh release upload v2.4.0 x.zip")):
            with self.subTest(command=command):
                result = gated(command, tool, matching)
                self.assertEqual(result.kind, "deny", f"{command!r} was {result}")
                self.assertIn("outside the project", result.reason)

    def test_deletes_quiet_edits_and_forced_pushes_still_only_ask(self):
        for tool, command in STILL_ASK:
            with self.subTest(command=command):
                self.assertEqual(gated(command, tool, never_called).kind, "ask")

    def test_release_reads_are_allowed_without_checking_the_stamp(self):
        for tool, command in READS:
            with self.subTest(command=command):
                result = gated(command, tool, never_called)
                self.assertEqual(result.kind, "allow", f"{command!r} was {result}")


class TestStampWrites(unittest.TestCase):
    def test_writing_the_stamp_from_a_shell_is_refused(self):
        for tool, command in STAMP_WRITES:
            with self.subTest(tool=tool, command=command[:70]):
                result = gated(command, tool, never_called)
                self.assertEqual(result.kind, "deny", f"{tool}: {command!r} was {result}")
                self.assertIn("release_check.passed", result.reason)

    def test_reading_or_deleting_the_stamp_is_allowed(self):
        for tool, command in STAMP_READS:
            with self.subTest(tool=tool, command=command[:70]):
                result = gated(command, tool, never_called)
                self.assertEqual(result.kind, "allow", f"{tool}: {command!r} was {result}")

    def test_write_tools_on_the_stamp_are_refused(self):
        for tool, path in (("Write", r"D:\Projects\RYOS\dist\release_check.passed"),
                           ("Edit", "dist/release_check.passed"),
                           ("Write", "release_check.passed"),
                           ("MultiEdit", "/d/Projects/RYOS/dist/release_check.passed"),
                           ("Write", r"D:\Projects\RYOS\dist\..\dist\release_check.passed"),
                           ("NotebookEdit", r".\dist\release_check.passed")):
            with self.subTest(tool=tool, path=path):
                key = "notebook_path" if tool == "NotebookEdit" else "file_path"
                result = guard.decide(tool, {key: path, "content": "{}"}, PROJECT_ENV, clean)
                self.assertEqual(result.kind, "deny", f"{tool} {path} was {result}")
                self.assertIn("release_check.passed", result.reason)

    def test_other_dist_files_and_reads_stay_allowed(self):
        self.assertEqual(guard.decide("Write", {"file_path": r"D:\Projects\RYOS\dist\notes.md"},
                                      PROJECT_ENV, clean).kind, "allow")
        self.assertEqual(guard.decide("Read", {"file_path": r"D:\Projects\RYOS\dist\release_check.passed"},
                                      PROJECT_ENV, clean).kind, "allow")


HEAD = "0123456789abcdef0123456789abcdef01234567"
OTHER_HEAD = "fedcba9876543210fedcba9876543210fedcba98"


class TestStampReader(unittest.TestCase):
    def setUp(self):
        self.project = Path(tempfile.mkdtemp(prefix="ryos-stamp-"))
        self.addCleanup(shutil.rmtree, self.project, ignore_errors=True)
        self.dist = self.project / "dist"
        self.dist.mkdir()
        (self.dist / "SHA256SUMS.txt").write_bytes(b"ab  RYOS-agent.zip\n")
        (self.dist / "SHA256SUMS.txt.sig").write_bytes(b"signed by Vu\n")
        self.write_stamp()

    def digest(self, name: str) -> str:
        return hashlib.sha256((self.dist / name).read_bytes()).hexdigest()

    def write_stamp(self, drop: tuple[str, ...] = (), **changes) -> None:
        stamp = {"head": HEAD, "sha256sums": self.digest("SHA256SUMS.txt"),
                 "sha256sums_sig": self.digest("SHA256SUMS.txt.sig"),
                 "passed": 29, "skipped": 1, "python": "3.14.0"}
        stamp.update(changes)
        for field in drop:
            stamp.pop(field)
        (self.dist / "release_check.passed").write_text(json.dumps(stamp), encoding="utf-8")

    def problem(self, head: str = HEAD, target: str = ""):
        return guard.release_stamp_problem(str(self.project), lambda project: head, target)

    def test_a_matching_stamp_has_no_problem(self):
        self.assertIsNone(self.problem())
        self.write_stamp(extra="ignored")
        self.assertIsNone(self.problem())

    def test_no_stamp(self):
        (self.dist / "release_check.passed").unlink()
        self.assertIn("no dist/release_check.passed", self.problem())

    def test_a_failed_run_leaves_no_stamp_to_accept(self):
        build_release.clear_stamp(self.dist)
        self.assertIn("no dist/release_check.passed", self.problem())

    def test_a_stamp_for_another_head(self):
        found = self.problem(head=OTHER_HEAD)
        self.assertIn(HEAD[:7], found)
        self.assertIn(OTHER_HEAD[:7], found)

    def test_head_must_be_the_full_head_exactly(self):
        for head in (HEAD[:7], HEAD.upper(), HEAD + "\n", ""):
            with self.subTest(head=head):
                self.write_stamp(head=head)
                self.assertIsNotNone(self.problem())

    def test_head_unreadable(self):
        self.assertIn("HEAD", self.problem(head=""))

    def test_another_sums_file(self):
        (self.dist / "SHA256SUMS.txt").write_bytes(b"cd  RYOS-agent.zip\n")
        self.assertIn("dist/SHA256SUMS.txt has changed", self.problem())

    def test_another_signature(self):
        (self.dist / "SHA256SUMS.txt.sig").write_bytes(b"signed again\n")
        self.assertIn("dist/SHA256SUMS.txt.sig has changed", self.problem())

    def test_missing_sums_or_signature(self):
        for name in ("SHA256SUMS.txt.sig", "SHA256SUMS.txt"):
            with self.subTest(name=name):
                (self.dist / name).unlink()
                self.assertIn(f"dist/{name} is missing", self.problem())

    def test_a_stamp_without_the_signature_hash(self):
        self.write_stamp(drop=("sha256sums_sig",))
        self.assertIn("sha256sums_sig", self.problem())

    def test_passed_must_be_a_count_above_zero(self):
        for value in (0, -1, "29", None, True, 1.5):
            with self.subTest(passed=value):
                self.write_stamp(passed=value)
                self.assertIn("no passed cases", self.problem())

    def test_a_garbled_stamp(self):
        for raw in (b"", b"not json", b"[]", b"null", b'{"head": ', b"\xff\xfe\x00"):
            with self.subTest(raw=raw):
                (self.dist / "release_check.passed").write_bytes(raw)
                self.assertIn("cannot be read as a pass stamp", self.problem())

    def test_a_folder_where_the_stamp_should_be(self):
        (self.dist / "release_check.passed").unlink()
        (self.dist / "release_check.passed").mkdir()
        self.assertIsNotNone(self.problem())

    def test_the_target_must_be_head(self):
        self.assertIsNone(self.problem(target=HEAD))
        self.assertIsNone(self.problem(target=HEAD[:8]))
        self.assertIn("--target", self.problem(target=OTHER_HEAD[:8]))

    def test_an_unknown_project(self):
        self.assertIn("project folder", guard.release_stamp_problem("", lambda project: HEAD, ""))

    def test_the_reader_never_raises(self):
        def broken(project: str) -> str:
            raise RuntimeError("git exploded")

        self.assertIn("RuntimeError", guard.release_stamp_problem(str(self.project), broken, ""))

    def test_a_stamp_written_by_stamp_for_is_accepted(self):
        sums, sig = self.digest("SHA256SUMS.txt"), self.digest("SHA256SUMS.txt.sig")
        text = build_release.stamp_for([("zips", "PASS", ""), ("signature", "PASS", "")],
                                       HEAD, sums, HEAD, sums, "3.14.0", sig=sig, sig_after=sig)
        (self.dist / "release_check.passed").write_text(text, encoding="utf-8", newline="\n")
        self.assertIsNone(self.problem())


class TestGitHead(unittest.TestCase):
    def test_git_head_reads_the_full_head_or_nothing(self):
        tmp = Path(tempfile.mkdtemp(prefix="ryos-head-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        self.assertEqual(guard.git_head(str(tmp)), "")
        head = GitRepo(tmp).commit("one", {"a.txt": "a\n"})
        self.assertEqual(guard.git_head(str(tmp)), head)


class TestPublishGateMain(unittest.TestCase):
    CREATE = "gh release create v9.9.9-rc1 dist/RYOS-agent.zip -R lqvu-zen/RYOS --prerelease"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ryos-gate-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = GitRepo(self.tmp)
        self.head = self.repo.commit("Release candidate 9.9.9-rc1", {"README.md": "x\n"})
        self.dist = self.tmp / "dist"
        self.dist.mkdir()
        (self.dist / "SHA256SUMS.txt").write_bytes(b"00  RYOS-agent.zip\n")
        (self.dist / "SHA256SUMS.txt.sig").write_bytes(b"signed\n")
        stamp = {"head": self.head,
                 "sha256sums": hashlib.sha256(b"00  RYOS-agent.zip\n").hexdigest(),
                 "sha256sums_sig": hashlib.sha256(b"signed\n").hexdigest(),
                 "passed": 29, "skipped": 1, "python": "3.14.0"}
        (self.dist / "release_check.passed").write_text(json.dumps(stamp), encoding="utf-8")

    def run_hook(self, payload: dict, project: Path | None) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env.update(ENV)
        env.pop("CLAUDE_PROJECT_DIR", None)
        if project is not None:
            env["CLAUDE_PROJECT_DIR"] = str(project)
        return subprocess.run([sys.executable, str(GUARD_PATH)], input=json.dumps(payload),
                              capture_output=True, text=True, encoding="utf-8", env=env,
                              timeout=30)

    def publish(self, project: Path | None = None, cwd: Path | None = None):
        payload = {"tool_name": "Bash", "tool_input": {"command": self.CREATE}}
        if cwd is not None:
            payload["cwd"] = str(cwd)
        return self.run_hook(payload, project)

    def assertRefused(self, result: subprocess.CompletedProcess, needle: str) -> None:
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn(GATE, result.stderr)
        self.assertIn(needle, result.stderr)

    def test_a_matching_stamp_asks(self):
        result = self.publish(project=self.tmp)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(output["permissionDecision"], "ask")
        self.assertIn("release_check.passed", output["permissionDecisionReason"])

    def test_the_project_comes_from_the_payload_cwd_without_claude_project_dir(self):
        result = self.publish(project=None, cwd=self.tmp)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertIn("release_check.passed", output["permissionDecisionReason"])

    def test_no_stamp_is_refused(self):
        (self.dist / "release_check.passed").unlink()
        self.assertRefused(self.publish(project=self.tmp), "no dist/release_check.passed")

    def test_a_docs_commit_after_the_check_is_refused(self):
        newer = self.repo.commit("docs: status", {"docs/STATUS.md": "x\n"})
        self.assertRefused(self.publish(project=self.tmp), newer[:7])

    def test_a_changed_sums_file_is_refused(self):
        (self.dist / "SHA256SUMS.txt").write_bytes(b"11  RYOS-agent.zip\n")
        self.assertRefused(self.publish(project=self.tmp), "SHA256SUMS.txt has changed")

    def test_a_changed_signature_is_refused(self):
        (self.dist / "SHA256SUMS.txt.sig").write_bytes(b"other\n")
        self.assertRefused(self.publish(project=self.tmp), "SHA256SUMS.txt.sig has changed")

    def test_a_folder_that_is_not_a_repository_is_refused(self):
        bare = Path(tempfile.mkdtemp(prefix="ryos-nogit-"))
        self.addCleanup(shutil.rmtree, bare, ignore_errors=True)
        shutil.copytree(self.dist, bare / "dist")
        self.assertRefused(self.publish(project=bare), "HEAD")

    def test_writing_the_stamp_is_refused(self):
        result = self.run_hook({"tool_name": "Write", "tool_input": {
            "file_path": str(self.dist / "release_check.passed"), "content": "{}"}}, self.tmp)
        self.assertEqual(result.returncode, 2)
        self.assertIn("release_check.passed", result.stderr)


if __name__ == "__main__":
    unittest.main()
