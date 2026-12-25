"""Run the repository's Python, UI and lint checks, several at a time."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent.parent
ENV = os.environ.copy()
for name in ("TOKEN_TRACKER_LEDGER", "TOKEN_TRACKER_CLAUDE_SEND"):
    ENV.pop(name, None)
# Seconds each test file takes on Windows CI, measured in runs 51779994222 and 51781211797.
# A file not listed is short or new: its size is a fair guess.
SECONDS = {"test_debug_report.py": 72, "test_ledger_ingest.py": 30, "test_reset_action_api.py": 19,
           "test_installer_launcher.py": 15, "test_run_checks.py": 11, "test_token_tracker.py": 10,
           "test_claude_usage_transport.py": 9, "test_bg_codex.py": 9, "test_ledger_endpoints.py": 9, "test_live_delta.py": 8,
           "test_claude_collection_api.py": 8, "test_core_lifecycle.py": 6, "test_ledger_purge.py": 5,
           "test_installer_release.py": 5, "test_widget_bridge_authority.py": 4, "test_claude_hooks.py": 3.5,
           "test_branchglance_runtime.py": 3.4, "test_claude_statusline.py": 3.3, "test_ledger_breakdown.py": 3,
           "test_limit_reset.py": 3, "test_ledger_accounting.py": 2.5, "test_ledger_fast_parity.py": 2.5,
           "test_config_docs.py": 2.4, "test_macos_host_proof.py": 2,
           # The browser rig:
           "test_insights_page.py": 130, "test_trees.py": 57, "test_widget_look.py": 46, "test_reset_panel.py": 29,
           "test_no_panel.py": 25, "test_widget.py": 21, "test_fixed_page.py": 17, "test_bar.py": 12,
           "test_open_close.py": 10, "test_tooltips.py": 5}
BYTES_PER_SECOND = 70_000
# More groups than run at once, so one slow group doesn't leave the rest waiting.
PYTHON_GROUPS = 12
# Files too long for one process: their tests are shared out between this many.
PARTS = {"test_debug_report.py": 3, "test_ledger_ingest.py": 2, "test_insights_page.py": 2}
# The tests that read files a docs-only pull request can change. test_run_checks.py looks for missing ones, and
# is one itself: its answer depends on which docs exist.
DOC_TESTS = ("test_config_docs.py", "test_repo_hygiene.py", "test_run_checks.py", "test_version_consistency.py")
# Markdown in these folders sits next to code or tests, so it doesn't count as docs.
CODE_FOLDERS = {".github", "macos", "packaging", "scripts", "tests", "token_tracker"}
# Seconds for the checks that aren't Python files.
NODE_SECONDS = 1
ESLINT_SECONDS = 14 if os.name == "nt" else 5  # mostly npx unpacking it


def weight(path):
    return SECONDS.get(path.name) or path.stat().st_size / BYTES_PER_SECOND


def share(files, count):
    """Split files into at most count groups of similar weight. Every file lands in exactly one."""
    groups = [[0, []] for _ in range(min(count, len(files)))]
    for path in sorted(files, key=lambda path: (-weight(path), path.name)):
        lightest = min(groups, key=lambda group: group[0])
        lightest[0] += weight(path)
        lightest[1].append(path)
    return [sorted(group[1]) for group in groups]


def python_files():
    """What a plain pytest run collects, less the browser rig, which has its own job."""
    return [path for path in sorted((ROOT / "tests").rglob("test_*.py")) if "ui_rig" not in path.parts]


def rig_files():
    return sorted((ROOT / "tests" / "ui_rig").glob("test_*.py"))


def python_checks(files, groups):
    """(name, files, pytest options, weight) for each pytest process: parts of the long files, then groups of the rest."""
    long = [path for path in files if path.name in PARTS]
    found = [(f"{path.name} {part}/{PARTS[path.name]}", [path],
              ("-p", "scripts.pytest_part", "--part", f"{part}/{PARTS[path.name]}"), weight(path) / PARTS[path.name])
             for path in long for part in range(1, PARTS[path.name] + 1)]
    rest = share([path for path in files if path not in long], groups)
    return found + [(f"{number}/{len(rest)}", group, (), sum(map(weight, group))) for number, group in enumerate(rest, 1)]


def is_doc(name):
    """Whether a changed file, as git names it, can only affect the tests in DOC_TESTS."""
    folder = name.split("/", 1)[0]
    if name.endswith(".md"):
        return folder not in CODE_FOLDERS
    return folder == "docs" and name.endswith((".gif", ".jpg", ".png", ".svg", ".webp"))


def only_docs_changed(root=ROOT):
    """Whether HEAD is a pull request's merge commit that changes nothing but docs. Any doubt means no."""
    def git(*arguments):
        return subprocess.run(["git", *arguments], cwd=root, check=True, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE).stdout.decode("utf-8")
    try:
        if len(git("rev-list", "--parents", "-n", "1", "HEAD").split()) != 3:
            return False
        # Without --no-renames, code moved into docs would show only its new name.
        names = [name for name in git("diff", "--name-only", "--no-renames", "-z", "HEAD^1", "HEAD").split("\0") if name]
    except (OSError, subprocess.CalledProcessError, UnicodeDecodeError):
        return False
    return bool(names) and all(map(is_doc, names))


def doc_checks():
    """What each shard runs for a docs-only change, so no shard passes without running anything."""
    return [("Python: tests that read docs", pytest_command([ROOT / "tests" / name for name in DOC_TESTS]))]


def pytest_command(files, *options):
    return [sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "--durations=5", *options,
            *(path.relative_to(ROOT).as_posix() for path in files)]


def run(command, env):
    started = time.monotonic()
    try:
        result = subprocess.run(command, cwd=ROOT, env=env, check=False, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        passed, output = result.returncode == 0, result.stdout.decode("utf-8", "replace")
    except OSError as exc:
        passed, output = False, f"Could not run: {exc}\n"
    return passed, output, time.monotonic() - started


def checks(only, shard):
    """(label, command) for every check asked for. A command of None is a failure: there was nothing to run."""
    number, count = shard
    found = []  # (label, command, weight)
    if only in (None, "main", "python"):
        found += [(f"Python {name}", pytest_command(files, *options), size)
                  for name, files, options, size in python_checks(python_files(), PYTHON_GROUPS)
                  ] or [("Python (none found)", None, 0)]
    if only in (None, "main", "node"):
        files = sorted((ROOT / "tests").glob("*.mjs"), key=lambda path: (-weight(path), path.name))
        found += [(f"Node: {path.name}", ["node", str(path)], NODE_SECONDS) for path in files
                  ] or [("Node tests (none found)", None, 0)]
    if only in (None, "main", "lint"):
        npx = "npx.cmd" if os.name == "nt" else "npx"
        found += [("Ruff", [sys.executable, "-m", "ruff", "check", "."], NODE_SECONDS),
                  ("ESLint", [npx, "--yes", "eslint@9.39.1", "token_tracker/static/*.js"], ESLINT_SECONDS)]
    if only == "rig":
        files = rig_files()
        parts = sum(PARTS.get(path.name, 1) for path in files if path.name in PARTS)
        found += [(f"Browser rig {name}", pytest_command(group, *options), size)
                  for name, group, options, size in python_checks(files, max(1, count - parts))
                  ] or [("Browser rig (none found)", None, 0)]
    # The heaviest check goes first, to the shard with the least so far, so every check runs in exactly one shard.
    shards = [[0, []] for _ in range(count)]
    for label, command, size in sorted(found, key=lambda check: (-check[2], check[0])):
        lightest = min(shards, key=lambda one: one[0])
        lightest[0] += size
        lightest[1].append((label, command))
    return shards[number - 1][1] or [(f"Nothing in shard {number}/{count}", None)]


def parse_shard(text):
    try:
        number, count = (int(part) for part in text.split("/"))
    except ValueError:
        raise argparse.ArgumentTypeError("use a form like 1/3") from None
    if not 1 <= number <= count:
        raise argparse.ArgumentTypeError("use a form like 1/3")
    return number, count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", choices=("main", "python", "node", "lint", "rig"),
                        help="main is everything but the browser rig, as with no --only")
    parser.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1), help="how many checks run at once")
    parser.add_argument("--shard", type=parse_shard, default=(1, 1), metavar="N/COUNT",
                        help="with --only, run one share of its checks")
    parser.add_argument("--docs-shortcut", action="store_true",
                        help="for CI: if the checked-out merge commit changes only docs, run just the tests that read them")
    args = parser.parse_args()
    if args.shard != (1, 1) and not args.only:
        parser.error("--shard needs --only")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    env = dict(ENV, TOKEN_TRACKER_UI_RIG="1") if args.only == "rig" else ENV
    # The browser tests have timing checks, so only one browser runs at a time.
    jobs = 1 if args.only == "rig" else args.jobs
    if args.docs_shortcut and only_docs_changed():
        print("Only docs changed: running the tests that read docs.", flush=True)
        todo = doc_checks()
    else:
        todo = checks(args.only, args.shard)
    results = []
    with ThreadPoolExecutor(max(1, jobs)) as pool:
        waiting = {}
        for label, command in todo:
            if command is None:
                results.append((label, False, 0))
            else:
                waiting[pool.submit(run, command, env)] = label
        # Each check prints whole once it ends, so parallel output never mixes.
        for done in as_completed(waiting):
            passed, output, seconds = done.result()
            print(f"\n== {waiting[done]} ({seconds:.0f}s) ==\n{output}", end="", flush=True)
            results.append((waiting[done], passed, seconds))
    print("\nCheck summary:")
    for label, passed, seconds in sorted(results, key=lambda result: (result[1], result[0])):
        print(f"  {'PASS' if passed else 'FAIL'} {label} ({seconds:.0f}s)")
    return 0 if results and all(passed for _, passed, _ in results) else 1


if __name__ == "__main__":
    sys.exit(main())
