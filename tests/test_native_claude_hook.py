"""The Claude hook inside Branchglance.exe (ClaudeHook in Branchglance.cs) against claude_hook.py.

The Python hook is the reference: for the same input both must write the same bytes. The few
differences kept on purpose are named tests here, never skipped inputs. The launcher can be newer
than the release that reads its lines, so a field may be added in both files but never renamed.
"""
from __future__ import annotations

import ctypes
import json
import os
import random
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from test_installer_launcher import CS, CSC, REFERENCES, ROOT, _csc, _hook_release
from token_tracker import agent_links, claude_hook

pytestmark = pytest.mark.skipif(sys.platform != "win32" or not CSC.is_file(),
                                reason="needs Windows and the in-box .NET Framework csc.exe")

SID = "00000000-0000-4000-8000-00000000000A"
NOW = 1_792_650_000_123_450  # microseconds
CULTURES = ["", "de-DE", "tr-TR", "th-TH"]
OPTIONAL = ["agent_id", "prompt_id", "agent_type", "tool_name", "tool_use_id", "source", "reason", "trigger",
            "notification_type", "model", "is_interrupt", "workspace", "claude_pid",
            "launcher_claude_session_id", "launcher_codex_thread_id", "ask"]

# Uses mscorlib only, so that `event` can judge what the hook itself loads.
HARNESS = r'''using System; using System.Collections.Generic; using System.Globalization; using System.IO; using System.Reflection;
using System.Runtime.CompilerServices; using System.Text; using System.Threading;
class Harness {
    static BinaryReader input; static BinaryWriter output;
    static string Str() { int n = input.ReadInt32(); return n < 0 ? null : Encoding.Unicode.GetString(input.ReadBytes(n)); }
    static void Out(string s) { if (s == null) { output.Write(-1); return; } byte[] b = Encoding.Unicode.GetBytes(s); output.Write(b.Length); output.Write(b); }
    static string[] Args() { int n = input.ReadInt32(); if (n < 0) return null; var a = new string[n]; for (int i = 0; i < n; i++) a[i] = Str(); return a; }
    [MethodImpl(MethodImplOptions.NoInlining)] static void TouchSystem() { new Stack<int>().Push(1); }
    static int Main(string[] a) {
        if (a[0] == "event") {  // event <root> <payload file> <plain|stack|broken-lookup>
            if (a[3] == "stack") TouchSystem();
            if (a[3] == "broken-lookup") ClaudeHook.Snapshot = delegate { throw new InvalidOperationException("test"); };
            byte[] raw = File.ReadAllBytes(a[2]); ClaudeHook.Handle(a[1], raw, raw.Length);
            foreach (Assembly loaded in AppDomain.CurrentDomain.GetAssemblies()) Console.WriteLine(loaded.GetName().Name);
            return 0; }
        if (a[0] == "slow-lookup") {
            ClaudeHook.Snapshot = delegate { Thread.Sleep(30000); return null; }; ClaudeHook.Run(); return 7; }
        if (a[0] == "append") {  // append <directory> <line length> <micros>
            Console.Write(ClaudeHook.AppendRecord(a[1], new string('x', int.Parse(a[2]) - 1) + "\n", long.Parse(a[3]))); return 0; }
        if (a[0] == "list") {
            var field = typeof(ClaudeHook).GetField(a[1], BindingFlags.NonPublic | BindingFlags.Static);
            Console.Write(String.Join(",", (string[])field.GetValue(null))); return 0; }
        // <mode> <culture> <input file> <output file>
        Thread.CurrentThread.CurrentCulture = Thread.CurrentThread.CurrentUICulture = new CultureInfo(a[1]);
        input = new BinaryReader(new MemoryStream(File.ReadAllBytes(a[2]))); output = new BinaryWriter(File.Create(a[3]));
        for (int left = input.ReadInt32(); left > 0; left--) {
            if (a[0] == "build") {
                byte[] raw = input.ReadBytes(input.ReadInt32()); long now = input.ReadInt64(); uint pid = input.ReadUInt32(); long created = input.ReadInt64();
                Out(ClaudeHook.Build(raw, raw.Length, now, pid, created, Str(), Str())); }
            else if (a[0] == "day") Out(ClaudeHook.DayName(input.ReadInt64()));
            else if (a[0] == "classify") Out(ClaudeHook.Classify(Str(), Args()));
            else {
                var rows = new List<ClaudeHook.ProcessRow>(); var argv = new Dictionary<uint, string[]>();
                for (int n = input.ReadInt32(); n > 0; n--) {
                    var row = new ClaudeHook.ProcessRow { Pid = input.ReadUInt32(), Parent = input.ReadUInt32(), Name = Str() };
                    rows.Add(row); argv[row.Pid] = Args(); }
                string kind; uint found = ClaudeHook.NearestAgent(rows, 1, delegate(uint pid) { if (argv[pid] == null) throw new IOException(); return argv[pid]; }, out kind);
                Out(found == 0 ? null : found + " " + kind); }
        }
        output.Close(); return 0; } }'''

# Runs "chain.exe [--tag=...] [--claude-pid=...] <program> <args...>" with its own stdin, and logs its pid and creation time.
CHAIN = r'''using System; using System.Collections.Generic; using System.Diagnostics; using System.IO; using System.Runtime.InteropServices;
class Chain {
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode)] static extern bool SetEnvironmentVariableW(string name, string value);
    static int Main(string[] a) {
        var self = Process.GetCurrentProcess(); int at = 0;
        File.AppendAllText(Environment.GetEnvironmentVariable("CHAIN_LOG"), Path.GetFileName(self.MainModule.FileName) + " " + self.Id + " " + self.StartTime.ToFileTimeUtc() + "\n");
        for (; a[at].StartsWith("--"); at++) if (a[at].StartsWith("--claude-pid="))
            SetEnvironmentVariableW("CLAUDE_PID", a[at].Substring(13).Replace("SELF", self.Id.ToString()));
        var rest = new List<string>(); for (int i = at + 1; i < a.Length; i++) rest.Add("\"" + a[i] + "\"");
        var bytes = new MemoryStream(); Console.OpenStandardInput().CopyTo(bytes); byte[] raw = bytes.ToArray();
        int skip = raw.Length > 2 && raw[0] == 0xEF ? 3 : 0;  // Process.StandardInput may have added a byte order mark
        var child = Process.Start(new ProcessStartInfo(a[at], String.Join(" ", rest.ToArray())) { UseShellExecute = false, RedirectStandardInput = true });
        child.StandardInput.BaseStream.Write(raw, skip, raw.Length - skip); child.StandardInput.BaseStream.Close();
        child.WaitForExit(); return child.ExitCode; } }'''


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    folder = tmp_path_factory.mktemp("native-hook")
    exe = folder / "Branchglance.exe"
    _csc("/target:winexe", "/out:" + str(exe), *REFERENCES, str(CS))  # as packaging/build.py builds it
    for name, source, extra in (("Harness", HARNESS, ["/reference:" + str(exe)]), ("Chain", CHAIN, [])):
        (folder / f"{name}.cs").write_text(source, encoding="utf-8")
        _csc("/target:exe", "/out:" + str(folder / f"{name}.exe"), *extra, str(folder / f"{name}.cs"))
    return folder


# ------------------------------------------------------------------ harness calls

def _text(value):
    if value is None:
        return struct.pack("<i", -1)
    raw = value.encode("utf-16-le", "surrogatepass")
    return struct.pack("<i", len(raw)) + raw


def _args(values):
    return struct.pack("<i", -1) if values is None else struct.pack("<i", len(values)) + b"".join(map(_text, values))


def _batch(built, tmp_path, mode, items, culture=""):
    source, target = tmp_path / "batch.in", tmp_path / "batch.out"
    source.write_bytes(struct.pack("<i", len(items)) + b"".join(items))
    subprocess.run([str(built / "Harness.exe"), mode, culture, str(source), str(target)], check=True,
                   capture_output=True, timeout=120)
    data, at, results = target.read_bytes(), 0, []
    while at < len(data):
        size = struct.unpack_from("<i", data, at)[0]
        at += 4
        results.append(None if size < 0 else data[at:at + size].decode("utf-16-le"))
        at += max(size, 0)
    assert len(results) == len(items)
    return results


def _case(payload, now=NOW, pid=0, created=0, claude=None, codex=None):
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode("ascii")
    return raw, now, pid, created, claude, codex


def _native_lines(built, tmp_path, cases, culture=""):
    return _batch(built, tmp_path, "build", [
        struct.pack("<i", len(raw)) + raw + struct.pack("<qIq", now, pid, created) + _text(claude) + _text(codex)
        for raw, now, pid, created, claude, codex in cases], culture)


def _python_line(case):
    """What claude_hook.handle would append."""
    raw, now, pid, created, claude, codex = case
    for name, value in (("CLAUDE_CODE_SESSION_ID", claude), ("CODEX_THREAD_ID", codex)):
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    try:
        payload = json.loads(raw.decode("utf-8-sig", "replace"))
    except ValueError:
        return None
    record = claude_hook.build_record(payload, now / 1e6, pid, created)
    return None if record is None else json.dumps(record, separators=(",", ":")) + "\n"


@pytest.fixture
def same(built, tmp_path, monkeypatch):
    # Restores both variables after _python_line has changed them.
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "")
    monkeypatch.setenv("CODEX_THREAD_ID", "")

    def check(cases, culture="", seed=None):
        native = _native_lines(built, tmp_path, cases, culture)
        for case, line in zip(cases, native):
            expected = _python_line(case)
            assert line == expected, f"seed {seed}, culture {culture!r}, input {case[0][:300]!r} {case[1:]}"
        return native
    return check


# ------------------------------------------------------------------ 1. builder parity

def _with(**fields):
    return {"hook_event_name": "PreToolUse", "session_id": SID, **fields}


def _skipped(text):
    """A valid event whose unwanted value is this exact JSON text."""
    return json.dumps(_with()).encode()[:-1] + b',"x":' + text + b"}"


def _raw_field(name, text):
    return json.dumps(_with()).encode()[:-1] + b',"' + name.encode() + b'":' + text + b"}"


CWDS = ["C:/a/b", "C:\\a\\b\\", "c:/", "C:", "C:x", "C:/a/.", "C:/a/..", "C:/ /", "C:/x/.t3/scratch/   ",
        "C:/x/.t3/scratch/some-chat", "C:/x/.T3/SCRATCH/some-chat", "C:/x/.t3/scratch", "C:/x/.t3/scratch/a/b",
        "C:/.t3/scratch/\n/", "C:/x/.t3/\u017fcratch/chat", "/.t3/scratch/..", "\\:/x", "/", "//", "\\", "/usr/me/app",
        "\\\\server\\share\\dir", "relative/dir", "", " ", "\t\n", "\u00e9:/x", "\u212a:/x", "\U0001d400:/x", "1:/x", ":/x",
        "C:/caf\u00e9", "C:/a\u0131b", "C:/a:b", "C:/a\"b", "C:/a\nb", "C:/a b_c.d+e-f", "C:/-", "C:/...", "C:/a\n",
        "C:/" + "a" * 47 + " b", "C:/" + "a" * 48 + "b", "C:/" + " " * 60 + "b", "C:/" + "a" * 48, "/" + "b" * 60,
        "C:/x/\ufeff", "\ufeffC:/x", "\u200bC:/x", "\u180eC:/x"]
CWDS += [f"{c}C:/a{c}" for c in "\x1c\x1d\x1e\x1f\x85\xa0\u1680\u2000\u200a\u2028\u2029\u202f\u205f\u3000\x0b\x0c\x00\x7f"]
TOOLS = [*claude_hook._TOOL_CATEGORIES, "mcp__server__tool", "mcp__", "mcp_", "MCP__x", "m\u00adcp__x", "\u00admcp__x",
         "mcp\u200d__x", "", "read", "Read ", "Read\u0000", "SomeNewTool", "TOD\u0130"]
IDS = ["a", "A_-9", "a" * 40, "a" * 41, "a" * 64, "a" * 65, "a" * 96, "a" * 97, "", "a.b", "a/b", "a\n", "a ", "\u00e9", "\uff11"]
UUIDS = [SID, SID.lower(), SID + "\n", SID[:-1], SID + "0", SID.replace("-", "_"), "g" + SID[1:], SID.replace("-", ""),
         "{" + SID + "}", "\uff10" + SID[1:], ""]
MODELS = ["claude-opus-5", "claude-", "claude-" + "a" * 48, "claude-" + "a" * 49, "Claude-x", "claude-X", "claude-a_b",
          "claude-a\n", "cl\u00adaude-x", "gpt-6", "claude-3.5"]
WRONG = [None, 1, 1.5, True, False, [], {}, ["Read"], {"a": SID}]


def _fixed_cases():
    cases = [_case(_with(cwd=v)) for v in CWDS] + [_case(_with(tool_name=v)) for v in TOOLS]
    for name in ("agent_id", "agent_type", "tool_use_id"):
        cases += [_case(_with(**{name: v})) for v in IDS]
    cases += [_case(_with(prompt_id=v)) for v in UUIDS] + [_case(_with(session_id=v)) for v in UUIDS + WRONG]
    cases += [_case(_with(model=v)) for v in MODELS]
    for name, values in claude_hook._ENUMS.items():
        cases += [_case(_with(**{name: v})) for v in [*sorted(values), "", "Startup", "x\n", *WRONG]]
    cases += [_case(_with(hook_event_name=v)) for v in [*sorted(claude_hook._EVENTS), "", "stop", "Stop ", "PreToolUseX", *WRONG]]
    for name in ("agent_id", "prompt_id", "agent_type", "tool_name", "tool_use_id", "model", "cwd", "is_interrupt"):
        cases += [_case(_with(**{name: v})) for v in WRONG]
    # Time, pid pair and environment.
    for now in (NOW, 1_792_650_000_000_000, 1_792_650_000_000_001, 1_792_650_000_100_000, 1_792_650_000_999_999, 1_792_650_000_010_000):
        cases.append(_case(_with(), now=now))
    for pid, created in ((0, 5), (5, 0), (4_294_967_292, 134_000_000_000_000_001), (4, 1)):
        cases.append(_case(_with(), pid=pid, created=created))
    cases += [_case(_with(), claude=v, codex=w) for v in (None, SID, SID + "x", " " + SID, "\u0130") for w in (None, SID)]
    # Whole documents: byte order marks, whitespace, trailing data, other top-level values.
    good = json.dumps(_with()).encode()
    cases += [_case(raw) for raw in (
        b"", b" ", good, b"\xef\xbb\xbf" + good, b"\xef\xbb\xbf\xef\xbb\xbf" + good, b"\xef\xbb" + good, b"\xff\xfe" + good,
        b"\xef\xbb\xbf", b" \t\r\n" + good + b" \t\r\n", b"\x0b" + good, b"\x0c" + good, b"\xc2\xa0" + good, good + b"\x00",
        good + b"x", good + good, good + b",", good[:-1], good[:-1] + b",}", b"[" + good + b"]", b"[]", b"[1,]", b"{}", b"{ }",
        b"null", b"1", b'"x"', b"true", good.replace(b'"', b"'"), b"{hook_event_name:1}", b"{,}", b'{"a"}', b'{"a":}', b'{"a" 1}',
        good.replace(b",", b" \r\n\t, \n").replace(b":", b" \t: \r"), b"/**/" + good, good.decode().encode("utf-16-le"))]
    # Keys: written with escapes, nested, duplicated.
    cases += [_case(raw) for raw in (
        good.replace(b"hook_event_name", b"hook\\u005fevent_name"), good.replace(b"session_id", b"\\u0073ession_id"),
        good.replace(b"session_id", b"session_id\\u0000"), good.replace(b"session_id", b"\xffsession_id"),
        good[:-1] + b',"session_id":1}', good[:-1] + b',"session_id":{"session_id":"x"}}', good[:-1] + b',"session_id":["x"]}',
        b'{"session_id":1,' + good[1:], good[:-1] + b',"hook_event_name":null}', good[:-1] + b',"tool_name":"Read","tool_name":[]}',
        good[:-1] + b',"tool_name":[],"tool_name":"Read"}', b'{"x":' + good + b"}", good[:-1] + b',"x":{"tool_name":"Read"}}',
        good[:-1] + b',"x":[{"tool_name":"Read"}],"model":"claude-x"}', good[:-1] + b',"":1,"\xf0\x9f\x98\x80":2}')]
    # Values that are only checked and skipped.
    texts = [b"0", b"-0", b"01", b"-01", b"-", b"+1", b"1.", b".5", b"1.5", b"1e5", b"1E+5", b"1e-5", b"1e", b"1e+", b"1.e5", b"0.0e0",
             b"0x1", b"1_0", b"1e999", b"-1.5E-10", b"NaN", b"-NaN", b"nan", b"Infinity", b"-Infinity", b"+Infinity", b"-Inf", b"Infinit",
             b"NaNx", b"true", b"tru", b"truex", b"True", b"null", b"nul", b"undefined", b"9" * 4300, b"-" + b"9" * 4300, b"9" * 4301,
             b"-" + b"9" * 4301, b"9" * 4301 + b".0", b"9" * 4301 + b"e1", b"1." + b"9" * 5000, b"[", b"]", b"[}", b"{]", b"[[]", b"[1 2]",
             b"[1,2]", b"[,1]", b"[1,]", b'{"a":1,}', b'{"a":1 "b":2}', b'{1:2}', b'{"a":[{"b":[]}]}', b"[" * 500 + b"]" * 500,
             b"[" * 500 + b"]" * 499, b'{"a":' * 200 + b"1" + b"}" * 200, b'"' + b"x" * 100_000 + b'"']
    cases += [_case(_skipped(text)) for text in texts]
    # Strings: escapes, control characters, bytes that aren't UTF-8. Once skipped, once in a value that is read.
    strings = [rb"\ud83d", rb"\ud83d\u0041", rb"\ud83d\ude00", rb"\ude00", rb"\ud83d\ud83d\ude00", rb"\ud83dx", rb"\ud83d\n", rb"\ud83d\u12",
               rb"\u+123", rb"\u 123", rb"\u1_23", rb"\u12", rb"\u123", rb"\u123g", rb"\U0041", rb"\x41", rb"\'", rb"\0", rb"\a", b"\\",
               b"\\\\", rb"\/", rb"\"", rb"\b\f\n\r\t", b"a\tb", b"a\nb", b"a\x00b", b"a\x1fb", b"a\x7fb", b"\xc2\x85", b"\xc3", b"\xe2\x82",
               b"\xf0\x9f\x98", b"\xff", b"\x80", b"\xed\xa0\x80", b"\xc0\x80", b"\xf4\x90\x80\x80", b"\xe2\x80\xc2\xa0", b"\xf0\x80\xc2\xa0",
               b"\xc2\xc2\xa0", b"\xe3\x80\x80"]
    for text in strings:
        cases += [_case(_skipped(b'"' + text + b'"')), _case(_raw_field("tool_name", b'"' + text + b'"')),
                  _case(_raw_field("cwd", b'"' + text + b"C:/a" + text + b'"')), _case(_raw_field("cwd", b'"C:/a/' + text + b'"'))]
    cases.append(_case(_raw_field("cwd", rb'"C:\\a\\b\/c"')))
    cases.append(_case(_raw_field("tool_name", rb'"\u0052ead"')))
    return cases


@pytest.mark.parametrize("culture", CULTURES)
def test_fixed_inputs_give_the_same_line(same, culture):
    lines = same(_fixed_cases(), culture)
    assert sum(line is not None for line in lines) > 300 and sum(line is None for line in lines) > 100


def _maybe(rng, valid, *odd):
    return rng.choice(valid) if rng.random() < 0.7 else rng.choice(odd or WRONG)


def _structured(rng):
    word = "".join(rng.choices("abcXYZ019_-", k=rng.randint(1, 45)))
    pools = {"agent_id": (["a1b2c3", word], IDS), "prompt_id": ([SID, SID.lower()], UUIDS), "agent_type": (["Explore", word], IDS),
             "tool_name": ([*TOOLS, "AskUserQuestion", "AskUserQuestion", word], WRONG), "tool_use_id": (["toolu_01abc", word], IDS),
             "model": (["claude-opus-5-6", "claude-" + word.lower()], MODELS), "is_interrupt": ([True, False], [0, 1, "true", None]),
             "cwd": (["C:/work/" + word, "D:\\x\\" + word + " " + word, rng.choice(CWDS)], CWDS + WRONG),
             **{name: ([*sorted(values), word], WRONG) for name, values in claude_hook._ENUMS.items()}}
    payload = {"hook_event_name": rng.choice(sorted(claude_hook._EVENTS)), "session_id": rng.choice([SID, SID.lower()])}
    for name, (valid, odd) in pools.items():
        if rng.random() < 0.6:
            payload[name] = _maybe(rng, valid, *odd)
    if rng.random() < 0.5:
        payload["tool_input"] = {"command": rng.choice(["ls \"x\"", "\u00e9\U0001f600\ud800", word]), "n": [1, -2.5e10, None, {"tool_name": "Read"}]}
    items = list(payload.items())
    rng.shuffle(items)
    raw = json.dumps(dict(items), ensure_ascii=rng.random() < 0.5, indent=rng.choice([None, None, 1])).encode("utf-8", "surrogatepass")
    pid = rng.choice([0, rng.randrange(1, 2**32)])
    return _case(raw, now=NOW + rng.randrange(10**13), pid=pid, created=rng.randrange(1, 2**57) if pid else 0,
                 claude=rng.choice([None, SID, "x"]), codex=rng.choice([None, SID, "x"]))


def test_structured_payloads_give_the_same_line(same):
    seed = 20261225
    rng = random.Random(seed)
    lines = same([_structured(rng) for _ in range(15_000)], seed=seed)
    records = [json.loads(line) for line in lines if line is not None]
    assert len(records) >= 13_500
    for name in OPTIONAL:
        present = sum(name in record for record in records)
        assert present >= 200 and len(records) - present >= 200, (name, present)


def test_broken_payloads_are_refused_alike(same):
    seed = 20261226
    rng = random.Random(seed)
    pieces = [b"{", b"}", b"[", b"]", b",", b":", b'"', b"\\", b"\\u", b"\\u00e9", b" ", b"\n", b"\t", b"\x00", b"\x1f", b"0", b"-", b".", b"e",
              b"1", b"N", b"NaN", b"null", b"\xff", b"\xc3", b"\xe2\x80\xa8", b"\xef\xbb\xbf", b"'", b"/"]

    def mutate():
        case = _structured(rng)
        raw = bytearray(case[0])
        for _ in range(rng.randint(1, 3)):
            at = rng.randrange(len(raw) + 1)
            kind = rng.random()
            if kind < 0.45:
                raw[at:at] = rng.choice(pieces)
            elif kind < 0.7:
                raw[at:at + rng.randint(1, 3)] = b""
            elif kind < 0.95:
                raw[at:at + 1] = rng.choice(pieces)
            else:
                raw = raw[:at]
        return (bytes(raw), *case[1:])
    lines = same([mutate() for _ in range(5_000)], seed=seed)
    accepted = sum(line is not None for line in lines)
    assert accepted >= 500 and len(lines) - accepted >= 1_500, accepted


def test_difference_very_deep_json_is_recorded(built, tmp_path):
    raw = _skipped(b"[" * 200_000 + b"]" * 200_000)
    with pytest.raises(RecursionError):
        json.loads(raw)
    line = _native_lines(built, tmp_path, [_case(raw)])[0]
    assert json.loads(line)["session_id"] == SID
    assert _native_lines(built, tmp_path, [_case(raw[:-2] + b"}")]) == [None]


# ------------------------------------------------------------------ tables, day names, process rules

def test_event_tool_and_enum_tables_are_the_same(built, tmp_path):
    def listed(name):
        return subprocess.run([str(built / "Harness.exe"), "list", name], check=True, capture_output=True, text=True).stdout.split(",")
    assert sorted(listed("Events")) == sorted(claude_hook._EVENTS)
    for field, name in (("source", "Sources"), ("reason", "Reasons"), ("trigger", "Triggers"), ("notification_type", "NotificationTypes")):
        assert {*listed(name), "other"} == claude_hook._ENUMS[field]
    body = CS.read_text(encoding="utf-8").split("static string ToolCategory(", 1)[1].split("default:", 1)[0]
    # TodoWrite is "other" in Python's table; the C# default says the same.
    assert {*re.findall(r'case "(\w+)"', body), "TodoWrite"} == set(claude_hook._TOOL_CATEGORIES)
    tools = list(claude_hook._TOOL_CATEGORIES)
    lines = _native_lines(built, tmp_path, [_case(_with(tool_name=tool)) for tool in tools])
    assert [json.loads(line)["tool_name"] for line in lines] == [claude_hook._TOOL_CATEGORIES[tool] for tool in tools]


@pytest.mark.parametrize("culture", CULTURES)
def test_day_file_name_around_local_midnight(built, tmp_path, culture):
    times = []
    for month in range(1, 13):
        midnight = int(time.mktime((2027, month, 1, 0, 0, 0, 0, 0, -1))) * 1_000_000
        times += [midnight - 1, midnight, midnight + 1, midnight + 43_200_000_000]
    names = _batch(built, tmp_path, "day", [struct.pack("<q", now) for now in times], culture)
    assert names == [claude_hook._day_name(now / 1e6) for now in times]
    assert names[0] == "20261231.jsonl" and names[1] == "20270101.jsonl"


NAMES = ["claude", "claude.exe", "CLAUDE.EXE", "Claude.exe", "codex.exe", "CODEX", "claude-code.exe", "claude.exe.bak", "node.exe", "NODE.EXE",
         "node", "mynode.exe", "bun", "BUN.exe", "node.exe ", "nodejs.exe", "", "cla\u00adude.exe", "cmd.exe", "CLA\u0130DE.exe"]
ARGVS = [None, [], ["node"], ["node", "C:\\npm\\@ANTHROPIC-AI\\claude-code\\cli.js"], ["node", "/x/@anthropic-ai/CLAUDE-CODE/cli.js"],
         ["node", "/usr/bin/claude"], ["node", "C:\\bin\\CLAUDE"], ["node", "claude"], ["node", "/usr/bin/claude "], ["node", "@OPENAI/codex"],
         ["node", "@openai/codex", "@anthropic-ai/claude-code"], ["node", "@anthrop\u0131c-ai/claude-code"], ["node", "@anthropic-a\u00adi/claude-code"],
         ["node", ""]]


@pytest.mark.parametrize("culture", CULTURES)
def test_process_rules_are_the_same(built, tmp_path, culture):
    pairs = [(name, argv) for name in NAMES for argv in ARGVS]
    kinds = _batch(built, tmp_path, "classify", [_text(name) + _args(argv) for name, argv in pairs], culture)
    assert kinds == [agent_links.classify_agent_process(name, argv) for name, argv in pairs]
    assert set(kinds) == {"claude", "codex", "other", "unknown"}

    rng = random.Random(7)
    tables = []
    for _ in range(400):
        size = rng.randint(0, 22)
        tables.append([(pid, rng.choice([pid + 1] * 12 + [rng.randint(0, 24)]),
                        rng.choice(["cmd.exe"] * 12 + NAMES), rng.choice(ARGVS)) for pid in range(1, size + 1)])
    found = _batch(built, tmp_path, "nearest", [
        struct.pack("<i", len(table)) + b"".join(struct.pack("<II", pid, parent) + _text(name) + _args(argv) for pid, parent, name, argv in table)
        for table in tables], culture)
    expected = []
    for table in tables:
        argvs = {pid: argv for pid, _, _, argv in table}
        hit = claude_hook.nearest_agent_ancestor({pid: (parent, name) for pid, parent, name, _ in table}, 1, argvs.__getitem__)
        expected.append(None if hit is None else f"{hit[0]} {hit[1]}")
    assert found == expected
    assert sum(hit is not None for hit in found) > 50 and sum(hit is None for hit in found) > 50


# ------------------------------------------------------------------ 2-5. the real program

@pytest.fixture
def hook(built, tmp_path):
    """Runs the real program from a folder with nothing else in it: no release, so no Python."""
    install = tmp_path / "install"
    install.mkdir()
    shutil.copyfile(built / "Branchglance.exe", install / "Branchglance.exe")
    return Hook([str(install / "Branchglance.exe"), "--claude-hook", "--branchglance-hook"], tmp_path / "native")


class Hook:
    def __init__(self, argv, local):
        self.argv, self.local, self.data = argv, local, local / "Branchglance"
        self.events = self.data / "claude-events"
        self.marker = self.data / claude_hook.CONSENT_NAME
        self.data.mkdir(parents=True)
        self.marker.write_text("{}")
        self.env = {**os.environ, "LOCALAPPDATA": str(local), "PYTHONPATH": str(ROOT)}

    def start(self, **options):
        return subprocess.Popen(self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                cwd=self.local, env=self.env, **options)

    def run(self, payload=None):
        process = self.start()
        raw = payload if isinstance(payload, bytes) else json.dumps(payload or _with()).encode()
        out, err = process.communicate(raw, timeout=30)
        assert (process.returncode, out, err) == (0, b"", b"")
        return self

    def files(self):
        return sorted(str(path.relative_to(self.data)) for path in self.data.rglob("*"))

    def lines(self):
        return [line for path in sorted(self.events.glob("2*.jsonl")) for line in path.read_text("ascii").splitlines()]


def _python_hook(local):
    return Hook([sys.executable, "-m", "token_tracker.claude_hook"], local)


def test_real_programs_write_the_same_files(hook, tmp_path):
    python = _python_hook(tmp_path / "python")
    payloads = [_with(tool_name="AskUserQuestion", cwd="C:\\work\\app", prompt="private"), _with(hook_event_name="Stop"),
                b"\xef\xbb\xbf" + json.dumps(_with(model="claude-x")).encode(), b"{", b"", _with(session_id="x")]
    for payload in payloads:
        hook.run(payload)
        python.run(payload)
    assert hook.files() == python.files() and len(hook.lines()) == 3
    masked = [[re.sub(r'^\{"ts":\d+\.\d+,', "{", line) for line in each.lines()] for each in (hook, python)]
    assert masked[0] == masked[1] and "private" not in "".join(masked[0])
    assert abs(json.loads(hook.lines()[-1])["ts"] - time.time()) < 60


CLAUDE_TAG = "--tag=C:\\npm\\@anthropic-ai\\claude-code\\cli.js"


@pytest.mark.parametrize("chain, found", [
    (["claude"], True), (["claude", "other"], True), (["claude", "other", "other"], True),
    (["node", CLAUDE_TAG], True), (["claude", "node", "--tag=server.js"], True), (["claude", "codex"], False),
    (["claude", "node", "--tag=@openai/codex/cli.js"], False),
    (["claude", "--claude-pid=SELF"], True), (["claude", "--claude-pid=00SELF"], True), (["claude", "--claude-pid=1"], False),
    (["claude", "--claude-pid="], False), (["claude", "--claude-pid=99999999999"], False), (["claude", "--claude-pid=" + "9" * 40], False),
    (["claude", "--claude-pid=x"], False), (["claude", "--claude-pid= SELF"], False), (["claude", "--claude-pid=\uff11"], False)])
def test_process_lookup_in_a_real_chain(built, hook, tmp_path, chain, found):
    tools = tmp_path / "tools"
    tools.mkdir()
    argv = [part if part.startswith("--") else str(tools / f"{part}.exe") for part in chain]
    for name in ("claude", "codex", "node", "other"):
        shutil.copyfile(built / "Chain.exe", tools / f"{name}.exe")
    for each in (hook, _python_hook(tmp_path / "python")):
        log = each.local / "chain.log"
        each.argv = [*argv, *each.argv]
        each.env.pop("CLAUDE_PID", None)
        each.env["CHAIN_LOG"] = str(log)
        each.run()
        record = json.loads(each.lines()[0])  # the event is written in every case
        _, pid, created = log.read_text().splitlines()[0].split()
        expected = (int(pid), int(created)) if found else (None, None)
        assert (record.get("claude_pid"), record.get("claude_pid_created")) == expected


def test_a_failing_lookup_costs_only_the_pid_fields(built, hook, tmp_path):
    (tmp_path / "payload").write_bytes(json.dumps(_with(tool_name="Read")).encode())
    subprocess.run([str(built / "Harness.exe"), "event", str(hook.data), str(tmp_path / "payload"), "broken-lookup"], check=True,
                   capture_output=True, timeout=30)
    record = json.loads(hook.lines()[0])
    assert record["tool_name"] == "read" and "claude_pid" not in record and "claude_pid_created" not in record


def test_no_consent_writes_nothing(hook, tmp_path):
    import _winapi
    hook.marker.unlink()
    assert hook.run().files() == []
    hook.marker.mkdir()
    assert hook.run().files() == [claude_hook.CONSENT_NAME]
    hook.marker.rmdir()
    target = tmp_path / "gone"
    target.mkdir()
    _winapi.CreateJunction(str(target), str(hook.marker))
    target.rmdir()  # now a link to nothing; needs no privilege, unlike a file link
    hook.run()
    assert not hook.events.exists()


def test_no_consent_leaves_the_input_unread(hook):
    hook.marker.unlink()
    process = hook.start()
    with pytest.raises(OSError):  # more than a pipe holds, so this only succeeds if something reads it
        process.stdin.write(b" " * 1_000_000)
        process.stdin.flush()
    assert process.wait(timeout=30) == 0


def test_consent_removed_while_the_payload_arrives_writes_nothing(hook):
    process = hook.start()
    raw = json.dumps(_with(x="y" * 1_000_000)).encode()
    process.stdin.write(raw[:-1])  # more than a pipe holds: returns once the hook, past its first check, is reading
    process.stdin.flush()
    hook.marker.unlink()
    process.stdin.write(raw[-1:])
    out, err = process.communicate(timeout=30)
    assert (process.returncode, out, err) == (0, b"", b"") and hook.files() == []


def test_marker_held_open_by_another_program_still_counts(hook):
    kernel = ctypes.WinDLL("kernel32")
    kernel.CreateFileW.restype = ctypes.c_void_p
    kernel.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    held = kernel.CreateFileW(str(hook.marker), 0xC0000000, 0, None, 3, 0, None)
    assert held != ctypes.c_void_p(-1).value
    try:
        with pytest.raises(PermissionError):
            hook.marker.read_text()
        assert len(hook.run().lines()) == 1
    finally:
        kernel.CloseHandle(ctypes.c_void_p(held))


@pytest.mark.parametrize("change", [
    {"LOCALAPPDATA": None}, {"LOCALAPPDATA": ""}, {"LOCALAPPDATA": None, "USERPROFILE": None}, {"LOCALAPPDATA": None, "USERPROFILE": None, "HOMEPATH": None}])
def test_data_folder_without_localappdata(built, tmp_path, change):
    home = tmp_path / "home"
    each = Hook([], home / "AppData" / "Local")
    for index, argv in enumerate(([str(built / "Branchglance.exe"), "--claude-hook"], [sys.executable, "-m", "token_tracker.claude_hook"]), 1):
        each.argv = argv
        each.env.update({"USERPROFILE": str(home), "HOMEDRIVE": home.drive, "HOMEPATH": str(home)[2:]})
        for name, value in change.items():
            each.env.pop(name, None)
            if value is not None:
                each.env[name] = value
        assert len(each.run().lines()) == (0 if "HOMEPATH" in change else index)


def test_input_size_limit(hook, tmp_path):
    python = _python_hook(tmp_path / "python")
    raw = json.dumps(_with()).encode()
    for each in (hook, python):
        assert len(each.run(raw.ljust(claude_hook.MAX_STDIN_BYTES)).lines()) == 1
        process = each.start()
        try:
            process.stdin.write(raw.ljust(claude_hook.MAX_STDIN_BYTES + 1))
            process.stdin.close()
        except OSError:
            pass  # it may stop reading at the limit
        assert process.wait(timeout=30) == 0 and len(each.lines()) == 1


def test_missing_stdin_and_empty_stdin(hook):
    # No handles at all, as when a windowed program starts it.
    assert subprocess.Popen(hook.argv, env=hook.env, cwd=hook.local).wait(timeout=30) == 0
    assert subprocess.run(hook.argv, env=hook.env, cwd=hook.local, stdin=subprocess.DEVNULL, timeout=30).returncode == 0
    assert not hook.events.exists()


def test_stdin_held_open_ends_after_two_seconds(hook):
    process = hook.start()
    process.stdin.write(json.dumps(_with()).encode())
    process.stdin.flush()
    start = time.monotonic()
    assert process.wait(timeout=30) == 0
    assert 1.0 < time.monotonic() - start < 4.5  # below the 5 s limit, so it was the 2 s one
    assert process.stdout.read() == process.stderr.read() == b"" and not hook.events.exists()


def test_a_hang_after_reading_ends_after_five_seconds(built, hook):
    hook.argv = [str(built / "Harness.exe"), "slow-lookup"]
    start = time.monotonic()
    hook.run()
    assert 4.0 < time.monotonic() - start < 15 and not hook.events.exists()


def test_line_and_day_and_drop_log_limits(built, hook):
    def append(length, now=NOW):
        done = subprocess.run([str(built / "Harness.exe"), "append", str(hook.events), str(length), str(now)], check=True,
                              capture_output=True, text=True, timeout=30)
        return done.stdout == "True"
    day, drops = hook.events / claude_hook._day_name(NOW / 1e6), hook.events / claude_hook.DROP_LOG_NAME
    assert append(claude_hook.MAX_LINE_BYTES) and day.stat().st_size == claude_hook.MAX_LINE_BYTES and not drops.exists()
    assert not append(claude_hook.MAX_LINE_BYTES + 1) and day.stat().st_size == claude_hook.MAX_LINE_BYTES
    assert drops.read_bytes() == b'{"ts": 1792650000.123, "reason": "oversize"}\n'
    os.truncate(day, claude_hook.MAX_DAY_BYTES - 100)
    assert append(100) and day.stat().st_size == claude_hook.MAX_DAY_BYTES
    assert not append(1) and day.stat().st_size == claude_hook.MAX_DAY_BYTES
    assert drops.read_text().splitlines()[1] == '{"ts": 1792650000.123, "reason": "day-cap"}'
    claude_hook._note_drop(str(hook.events), "day-cap", NOW / 1e6)
    assert drops.read_text().splitlines()[2] == drops.read_text().splitlines()[1]
    os.truncate(drops, claude_hook.MAX_DROP_LOG_BYTES - 10)
    assert not append(1) and drops.stat().st_size == claude_hook.MAX_DROP_LOG_BYTES - 10


def test_events_path_that_is_a_file_loses_the_event_quietly(hook):
    hook.events.write_text("mine")
    hook.run()
    assert hook.events.read_text() == "mine"


def test_difference_tz_variable_does_not_move_the_day_file(hook):
    # Python would name the file by this zone; the app that reads it uses Windows time.
    # The two zones are 26 hours apart, so at least one of them has another date than this PC.
    now = time.time()
    zones = {"XXX-14": time.gmtime(now + 14 * 3600).tm_mday, "XXX+12": time.gmtime(now - 12 * 3600).tm_mday}
    hook.env["TZ"] = next(zone for zone, day in zones.items() if day != time.localtime(now).tm_mday)
    before = claude_hook._day_name(time.time())
    hook.run()
    assert {path.name for path in hook.events.iterdir()} <= {before, claude_hook._day_name(time.time())}


# ------------------------------------------------------------------ 6. writers

def test_native_and_python_writers_share_a_day_file(hook, tmp_path):
    python = Hook.__new__(Hook)
    python.__dict__ = {**hook.__dict__, "argv": [sys.executable, "-m", "token_tracker.claude_hook"]}
    failures = []

    def work(each, name, count):
        try:
            for index in range(count):
                each.run(_with(tool_use_id=f"{name}_{index}", cwd="C:/" + "a" * 48))
        except BaseException as error:
            failures.append(error)
    threads = [threading.Thread(target=work, args=(hook, f"n{i}", 12)) for i in range(5)]
    threads += [threading.Thread(target=work, args=(python, f"p{i}", 4)) for i in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not failures
    ids = [json.loads(line)["tool_use_id"] for line in hook.lines()]
    assert len(ids) == len(set(ids)) == 5 * 12 + 3 * 4


# ------------------------------------------------------------------ 8. what gets loaded

class _Region(ctypes.Structure):
    _fields_ = [("base", ctypes.c_size_t), ("allocation", ctypes.c_size_t), ("protection", ctypes.c_uint32), ("partition", ctypes.c_uint32),
                ("size", ctypes.c_size_t), ("state", ctypes.c_uint32), ("protect", ctypes.c_uint32), ("kind", ctypes.c_uint32)]


def _modules(process):
    """Names of all files mapped into the process. The module list misses assemblies that have no native image."""
    kernel = ctypes.WinDLL("kernel32")
    kernel.VirtualQueryEx.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
    kernel.VirtualQueryEx.restype = ctypes.c_size_t
    kernel.K32GetMappedFileNameW.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_wchar_p, ctypes.c_uint32]
    handle, region, name, names, at = int(process._handle), _Region(), ctypes.create_unicode_buffer(1024), set(), 0
    while kernel.VirtualQueryEx(handle, at, ctypes.byref(region), ctypes.sizeof(region)):
        if region.kind in (0x40000, 0x1000000) and region.base == region.allocation:  # mapped file or image, once each
            if kernel.K32GetMappedFileNameW(handle, region.base, name, 1024):
                names.add(name.value.rsplit("\\", 1)[-1].lower())
        at = region.base + region.size
    return names


def _heavy(names):
    return {name for name in names if name.startswith("system.")}


def _watch(process, done):
    """Every module seen until done(names) or the process ends."""
    seen = set()
    while process.poll() is None and not done(seen):
        seen |= _modules(process)
        time.sleep(0.02)
    return seen


def test_startup_loads_no_other_assembly(built, hook, tmp_path):
    process = hook.start()
    raw = json.dumps(_with(x="y" * 1_000_000)).encode()
    process.stdin.write(raw[:-1])  # returns once the hook is reading, so .NET and the hook have started
    process.stdin.flush()
    names = _modules(process)
    process.communicate(raw[-1:], timeout=30)
    assert "clr.dll" in names and any(name.startswith("mscorlib") for name in names)
    assert len(hook.lines()) == 1 and _heavy(names) == set()
    # Control: the status line mode of the same program does use them, and the same look finds them.
    (tmp_path / "Blocker.cs").write_text("class B { static void Main() { System.Threading.Thread.Sleep(3000); } }")
    _csc("/target:exe", "/out:" + str(tmp_path / "Blocker.exe"), str(tmp_path / "Blocker.cs"))
    _hook_release(Path(hook.argv[0]).parent, tmp_path / "Blocker.exe")
    hook.argv = [hook.argv[0], "--statusline"]
    process = hook.start()
    seen = _watch(process, lambda names: any(name.startswith("system.web.extensions") for name in names))
    process.communicate(timeout=30)
    assert any(name.startswith("system.web.extensions") for name in seen)


def test_a_whole_event_loads_no_other_assembly(built, hook, tmp_path):
    (tmp_path / "payload").write_bytes(json.dumps(_with(tool_name="Read", cwd="C:/a", model="claude-x")).encode())

    env = {**hook.env, "CHAIN_LOG": str(tmp_path / "chain.log")}
    env.pop("CLAUDE_PID", None)

    def loaded(mode, *parent):
        done = subprocess.run([*parent, str(built / "Harness.exe"), "event", str(hook.data), str(tmp_path / "payload"), mode],
                              check=True, capture_output=True, text=True, timeout=30, env=env, input="")
        return set(done.stdout.split())
    own = {"mscorlib", "Harness", "Branchglance"}
    assert loaded("plain") == own
    assert len(hook.lines()) == 1
    # Under a Claude the lookup goes on: creation time, CLAUDE_PID, and node's command line.
    for name, *tag in (("claude", "--claude-pid=SELF"), ("node", CLAUDE_TAG)):
        shutil.copyfile(built / "Chain.exe", tmp_path / f"{name}.exe")
        assert loaded("plain", str(tmp_path / f"{name}.exe"), *tag) == own
        _, pid, created = (tmp_path / "chain.log").read_text().splitlines()[-1].split()
        record = json.loads(hook.lines()[-1])
        assert (record["claude_pid"], record["claude_pid_created"]) == (int(pid), int(created))
    assert "System" in loaded("stack")
