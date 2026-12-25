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


# Only pull requests into master may take the shortcut. Another base could hold code that never ran every check.
SHORTCUT = " ${{ github.event_name == 'pull_request' && github.base_ref == 'master' && '--docs-shortcut' || '' }}"


def test_required_checks_pass_only_when_every_shard_did():
    """master requires `test (windows-latest)` and `test (macos-latest)`; both must depend on all the shards."""
    jobs = ci_jobs()
    shards, gate = jobs["checks"].splitlines(), jobs["test"].splitlines()
    for line in ("    runs-on: ${{ matrix.os }}",
                 "        run: python scripts/run_checks.py --only main --shard ${{ matrix.shard }}" + SHORTCUT):
        assert shards.count(line) == 1, line
    assert ("        run: python scripts/run_checks.py --only rig --shard ${{ matrix.shard }}/5" + SHORTCUT
            in jobs["ui-rig"].splitlines())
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
        assert jobs[name].count("--docs-shortcut") == 1
        assert "          fetch-depth: 2" in jobs[name].splitlines()


@pytest.mark.parametrize("name, expected", [
    ("README.md", True), ("CHANGELOG.md", True), ("docs/GUIDE.md", True), ("docs/images/widget.png", True),
    ("docs/images/a b.svg", True), ("assets/brand/RATIONALE.md", True),
    ("assets/brand/logo.svg", False), ("docs/tool.py", False), ("docs/images/page.html", False), ("requirements-dev.txt", False),
    ("token_tracker/notes.md", False), ("tests/ui_rig/README.md", False), (".github/pull_request_template.md", False),
    ("scripts/screenshots/README.md", False), ("README.md.py", False), ("docs", False)])
def test_what_counts_as_docs(name, expected):
    assert run_checks.is_doc(name) is expected


def git(repo, *arguments):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.autocrlf=false",
                           "-c", "commit.gpgsign=false", *arguments], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def pull_request(repo, change):
    """A repository checked out the way CI sees a pull request: a merge of its branch into a base that has moved on."""
    repo.mkdir()
    git(repo, "init", "-q", "-b", "master")
    (repo / "docs").mkdir()
    for name in ("README.md", "app.py", "docs/GUIDE.md"):
        (repo / name).write_text(f"{name}\n" * 20, encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "start")
    git(repo, "checkout", "-qb", "change")
    change(repo)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "change", "--allow-empty")
    git(repo, "checkout", "-q", "master")
    (repo / "other.py").write_text("moved = True\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "the base moved on")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", "change")
    return repo


def append(*names):
    def change(repo):
        for name in names:
            with (repo / name).open("a", encoding="utf-8") as file:
                file.write("more\n")
    return change


@pytest.mark.parametrize("change, expected", [
    (append("README.md", "docs/GUIDE.md"), True),
    (append("README.md", "app.py"), False),
    (lambda repo: (repo / "docs/GUIDE.md").unlink(), True),
    (lambda repo: (repo / "app.py").unlink(), False),
    (lambda repo: (repo / "app.py").rename(repo / "docs/app.md"), False),
    (lambda repo: None, False)],
    ids=["docs", "docs and code", "deleted doc", "deleted code", "code renamed to a doc", "nothing"])
def test_only_a_docs_change_takes_the_shortcut(tmp_path, change, expected):
    repo = pull_request(tmp_path / "repo", change)
    assert run_checks.only_docs_changed(repo) is expected
    # The way CI fetches it: this commit and its parents, nothing older.
    git(tmp_path, "clone", "-q", "--depth", "2", repo.as_uri(), "shallow")
    assert run_checks.only_docs_changed(tmp_path / "shallow") is expected


def test_any_doubt_about_the_change_means_every_check(tmp_path, monkeypatch):
    repo = pull_request(tmp_path / "repo", append("README.md"))
    git(tmp_path, "clone", "-q", "--depth", "1", repo.as_uri(), "no-base")
    assert not run_checks.only_docs_changed(tmp_path / "no-base")
    git(repo, "checkout", "-q", "change")  # a plain commit, not a merge
    assert not run_checks.only_docs_changed(repo)
    git(repo, "checkout", "-q", "master")
    assert run_checks.only_docs_changed(repo)
    assert not run_checks.only_docs_changed(tmp_path / "missing")
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(run_checks.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("git")))
    assert not run_checks.only_docs_changed(repo)


# These name docs without reading them.
NOT_READERS = {"test_asset_sync.py": "reads social-preview.png in assets/brand, not the one in docs/brand",
               "test_installer_build.py": "looks for the names inside release.yml",
               "test_run_checks.py": "uses the names in made-up repositories"}


def test_every_test_that_reads_docs_is_known():
    """Finds names of real docs and listings of tracked files. A run on master still covers an indirect read."""
    listed = subprocess.run(["git", "ls-files"], cwd=run_checks.ROOT, capture_output=True, text=True, check=False)
    if listed.returncode:
        pytest.skip("not a git checkout")
    docs = [name for name in listed.stdout.splitlines() if run_checks.is_doc(name)]
    patterns = [re.escape(name) for name in docs] + [r'"docs"', r"ls-files"]
    # A bare file name counts when quoted, as in ROOT / "docs" / "GUIDE.md".
    patterns += [f"[\"'/]{re.escape(name.rsplit('/', 1)[-1])}[\"']" for name in docs]
    reads = re.compile("|".join(patterns))
    tests = [path for path in (run_checks.ROOT / "tests").rglob("*") if path.suffix in (".py", ".mjs")]
    # A comment that names a doc isn't a read.
    found = {path.name for path in tests if reads.search("\n".join(
        line for line in path.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith(("#", "//"))))}
    assert found == set(run_checks.DOC_TESTS) | set(NOT_READERS)


def run_main(monkeypatch, *arguments):
    """The commands main() starts, without running them."""
    started = []
    monkeypatch.setattr(run_checks, "run", lambda command, env: (started.append(command), (True, "", 0))[1])
    monkeypatch.setattr(sys, "argv", ["run_checks.py", *arguments])
    assert run_checks.main() == 0
    return started


@pytest.mark.parametrize("only, shard", [("main", "1/3"), ("main", "3/3"), ("rig", "1/5"), ("rig", "5/5")])
def test_a_docs_only_shard_runs_the_doc_tests_and_any_other_runs_everything(monkeypatch, only, shard):
    monkeypatch.setattr(run_checks, "only_docs_changed", lambda: True)
    [command] = run_main(monkeypatch, "--only", only, "--shard", shard, "--docs-shortcut")
    assert [name for name in command if name.startswith("tests/")] == [f"tests/{name}" for name in run_checks.DOC_TESTS]
    everything = sorted(command for _, command in run_checks.checks(only, run_checks.parse_shard(shard)))
    assert sorted(run_main(monkeypatch, "--only", only, "--shard", shard)) == everything  # not asked for
    monkeypatch.setattr(run_checks, "only_docs_changed", lambda: False)
    assert sorted(run_main(monkeypatch, "--only", only, "--shard", shard, "--docs-shortcut")) == everything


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
