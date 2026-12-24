"""The check runner must run every test file once and fail when anything in it fails."""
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


def test_rig_shards_cover_every_rig_file_once():
    files = [name for number in (1, 2, 3) for _, command in run_checks.checks("rig", (number, 3))
             for name in command if name.startswith("tests/")]
    assert sorted(files) == [path.relative_to(run_checks.ROOT).as_posix() for path in run_checks.rig_files()]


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
