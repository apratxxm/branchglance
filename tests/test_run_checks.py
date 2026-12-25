"""The check runner must run every test file once and fail when anything in it fails."""
import json
import re
import subprocess
import sys

import pytest

from scripts import run_checks


def test_every_test_file_lands_in_exactly_one_group():
    tests = run_checks.ROOT / "tests"
    grouped = [path for group in run_checks.share(run_checks.python_files(), run_checks.PYTHON_GROUPS) for path in group]
    rig = [path for group in run_checks.share(run_checks.rig_files(), 3) for path in group]
    assert sorted(grouped + rig) == sorted(tests.rglob("test_*.py"))
    assert grouped and rig and not set(grouped) & set(rig)


def ci_jobs():
    """Each ci.yml job's lines without comments, so a commented-out shard counts as gone."""
    text = (run_checks.ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    lines = [line.split(" #")[0].rstrip() for line in text.splitlines() if not line.lstrip().startswith("#")]
    jobs = "\n".join(lines).split("\njobs:\n", 1)[1]
    parts = re.split(r"^  ([\w-]+):$", jobs, flags=re.M)
    return dict(zip(parts[1::2], parts[2::2]))


def ci_shards(only):
    """The shards ci.yml really asks for, so a wrong count there fails here."""
    found = {}
    if only == "rig":
        block = ci_jobs()["ui-rig"]
        numbers = json.loads(re.search(r"shard: (\[.*?\])", block).group(1))
        count = int(re.search(r"--only rig --shard \$\{\{ matrix\.shard \}\}/(\d+)", block).group(1))
        return {"windows": [(number, count) for number in numbers]}
    for system, shard in re.findall(r"- \{ os: (\w+)-latest, shard: (\d+/\d+) \}", ci_jobs()["checks"]):
        found.setdefault(system, []).append(run_checks.parse_shard(shard))
    return found


@pytest.mark.parametrize("only, systems", [("main", {"windows", "macos"}), ("rig", {"windows"})])
def test_ci_shards_run_every_check_exactly_once(only, systems):
    shards = ci_shards(only)
    assert set(shards) == systems
    whole = sorted(run_checks.checks(only, (1, 1)))
    for wanted in shards.values():
        count = wanted[0][1]
        assert wanted == [(number, count) for number in range(1, count + 1)]
        split = [check for shard in wanted for check in run_checks.checks(only, shard)]
        assert all(command for _, command in split)
        if only == "main":
            assert sorted(split) == whole
        # Each file is run whole once, or as every one of its parts once.
        runs = {}
        for _, command in split:
            part = command[command.index("--part") + 1] if "--part" in command else "whole"
            for name in command:
                if name.startswith("tests/") and name.endswith(".py"):
                    runs.setdefault(name, []).append(part)
        files = run_checks.rig_files() if only == "rig" else run_checks.python_files()
        assert sorted(runs) == sorted(path.relative_to(run_checks.ROOT).as_posix() for path in files)
        for name, parts in runs.items():
            size = run_checks.PARTS.get(name.rsplit("/", 1)[1])
            assert sorted(parts) == ([f"{n}/{size}" for n in range(1, size + 1)] if size else ["whole"]), name


def test_required_checks_pass_only_when_every_shard_did():
    """master requires `test (windows-latest)` and `test (macos-latest)`; both must depend on all the shards."""
    jobs = ci_jobs()
    shards, gate = jobs["checks"].splitlines(), jobs["test"].splitlines()
    for line in ("    runs-on: ${{ matrix.os }}",
                 "        run: python scripts/run_checks.py --only main --shard ${{ matrix.shard }}"):
        assert shards.count(line) == 1, line
    assert "        run: python scripts/run_checks.py --only rig --shard ${{ matrix.shard }}/5" in jobs["ui-rig"].splitlines()
    assert [line for line in gate if line.strip()] == [
        "    needs: checks",
        "    if: ${{ always() }}",
        "    strategy:",
        "      fail-fast: false",
        "      matrix:",
        "        os: [windows-latest, macos-latest]",
        "    runs-on: ubuntu-latest",
        "    steps:",
        "      - name: Require every shard",
        "        env:",
        "          RESULT: ${{ needs.checks.result }}",
        '        run: test "$RESULT" = success',
    ]
    for name in ("checks", "ui-rig"):
        assert "continue-on-error" not in jobs[name]
        assert not re.search(r"^\s*(- )?if:", jobs[name], flags=re.M)


def test_main_holds_every_node_and_lint_check():
    labels = [label for label, _ in run_checks.checks("main", (1, 1))]
    assert len(labels) == len(set(labels))
    assert {"Ruff", "ESLint"} <= set(labels)
    assert {label for label in labels if label.startswith("Node: ")} == {
        f"Node: {path.name}" for path in (run_checks.ROOT / "tests").glob("*.mjs")}
    assert sorted(run_checks.checks(None, (1, 1))) == sorted(run_checks.checks("main", (1, 1)))


def test_the_parts_of_a_file_hold_each_test_once(tmp_path):
    (tmp_path / "test_many.py").write_text(
        "import pytest\n@pytest.mark.parametrize('n', range(7))\ndef test_n(n):\n    print(f'ran {n}.')\n", encoding="utf-8")

    def ran(part):
        result = subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-s", "-p", "no:cacheprovider", "-p", "scripts.pytest_part",
                                 "--part", part, "--rootdir", str(tmp_path), str(tmp_path / "test_many.py")],
                                cwd=run_checks.ROOT, capture_output=True, text=True, check=False)
        return result.returncode, [int(n) for n in re.findall(r"ran (\d)\.", result.stdout)]

    parts = [ran(f"{number}/3") for number in (1, 2, 3)]
    assert [code for code, _ in parts] == [0, 0, 0]
    assert sorted(n for _, numbers in parts for n in numbers) == list(range(7))
    assert ran("8/8") == (5, [])  # an empty part fails the check instead of passing unnoticed


@pytest.mark.parametrize("codes, expected", [((0, 0), 0), ((0, 3), 1), ((3, 0), 1), ((), 1)])
def test_one_failing_check_fails_the_run(monkeypatch, capsys, codes, expected):
    todo = [(f"check {i}", [sys.executable, "-c", f"print('ran {i}'); raise SystemExit({code})"])
            for i, code in enumerate(codes)]
    monkeypatch.setattr(run_checks, "checks", lambda only, shard: todo)
    monkeypatch.setattr(sys, "argv", ["run_checks.py"])
    assert run_checks.main() == expected
    out = capsys.readouterr().out
    assert all(f"ran {i}" in out for i in range(len(codes)))
    assert out.count("FAIL") == sum(code != 0 for code in codes)


@pytest.mark.parametrize("command", [None, ["no-such-program-branchglance"]])
def test_a_check_that_cannot_run_is_a_failure(monkeypatch, command):
    monkeypatch.setattr(run_checks, "checks", lambda only, shard: [("missing", command)])
    monkeypatch.setattr(sys, "argv", ["run_checks.py"])
    assert run_checks.main() == 1


@pytest.mark.parametrize("arguments", [["--only", "rig", "--shard", "4/3"], ["--only", "rig", "--shard", "0/3"], ["--shard", "1/3"]])
def test_a_wrong_shard_is_refused(arguments):
    result = subprocess.run([sys.executable, "-B", str(run_checks.ROOT / "scripts" / "run_checks.py"), *arguments],
                            capture_output=True, check=False)
    assert result.returncode == 2
