"""Install, remove and report Branchglance's Claude Code hooks in user settings.

Safety rules:
* Only ``~/.claude/settings.json`` (user scope) is touched, never project,
  local or managed settings.
* Only matcher groups whose every hook is a Branchglance invocation with the
  standalone ``--branchglance-hook`` argument are ours. Groups with
  any other hook are user-owned and never edited.
* Refuse on an unparseable or non-object settings file, and when any path
  component from %USERPROFILE% down to settings.json is a symlink, junction
  or other reparse point.
* Writes use a bounded compare-before-replace protocol: capture bytes and file
  identity, write a unique backup and temp file, then immediately re-read and
  compare before replacement. A concurrent edit restarts the transform.
* The consent marker (what lets the hook write anything) is created last on
  install and removed on uninstall.

Two forms of the same command are written. The bash form is one shell string,
run through Git Bash. The exec form (Windows, installed builds) is the program
plus ``args``, which Claude Code starts without a shell.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import claude_hook, product
from .product import claude_config_dir, claude_config_override

MARKER = "--branchglance-hook"
HOOK_TIMEOUT_SECONDS = 10  # Claude Code's own bound; the hook also self-exits sooner
WRITE_SAFETY = ("Best-effort compare-and-swap: bytes and file identity are rechecked immediately before replacement, "
                "concurrent edits are retried, but this is not atomic CAS against another process.")
EVENTS = (
    "SessionStart", "SessionEnd", "UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure",
    "PermissionRequest", "Notification", "Stop", "StopFailure", "SubagentStart", "SubagentStop",
    "PreCompact", "PostCompact",
)
EXEC_FORM_MINIMUM = (2, 1, 139)  # the first Claude Code that reads a hook's ``args``
TOO_OLD = "claude_too_old"
GIT_BASH_REMOVED = "git_bash_removed"
SOURCE_NEEDS_GIT_BASH = "source_needs_git_bash"
SESSION_DAYS = 30
SCAN_SECONDS = 6.0
SCAN_BYTES = 4 * 1024 ** 3
SCAN_LINE_BYTES = 32 * 1024 ** 2
VERSION_SECONDS = 5.0


class HookInstallError(Exception):
    """The settings file cannot be edited safely; nothing was changed.

    ``code`` names a refusal the settings page explains; ``version`` is the
    Claude Code version behind ``claude_too_old``.
    """

    def __init__(self, message: str, code: str | None = None, version: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.version = version


class _ConcurrentSettingsEdit(Exception):
    """The target changed while one consistent snapshot was being captured."""


@dataclass(frozen=True)
class _SettingsSnapshot:
    raw: bytes | None
    digest: str | None
    mtime_ns: int | None
    device: int | None
    inode: int | None
    size: int | None

    def matches(self, other: "_SettingsSnapshot") -> bool:
        return (self.raw == other.raw and self.digest == other.digest and self.mtime_ns == other.mtime_ns
                and self.device == other.device and self.inode == other.inode and self.size == other.size)


def default_settings_path() -> Path:
    return claude_config_dir() / "settings.json"


def _bash_quote(value: str | os.PathLike[str]) -> str:
    """Single-quote one literal shell argument for Claude's bash hook runner."""
    return "'" + os.fspath(value).replace("'", "'\"'\"'") + "'"


def default_command(executable: str | os.PathLike[str] | None = None,
                   script: str | os.PathLike[str] | None = None) -> str:
    """Stable hook command: the frozen launcher, or the hook script in a source checkout."""
    if getattr(sys, "frozen", False):
        from . import product
        launcher = executable or product.launcher_path().as_posix()
        return f"{_bash_quote(str(launcher).replace(chr(92), '/'))} --claude-hook {MARKER}"
    executable = executable or Path(sys.executable).as_posix()
    script = script or Path(claude_hook.__file__).resolve().as_posix()
    return f"{_bash_quote(executable)} {_bash_quote(script)} {MARKER}"


def _group(command: str, exec_form: bool = False) -> dict[str, Any]:
    # "shell": "bash" pins Claude Code to Git Bash; the command is bash-quoted
    # and must never be run by the PowerShell fallback. With "args" Claude Code
    # ignores it. A version that doesn't know "args" hands the bare path to bash,
    # which drops the backslashes and finds nothing to run.
    hook: dict[str, Any] = {"type": "command", "command": command}
    if exec_form:
        program, *arguments = shlex.split(command, posix=True)
        hook.update(command=program.replace("/", "\\"), args=arguments)
    hook.update({"shell": "bash", "async": True, "timeout": HOOK_TIMEOUT_SECONDS})
    return {"hooks": [hook]}


# ------------------------------------------------------------ capabilities

def find_git_bash() -> str | None:
    """Path of the Git Bash that Claude Code runs hooks with, or None."""
    if os.name != "nt":
        return shutil.which("bash")
    candidates: list[Path] = []
    configured = os.environ.get("CLAUDE_CODE_GIT_BASH_PATH")
    if configured:
        candidates.append(Path(configured))
    git = shutil.which("git")
    if git:
        git_dir = Path(git).resolve().parent  # .../Git/cmd or .../Git/bin
        candidates += [git_dir / "bash.exe", git_dir.parent / "bin" / "bash.exe"]
    for variable in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(variable)
        if base:
            sub = Path(base) / ("Programs/Git" if variable == "LOCALAPPDATA" else "Git")
            candidates.append(sub / "bin" / "bash.exe")
    found = shutil.which("bash")
    if found:
        lowered = found.lower().replace("/", "\\")
        # System32\bash.exe and the WindowsApps alias are WSL, not Git Bash.
        if "\\system32\\" not in lowered and "\\windowsapps\\" not in lowered:
            candidates.append(Path(found))
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def _launcher_supports_hook() -> bool:
    """Whether a frozen build's launcher implements ``--claude-hook``.

    The packaging lane sets ``product.CLAUDE_HOOK_LAUNCHER``; until then a
    frozen install would write hook commands nothing can run.
    """
    try:
        from . import product  # type: ignore[attr-defined]
    except ImportError:
        return False
    return getattr(product, "CLAUDE_HOOK_LAUNCHER", False) is True


# ------------------------------------------------------- Claude Code version

_VERSION = re.compile(r"\s*v?([0-9]{1,6})\.([0-9]{1,6})\.([0-9]{1,6})(?![0-9.])")
_VERSION_KEY = b'"version"'
_VERSION_FIELD = re.compile(rb'"version"\s*:\s*"([^"\\]{1,64})"')


def _parse_version(text: str) -> tuple[int, int, int] | None:
    match = _VERSION.match(text)
    return (int(match[1]), int(match[2]), int(match[3])) if match else None


@dataclass
class _SessionVersions:
    seen: set[tuple[int, int, int]] = field(default_factory=set)
    complete: bool = True  # every recent transcript was read and every version understood


def _recent_transcripts(root: Path, since: float, deadline: float, result: _SessionVersions) -> list[Path]:
    def failed(error: OSError) -> None:
        if not isinstance(error, FileNotFoundError):
            result.complete = False

    found: list[tuple[float, str]] = []
    for directory, _names, files in os.walk(root, onerror=failed):
        if time.monotonic() > deadline:
            result.complete = False
            break
        for name in files:
            if name.endswith(".jsonl"):
                path = os.path.join(directory, name)
                try:
                    modified = os.stat(path).st_mtime
                except OSError as exc:
                    failed(exc)
                    continue
                if modified >= since:
                    found.append((modified, path))
    return [Path(path) for _modified, path in sorted(found, reverse=True)]


def _session_versions(stop, now: float | None = None) -> _SessionVersions:
    """Claude Code versions named by recent transcripts, newest file first.

    ``stop(version)`` ends the search early once one version settles the
    question. Reads stay inside a time and byte limit; reaching it leaves the
    result incomplete.
    """
    result = _SessionVersions()
    deadline = time.monotonic() + SCAN_SECONDS
    since = (time.time() if now is None else now) - SESSION_DAYS * 86400
    left = SCAN_BYTES
    known: set[bytes] = set()
    for path in _recent_transcripts(claude_config_dir() / "projects", since, deadline, result):
        try:
            with path.open("rb") as handle:
                while line := handle.readline(SCAN_LINE_BYTES):
                    left -= len(line)
                    if left < 0 or time.monotonic() > deadline:
                        result.complete = False
                        return result
                    if len(line) == SCAN_LINE_BYTES and not line.endswith(b"\n"):
                        result.complete = False
                        break
                    version = _line_version(line, known)
                    if version is None:
                        continue
                    parsed = _parse_version(version)
                    if parsed is None:
                        result.complete = False
                        continue
                    result.seen.add(parsed)
                    if stop(parsed):
                        return result
        except FileNotFoundError:
            continue
        except OSError:
            result.complete = False
    return result


def _line_version(line: bytes, known: set[bytes]) -> str | None:
    """A version this transcript line adds, or None. Only the record's own field
    counts, so a new value is checked against the parsed line."""
    at = line.find(_VERSION_KEY)
    while at >= 0:
        match = _VERSION_FIELD.match(line, at)
        if match and match[1] not in known:
            try:
                record = json.loads(line)
            except (ValueError, RecursionError):
                return None
            version = record.get("version") if isinstance(record, dict) else None
            if not isinstance(version, str) or version.encode("utf-8", "replace") in known:
                return None
            known.add(version.encode("utf-8", "replace"))
            return version
        at = line.find(_VERSION_KEY, at + len(_VERSION_KEY))
    return None


def _claude_copies() -> list[Path]:
    """Claude Code programs to ask for a version: PATH, ~/.local/bin, then npm."""
    folders = [Path(entry.strip('"')) for entry in os.environ.get("PATH", "").split(os.pathsep) if entry.strip('"')]
    folders.append(Path.home() / ".local" / "bin")
    folders.append(Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "npm")
    copies: list[Path] = []
    for folder in folders:
        # Claude Desktop's WindowsApps alias opens the desktop app.
        if not folder.is_absolute() or "\\windowsapps" in str(folder).lower():
            continue
        for name in ("claude.exe", "claude.cmd"):
            copy_path = folder / name
            if copy_path not in copies and copy_path.is_file():
                copies.append(copy_path)
    return copies


def _version_output(path: Path, seconds: float) -> str:
    """What ``claude --version`` prints; "" if it fails or takes too long.

    npm's claude.cmd starts node below cmd.exe. A pipe would stay open until
    node ends, however long that takes, so the output goes to a file, and a
    late copy is ended together with what it started.
    """
    # cmd.exe runs a .cmd and would act on these characters in its path.
    if path.suffix.lower() == ".cmd" and any(mark in str(path) for mark in "&^%"):
        return ""
    with tempfile.TemporaryFile() as output:
        process = subprocess.Popen([str(path), "--version"], cwd=path.parent, stdin=subprocess.DEVNULL,
                                   stdout=output, stderr=subprocess.DEVNULL,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            code = process.wait(seconds)
        except subprocess.TimeoutExpired:
            _end_tree(process)
            return ""
        output.seek(0)
        return output.read(4096).decode("utf-8", "replace") if code == 0 else ""


def _end_tree(process: subprocess.Popen) -> None:
    if os.name == "nt":
        taskkill = Path(os.environ.get("SystemRoot") or r"C:\Windows") / "System32" / "taskkill.exe"
        try:
            subprocess.run([str(taskkill), "/F", "/T", "/PID", str(process.pid)], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError):
            pass
    process.kill()


def _copy_versions() -> Iterator[tuple[int, int, int] | None]:
    """The version of each copy, asked for one at a time. None means unknown:
    it named no version, could not be run, or the time limit was reached."""
    copies = _claude_copies()
    deadline = time.monotonic() + VERSION_SECONDS
    for path in copies:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            yield None
            return
        try:
            yield _parse_version(_version_output(path, remaining))
        except (OSError, subprocess.SubprocessError):
            yield None


def _installed_version() -> tuple[bool, tuple[int, int, int] | None]:
    """(a copy was found, the version the first readable copy reports)."""
    found = False
    for version in _copy_versions():
        found = True
        if version:
            return True, version
    return found, None


def _use_exec_form(git_bash: str | None) -> bool:
    """Whether to write the exec form; refuses when nothing here could run it.

    With Git Bash the bash form always works, so exec needs proof that every
    Claude Code in use, and every installed copy, reads ``args``. Without it
    exec is the only choice.
    Source checkouts keep bash: started without arguments, the launcher does
    nothing, but python.exe would run the hook's input as a program.
    """
    if os.name != "nt" or not getattr(sys, "frozen", False):
        return False
    if git_bash is not None:
        sessions = _session_versions(lambda version: version < EXEC_FORM_MINIMUM)
        if not sessions.complete or not sessions.seen or min(sessions.seen) < EXEC_FORM_MINIMUM:
            return False
        return all(version is not None and version >= EXEC_FORM_MINIMUM for version in _copy_versions())
    seen = _session_versions(lambda version: version >= EXEC_FORM_MINIMUM).seen
    if not seen or max(seen) < EXEC_FORM_MINIMUM:
        version = _installed_version()[1]
        seen = seen | ({version} if version else set())
    if seen and max(seen) < EXEC_FORM_MINIMUM:
        newest = ".".join(map(str, max(seen)))
        raise HookInstallError(f"blocked: Claude Code {newest} needs Git Bash to run Branchglance hooks; "
                               f"{'.'.join(map(str, EXEC_FORM_MINIMUM))} or later does not", TOO_OLD, newest)
    return True


# ------------------------------------------------------------- ownership

def _norm_exe(value: str) -> str:
    return os.path.normcase(value.replace("\\", "/")).replace("\\", "/")


def _shell_words(command: Any) -> list[str] | None:
    if not isinstance(command, str):
        return None
    try:
        return shlex.split(command, posix=True) or None
    except ValueError:
        return None


def _hook_words(hook: Any) -> list[str] | None:
    """The program and arguments a hook runs, for either form."""
    if not isinstance(hook, dict):
        return None
    if "args" not in hook:
        return _shell_words(hook.get("command"))
    command, arguments = hook.get("command"), hook["args"]
    if (not isinstance(command, str) or not isinstance(arguments, list)
            or not all(isinstance(value, str) for value in arguments)):
        return None
    return [command, *arguments]


def _executable_of(command: Any) -> str | None:
    words = _shell_words(command)
    return _norm_exe(words[0]) if words else None


def default_executables() -> frozenset[str]:
    """The configured launcher (frozen) or this checkout's interpreter (dev)."""
    found = {_norm_exe(Path(sys.executable).as_posix())}
    default_exe = _executable_of(default_command())
    if default_exe:
        found.add(default_exe)
    return frozenset(found)


def _hooks(group: Any) -> list[Any]:
    hooks = group.get("hooks") if isinstance(group, dict) else None
    return hooks if isinstance(hooks, list) else []


def is_ours(group: Any, executables: frozenset[str] | set[str] | None = None) -> bool:
    known = default_executables() if executables is None else executables
    hooks = _hooks(group)
    return bool(hooks) and all(_is_branchglance_call(_hook_words(hook), known) for hook in hooks)


def _is_branchglance_call(words: list[str] | None, executables: frozenset[str] | set[str] | None = None) -> bool:
    if not words or MARKER not in words:
        return False
    if executables is not None and _norm_exe(words[0]) not in executables:
        return False
    # The frozen launcher's mode flag, ``-m token_tracker.claude_hook``, or the
    # hook script itself as the first argument after the interpreter.
    return ("--claude-hook" in words
            or any(words[i:i + 2] == ["-m", "token_tracker.claude_hook"] for i in range(len(words) - 1))
            or (len(words) >= 2 and words[1].replace("\\", "/").rsplit("/", 1)[-1] == "claude_hook.py"))


def _touches_marker(group: Any) -> bool:
    for hook in _hooks(group):
        if not isinstance(hook, dict):
            continue
        arguments = hook.get("args")
        if MARKER in (_shell_words(hook.get("command")) or []):
            return True
        if MARKER in (arguments if isinstance(arguments, list) else _shell_words(arguments) or []):
            return True
    return False


def _needs_bash(group: Any) -> bool:
    return any("args" not in hook for hook in _hooks(group) if isinstance(hook, dict))


# --------------------------------------------------------------------- files

def _is_reparse(path: Path, info: os.stat_result) -> bool:
    return os.path.islink(path) or product.info_is_reparse(info)


def _chain_root(absolute: Path) -> Path:
    """%USERPROFILE% when settings live under it (the normal case), else the volume root."""
    try:
        home = Path(os.path.abspath(Path.home()))
        absolute.relative_to(home)
        return home
    except (ValueError, RuntimeError, OSError):
        return Path(absolute.anchor)


def _validate_path_chain(path: Path) -> None:
    """Refuse symlink/junction components from %USERPROFILE% down to settings."""
    absolute = Path(os.path.abspath(path))
    cursor = _chain_root(absolute)
    for part in absolute.parts[len(cursor.parts):]:
        cursor = cursor / part
        try:
            info = cursor.lstat()
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise HookInstallError("cannot validate settings path chain") from exc
        if _is_reparse(cursor, info):
            raise HookInstallError("settings path contains a symlink or reparse point; refusing to edit it")


def _snapshot_file(path: Path) -> _SettingsSnapshot:
    """Capture bytes and identity from one stable regular-file observation."""
    _validate_path_chain(path)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return _SettingsSnapshot(None, None, None, None, None, None)
    except OSError as exc:
        raise HookInstallError(f"cannot inspect settings.json ({exc.__class__.__name__})") from None
    if _is_reparse(path, info):
        raise HookInstallError("settings.json is a symlink or reparse point; refusing to edit it")
    if not stat.S_ISREG(info.st_mode):
        raise HookInstallError("settings.json is not a regular file")
    try:
        raw = path.read_bytes()
    except OSError as exc:
        if isinstance(exc, FileNotFoundError):
            raise _ConcurrentSettingsEdit from None
        raise HookInstallError(f"cannot read settings.json ({exc.__class__.__name__})") from None
    try:
        after = path.lstat()
    except FileNotFoundError:
        raise _ConcurrentSettingsEdit from None
    except OSError as exc:
        raise HookInstallError(f"cannot recheck settings.json ({exc.__class__.__name__})") from None
    if _is_reparse(path, after) or not stat.S_ISREG(after.st_mode):
        raise HookInstallError("settings.json changed to an unsafe file; aborted")
    before_identity = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
    after_identity = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
    if before_identity != after_identity or len(raw) != after.st_size:
        raise _ConcurrentSettingsEdit
    return _SettingsSnapshot(raw, _digest(raw), after.st_mtime_ns, after.st_dev, after.st_ino, after.st_size)


def _parse_snapshot(snapshot: _SettingsSnapshot) -> tuple[dict[str, Any], bool]:
    raw = snapshot.raw
    if raw is None:
        return {}, False
    bom = raw.startswith(b"\xef\xbb\xbf")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HookInstallError("settings.json is not valid UTF-8") from exc
    if not text.strip():
        return {}, bom
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise HookInstallError("settings.json is not parseable JSON; refusing to edit it") from exc
    if not isinstance(data, dict):
        raise HookInstallError("settings.json root is not an object")
    hooks = data.get("hooks")
    if hooks is not None and not isinstance(hooks, dict):
        raise HookInstallError("settings.json 'hooks' is not an object")
    for event, groups in (hooks or {}).items():
        if not isinstance(groups, list):
            raise HookInstallError(f"hooks.{event} is not a list")
    return data, bom


def _read_versioned(path: Path) -> tuple[_SettingsSnapshot, dict[str, Any], bool]:
    snapshot = _snapshot_file(path)
    data, bom = _parse_snapshot(snapshot)
    return snapshot, data, bom


def _read(path: Path) -> tuple[bytes | None, dict[str, Any], bool]:
    """(raw bytes or None, parsed settings, had_bom). Refuses unsafe files."""
    snapshot, data, bom = _read_versioned(path)
    return snapshot.raw, data, bom


def preflight_statusline_connect(settings_path: str | os.PathLike[str] | None = None) -> None:
    """Refuse chaining until Claude Code's shell invocation can be reproduced.

    This preflight does not connect a status line or write any files. An absent
    statusLine is safe to proceed with; callers must still perform their own
    guarded, conflict-checked write.
    """
    path = Path(settings_path) if settings_path is not None else claude_config_dir() / "settings.json"
    try:
        _, data, _ = _read_versioned(path)
    except _ConcurrentSettingsEdit:
        raise HookInstallError("settings.json changed while reading; connect refused") from None
    if "statusLine" in data:
        raise HookInstallError(
            "Cannot safely chain the existing status line because Claude Code's shell "
            "invocation could not be established. Keep the current status line and "
            "configure the Branchglance helper manually instead."
        )


def _serialize(data: dict[str, Any], bom: bool, original: bytes | None = None) -> bytes:
    if original is None:
        indent, compact, newline, trailing_newline, ensure_ascii = 2, False, "\n", True, False
    else:
        source = original.decode("utf-8-sig")
        newline = "\r\n" if "\r\n" in source else "\n"
        trailing_newline = source.endswith(("\n", "\r"))
        match = re.search(r"(?m)^([ \t]+)\"[^\"\r\n]+\"\s*:", source)
        indent = match.group(1) if match else 2
        compact = not ("\n" in source or "\r" in source)
        ensure_ascii = not any(ord(char) > 127 for char in source)
    options = ({"separators": (",", ":")} if compact else {"indent": indent})
    text = json.dumps(data, ensure_ascii=ensure_ascii, **options)
    if newline != "\n":
        text = text.replace("\n", newline)
    if trailing_newline:
        text += newline
    return (b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8")


def _digest(raw: bytes | None) -> str | None:
    return hashlib.sha256(raw).hexdigest() if raw is not None else None


def _exclusive_file(path: Path, payload: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    try:
        view = memoryview(payload)
        while view:
            count = os.write(fd, view)
            if count <= 0:
                raise OSError("short write")
            view = view[count:]
        os.fsync(fd)
    finally:
        os.close(fd)


def _unique_adjacent(path: Path, tag: str, payload: bytes) -> Path:
    for _ in range(32):
        candidate = path.with_name(f"{path.name}.branchglance-{tag}-{secrets.token_hex(8)}")
        try:
            _exclusive_file(candidate, payload)
            return candidate
        except FileExistsError:
            continue
    raise HookInstallError(f"could not create a unique {tag} file")


KEEP_BACKUPS = 5


def _backup_pattern(path: Path) -> re.Pattern[str]:
    return re.compile(re.escape(path.name) + r"\.branchglance-backup-\d{8}-\d{6}-[0-9a-f]{16}")


def _prune_backups(path: Path, keep: int = KEEP_BACKUPS) -> list[str]:
    """Delete all but the newest ``keep`` backups matching our exact name pattern.

    Only regular files are removed; links, directories and anything not
    matching the pattern are left alone. Failures are ignored.
    """
    pattern = _backup_pattern(path)
    found: list[tuple[str, Path]] = []
    try:
        with os.scandir(path.parent) as entries:
            for entry in entries:
                if pattern.fullmatch(entry.name) and entry.is_file(follow_symlinks=False):
                    info = entry.stat(follow_symlinks=False)
                    if _is_reparse(Path(entry.path), info):
                        continue
                    stamp = entry.name[len(path.name) + len(".branchglance-backup-"):][:15]
                    found.append((stamp + f"{info.st_mtime_ns:020d}", Path(entry.path)))
    except OSError:
        return []
    removed = []
    for _key, old in sorted(found)[:-keep] if keep > 0 else sorted(found):
        try:
            old.unlink()
            removed.append(old.name)
        except OSError:
            pass
    return removed


def _replace_with_retry(temp: Path, path: Path, expected: _SettingsSnapshot) -> None:
    """Recheck and replace, briefly retrying Windows sharing violations."""
    for retry in range(3):
        current = _snapshot_file(path)
        if not expected.matches(current):
            raise _ConcurrentSettingsEdit
        try:
            os.replace(temp, path)
            return
        except PermissionError:
            if retry == 2:
                raise
            time.sleep(0.025 * (retry + 1))


def _json_equal(left: Any, right: Any) -> bool:
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_json_equal(left[k], right[k]) for k in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(_json_equal(a, b) for a, b in zip(left, right))
    return left == right


def _verify_only_owned_changed(before: dict[str, Any], payload: bytes, known: frozenset[str]) -> None:
    try:
        after = json.loads(payload.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError, AttributeError):
        raise HookInstallError("internal check failed: edited settings are not valid JSON; nothing was written") from None
    if not isinstance(after, dict):
        raise HookInstallError("internal check failed: edited settings are not an object; nothing was written")
    hooks = after.get("hooks", {})
    if (not isinstance(hooks, dict) or any(
            not isinstance(groups, list) or any(
                not isinstance(group, dict) or not isinstance(group.get("hooks"), list)
                or any(not isinstance(hook, dict) for hook in group["hooks"])
                for group in groups)
            for groups in hooks.values())):
        raise HookInstallError("internal check failed: edited hooks have an invalid shape; nothing was written")
    if not _json_equal({k: v for k, v in before.items() if k != "hooks"},
                       {k: v for k, v in after.items() if k != "hooks"}):
        raise HookInstallError("internal check failed: a non-hook setting would change; nothing was written")
    old_hooks = before.get("hooks") or {}
    for event in old_hooks.keys() | hooks.keys():
        old_groups = [group for group in old_hooks.get(event, []) if not is_ours(group, known)]
        new_groups = [group for group in hooks.get(event, []) if not is_ours(group, known)]
        if not _json_equal(old_groups, new_groups):
            raise HookInstallError("internal check failed: a user-owned hook would change; nothing was written")


def _guarded(transform, known: frozenset[str]):
    def run(data, bom, original):
        payload = transform(copy.deepcopy(data), bom, original)
        if payload is not None:
            _verify_only_owned_changed(data, payload, known)
        return payload
    return run


def _write_transform_checked(path: Path, transform, now: float) -> str | None:
    """Apply a transform only to a stable, freshly rechecked snapshot."""
    saw_existing = False
    for attempt in range(3):
        try:
            snapshot, data, bom = _read_versioned(path)
        except _ConcurrentSettingsEdit:
            if attempt == 2:
                raise HookInstallError("settings.json kept changing; latest content was left untouched") from None
            continue
        original = snapshot.raw
        if original is None and saw_existing:
            raise HookInstallError("settings.json changed while editing; it disappeared and was left untouched")
        saw_existing = saw_existing or original is not None
        payload = transform(data, bom, original)
        if payload is None:
            return None
        backup: str | None = None
        temp: Path | None = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            _validate_path_chain(path)
            if original is not None:
                stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
                backup = str(_unique_adjacent(path, f"backup-{stamp}", original))
            temp = _unique_adjacent(path, "tmp", payload)
            try:
                _replace_with_retry(temp, path, snapshot)
            except _ConcurrentSettingsEdit:
                if attempt == 2:
                    raise HookInstallError("settings.json kept changing; latest content was left untouched") from None
                continue
            temp = None
            try:
                after = _snapshot_file(path)
            except _ConcurrentSettingsEdit:
                after = None
            if after is not None and after.raw == payload:
                _prune_backups(path)
                return backup
            if attempt == 2:
                raise HookInstallError("settings.json changed during verification; update refused")
        except OSError as exc:
            action = "backup" if original is not None and backup is None else "update"
            raise HookInstallError(f"could not write settings {action} ({exc.__class__.__name__}); settings were left unchanged") from None
        finally:
            if temp is not None:
                try:
                    temp.unlink()
                except OSError:
                    pass
    raise HookInstallError("settings.json kept changing; update refused")


# ------------------------------------------------------------------ consent

def _consent_file(data_directory: str | os.PathLike[str] | None) -> Path:
    return (Path(data_directory) if data_directory is not None else Path(claude_hook.data_dir())) / claude_hook.CONSENT_NAME


def _write_consent(data_directory: str | os.PathLike[str] | None, now: float, command: str,
                   settings_path: Path) -> None:
    marker = _consent_file(data_directory)
    marker.parent.mkdir(parents=True, exist_ok=True)
    # The installed executable is recorded so a later uninstall/status can
    # recognise our groups even when the configured launcher path changed.
    marker.write_text(json.dumps({"version": 1, "enabled": True, "createdAt": round(now, 3),
                                  "executable": _executable_of(command),
                                  "settingsPath": str(settings_path)}), encoding="utf-8")


def _legacy_claude_home_set() -> bool:
    """Legacy uninstall guard only: CLAUDE_HOME is not a config location and is never resolved."""
    return bool(os.environ.get("CLAUDE_HOME"))


def _recorded_settings_path(data_directory: str | os.PathLike[str] | None) -> tuple[str, Path | None]:
    """("recorded", path) | ("legacy", None) for a valid record written before
    targets were recorded | ("invalid", None) for anything unreadable or malformed."""
    try:
        record = json.loads(_consent_file(data_directory).read_text(encoding="utf-8"))
        if not isinstance(record, dict):
            return "invalid", None
        if "settingsPath" not in record:
            # The only format written before targets were recorded.
            executable = record.get("executable")
            legacy = (record.get("version") == 1 and record.get("enabled") is True
                      and isinstance(executable, str) and bool(executable.strip()))
            return ("legacy", None) if legacy else ("invalid", None)
        value = record["settingsPath"]
        if not isinstance(value, str) or not value:
            return "invalid", None
        path = Path(value)
        if not path.is_absolute() or path.resolve() != path:
            return "invalid", None
        return "recorded", path
    except (OSError, ValueError, AttributeError, RuntimeError):
        return "invalid", None


def _recorded_executable(data_directory: str | os.PathLike[str] | None) -> str | None:
    try:
        value = json.loads(_consent_file(data_directory).read_text(encoding="utf-8")).get("executable")
    except (OSError, ValueError, AttributeError):
        return None
    return _norm_exe(value) if isinstance(value, str) and value else None


def _remove_consent(data_directory: str | os.PathLike[str] | None) -> bool:
    """Remove the consent marker; True when it no longer exists."""
    marker = _consent_file(data_directory)
    try:
        marker.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        return False
    return not marker.exists()


def _known_executables(data_directory: str | os.PathLike[str] | None,
                       command: str | None = None) -> frozenset[str]:
    known = set(default_executables())
    for value in (_recorded_executable(data_directory), _executable_of(command)):
        if value:
            known.add(value)
    return frozenset(known)


def _source_checkout_on_windows() -> bool:
    return os.name == "nt" and not getattr(sys, "frozen", False)


def _preflight() -> str | None:
    """Refuse where no hook could run; returns the Git Bash path, if any."""
    if getattr(sys, "frozen", False) and not _launcher_supports_hook():
        raise HookInstallError("blocked: this build's launcher cannot run the Claude hook yet "
                               "(--claude-hook unsupported); refusing to install")
    git_bash = find_git_bash()
    if git_bash is None and os.name != "nt":
        raise HookInstallError("blocked: bash not found; Claude Code needs it to run Branchglance hooks")
    if git_bash is None and _source_checkout_on_windows():
        raise HookInstallError("blocked: Git Bash not found; a source checkout needs it to run Branchglance hooks",
                               SOURCE_NEEDS_GIT_BASH)
    return git_bash


# --------------------------------------------------------------------- public

def install(settings_path: str | os.PathLike[str] | None = None, command: str | None = None,
            data_directory: str | os.PathLike[str] | None = None, now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else now
    git_bash = _preflight()
    path = Path(settings_path) if settings_path is not None else default_settings_path()
    canonical_path = path.resolve()
    command = command or default_command()
    if not _is_branchglance_call(_shell_words(command)):
        raise HookInstallError("hook command must be a Branchglance invocation with a standalone marker argument")
    known = _known_executables(data_directory, command)
    desired = _group(command, _use_exec_form(git_bash))
    changed = False

    def ensure_hooks(data, bom, original):
        nonlocal changed
        changed = False
        hooks = data.setdefault("hooks", {})
        for event in EVENTS:
            groups = hooks.setdefault(event, [])
            ours = [g for g in groups if is_ours(g, known)]
            if _json_equal(ours, [desired]):
                continue
            hooks[event] = [g for g in groups if not is_ours(g, known)] + [desired]
            changed = True
        return _serialize(data, bom, original) if changed else None

    backup = _write_transform_checked(path, _guarded(ensure_hooks, known), now)
    try:
        _write_consent(data_directory, now, command, canonical_path)
    except OSError as exc:
        raise HookInstallError(f"hooks installed but the consent marker could not be written "
                               f"({exc.__class__.__name__}); the hook stays a no-op") from None
    return {"ok": True, "changed": changed, "backup": backup, "events": list(EVENTS),
            "writeSafety": WRITE_SAFETY}


def _hooks_left(path: Path, known: frozenset[str]) -> list[str] | None:
    """Events still carrying our groups or the marker; None when unreadable."""
    try:
        _raw, data, _bom = _read(path)
    except HookInstallError:
        return None
    hooks = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
    return sorted(event for event, groups in hooks.items()
                  if any(is_ours(g, known) or _touches_marker(g) for g in groups))


def uninstall(settings_path: str | os.PathLike[str] | None = None,
              data_directory: str | os.PathLike[str] | None = None, now: float | None = None,
              command: str | None = None) -> dict[str, Any]:
    """Consent goes first and unconditionally, so the hook is inert even if
    the settings edit then fails; any hooks left behind are reported."""
    now = time.time() if now is None else now
    marker_present = _consent_file(data_directory).exists()
    provenance, path = _recorded_settings_path(data_directory) if marker_present else ("absent", None)
    if provenance == "legacy" and claude_config_override() is None and not _legacy_claude_home_set():
        # Consent written before the target was recorded: those installs used
        # ~/.claude unless a config override was set, so with no override now
        # that is the only file they can have edited. CLAUDE_HOME, which older
        # releases honoured, may have pointed them elsewhere: refuse to guess.
        path = Path(settings_path) if settings_path is not None else default_settings_path()
    known = _known_executables(data_directory, command)  # read before the marker is removed
    consent_removed = _remove_consent(data_directory)
    result: dict[str, Any] = {"ok": True, "changed": False, "backup": None, "consentRemoved": consent_removed,
                              "hooksLeft": [], "mixedGroupsLeft": [], "error": None, "writeSafety": WRITE_SAFETY}
    if path is None:
        if not marker_present:
            current = Path(settings_path) if settings_path is not None else default_settings_path()
            left = _hooks_left(current, known)
            if left == []:
                return result
        result.update(ok=False, hooksLeft="unknown",
                      error="hooks retained: the installed settings target has no verifiable provenance")
        return result
    try:
        changed = False
        left_mixed: list[str] = []

        def remove_owned(data, bom, original):
            nonlocal changed, left_mixed
            hooks = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
            changed, left_mixed = False, []
            for event in list(hooks):
                groups = hooks[event]
                kept = [g for g in groups if not is_ours(g, known)]
                left_mixed += [event for g in kept if _touches_marker(g)]
                if len(kept) != len(groups):
                    changed = True
                    if kept:
                        hooks[event] = kept
                    else:
                        del hooks[event]
            if changed and not hooks:
                data.pop("hooks", None)
            return _serialize(data, bom, original) if changed else None

        backup = _write_transform_checked(path, _guarded(remove_owned, known), now)
    except HookInstallError as exc:
        left = _hooks_left(path, known)
        result.update(ok=False, error=str(exc), hooksLeft=left if left is not None else "unknown")
        return result
    result.update(changed=changed, backup=backup, mixedGroupsLeft=sorted(set(left_mixed)),
                  hooksLeft=sorted(set(left_mixed)))
    if not consent_removed:
        result.update(ok=False, error="the consent marker could not be removed")
    return result


def status(settings_path: str | os.PathLike[str] | None = None,
           data_directory: str | os.PathLike[str] | None = None,
           command: str | None = None) -> dict[str, Any]:
    path = Path(settings_path) if settings_path is not None else default_settings_path()
    note = "Managed (organization) policy cannot be detected; it may still disable hooks."
    result: dict[str, Any] = {"state": "missing", "installed": [], "missing": list(EVENTS), "cannotRun": [],
                              "consent": _consent_file(data_directory).is_file(), "reason": None,
                              "reasonCode": None, "gitBash": find_git_bash() is not None,
                              "managedPolicy": "not detectable", "note": note, "writeSafety": WRITE_SAFETY}
    known = _known_executables(data_directory, command)
    try:
        _raw, data, _bom = _read(path)
    except HookInstallError as exc:
        result.update(state="blocked", reason=str(exc))
        return result
    hooks = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
    owned = {event: [g for g in hooks.get(event, []) if is_ours(g, known)] for event in EVENTS}
    installed = [event for event in EVENTS if owned[event]]
    result["installed"] = installed
    if not result["gitBash"]:
        result["cannotRun"] = [event for event in installed if all(_needs_bash(g) for g in owned[event])]
    result["missing"] = [event for event in EVENTS if event not in installed]
    if getattr(sys, "frozen", False) and not _launcher_supports_hook():
        result.update(state="blocked", reason="blocked: this build's launcher cannot run the Claude hook yet")
    elif not result["gitBash"] and os.name != "nt":
        result.update(state="blocked", reason="blocked: bash not found")
    elif not result["gitBash"] and _source_checkout_on_windows():
        result.update(state="blocked", reason="blocked: Git Bash not found", reasonCode=SOURCE_NEEDS_GIT_BASH)
    elif data.get("disableAllHooks") is True:
        result.update(state="blocked", reason="disableAllHooks is true in user settings")
    elif data.get("allowManagedHooksOnly") is True:
        result.update(state="blocked", reason="allowManagedHooksOnly is true")
    elif result["cannotRun"]:
        result.update(state="partial", reason="Git Bash is gone, and the installed hooks need it",
                      reasonCode=GIT_BASH_REMOVED)
    elif len(installed) == len(EVENTS):
        result["state"] = "installed" if result["consent"] else "partial"
        if not result["consent"]:
            result["reason"] = "hooks are installed but the consent marker is missing"
    elif installed:
        result.update(state="partial", reason="some events are not installed")
    return result


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    action = args[0] if args else "status"
    try:
        if action == "install":
            result = install()
        elif action == "uninstall":
            result = uninstall()
        elif action == "status":
            result = status()
        else:
            print("usage: claude_hook_install [install|uninstall|status]", file=sys.stderr)
            return 2
    except HookInstallError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 1
    print(json.dumps(result, indent=2))
    return 0 if result.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
