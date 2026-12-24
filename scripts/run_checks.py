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
# Test files are shared out by size, a fair guess at their time. These run longer than they look.
SLOW = {"test_ledger_ingest.py": 4}
# More groups than run at once, so one slow group doesn't leave the rest waiting.
PYTHON_GROUPS = 8


def weight(path):
    return path.stat().st_size * SLOW.get(path.name, 1)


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


def pytest_command(files, *options):
    return [sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", *options,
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
    found = []
    if only in (None, "python"):
        groups = share(python_files(), PYTHON_GROUPS)
        found += [(f"Python {number}/{len(groups)}", pytest_command(files))
                  for number, files in enumerate(groups, 1)] or [("Python (none found)", None)]
    if only in (None, "node"):
        files = sorted((ROOT / "tests").glob("*.mjs"), key=lambda path: (-weight(path), path.name))
        found += [(f"Node: {path.name}", ["node", str(path)]) for path in files] or [("Node tests (none found)", None)]
    if only in (None, "lint"):
        npx = "npx.cmd" if os.name == "nt" else "npx"
        found += [("Ruff", [sys.executable, "-m", "ruff", "check", "."]),
                  ("ESLint", [npx, "--yes", "eslint@9.39.1", "token_tracker/static/*.js"])]
    if only == "rig":
        number, count = shard
        groups = share(rig_files(), count)
        found.append((f"Browser rig {number}/{count}", pytest_command(groups[number - 1]) if number <= len(groups) else None))
    return found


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
    parser.add_argument("--only", choices=("python", "node", "lint", "rig"))
    parser.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1), help="how many checks run at once")
    parser.add_argument("--shard", type=parse_shard, default=(1, 1), metavar="N/COUNT",
                        help="with --only rig, run one share of its files")
    args = parser.parse_args()
    if args.shard != (1, 1) and args.only != "rig":
        parser.error("--shard needs --only rig")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    env = dict(ENV, TOKEN_TRACKER_UI_RIG="1") if args.only == "rig" else ENV
    todo, results = checks(args.only, args.shard), []
    with ThreadPoolExecutor(max(1, args.jobs)) as pool:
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
