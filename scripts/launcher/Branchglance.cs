// Branchglance.exe: the small native launcher in the install root.
//
// It records Claude Code hook events itself (ClaudeHook), resolves current.json to a
// verified release and starts the app, relays the status line and Codex receipts to the
// release's console entry, and offers the maintenance-exit client. Installing, recovery and uninstall live in the Python
// installer core (scripts/branchglance_installer), frozen as the setup and
// uninstall executables.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Principal;
using Microsoft.Win32.SafeHandles;

/// The Claude Code hook (--claude-hook): one allowlisted JSON line per event, written here
/// without a release, a child process or Python. It never prints and always exits 0.
///
/// token_tracker/claude_hook.py is the reference: same fields, same order, same bytes
/// (tests/test_native_claude_hook.py compares them). This file can be newer than the
/// installed release, whose app reads these lines: fields may be added, never renamed.
///
/// Rules for this class. Tests hold the first two, and that no other value reaches the file:
/// - Only mscorlib and P/Invoke, and no static field of BranchglanceLauncher. Regex, Process,
///   Stopwatch, Stack, HashSet or LINQ would load another assembly on every event.
/// - Nothing depends on the Windows language: ordinal comparisons, invariant numbers, ASCII case.
/// - Only top-level keys and the values named in Fields are turned into text; the rest is
///   checked and skipped.
public static class ClaudeHook
{
    public const int MaxInputBytes = 8 * 1024 * 1024;
    public const int MaxLineBytes = 4096;
    public const long MaxDayBytes = 32L * 1024 * 1024;
    public const long MaxDropLogBytes = 64L * 1024;
    const int ReadDeadlineMs = 2000;
    const int DeadlineMs = 5000;
    const long UnixEpochFileTime = 116444736000000000L;

    // ---------------------------------------------------------------- one event

    static ManualResetEvent inputRead, finished;

    /// Runs one hook event and ends the process with exit code 0, whatever happens.
    public static void Run()
    {
        try
        {
            int start = Environment.TickCount;
            inputRead = new ManualResetEvent(false);
            finished = new ManualResetEvent(false);
            var worker = new Thread(Work);
            worker.IsBackground = true;
            worker.Start();
            if (inputRead.WaitOne(TimeLeft(start, ReadDeadlineMs))) finished.WaitOne(TimeLeft(start, DeadlineMs));
        }
        catch { }
        // Not a normal exit: that could wait for a worker blocked on stdin or a hung disk.
        TerminateProcess(GetCurrentProcess(), 0);
    }

    /// Always 0 to limit, also when TickCount wraps.
    static int TimeLeft(int start, int limit)
    {
        uint elapsed = unchecked((uint)(Environment.TickCount - start));
        return elapsed >= (uint)limit ? 0 : limit - (int)elapsed;
    }

    static void Work()
    {
        try
        {
            // Consent first: without the marker nothing is read, parsed or written.
            string root = DataRoot();
            if (!HasConsent(root)) return;
            int length;
            byte[] raw = ReadInput(out length);
            inputRead.Set();
            if (raw != null) Handle(root, raw, length);
        }
        catch { }
        finally
        {
            inputRead.Set();
            finished.Set();
        }
    }

    /// Records one payload: consent (again, it may be gone by now), parse, lookup, append.
    public static void Handle(string root, byte[] raw, int length)
    {
        if (!HasConsent(root)) return;
        long now = (DateTime.UtcNow.Ticks - 621355968000000000L) / 10;
        object[] values = Accept(raw, length);
        if (values == null) return;
        uint pid;
        long created;
        FindClaude(out pid, out created);
        AppendRecord(root + "\\claude-events", Format(values, now, pid, created,
            Environment.GetEnvironmentVariable("CLAUDE_CODE_SESSION_ID"),
            Environment.GetEnvironmentVariable("CODEX_THREAD_ID")), now);
    }

    // ---------------------------------------------------------------- consent and input

    /// The same folder as product.hook_data_root(); null when Windows names no user folder.
    public static string DataRoot()
    {
        string local = Environment.GetEnvironmentVariable("LOCALAPPDATA");
        if (String.IsNullOrEmpty(local))
        {
            string home = Environment.GetEnvironmentVariable("USERPROFILE");
            if (String.IsNullOrEmpty(home))
            {
                string path = Environment.GetEnvironmentVariable("HOMEPATH");
                if (String.IsNullOrEmpty(path)) return null;
                home = Environment.GetEnvironmentVariable("HOMEDRIVE") + path;
            }
            local = home + "\\AppData\\Local";
        }
        return local + "\\Branchglance";
    }

    /// The marker must open, following links, and not be a directory. File.Exists says yes to a
    /// broken link. Attribute access only, so a program holding the file can't cause a false no.
    static bool HasConsent(string root)
    {
        if (root == null) return false;
        const uint ReadAttributes = 0x80, ShareAll = 7, OpenExisting = 3, BackupSemantics = 0x02000000, Directory = 0x10;
        IntPtr handle = CreateFileW(root + "\\claude-consent.json", ReadAttributes, ShareAll, IntPtr.Zero,
            OpenExisting, BackupSemantics, IntPtr.Zero);
        if (Invalid(handle)) return false;
        try
        {
            var info = new uint[13];  // BY_HANDLE_FILE_INFORMATION, attributes first
            return GetFileInformationByHandle(handle, info) && (info[0] & Directory) == 0;
        }
        finally { CloseHandle(handle); }
    }

    /// Everything on stdin, or null when it fails or is larger than MaxInputBytes.
    static byte[] ReadInput(out int length)
    {
        const int StdInput = -10, EndOfFile = 38, BrokenPipe = 109;
        length = 0;
        IntPtr input = GetStdHandle(StdInput);
        if (Invalid(input)) return null;
        var chunk = new byte[64 * 1024];
        var all = new byte[64 * 1024];
        while (true)
        {
            uint got;
            if (!ReadFile(input, chunk, (uint)chunk.Length, out got, IntPtr.Zero))
            {
                int error = Marshal.GetLastWin32Error();
                return error == BrokenPipe || error == EndOfFile ? all : null;
            }
            if (got == 0) return all;
            if (length + (int)got > MaxInputBytes) return null;
            if (length + (int)got > all.Length)
            {
                var larger = new byte[Math.Max(all.Length * 2, length + (int)got)];
                Buffer.BlockCopy(all, 0, larger, 0, length);
                all = larger;
            }
            Buffer.BlockCopy(chunk, 0, all, length, (int)got);
            length += (int)got;
        }
    }

    // ---------------------------------------------------------------- JSON

    const int Event = 0, Session = 1, AgentId = 2, PromptId = 3, AgentType = 4, ToolName = 5, ToolUseId = 6,
        Source = 7, Reason = 8, Trigger = 9, NotificationType = 10, Model = 11, IsInterrupt = 12, Cwd = 13;
    static readonly string[] Fields = {
        "hook_event_name", "session_id", "agent_id", "prompt_id", "agent_type", "tool_name", "tool_use_id",
        "source", "reason", "trigger", "notification_type", "model", "is_interrupt", "cwd" };

    /// A strict JSON reader over the raw bytes, accepting what Python's json.loads accepts.
    /// It keeps the top-level values named in Fields: a string, a bool, or null for any other type.
    sealed class Reader
    {
        readonly byte[] data;
        readonly int end;
        int at;
        byte[] nesting = new byte[64];  // '{' or '[' per open level; no recursion, so depth can't overflow a stack
        int depth;
        int field = -1;                 // index into Fields of the value being read
        readonly object[] values = new object[Fields.Length];
        static readonly UTF8Encoding Utf8 = new UTF8Encoding(false, false);

        public Reader(byte[] raw, int length) { data = raw; end = length; }

        /// The kept values, or null when the text isn't valid JSON or isn't an object.
        public object[] Read()
        {
            // One byte order mark: a .NET Framework parent writing through a UTF-8 console adds it.
            if (end >= 3 && data[0] == 0xEF && data[1] == 0xBB && data[2] == 0xBF) at = 3;
            SkipSpace();
            bool isObject = at < end && data[at] == '{';
            while (true)
            {
                SkipSpace();
                if (at >= end) return null;
                byte c = data[at];
                if (c == '{' || c == '[')
                {
                    Keep(null);
                    Push(c);
                    at++;
                    SkipSpace();
                    if (at < end && data[at] == Closer(c)) { at++; depth--; }
                    else if (c == '[') continue;
                    else if (Key()) continue;
                    else return null;
                }
                else if (!Scalar(c)) return null;
                // A value just ended: close levels until a comma brings the next one.
                while (true)
                {
                    SkipSpace();
                    if (depth == 0) return at == end && isObject ? values : null;
                    if (at >= end) return null;
                    byte open = nesting[depth - 1];
                    if (data[at] == Closer(open)) { at++; depth--; continue; }
                    if (data[at] != ',') return null;
                    at++;
                    SkipSpace();
                    if (open == '{' && !Key()) return null;
                    break;
                }
            }
        }

        static int Closer(byte open) { return open == '{' ? '}' : ']'; }

        void Push(byte open)
        {
            if (depth == nesting.Length)
            {
                var larger = new byte[depth * 2];
                Buffer.BlockCopy(nesting, 0, larger, 0, depth);
                nesting = larger;
            }
            nesting[depth++] = open;
        }

        void Keep(object value)
        {
            if (field >= 0) values[field] = value;  // the last duplicate wins, whatever its type
            field = -1;
        }

        void SkipSpace()
        {
            while (at < end && (data[at] == ' ' || data[at] == '\t' || data[at] == '\n' || data[at] == '\r')) at++;
        }

        bool Key()
        {
            int start = at + 1;
            if (at >= end || data[at] != '"' || !SkipString()) return false;
            if (depth == 1) field = Array.IndexOf(Fields, Text(start, at - 1));
            SkipSpace();
            if (at >= end || data[at] != ':') return false;
            at++;
            return true;
        }

        bool Scalar(byte c)
        {
            if (c == '"')
            {
                int start = at + 1;
                if (!SkipString()) return false;
                Keep(field >= 0 ? Text(start, at - 1) : null);
                return true;
            }
            if (c == 't' && Word("true")) { Keep(true); return true; }
            if (c == 'f' && Word("false")) { Keep(false); return true; }
            Keep(null);
            if (c == 'n') return Word("null");
            if (c == 'N') return Word("NaN");
            if (c == 'I') return Word("Infinity");
            return Number();
        }

        bool Word(string word)
        {
            if (end - at < word.Length) return false;
            for (int i = 0; i < word.Length; i++) if (data[at + i] != word[i]) return false;
            at += word.Length;
            return true;
        }

        int Digits()
        {
            int start = at;
            while (at < end && data[at] >= '0' && data[at] <= '9') at++;
            return at - start;
        }

        bool Number()
        {
            if (data[at] == '-')
            {
                at++;
                if (at < end && data[at] == 'I') return Word("Infinity");
            }
            bool zero = at < end && data[at] == '0';
            int digits = Digits();
            if (digits == 0 || zero && digits > 1) return false;
            bool whole = true;
            if (at < end && data[at] == '.')
            {
                at++;
                whole = false;
                if (Digits() == 0) return false;
            }
            if (at < end && (data[at] == 'e' || data[at] == 'E'))
            {
                at++;
                whole = false;
                if (at < end && (data[at] == '+' || data[at] == '-')) at++;
                if (Digits() == 0) return false;
            }
            return !whole || digits <= 4300;  // Python refuses to convert longer integers
        }

        /// From the opening quote to just past the closing one; false on anything Python refuses.
        bool SkipString()
        {
            at++;
            while (at < end)
            {
                byte c = data[at++];
                if (c == '"') return true;
                if (c < 0x20) return false;
                if (c != '\\') continue;
                if (at >= end) return false;
                switch (data[at++])
                {
                    case (byte)'"': case (byte)'\\': case (byte)'/': case (byte)'b': case (byte)'f':
                    case (byte)'n': case (byte)'r': case (byte)'t':
                        break;
                    case (byte)'u':
                        if (end - at < 4) return false;
                        for (int i = 0; i < 4; i++) if (Hex(data[at + i]) < 0) return false;
                        at += 4;
                        break;
                    default:
                        return false;
                }
            }
            return false;
        }

        static int Hex(byte c)
        {
            if (c >= '0' && c <= '9') return c - '0';
            if (c >= 'a' && c <= 'f') return c - 'a' + 10;
            if (c >= 'A' && c <= 'F') return c - 'A' + 10;
            return -1;
        }

        /// The text of a string SkipString accepted, between its quotes.
        string Text(int start, int stop)
        {
            var text = new StringBuilder();
            int i = start;
            while (i < stop)
            {
                int run = i;
                while (i < stop && data[i] != '\\') i++;
                if (i > run) text.Append(Utf8.GetString(data, run, i - run));
                if (i >= stop) break;
                byte c = data[i + 1];
                i += 2;
                if (c == 'u')
                {
                    text.Append((char)(Hex(data[i]) << 12 | Hex(data[i + 1]) << 8 | Hex(data[i + 2]) << 4 | Hex(data[i + 3])));
                    i += 4;
                }
                else text.Append(c == 'b' ? '\b' : c == 'f' ? '\f' : c == 'n' ? '\n' : c == 'r' ? '\r' : c == 't' ? '\t' : (char)c);
            }
            return text.ToString();
        }
    }

    // ---------------------------------------------------------------- the record

    static readonly string[] Events = {
        "SessionStart", "SessionEnd", "UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure",
        "PermissionRequest", "Notification", "Stop", "StopFailure", "SubagentStart", "SubagentStop",
        "PreCompact", "PostCompact" };
    static readonly string[] Sources = { "startup", "resume", "clear", "compact", "fork" };
    static readonly string[] Reasons = { "clear", "resume", "logout", "prompt_input_exit", "bypass_permissions_disabled" };
    static readonly string[] Triggers = { "auto", "manual" };
    static readonly string[] NotificationTypes = { "idle_prompt", "permission_prompt", "elicitation_dialog", "auth_success" };

    /// The line for one payload, or null when it isn't an event to record. For the parity tests.
    public static string Build(byte[] raw, int length, long nowMicros, uint claudePid, long claudeCreated,
        string claudeSession, string codexThread)
    {
        object[] values = Accept(raw, length);
        return values == null ? null : Format(values, nowMicros, claudePid, claudeCreated, claudeSession, codexThread);
    }

    static object[] Accept(byte[] raw, int length)
    {
        object[] values = new Reader(raw, length).Read();
        if (values == null || Array.IndexOf(Events, values[Event] as string) < 0 || !IsUuid(values[Session] as string))
            return null;
        return values;
    }

    /// Every value written is ASCII without a quote or backslash, so nothing needs escaping.
    static string Format(object[] values, long nowMicros, uint claudePid, long claudeCreated,
        string claudeSession, string codexThread)
    {
        var line = new StringBuilder(512);
        line.Append("{\"ts\":").Append(Seconds(nowMicros, 6));
        Put(line, "event", (string)values[Event]);
        Put(line, "session_id", (string)values[Session]);
        if (IsName(values[AgentId] as string, 64)) Put(line, "agent_id", (string)values[AgentId]);
        if (IsUuid(values[PromptId] as string)) Put(line, "prompt_id", (string)values[PromptId]);
        if (IsName(values[AgentType] as string, 40)) Put(line, "agent_type", (string)values[AgentType]);
        string category = ToolCategory(values[ToolName] as string);
        Put(line, "tool_name", category);
        if (IsName(values[ToolUseId] as string, 96)) Put(line, "tool_use_id", (string)values[ToolUseId]);
        Put(line, "source", Listed(values[Source] as string, Sources));
        Put(line, "reason", Listed(values[Reason] as string, Reasons));
        Put(line, "trigger", Listed(values[Trigger] as string, Triggers));
        Put(line, "notification_type", Listed(values[NotificationType] as string, NotificationTypes));
        if (IsModel(values[Model] as string)) Put(line, "model", (string)values[Model]);
        if (values[IsInterrupt] is bool) line.Append(",\"is_interrupt\":").Append((bool)values[IsInterrupt] ? "true" : "false");
        Put(line, "workspace", WorkspaceLabel(values[Cwd] as string));
        if (claudePid != 0 && claudeCreated != 0)
        {
            line.Append(",\"claude_pid\":").Append(Whole(claudePid));
            line.Append(",\"claude_pid_created\":").Append(Whole(claudeCreated));
        }
        if (IsUuid(claudeSession)) Put(line, "launcher_claude_session_id", Lower(claudeSession));
        if (IsUuid(codexThread)) Put(line, "launcher_codex_thread_id", Lower(codexThread));
        if (category == "ask") line.Append(",\"ask\":true");
        return line.Append("}\n").ToString();
    }

    static void Put(StringBuilder line, string name, string value)
    {
        if (value != null) line.Append(",\"").Append(name).Append("\":\"").Append(value).Append('"');
    }

    static string Whole(long value) { return value.ToString(CultureInfo.InvariantCulture); }

    /// Seconds as Python prints a float: trailing zeros cut, at least one decimal.
    static string Seconds(long micros, int decimals)
    {
        if (decimals == 3) micros = (micros + 500) / 1000 * 1000;
        string fraction = (micros % 1000000).ToString("000000", CultureInfo.InvariantCulture).TrimEnd('0');
        return Whole(micros / 1000000) + "." + (fraction.Length == 0 ? "0" : fraction);
    }

    static string Listed(string value, string[] allowed)
    {
        return value == null ? null : Array.IndexOf(allowed, value) >= 0 ? value : "other";
    }

    static string ToolCategory(string tool)
    {
        if (tool == null) return null;
        if (tool.StartsWith("mcp__", StringComparison.Ordinal)) return "mcp";
        switch (tool)
        {
            case "Read": return "read";
            case "Edit": case "Write": case "MultiEdit": case "NotebookEdit": return "edit";
            case "Grep": case "Glob": return "search";
            case "Bash": case "PowerShell": return "command";
            case "WebSearch": return "web_search";
            case "WebFetch": return "web_fetch";
            case "Task": case "Agent": return "agent";
            case "AskUserQuestion": return "ask";
            default: return "other";
        }
    }

    static bool IsLetter(char c) { return c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z'; }
    static bool IsDigit(char c) { return c >= '0' && c <= '9'; }

    static bool IsUuid(string value)
    {
        if (value == null || value.Length != 36) return false;
        for (int i = 0; i < 36; i++)
        {
            char c = value[i];
            if (i == 8 || i == 13 || i == 18 || i == 23) { if (c != '-') return false; }
            else if (!(IsDigit(c) || c >= 'a' && c <= 'f' || c >= 'A' && c <= 'F')) return false;
        }
        return true;
    }

    static bool IsName(string value, int longest)
    {
        if (value == null || value.Length == 0 || value.Length > longest) return false;
        foreach (char c in value) if (!IsLetter(c) && !IsDigit(c) && c != '_' && c != '-') return false;
        return true;
    }

    static bool IsModel(string value)
    {
        const string Prefix = "claude-";
        if (value == null || !value.StartsWith(Prefix, StringComparison.Ordinal)) return false;
        int rest = value.Length - Prefix.Length;
        if (rest < 1 || rest > 48) return false;
        for (int i = Prefix.Length; i < value.Length; i++)
        {
            char c = value[i];
            if (!(c >= 'a' && c <= 'z') && !IsDigit(c) && c != '.' && c != '-') return false;
        }
        return true;
    }

    /// ASCII only, whatever the Windows language says about i and I.
    static string Lower(string value)
    {
        char[] text = value.ToCharArray();
        for (int i = 0; i < text.Length; i++) if (text[i] >= 'A' && text[i] <= 'Z') text[i] = (char)(text[i] + 32);
        return new string(text);
    }

    /// The characters Python's str.strip() removes; Char.IsWhiteSpace has a different list.
    static bool IsSpace(char c)
    {
        return c >= '\t' && c <= '\r' || c >= '\x1c' && c <= ' ' || c == '\x85' || c == '\xa0' || c == '\u1680'
            || c >= '\u2000' && c <= '\u200a' || c == '\u2028' || c == '\u2029' || c == '\u202f' || c == '\u205f' || c == '\u3000';
    }

    static string Strip(string value)
    {
        int start = 0, stop = value.Length;
        while (start < stop && IsSpace(value[start])) start++;
        while (stop > start && IsSpace(value[stop - 1])) stop--;
        return value.Substring(start, stop - start);
    }

    /// Drive plus last folder only, never the full path.
    static string WorkspaceLabel(string cwd)
    {
        const int LongestLeaf = 48;
        if (cwd == null) return null;
        string text = Strip(cwd).Replace('\\', '/');
        if (text.Length == 0) return null;
        bool rooted = text[0] == '/';
        text = text.TrimEnd('/');
        string drive = text.Length >= 2 && text[1] == ':' && IsLetter(text[0]) ? text.Substring(0, 2) : "";
        // Only an absolute working directory names a folder; anything else is not a cwd.
        if (!rooted && (drive.Length == 0 || text.Length > 2 && text[2] != '/')) return null;
        int slash = text.LastIndexOf('/');
        string leaf = text.Substring(slash + 1);
        // T3 names each scratch folder after its chat's first words; that name is no project.
        if (slash >= 0 && Lower(text.Substring(0, slash)).EndsWith("/.t3/scratch", StringComparison.Ordinal)) leaf = "scratch";
        foreach (char c in leaf)
            if (!IsLetter(c) && !IsDigit(c) && c != ' ' && c != '_' && c != '.' && c != '+' && c != '-') { leaf = ""; break; }
        if (leaf == "." || leaf == "..") leaf = "";
        if (leaf.Length > LongestLeaf) leaf = leaf.Substring(0, LongestLeaf);
        leaf = leaf.TrimEnd(' ');
        string label = drive.Length > 0 && leaf.Length > 0 ? drive + "/" + leaf : drive + leaf;
        return label.Length == 0 ? null : label;
    }

    // ---------------------------------------------------------------- files

    /// The local date in the plain calendar. .NET's own formatting would use the Windows language's calendar.
    public static string DayName(long nowMicros)
    {
        long time = nowMicros * 10 + UnixEpochFileTime;
        var utc = new ushort[8];
        var local = new ushort[8];  // SYSTEMTIME: year, month, weekday, day, ...
        if (!FileTimeToSystemTime(ref time, utc) || !SystemTimeToTzSpecificLocalTime(IntPtr.Zero, utc, local))
            throw new InvalidOperationException("local time");
        return Whole(local[0] * 10000 + local[1] * 100 + local[3]) + ".jsonl";
    }

    /// Appends one record to today's file; true when the whole line was written.
    public static bool AppendRecord(string directory, string line, long nowMicros)
    {
        CreateDirectoryW(directory, IntPtr.Zero);  // usually there already; the append fails if it can't be made
        if (line.Length > MaxLineBytes)
        {
            NoteDrop(directory, "oversize", nowMicros);
            return false;
        }
        int outcome = Append(directory + "\\" + DayName(nowMicros), line, MaxDayBytes);
        if (outcome == Capped) NoteDrop(directory, "day-cap", nowMicros);
        return outcome == Written;
    }

    /// A bounded note that an event was dropped, never which one.
    static void NoteDrop(string directory, string reason, long nowMicros)
    {
        Append(directory + "\\dropped.jsonl",
            "{\"ts\": " + Seconds(nowMicros, 3) + ", \"reason\": \"" + reason + "\"}\n", MaxDropLogBytes);
    }

    const int Written = 0, Capped = 1, Failed = 2;

    /// One WriteFile on a handle with append-only access: Windows puts each such write at the end of
    /// the file, so hooks running at once, native or Python, never tear or lose a line.
    static int Append(string path, string line, long cap)
    {
        const uint AppendData = 0x4, ReadAttributes = 0x80, ShareAll = 7, OpenAlways = 4, Normal = 0x80;
        var bytes = new byte[line.Length];
        for (int i = 0; i < bytes.Length; i++) bytes[i] = (byte)line[i];  // ASCII, see Format
        IntPtr handle = CreateFileW(path, AppendData | ReadAttributes, ShareAll, IntPtr.Zero, OpenAlways, Normal, IntPtr.Zero);
        if (Invalid(handle)) return Failed;
        try
        {
            long size;
            uint written;
            if (!GetFileSizeEx(handle, out size)) return Failed;
            if (size + bytes.Length > cap) return Capped;
            return WriteFile(handle, bytes, (uint)bytes.Length, out written, IntPtr.Zero) && written == bytes.Length ? Written : Failed;
        }
        finally { CloseHandle(handle); }
    }

    // ---------------------------------------------------------------- the Claude process

    public sealed class ProcessRow
    {
        public uint Pid, Parent;
        public string Name;
    }
    public delegate List<ProcessRow> SnapshotReader();
    public delegate string[] ArgumentReader(uint pid);
    /// Replaced only by the tests.
    public static SnapshotReader Snapshot = TakeSnapshot;

    /// The Claude process this event came from, or 0 and 0. A failure here costs only these two
    /// fields; the event is still written.
    static void FindClaude(out uint pid, out long created)
    {
        pid = 0;
        created = 0;
        try
        {
            string kind;
            uint found = NearestAgent(Snapshot(), GetCurrentProcessId(), CommandArguments, out kind);
            if (kind != "claude" || !MatchesClaudePid(found)) return;
            created = CreationTime(found);
            pid = found;
        }
        catch { pid = 0; created = 0; }
    }

    /// CLAUDE_PID, when set, must name the process that was found. .NET reports an empty variable
    /// as missing, so Windows is asked whether it exists.
    static bool MatchesClaudePid(uint pid)
    {
        const int NotFound = 203;
        if (GetEnvironmentVariableW("CLAUDE_PID", IntPtr.Zero, 0) == 0) return Marshal.GetLastWin32Error() == NotFound;
        string text = Environment.GetEnvironmentVariable("CLAUDE_PID");
        if (String.IsNullOrEmpty(text)) return false;
        long value = 0;
        foreach (char c in text)
        {
            if (!IsDigit(c)) return false;
            value = value * 10 + (c - '0');
            if (value > uint.MaxValue) return false;
        }
        return value == pid;
    }

    /// The nearest Claude or Codex above start. A node or bun whose arguments can't be read ends the search.
    public static uint NearestAgent(List<ProcessRow> table, uint start, ArgumentReader arguments, out string kind)
    {
        kind = null;
        var seen = new List<uint>();
        uint pid = start;
        for (int step = 0; step < 16; step++)
        {
            ProcessRow row = null;
            foreach (ProcessRow candidate in table) if (candidate.Pid == pid) row = candidate;
            if (row == null || seen.Contains(pid)) return 0;
            seen.Add(pid);
            string[] argv = null;
            if (IsScriptHost(Lower(row.Name)))
            {
                try { argv = arguments(pid); } catch { }
            }
            string found = Classify(row.Name, argv);
            if (found == "unknown") return 0;
            if (found != "other") { kind = found; return pid; }
            pid = row.Parent;
        }
        return 0;
    }

    static bool IsScriptHost(string image)
    {
        return image.EndsWith("node", StringComparison.Ordinal) || image.EndsWith("node.exe", StringComparison.Ordinal)
            || image.EndsWith("bun", StringComparison.Ordinal) || image.EndsWith("bun.exe", StringComparison.Ordinal);
    }

    /// The same answers as agent_links.classify_agent_process.
    public static string Classify(string name, string[] argv)
    {
        string image = Lower(name);
        if (image == "claude" || image == "claude.exe") return "claude";
        if (image == "codex" || image == "codex.exe") return "codex";
        if (!IsScriptHost(image)) return "other";
        if (argv == null) return "unknown";
        bool codex = false;
        foreach (string raw in argv)
        {
            string item = Lower(raw.Replace('\\', '/'));
            if (item.IndexOf("@anthropic-ai/claude-code", StringComparison.Ordinal) >= 0
                || item.EndsWith("/claude", StringComparison.Ordinal)) return "claude";
            if (item.IndexOf("@openai/codex", StringComparison.Ordinal) >= 0) codex = true;
        }
        return codex ? "codex" : "other";
    }

    static List<ProcessRow> TakeSnapshot()
    {
        const uint Processes = 2;
        var table = new List<ProcessRow>();
        IntPtr snapshot = CreateToolhelp32Snapshot(Processes, 0);
        if (Invalid(snapshot)) return table;
        try
        {
            var entry = new PROCESSENTRY32W();
            entry.Size = (uint)Marshal.SizeOf(typeof(PROCESSENTRY32W));
            for (bool more = Process32FirstW(snapshot, ref entry); more; more = Process32NextW(snapshot, ref entry))
                table.Add(new ProcessRow { Pid = entry.ProcessId, Parent = entry.ParentProcessId, Name = entry.ExeFile });
        }
        finally { CloseHandle(snapshot); }
        return table;
    }

    /// Creation time (FILETIME ticks) of a live process, else 0.
    static long CreationTime(uint pid)
    {
        const uint StillActive = 259;
        IntPtr process = OpenProcess(QueryLimitedInformation, false, pid);
        if (process == IntPtr.Zero) return 0;
        try
        {
            uint code;
            long created, exited, kernel, user;
            if (GetExitCodeProcess(process, out code) && code != StillActive) return 0;
            return GetProcessTimes(process, out created, out exited, out kernel, out user) ? created : 0;
        }
        finally { CloseHandle(process); }
    }

    /// The arguments of a process, or null when they can't be read. They are only compared, never kept.
    static string[] CommandArguments(uint pid)
    {
        string line = CommandLine(pid);
        if (String.IsNullOrEmpty(line)) return null;
        int count;
        IntPtr values = CommandLineToArgvW(line, out count);
        if (values == IntPtr.Zero) return null;
        try
        {
            if (count <= 0 || count > 32768) return null;
            var argv = new string[count];
            for (int i = 0; i < count; i++) argv[i] = Marshal.PtrToStringUni(Marshal.ReadIntPtr(values, i * IntPtr.Size));
            return argv;
        }
        finally { LocalFree(values); }
    }

    /// The same bounds as agent_links._read_process_command_line.
    static string CommandLine(uint pid)
    {
        const int ProcessCommandLineInformation = 60, Longest = 32767 * 2;
        IntPtr process = OpenProcess(QueryLimitedInformation, false, pid);
        if (process == IntPtr.Zero) return null;
        IntPtr buffer = IntPtr.Zero;
        try
        {
            int header = IntPtr.Size * 2, required, returned;  // UNICODE_STRING: two lengths, then the pointer
            if (NtQueryInformationProcess(process, ProcessCommandLineInformation, IntPtr.Zero, 0, out required) == 0
                || required < header || required > header + Longest) return null;
            buffer = Marshal.AllocHGlobal(required);
            if (NtQueryInformationProcess(process, ProcessCommandLineInformation, buffer, required, out returned) != 0
                || returned < header || returned > required) return null;
            int length = (ushort)Marshal.ReadInt16(buffer, 0), maximum = (ushort)Marshal.ReadInt16(buffer, 2);
            IntPtr text = Marshal.ReadIntPtr(buffer, IntPtr.Size);
            long offset = text.ToInt64() - buffer.ToInt64();
            if (length == 0 || length % 2 != 0 || length > Longest || maximum < length || maximum > Longest
                || offset < header || offset > returned || offset + maximum > returned) return null;
            return Marshal.PtrToStringUni(text, length / 2);
        }
        finally
        {
            if (buffer != IntPtr.Zero) Marshal.FreeHGlobal(buffer);
            CloseHandle(process);
        }
    }

    // ---------------------------------------------------------------- Windows

    const uint QueryLimitedInformation = 0x1000;

    static bool Invalid(IntPtr handle) { return handle == IntPtr.Zero || handle == new IntPtr(-1); }

    [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)] struct PROCESSENTRY32W
    {
        public uint Size, Usage, ProcessId;
        public IntPtr DefaultHeapId;
        public uint ModuleId, Threads, ParentProcessId;
        public int BasePriority;
        public uint Flags;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst=260)] public string ExeFile;
    }
    [DllImport("kernel32.dll")] static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll")] static extern uint GetCurrentProcessId();
    [DllImport("kernel32.dll")] static extern bool TerminateProcess(IntPtr process, uint exitCode);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll")] static extern IntPtr GetStdHandle(int kind);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern uint GetEnvironmentVariableW(string name, IntPtr buffer, uint size);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode)]
    static extern IntPtr CreateFileW(string name, uint access, uint share, IntPtr security, uint disposition, uint flags, IntPtr template);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode)]
    static extern bool CreateDirectoryW(string name, IntPtr security);
    [DllImport("kernel32.dll")]
    static extern bool GetFileInformationByHandle(IntPtr handle, [Out] uint[] info);
    [DllImport("kernel32.dll")] static extern bool GetFileSizeEx(IntPtr handle, out long size);
    [DllImport("kernel32.dll", SetLastError=true)]
    static extern bool ReadFile(IntPtr handle, [Out] byte[] buffer, uint size, out uint read, IntPtr overlapped);
    [DllImport("kernel32.dll")]
    static extern bool WriteFile(IntPtr handle, byte[] buffer, uint size, out uint written, IntPtr overlapped);
    [DllImport("kernel32.dll")] static extern bool FileTimeToSystemTime(ref long time, [Out] ushort[] system);
    [DllImport("kernel32.dll")]
    static extern bool SystemTimeToTzSpecificLocalTime(IntPtr zone, ushort[] utc, [Out] ushort[] local);
    [DllImport("kernel32.dll")] static extern IntPtr CreateToolhelp32Snapshot(uint flags, uint pid);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode)]
    static extern bool Process32FirstW(IntPtr snapshot, ref PROCESSENTRY32W entry);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode)]
    static extern bool Process32NextW(IntPtr snapshot, ref PROCESSENTRY32W entry);
    [DllImport("kernel32.dll")] static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
    [DllImport("kernel32.dll")] static extern bool GetExitCodeProcess(IntPtr process, out uint code);
    [DllImport("kernel32.dll")]
    static extern bool GetProcessTimes(IntPtr process, out long created, out long exited, out long kernel, out long user);
    [DllImport("kernel32.dll")] static extern IntPtr LocalFree(IntPtr memory);
    [DllImport("ntdll.dll")]
    static extern int NtQueryInformationProcess(IntPtr process, int kind, IntPtr buffer, int size, out int returned);
    [DllImport("shell32.dll", CharSet=CharSet.Unicode)]
    static extern IntPtr CommandLineToArgvW(string line, out int count);
}

public static class BranchglanceLauncher
{
    const uint JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9;
    const uint JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000;
    [StructLayout(LayoutKind.Sequential)] struct IO_COUNTERS
    { public ulong ReadOperationCount, WriteOperationCount, OtherOperationCount, ReadTransferCount, WriteTransferCount, OtherTransferCount; }
    [StructLayout(LayoutKind.Sequential)] struct JOBOBJECT_BASIC_LIMIT_INFORMATION
    {
        public long PerProcessUserTimeLimit, PerJobUserTimeLimit;
        public uint LimitFlags;
        public UIntPtr MinimumWorkingSetSize, MaximumWorkingSetSize;
        public uint ActiveProcessLimit;
        public UIntPtr Affinity;
        public uint PriorityClass, SchedulingClass;
    }
    [StructLayout(LayoutKind.Sequential)] struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    {
        public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
        public IO_COUNTERS IoInfo;
        public UIntPtr ProcessMemoryLimit, JobMemoryLimit, PeakProcessMemoryUsed, PeakJobMemoryUsed;
    }
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern IntPtr CreateJobObjectW(IntPtr attributes, string name);
    [DllImport("kernel32.dll", SetLastError=true)]
    static extern bool SetInformationJobObject(IntPtr job, uint infoClass, IntPtr info, uint infoLength);
    [DllImport("kernel32.dll", SetLastError=true)]
    static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
    [DllImport("kernel32.dll")]
    static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll")]
    static extern IntPtr GetStdHandle(int kind);
    [DllImport("kernel32.dll")]
    static extern uint GetFileType(IntPtr handle);
    [DllImport("kernel32.dll", SetLastError=true)]
    static extern bool TerminateJobObject(IntPtr job, uint exitCode);
    [DllImport("kernel32.dll", SetLastError=true)]
    static extern bool CloseHandle(IntPtr handle);
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 64 * 1024 * 1024 };
    // Kept identical to scripts/branchglance_installer/core.py VERSION_RE: no empty dot segment.
    static readonly string VersionPattern = @"\A\d+\.\d+\.\d+(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?\+[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*\z";
    const string Manifest = "release-manifest.json";
    const string Product = "Branchglance";
    const int MaxProbePackages = 4096; // one existence check per package; real machines exceed 128
    const int RelaunchRequestLimit = 64 * 1024;
    static Stopwatch ActiveHookClock;

    public sealed class RelaunchRequest
    {
        public string Id;
        public string[] Arguments;
        public bool Guard;
#if TEST
        public string TestReport;
#endif
    }

    static void LauncherLog(string message)
    {
        try { File.AppendAllText(Path.Combine(Path.GetTempPath(), "Branchglance-launcher.log"),
            DateTime.UtcNow.ToString("o") + " " + message + Environment.NewLine, Encoding.UTF8); } catch { }
    }

    static long LauncherLogBytes()
    {
        try { return new FileInfo(Path.Combine(Path.GetTempPath(), "Branchglance-launcher.log")).Length; }
        catch { return 0; }
    }

    public static string ProbeAppData(string localAppData, out long elapsedMs, string simulateRedirectRoot = null)
    {
        var clock = Stopwatch.StartNew();
        string root = Path.Combine(localAppData, Product);
        string id = Guid.NewGuid().ToString("N");
        string name = ".branchglance-probe-" + id;
        string probeDir = Path.Combine(root, name);
        string probeFile = Path.Combine(probeDir, "probe.bin");
        bool rootCreated = false;
        var packageRoots = new List<string>();
        var packageRootsBefore = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var packageCacheDirs = new List<string>();
        var packageCacheDirsBefore = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var packageDirs = new List<string>();
        string result = "unknown";
        string reason = "probe did not complete";
        try
        {
            if (!DirectoryExistsStrict(root))
            {
                try { Directory.CreateDirectory(root); rootCreated = true; }
                catch (IOException) { if (!DirectoryExistsStrict(root)) throw; }
            }
            string packages = Path.Combine(localAppData, "Packages");
            if (DirectoryExistsStrict(packages))
            {
                foreach (string package in Directory.EnumerateDirectories(packages))
                {
                    if (packageDirs.Count >= MaxProbePackages)
                        throw new InvalidDataException("Package scan exceeded its bounded limit");
                    string localCache = Path.Combine(package, "LocalCache");
                    string local = Path.Combine(localCache, "Local");
                    string packageRoot = Path.Combine(local, Product);
                    bool cacheBefore = DirectoryExistsFollow(localCache);
                    bool localBefore = DirectoryExistsFollow(local);
                    bool rootBefore = DirectoryExistsFollow(packageRoot);
                    packageDirs.Add(package);
                    packageCacheDirs.Add(localCache);
                    packageCacheDirs.Add(local);
                    if (cacheBefore) packageCacheDirsBefore.Add(localCache);
                    if (localBefore) packageCacheDirsBefore.Add(local);
                    packageRoots.Add(packageRoot);
                    if (rootBefore) packageRootsBefore.Add(packageRoot);
                }
            }
            Directory.CreateDirectory(probeDir);
            using (var stream = new FileStream(probeFile, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                byte[] marker = Encoding.ASCII.GetBytes(id);
                stream.Write(marker, 0, marker.Length);
                stream.Flush(true);
            }
            if (simulateRedirectRoot != null)
            {
                bool allowed = false;
                foreach (string branchRoot in packageRoots)
                    if (String.Equals(Path.GetFullPath(branchRoot), Path.GetFullPath(simulateRedirectRoot), StringComparison.OrdinalIgnoreCase))
                        allowed = true;
                if (!allowed) throw new InvalidDataException("Redirect simulation must target a plain discovered package root");
                string simulated = Path.Combine(simulateRedirectRoot, name);
                Directory.CreateDirectory(simulated);
                File.Copy(probeFile, Path.Combine(simulated, "probe.bin"), false);
            }
            if (packageDirs.Count == 0)
            {
                result = "not_redirected";
                reason = null;
            }
            else
            {
                foreach (string localCache in packageRoots)
                {
                    if (!DirectoryExistsFollow(localCache)) continue;
                    string candidate = Path.Combine(localCache, name);
                    if (Directory.Exists(candidate) && File.Exists(Path.Combine(candidate, "probe.bin")))
                    {
                        result = "redirected";
                        reason = "probe subfolder appeared under a package LocalCache";
                        break;
                    }
                }
                if (result == "unknown") { result = "not_redirected"; reason = null; }
            }
        }
        catch (Exception e) { result = "unknown"; reason = e.GetType().Name + ": " + e.Message; }
        finally
        {
            try { if (FileExistsStrict(probeFile)) File.Delete(probeFile); } catch { result = "unknown"; reason = "probe file cleanup failed"; }
            foreach (string packageRoot in packageRoots)
            {
                string candidate = Path.Combine(packageRoot, name);
                try { if (File.Exists(Path.Combine(candidate, "probe.bin"))) File.Delete(Path.Combine(candidate, "probe.bin")); } catch { result = "unknown"; reason = "redirected probe cleanup failed"; }
                try { if (Directory.Exists(candidate) && Directory.GetFileSystemEntries(candidate).Length == 0) Directory.Delete(candidate, false); } catch { result = "unknown"; reason = "redirected probe folder cleanup failed"; }
            }
            try { if (DirectoryExistsStrict(probeDir)) Directory.Delete(probeDir, false); } catch { result = "unknown"; reason = "probe folder cleanup failed"; }
            foreach (string packageRoot in packageRoots)
            {
                if (PathHasReparseAncestor(packageRoot)) continue;
                if (!packageRootsBefore.Contains(packageRoot))
                { try { if (DirectoryExistsStrict(packageRoot) && Directory.GetFileSystemEntries(packageRoot).Length == 0) Directory.Delete(packageRoot, false); } catch { } }
            }
            foreach (string cacheDir in packageCacheDirs)
            {
                if (PathHasReparseAncestor(cacheDir)) continue;
                if (!packageCacheDirsBefore.Contains(cacheDir))
                { try { if (DirectoryExistsStrict(cacheDir) && Directory.GetFileSystemEntries(cacheDir).Length == 0) Directory.Delete(cacheDir, false); } catch { } }
            }
            if (rootCreated) { try { if (DirectoryExistsStrict(root) && Directory.GetFileSystemEntries(root).Length == 0) Directory.Delete(root, false); } catch { } }
        }
        clock.Stop();
        elapsedMs = clock.ElapsedMilliseconds;
        if (result == "unknown") LauncherLog("AppData probe unknown: " + reason);
        return result;
    }

    static bool DirectoryExistsStrict(string path)
    {
        try
        {
            FileAttributes attrs = File.GetAttributes(path);
            if ((attrs & FileAttributes.ReparsePoint) != 0) throw new IOException("reparse point in package cache");
            return (attrs & FileAttributes.Directory) != 0;
        }
        catch (FileNotFoundException) { return false; }
        catch (DirectoryNotFoundException) { return false; }
    }

    static bool DirectoryExistsFollow(string path)
    {
        try { return (File.GetAttributes(path) & FileAttributes.Directory) != 0; }
        catch (FileNotFoundException) { return false; }
        catch (DirectoryNotFoundException) { return false; }
    }

    static bool PathHasReparseAncestor(string path)
    {
        string current = Path.GetFullPath(path);
        while (!String.IsNullOrEmpty(current))
        {
            try { if ((File.GetAttributes(current) & FileAttributes.ReparsePoint) != 0) return true; } catch { }
            string parent = Path.GetDirectoryName(current);
            if (parent == current) break;
            current = parent;
        }
        return false;
    }

    static bool FileExistsStrict(string path)
    {
        try
        {
            FileAttributes attrs = File.GetAttributes(path);
            if ((attrs & FileAttributes.ReparsePoint) != 0) throw new IOException("reparse point in package cache");
            return (attrs & FileAttributes.Directory) == 0;
        }
        catch (FileNotFoundException) { return false; }
        catch (DirectoryNotFoundException) { return false; }
    }

    static string RequestMutexName(string root)
    {
        using (var sha = SHA256.Create())
            return "Local\\Branchglance-Relaunch-" + Hex(sha.ComputeHash(Encoding.UTF8.GetBytes(Path.GetFullPath(root).ToUpperInvariant()))).Substring(0, 32);
    }

    // ---- Authenticated relaunch requests (redirected AppData -> Explorer-launched launcher) ----
    //
    // The redirected launcher cannot hand argv to the Explorer-launched one through a path under
    // its (virtualised) LocalAppData, and the install root is not a trust boundary. Both sides
    // therefore use one per-user state directory under the user profile (not AppData):
    //   <UserProfile>\.branchglance-relaunch
    // It is opened without following links, and its owner and DACL are verified on the held handle
    // (protected DACL: current user and SYSTEM only). It holds a per-user random key (created once,
    // published by rename) and one file per request. A request carries an HMAC-SHA256 over a
    // length-prefixed encoding of: the domain string, the user SID, the install root, the request ID,
    // the expiry and the forwarded argv. The consumer claims a request by renaming it, then reads it
    // through a verified handle opened delete-on-close, so a request is used once. HMAC does not
    // defend against a process that can read the key or replace the launcher; that is out of scope.
    const string RelaunchDomain = "branchglance-relaunch-v1";
    const string RelaunchDirectoryName = ".branchglance-relaunch";
    const string RelaunchKeyName = "relaunch.key";
    const int RelaunchKeyLength = 32;
    const int RelaunchMaxLifetimeSeconds = 60;
    const int RelaunchMaxArguments = 8;
    const uint GENERIC_READ = 0x80000000, DELETE_ACCESS = 0x00010000, READ_CONTROL = 0x00020000, FILE_READ_ATTRIBUTES = 0x80;
    const uint OPEN_EXISTING = 3, FILE_FLAG_BACKUP_SEMANTICS = 0x02000000, FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000, FILE_FLAG_DELETE_ON_CLOSE = 0x04000000;

    [StructLayout(LayoutKind.Sequential)] struct BY_HANDLE_FILE_INFORMATION
    {
        public uint FileAttributes;
        public uint CreationLow, CreationHigh, AccessLow, AccessHigh, WriteLow, WriteHigh;
        public uint VolumeSerialNumber, FileSizeHigh, FileSizeLow, NumberOfLinks, FileIndexHigh, FileIndexLow;
    }
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern SafeFileHandle CreateFileW(string name, uint access, uint share, IntPtr attributes, uint disposition, uint flags, IntPtr template);
    [DllImport("kernel32.dll", SetLastError=true)]
    static extern bool GetFileInformationByHandle(SafeFileHandle handle, out BY_HANDLE_FILE_INFORMATION info);
    [DllImport("advapi32.dll", SetLastError=true)]
    static extern bool GetKernelObjectSecurity(SafeFileHandle handle, uint information, byte[] descriptor, uint length, out uint needed);

    static SecurityIdentifier CurrentUserSid() { return WindowsIdentity.GetCurrent().User; }
    static SecurityIdentifier SystemSid() { return new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null); }

    // Tests point both sides at a disposable base. Release builds always use the user profile.
    static string TestStateBase()
    {
#if TEST
        string overridden = Environment.GetEnvironmentVariable("BRANCHGLANCE_RELAUNCH_STATE_BASE");
        if (!String.IsNullOrEmpty(overridden)) return overridden;
#endif
        return null;
    }

    public static string DefaultRelaunchStateBase() { return Environment.GetFolderPath(Environment.SpecialFolder.UserProfile); }

    // Open one object without following a final-component link.
    static SafeFileHandle OpenNoFollow(string path, uint access, uint share, uint extraFlags)
    {
        SafeFileHandle handle = CreateFileW(path, access, share, IntPtr.Zero, OPEN_EXISTING,
            FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT | extraFlags, IntPtr.Zero);
        if (handle.IsInvalid) { int error = Marshal.GetLastWin32Error(); handle.Dispose(); throw new System.ComponentModel.Win32Exception(error, "Cannot open " + path); }
        return handle;
    }

    static long VerifyProtectedObject(SafeFileHandle handle, bool directory, string label)
    {
        BY_HANDLE_FILE_INFORMATION info;
        if (!GetFileInformationByHandle(handle, out info)) throw new IOException("Cannot inspect " + label);
        var attributes = (FileAttributes)info.FileAttributes;
        if ((attributes & FileAttributes.ReparsePoint) != 0) throw new IOException(label + " is a reparse point");
        if (((attributes & FileAttributes.Directory) != 0) != directory) throw new IOException(label + " has the wrong type");
        uint needed;
        GetKernelObjectSecurity(handle, 5, null, 0, out needed); // OWNER | DACL
        if (needed == 0 || needed > 65536) throw new IOException("Cannot read the security descriptor of " + label);
        var bytes = new byte[needed];
        if (!GetKernelObjectSecurity(handle, 5, bytes, needed, out needed)) throw new IOException("Cannot read the security descriptor of " + label);
        var descriptor = new RawSecurityDescriptor(bytes, 0);
        SecurityIdentifier user = CurrentUserSid(), system = SystemSid();
        if (descriptor.Owner == null || !descriptor.Owner.Equals(user)) throw new IOException(label + " is not owned by the current user");
        if ((descriptor.ControlFlags & ControlFlags.DiscretionaryAclProtected) == 0) throw new IOException(label + " has an inheriting DACL");
        RawAcl acl = descriptor.DiscretionaryAcl;
        if (acl == null || acl.Count == 0 || acl.Count > 2) throw new IOException(label + " has an unexpected DACL");
        bool hasUser = false;
        foreach (GenericAce entry in acl)
        {
            var ace = entry as CommonAce;
            if (ace == null || ace.AceType != AceType.AccessAllowed) throw new IOException(label + " has an unexpected access entry");
            if (ace.SecurityIdentifier.Equals(user)) hasUser = true;
            else if (!ace.SecurityIdentifier.Equals(system)) throw new IOException(label + " grants access to another principal");
        }
        if (!hasUser) throw new IOException(label + " does not grant the current user access");
        return ((long)info.FileSizeHigh << 32) | info.FileSizeLow;
    }

    static DirectorySecurity ProtectedDirectorySecurity()
    {
        var security = new DirectorySecurity();
        SecurityIdentifier user = CurrentUserSid();
        security.SetOwner(user);
        security.SetAccessRuleProtection(true, false);
        foreach (SecurityIdentifier sid in new[] { user, SystemSid() })
            security.AddAccessRule(new FileSystemAccessRule(sid, FileSystemRights.FullControl,
                InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit, PropagationFlags.None, AccessControlType.Allow));
        return security;
    }

    /// Creates a new file that is born with the protected user+SYSTEM DACL (no window with a weaker one).
    public static FileStream CreateProtectedFile(string path)
    {
        var security = new FileSecurity();
        SecurityIdentifier user = CurrentUserSid();
        security.SetOwner(user);
        security.SetAccessRuleProtection(true, false);
        foreach (SecurityIdentifier sid in new[] { user, SystemSid() })
            security.AddAccessRule(new FileSystemAccessRule(sid, FileSystemRights.FullControl, AccessControlType.Allow));
        var stream = new FileStream(path, FileMode.CreateNew, FileSystemRights.Write | FileSystemRights.ReadPermissions,
            FileShare.None, 4096, FileOptions.WriteThrough, security);
        try { VerifyProtectedObject(stream.SafeFileHandle, false, "new relaunch file"); return stream; }
        catch { stream.Dispose(); throw; }
    }

    sealed class RelaunchStore : IDisposable
    {
        public string Path;
        SafeFileHandle held;
        public void Dispose() { if (held != null) held.Dispose(); }

        // Opens (and, for the producer, creates) the per-user directory and verifies it on the held
        // handle. The handle is shared READ|WRITE only, so the directory cannot be renamed or replaced
        // while it is held. Returns null when it does not exist and create is false.
        public static RelaunchStore Open(string stateBase, bool create)
        {
            string path = System.IO.Path.Combine(stateBase, RelaunchDirectoryName);
            if (!Directory.Exists(path))
            {
                if (!create) return null;
                try { Directory.CreateDirectory(path, ProtectedDirectorySecurity()); } catch (IOException) { }
            }
            SafeFileHandle handle = OpenNoFollow(path, FILE_READ_ATTRIBUTES | READ_CONTROL, 3, 0);
            try { VerifyProtectedObject(handle, true, "relaunch directory"); }
            catch { handle.Dispose(); throw; }
            return new RelaunchStore { Path = path, held = handle };
        }

        // Reads exactly what a verified, link-free file holds (bounded), through one handle.
        public static byte[] ReadVerified(string file, int limit, bool exactLimit)
        {
            using (SafeFileHandle handle = OpenNoFollow(file, GENERIC_READ | READ_CONTROL, 5, 0))
            {
                long length = VerifyProtectedObject(handle, false, System.IO.Path.GetFileName(file));
                if (length > limit || (exactLimit && length != limit)) throw new InvalidDataException("Unexpected size: " + System.IO.Path.GetFileName(file));
                var bytes = new byte[length];
                using (var stream = new FileStream(handle, FileAccess.Read, 1, false))
                {
                    int read = 0;
                    while (read < bytes.Length) { int count = stream.Read(bytes, read, bytes.Length - read); if (count <= 0) throw new EndOfStreamException(); read += count; }
                }
                return bytes;
            }
        }

        // Per-user key, created once. Written under a temporary name, then published by a rename that
        // cannot replace, so no reader sees a partial key and two creators cannot disagree.
        public byte[] Key(bool create)
        {
            string keyPath = System.IO.Path.Combine(Path, RelaunchKeyName);
            if (!File.Exists(keyPath))
            {
                if (!create) return null;
                string temp = System.IO.Path.Combine(Path, ".key-" + Guid.NewGuid().ToString("N"));
                var key = new byte[RelaunchKeyLength];
                using (var rng = RandomNumberGenerator.Create()) rng.GetBytes(key);
                using (FileStream stream = CreateProtectedFile(temp)) { stream.Write(key, 0, key.Length); stream.Flush(true); }
                try { File.Move(temp, keyPath); }
                catch (IOException) { try { File.Delete(temp); } catch { } }
            }
            return ReadVerified(keyPath, RelaunchKeyLength, true);
        }
    }

    static void AppendField(MemoryStream stream, string value)
    {
        byte[] data = Encoding.UTF8.GetBytes(value ?? "");
        stream.WriteByte((byte)(data.Length >> 24)); stream.WriteByte((byte)(data.Length >> 16));
        stream.WriteByte((byte)(data.Length >> 8)); stream.WriteByte((byte)data.Length);
        stream.Write(data, 0, data.Length);
    }

    // Request files are namespaced per installation (hex SHA-256 of the normalised root), so one
    // install never enumerates, claims or deletes another install's requests. The root stays in the MAC.
    static string RequestNamespace(string root)
    {
        using (var sha = SHA256.Create()) return Hex(sha.ComputeHash(Encoding.UTF8.GetBytes(NormalizeRoot(root)))).Substring(0, 32);
    }

    static string NormalizeRoot(string root) { return Path.GetFullPath(root).TrimEnd('\\').ToUpperInvariant(); }

    // Canonical, length-prefixed MAC input. Unknown or reordered fields cannot collide.
    static byte[] RelaunchCanonical(string root, string id, long expires, IList<string> argv, string extraField)
    {
        using (var stream = new MemoryStream())
        {
            AppendField(stream, RelaunchDomain);
            AppendField(stream, CurrentUserSid().Value);
            AppendField(stream, NormalizeRoot(root));
            AppendField(stream, id);
            AppendField(stream, expires.ToString(System.Globalization.CultureInfo.InvariantCulture));
            AppendField(stream, argv.Count.ToString(System.Globalization.CultureInfo.InvariantCulture));
            foreach (string item in argv) AppendField(stream, item);
#if TEST
            AppendField(stream, extraField);
#endif
            return stream.ToArray();
        }
    }

    static string RelaunchMac(byte[] key, string root, string id, long expires, IList<string> argv, string extraField)
    {
        using (var hmac = new HMACSHA256(key)) return Hex(hmac.ComputeHash(RelaunchCanonical(root, id, expires, argv, extraField)));
    }

    static long UnixNow() { return (long)(DateTime.UtcNow - new DateTime(1970, 1, 1)).TotalSeconds; }

    /// The forwarded argv must be a subset of the launcher's real CLI (token_tracker.widget.main):
    /// --background, --recenter, --redirect-relaunch and --install-handoff <hex token>, each once.
    public static bool RelaunchArgumentsAllowed(IList<string> args)
    {
        if (args == null || args.Count > RelaunchMaxArguments) return false;
        var seen = new HashSet<string>(StringComparer.Ordinal);
        for (int i = 0; i < args.Count; i++)
        {
            string arg = args[i];
            if (arg == null || !seen.Add(arg.StartsWith("--install-handoff", StringComparison.Ordinal) ? "--install-handoff" : arg)) return false;
            if (arg == "--background" || arg == "--recenter" || arg == "--redirect-relaunch") continue;
            if (arg == "--install-handoff" && i + 1 < args.Count && Regex.IsMatch(args[i + 1], @"\A[0-9a-f]{12,64}\z")) { i++; continue; }
            return false;
        }
        return true;
    }

    /// Writes one authenticated request into the per-user directory and returns its path.
    /// argv is validated against the supported CLI first.
    public static string WriteRelaunchRequest(string root, string[] argv, string stateBase = null)
    {
        if (!RelaunchArgumentsAllowed(argv)) throw new InvalidDataException("Unsupported launcher arguments cannot be relayed");
        return WriteRelaunchCore(root, argv, stateBase, 30, null);
    }

    static string WriteRelaunchCore(string root, string[] argv, string stateBase, int lifetimeSeconds, string extraField)
    {
        string id = Guid.NewGuid().ToString("N");
        long expires = UnixNow() + lifetimeSeconds;
        using (RelaunchStore store = RelaunchStore.Open(stateBase ?? DefaultRelaunchStateBase(), true))
        {
            byte[] key = store.Key(true);
            var record = new Dictionary<string, object> {
                { "schemaVersion", 2 }, { "id", id }, { "expires", expires }, { "argv", argv },
                { "mac", RelaunchMac(key, root, id, expires, argv, extraField) }
            };
#if TEST
            if (extraField != null) record["testReport"] = extraField;
#endif
            byte[] bytes = Encoding.UTF8.GetBytes(Json.Serialize(record));
            if (bytes.Length > RelaunchRequestLimit) throw new InvalidDataException("Relaunch arguments exceed the request limit");
            string path = Path.Combine(store.Path, ".relaunch-" + RequestNamespace(root) + "-" + id + ".json");
            string temp = Path.Combine(store.Path, ".tmp-" + id);
            using (FileStream stream = CreateProtectedFile(temp)) { stream.Write(bytes, 0, bytes.Length); stream.Flush(true); }
            File.Move(temp, path); // consumers only look at the final name, so they never see a partial file
            return path;
        }
    }

    // Validates one claimed request. Returns null (and the claim is deleted on close) for anything
    // forged, malformed, oversize, expired, replayed or carrying unsupported arguments.
    static RelaunchRequest ValidateClaim(RelaunchStore store, string claimPath, string id, string root, byte[] key)
    {
        byte[] bytes = RelaunchStore.ReadVerified(claimPath, RelaunchRequestLimit, false);
        var record = Object(Json.DeserializeObject(Encoding.UTF8.GetString(bytes)), "relaunch request");
        var allowed = new HashSet<string> { "schemaVersion", "id", "expires", "argv", "mac" };
#if TEST
        allowed.Add("testReport");
#endif
        foreach (string name in record.Keys) if (!allowed.Contains(name)) throw new InvalidDataException("Unknown relaunch field: " + name);
        object schema, expiry, rawArgs, mac;
        if (!record.TryGetValue("schemaVersion", out schema) || !(schema is int) || (int)schema != 2
            || !record.TryGetValue("expires", out expiry) || !(expiry is long || expiry is int)
            || !record.TryGetValue("argv", out rawArgs) || !(rawArgs is object[])
            || !record.TryGetValue("mac", out mac) || !(mac is string)
            || !String.Equals(GetString(record, "id"), id, StringComparison.Ordinal)) throw new InvalidDataException("Malformed relaunch request");
        object[] items = (object[])rawArgs;
        var args = new List<string>();
        foreach (object item in items) { if (!(item is string)) throw new InvalidDataException("Malformed relaunch argv"); args.Add((string)item); }
        string extraField = null;
#if TEST
        if (record.ContainsKey("testReport")) extraField = record["testReport"] as string;
#endif
        long expires = Convert.ToInt64(expiry);
        if (!FixedTimeEquals((string)mac, RelaunchMac(key, root, id, expires, args, extraField))) throw new InvalidDataException("Relaunch request failed authentication");
        long now = UnixNow();
        if (expires <= now || expires > now + RelaunchMaxLifetimeSeconds) throw new InvalidDataException("Relaunch request is expired or its expiry is out of bounds");
        if (!RelaunchArgumentsAllowed(args)) throw new InvalidDataException("Relaunch request carries unsupported arguments");
        // Replay guard: a used-ID marker outlives the request within its (<= 60 s) validity.
        try { using (CreateProtectedFile(Path.Combine(store.Path, ".used-" + id))) { } }
        catch (IOException) { throw new InvalidDataException("Relaunch request was already used"); }
        var request = new RelaunchRequest { Id = id, Arguments = args.ToArray() };
#if TEST
        request.TestReport = extraField;
#endif
        return request;
    }

    static RelaunchRequest ConsumeRelaunchRequest(string root, string stateBase)
    {
        string mutexName = RequestMutexName(root);
        string ns = RequestNamespace(root);
        using (var mutex = new Mutex(false, mutexName))
        {
            bool held = false;
            try { try { held = mutex.WaitOne(750); } catch (AbandonedMutexException) { held = true; }
                if (!held) throw new TimeoutException("Relaunch request lock is busy");
                using (RelaunchStore store = RelaunchStore.Open(stateBase ?? DefaultRelaunchStateBase(), false))
                {
                    if (store == null) return null;
                    byte[] key = store.Key(false);
                    if (key == null) return null;
                    long staleBefore = DateTime.UtcNow.AddMinutes(-10).Ticks;
                    foreach (string stale in Directory.GetFiles(store.Path, ".used-*"))
                        try { if (File.GetCreationTimeUtc(stale).Ticks < staleBefore) File.Delete(stale); } catch { }
                    var candidates = new List<string>();
                    foreach (string path in Directory.GetFiles(store.Path, ".relaunch-" + ns + "-*.json"))
                        if (Regex.IsMatch(Path.GetFileName(path), @"\A\.relaunch-" + ns + @"-[0-9a-f]{32}\.json\z")) candidates.Add(path);
                    candidates.Sort((a, b) => File.GetCreationTimeUtc(a).CompareTo(File.GetCreationTimeUtc(b))); // oldest first
                    foreach (string path in candidates)
                    {
                        string file = Path.GetFileName(path);
                        string id = file.Substring(".relaunch-".Length + ns.Length + 1, 32);
                        string claim = Path.Combine(store.Path, ".claim-" + id + "-" + Guid.NewGuid().ToString("N"));
                        try
                        {
                            FileAttributes attributes = File.GetAttributes(path);
                            if ((attributes & (FileAttributes.Directory | FileAttributes.ReparsePoint)) != 0) continue;
                            File.Move(path, claim); // atomic claim: only one consumer wins this name
                        }
                        catch (IOException) { continue; }
                        catch (UnauthorizedAccessException) { continue; }
                        RelaunchRequest request = null;
                        try
                        {
                            // Delete-on-close: the claimed file is gone once this handle closes, valid or not.
                            using (SafeFileHandle deleter = OpenNoFollow(claim, DELETE_ACCESS | READ_CONTROL | FILE_READ_ATTRIBUTES, 7, FILE_FLAG_DELETE_ON_CLOSE))
                                request = ValidateClaimWhileHeld(store, claim, id, root, key);
                        }
                        catch (Exception e) { LauncherLog("Rejected relaunch request " + file + ": " + e.Message); }
                        if (request != null) return request;
                    }
                    return null;
                }
            }
            finally { if (held) mutex.ReleaseMutex(); }
        }
    }

    static RelaunchRequest ValidateClaimWhileHeld(RelaunchStore store, string claim, string id, string root, byte[] key)
    { return ValidateClaim(store, claim, id, root, key); }

    // Shared by Main and the harness: redirected/unknown probes never consume
    // another process's request and therefore never receive an appdata-ok token.
    public static bool MayConsumeRelaunchRequest(string appDataState)
    { return String.Equals(appDataState, "not_redirected", StringComparison.Ordinal); }

    public static RelaunchRequest TryConsumeRelaunchRequest(string root, string appDataState, string stateBase = null)
    { return MayConsumeRelaunchRequest(appDataState) ? ConsumeRelaunchRequest(root, stateBase) : null; }

    static Dictionary<string, object> Object(object value, string label)
    {
        var result = value as Dictionary<string, object>;
        if (result == null) throw new InvalidDataException("Invalid " + label + " object");
        return result;
    }

    static object ReadJsonBounded(string path)
    {
        const int limit = 4 * 1024 * 1024;
        using (var stream = File.OpenRead(path))
        {
            if (stream.Length > limit) throw new InvalidDataException("Metadata exceeds 4 MiB");
            var bytes = new byte[(int)stream.Length];
            int offset = 0, read;
            while (offset < bytes.Length && (read = stream.Read(bytes, offset, bytes.Length - offset)) > 0) offset += read;
            if (offset != bytes.Length) throw new EndOfStreamException("Metadata read was incomplete");
            return Json.DeserializeObject(Encoding.UTF8.GetString(bytes));
        }
    }

    static void CheckDirectories(string release, string file)
    {
        string current = release;
        if (IsReparse(current)) throw new InvalidDataException("Release is a reparse point");
        string relative = file.Substring(release.Length + 1);
        string parent = Path.GetDirectoryName(relative);
        if (parent == null) return;
        foreach (string part in parent.Split(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar))
        {
            current = Path.Combine(current, part);
            if (!Directory.Exists(current) || IsReparse(current))
                throw new InvalidDataException("Release directory is missing or redirected: " + current);
        }
    }

    static string GetString(Dictionary<string, object> value, string key)
    {
        object found;
        if (!value.TryGetValue(key, out found) || !(found is string)) throw new InvalidDataException("Invalid " + key);
        return (string)found;
    }

    static void RequireSchema(Dictionary<string, object> value)
    {
        object found;
        if (!value.TryGetValue("schemaVersion", out found) || !(found is int) || (int)found != 1)
            throw new InvalidDataException("Unsupported schemaVersion");
    }

    static string Hex(byte[] bytes)
    {
        var text = new StringBuilder(bytes.Length * 2);
        foreach (byte b in bytes) text.Append(b.ToString("x2"));
        return text.ToString();
    }

    static string Hash(string path)
    {
        using (var sha = SHA256.Create())
        using (var stream = File.OpenRead(path))
            return Hex(sha.ComputeHash(stream));
    }

    static bool IsReparse(string path)
    {
        return (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0;
    }

    static string SafeEntry(string release, string relative)
    {
        if (relative.Length == 0 || Path.IsPathRooted(relative) || relative.Contains("\\") || relative.Contains(":"))
            throw new InvalidDataException("Unsafe manifest path");
        foreach (string part in relative.Split('/'))
            if (part.Length == 0 || part == "." || part == "..") throw new InvalidDataException("Unsafe manifest path");
        string file = Path.GetFullPath(Path.Combine(release, relative.Replace('/', Path.DirectorySeparatorChar)));
        if (!file.StartsWith(release + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("Manifest path escaped the release");
        return file;
    }

    /// The release directory for a pointer entry, with its manifest, after checking
    /// that the version is well formed and nothing on the way is a reparse point.
    /// Absolute or relative paths stored in the pointer are ignored.
    static string ReleaseDirectory(Dictionary<string, object> item, string root, out Dictionary<string, object> manifest)
    {
        var version = GetString(item, "version");
        if (!Regex.IsMatch(version, VersionPattern, RegexOptions.CultureInvariant))
            throw new InvalidDataException("Invalid release version");
        root = Path.GetFullPath(root).TrimEnd(Path.DirectorySeparatorChar);
        string releases = Path.Combine(root, "releases");
        string release = Path.GetFullPath(Path.Combine(releases, version));
        if (!release.StartsWith(releases + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("Release escaped install root");
        foreach (string directory in new[] { root, releases, release })
        {
            if (!Directory.Exists(directory)) throw new DirectoryNotFoundException("Release folder is missing: " + directory);
            if (IsReparse(directory)) throw new InvalidDataException("Install path is a reparse point: " + directory);
        }
        string manifestPath = Path.Combine(release, Manifest);
        if (!File.Exists(manifestPath)) throw new FileNotFoundException("Release manifest missing", manifestPath);
        manifest = Object(ReadJsonBounded(manifestPath), "manifest");
        RequireSchema(manifest);
        if (GetString(manifest, "product") != "Branchglance" || GetString(manifest, "version") != version)
            throw new InvalidDataException("Release manifest identity mismatch");
        return release;
    }

    /// Full verification (app launch): every file hashed, nothing missing or extra.
    static string ReleaseFor(Dictionary<string, object> item, string root)
    {
        Dictionary<string, object> manifest;
        string release = ReleaseDirectory(item, root, out manifest);
        var files = Object(manifest["files"], "files");
        if (files.Count == 0) throw new InvalidDataException("Release manifest is empty");
        var actual = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var pending = new Stack<string>();
        pending.Push(release);
        string manifestPath = Path.Combine(release, Manifest);
        while (pending.Count > 0)
        {
            string directory = pending.Pop();
            foreach (string child in Directory.GetFileSystemEntries(directory))
            {
                var attributes = File.GetAttributes(child);
                if ((attributes & FileAttributes.ReparsePoint) != 0) throw new InvalidDataException("Release contains a reparse point");
                if ((attributes & FileAttributes.Directory) != 0) pending.Push(child);
                else if (!String.Equals(child, manifestPath, StringComparison.OrdinalIgnoreCase))
                    actual.Add(child.Substring(release.Length + 1).Replace('\\', '/'));
            }
        }
        if (actual.Count != files.Count) throw new InvalidDataException("Release contains missing or unmanifested files");
        foreach (var entry in files)
        {
            string file = SafeEntry(release, entry.Key);
            if (!actual.Contains(entry.Key) || !File.Exists(file)) throw new FileNotFoundException("Manifest file missing", file);
            if (!(entry.Value is string) || !String.Equals(Hash(file), (string)entry.Value, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("Release hash mismatch: " + entry.Key);
        }
        if (!File.Exists(Path.Combine(release, "BranchglanceApp.exe")))
            throw new FileNotFoundException("Branchglance application is missing");
        return release;
    }

    /// Light verification (hook mode, every Claude Code event): the manifest exists
    /// and every installed file still has the size and modification time recorded
    /// at install ("stamps"). No hashing; full hashing happens at launch and install.
    static string ReleaseForHook(Dictionary<string, object> item, string root)
    {
        Dictionary<string, object> manifest;
        string release = ReleaseDirectory(item, root, out manifest);
        object raw;
        if (!manifest.TryGetValue("stamps", out raw)) throw new InvalidDataException("Release has no install stamps");
        var stamps = Object(raw, "stamps");
        var files = Object(manifest["files"], "files");
        if (stamps.Count != files.Count)
            throw new InvalidDataException("Release stamp list is incomplete");
        foreach(string name in files.Keys)
            if(!stamps.ContainsKey(name)) throw new InvalidDataException("Release stamp is missing: " + name);
        if (!stamps.ContainsKey("BranchglanceHook.exe")) throw new InvalidDataException("Hook entry is not part of the release");
        foreach (var entry in stamps)
        {
            if (ActiveHookClock != null && ActiveHookClock.ElapsedMilliseconds >= HookDeadlineMs)
                throw new TimeoutException("Hook stamp verification exceeded its deadline");
            string file = SafeEntry(release, entry.Key);
            CheckDirectories(release, file);
            var pair = entry.Value as object[];
            var info = new FileInfo(file);
            if (pair == null || pair.Length != 2 || !info.Exists || (info.Attributes & FileAttributes.ReparsePoint) != 0
                || info.Length != Convert.ToInt64(pair[0]) || info.LastWriteTimeUtc.ToFileTimeUtc() != Convert.ToInt64(pair[1]))
                throw new InvalidDataException("Release file changed since install: " + entry.Key);
        }
        return release;
    }

    static string Resolve(string root, string pointerPath, Func<Dictionary<string, object>, string, string> check)
    {
        var pointer = Object(ReadJsonBounded(pointerPath), "pointer");
        RequireSchema(pointer);
        object current, previous;
        pointer.TryGetValue("current", out current);
        pointer.TryGetValue("previous", out previous);
        try { return check(Object(current, "current release"), root); }
        catch (Exception currentError)
        {
            if (previous == null) throw new InvalidDataException("Current release is invalid and no previous release is available", currentError);
            try { return check(Object(previous, "previous release"), root); }
            catch (Exception previousError) { throw new InvalidDataException("Current and previous releases are invalid", previousError); }
        }
    }

    public static string ResolveRelease(string root, string pointerPath) { return Resolve(root, pointerPath, ReleaseFor); }
    public static string ResolveHookRelease(string root, string pointerPath) { return Resolve(root, pointerPath, ReleaseForHook); }

    static string Quote(string value)
    {
        if (value == null) return "\"\"";
        var b = new StringBuilder("\"");
        int slashes = 0;
        foreach (char c in value)
        {
            if (c == '\\') { slashes++; continue; }
            if (c == '"') { b.Append('\\', slashes * 2 + 1).Append(c); slashes = 0; continue; }
            b.Append('\\', slashes).Append(c); slashes = 0;
        }
        b.Append('\\', slashes * 2).Append('"');
        return b.ToString();
    }

    /// A tool that runs Claude Code's hooks but drops their arguments starts this
    /// program bare on every event. Such a start has a piped stdin or a hook's
    /// environment; Explorer, shortcuts and Start-Process have neither.
    static bool StartedByHookRunner()
    {
        const int StdInput = -10;
        const uint FileTypePipe = 3;
        return Environment.GetEnvironmentVariable("CLAUDE_PROJECT_DIR") != null
            || Environment.GetEnvironmentVariable("CURSOR_PROJECT_DIR") != null
            || GetFileType(GetStdHandle(StdInput)) == FileTypePipe;
    }

    /// .NET loads what a method mentions when it first compiles that method. Everything but the
    /// hook is therefore in Launch, so a hook event loads neither WinForms nor System.Web.
    public static int Main(string[] args)
    {
        if (args.Length > 0 && args[0] == "--claude-hook")
        {
            try { ClaudeHook.Run(); } catch { }
            return 0;
        }
        return Launch(args);
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    static int Launch(string[] args)
    {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        // These helper modes must retain the caller's environment and never show UI
        // or go through the Explorer AppData relaunch.
        if (args.Length > 0 && (args[0] == "--claude-hook" || args[0] == "--link-codex" || args[0] == "--statusline"))
            return RunHook(root, args);
        if (args.Length == 0 && StartedByHookRunner())
        {
            // This can repeat on every hook event, so it stops once the log is large.
            if (LauncherLogBytes() < 256 * 1024)
                LauncherLog("Started without arguments by a hook runner; not opening the app");
            return 0;
        }
        if (args.Length > 0 && args[0] == "--appdata-probe" && args.Length == 2)
        {
            long elapsed;
            string state = ProbeAppData(args[1], out elapsed);
            Console.WriteLine(state + " " + elapsed.ToString() + "ms");
            return state == "redirected" ? 10 : state == "unknown" ? 11 : 0;
        }
        if (args.Length > 0 && args[0] == "--appdata-probe-simulate" && args.Length == 3)
        {
            long elapsed;
            string state = ProbeAppData(args[1], out elapsed, args[2]);
            Console.WriteLine(state + " " + elapsed.ToString() + "ms");
            return state == "redirected" ? 10 : state == "unknown" ? 11 : 0;
        }
#if TEST
        if (args.Length == 2 && args[0] == "--explorer-roundtrip-test")
        {
            try
            {
                string[] expected = { "--install-handoff", "a1b2c3d4e5f6", "--background", "--recenter" };
                WriteRelaunchCore(root, expected, TestStateBase(), 30, args[1]);
                string own = Process.GetCurrentProcess().MainModule.FileName;
                var explorerTest = Process.Start(new ProcessStartInfo("explorer.exe", Quote(own)) { UseShellExecute = true });
                return explorerTest == null ? 1 : 0;
            }
            catch (Exception e) { LauncherLog("Explorer round-trip test failed to start: " + e.Message); return 1; }
        }
#endif
        try
        {
            string ownPath = Process.GetCurrentProcess().MainModule.FileName;
            RelaunchRequest request = null;
            string[] launchArgs = args;
            string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            long probeMilliseconds;
            string appDataState = ProbeAppData(local, out probeMilliseconds);
            if (appDataState == "redirected")
            {
                WriteRelaunchRequest(root, launchArgs, TestStateBase());
                Process explorer = Process.Start(new ProcessStartInfo("explorer.exe", Quote(ownPath)) { UseShellExecute = true });
                if (explorer == null) throw new InvalidOperationException("Explorer did not accept the launcher request");
                return 0;
            }
            if (args.Length == 0 && MayConsumeRelaunchRequest(appDataState))
            {
                request = TryConsumeRelaunchRequest(root, appDataState, TestStateBase());
                if (request != null)
                {
#if TEST
                    if (request.TestReport != null)
                    {
                        File.WriteAllText(request.TestReport, Json.Serialize(new Dictionary<string, object> {
                            { "id", request.Id }, { "argv", request.Arguments } }), new UTF8Encoding(false));
                        return 0;
                    }
#endif
                    launchArgs = request.Arguments;
                }
            }
            string release = ResolveRelease(root, Path.Combine(root, "current.json"));
            string app = Path.Combine(release, "BranchglanceApp.exe");
            var start = new ProcessStartInfo(app);
            start.WorkingDirectory = release;
            start.UseShellExecute = false;
            var forwardedArgs = new List<string>(launchArgs);
            forwardedArgs.RemoveAll(a => a == "--launcher-appdata-ok" || a == "--launcher-appdata-unknown");
            if (appDataState == "not_redirected") forwardedArgs.Add("--launcher-appdata-ok");
            else if (appDataState == "unknown") forwardedArgs.Add("--launcher-appdata-unknown");
            start.Arguments = String.Join(" ", forwardedArgs.ConvertAll(Quote).ToArray());
            Process.Start(start);
            return 0;
        }
        catch (Exception e)
        {
            Console.Error.WriteLine("Branchglance could not start: " + e.Message);
            try { System.Windows.Forms.MessageBox.Show("Branchglance could not start:\n\n" + e.Message,
                "Branchglance", System.Windows.Forms.MessageBoxButtons.OK, System.Windows.Forms.MessageBoxIcon.Error); } catch { }
            return 1;
        }
    }

    // Claude Code gives the hook a 10 s timeout and the hook entry (claude_hook.run)
    // ends itself after 5 s; the relay stops waiting before Claude Code would.
    public static int HookDeadlineMs = 9000;

    /// Raw byte copy: no encoding or code page anywhere in the hook path.
    static Thread Pump(Stream from, Stream to, bool closeTarget)
    {
        var thread = new Thread(() => {
            var buffer = new byte[65536];
            try { int count; while ((count = from.Read(buffer, 0, buffer.Length)) > 0) { to.Write(buffer, 0, count); to.Flush(); } } catch { }
            if (closeTarget) { try { to.Close(); } catch { } }
        });
        thread.IsBackground = true;
        thread.Start();
        return thread;
    }

    // Keep status-line output private until the helper exits within its deadline.
    static Thread PumpStatusLine(Stream from, MemoryStream target)
    {
        var thread = new Thread(() => {
            var buffer = new byte[4096];
            try { int count; while ((count = from.Read(buffer, 0, buffer.Length)) > 0) {
                int keep = (int)Math.Min(count, Math.Max(0, 65536 - target.Length));
                if (keep > 0) target.Write(buffer, 0, keep);
            } } catch { }
        });
        thread.IsBackground = true;
        thread.Start();
        return thread;
    }

    static void Note(string text)
    {
        try { using (var error = Console.OpenStandardError()) { var bytes = Encoding.UTF8.GetBytes(text + "\n"); error.Write(bytes, 0, bytes.Length); } } catch { }
    }

    /// Runs the release's console hook entry with this process's stdin/stdout/stderr
    /// relayed as bytes. Always returns 0: a missing release or a slow hook must
    /// never block or fail Claude Code.
    public static int RunHook(string root, string[] args)
    {
        HookDiagnosticCategory = "";
        bool quiet = args.Length > 0 && args[0] == "--statusline";
        var clock = Stopwatch.StartNew();
        ActiveHookClock = clock;
        int deadline = Math.Max(1, HookDeadlineMs);
        try
        {
            string release = ResolveHookRelease(root, Path.Combine(root, "current.json"));
            if (clock.ElapsedMilliseconds >= deadline) throw new TimeoutException("Hook verification exceeded its deadline");
            string hook = Path.Combine(release, "BranchglanceHook.exe");
            var start = new ProcessStartInfo(hook) {
                WorkingDirectory = release, UseShellExecute = false, CreateNoWindow = true,
                // stdin is inherited, not relayed: .NET Framework's redirected StandardInput writer
                // emits the console encoding's preamble (a UTF-8 BOM under code page 65001).
                RedirectStandardInput = false, RedirectStandardOutput = true, RedirectStandardError = true };
            start.Arguments = String.Join(" ", new List<string>(args).ConvertAll(Quote).ToArray());
            IntPtr job = CreateJobObjectW(IntPtr.Zero, null);
            if (job == IntPtr.Zero) throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error(), "CreateJobObjectW failed");
            bool launcherInJob = false;
            try
            {
                var limits = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
                limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
                IntPtr buffer = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION)));
                try
                {
                    Marshal.StructureToPtr(limits, buffer, false);
                    if (!SetInformationJobObject(job, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, buffer,
                            (uint)Marshal.SizeOf(typeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION))))
                        throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error(), "SetInformationJobObject failed");
                }
                finally { Marshal.FreeHGlobal(buffer); }
                launcherInJob = AssignProcessToJobObject(job, GetCurrentProcess());
                if (!launcherInJob && !quiet) NoteAsync("Branchglance hook launcher self-assignment failed; using child-assignment fallback");
                using (var child = Process.Start(start))
                {
                    if (child == null) throw new InvalidOperationException("Hook process did not start");
                    if (!launcherInJob && !AssignProcessToJobObject(job, child.Handle))
                    {
                        try { child.Kill(); } catch { }
                        throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error(), "AssignProcessToJobObject failed");
                    }
                    var statusOutput = quiet ? new MemoryStream() : null;
                    var output = quiet ? PumpStatusLine(child.StandardOutput.BaseStream, statusOutput)
                                       : Pump(child.StandardOutput.BaseStream, Console.OpenStandardOutput(), false);
                    var error = Pump(child.StandardError.BaseStream, quiet ? Stream.Null : Console.OpenStandardError(), false);
                    int remaining = Math.Max(1, deadline - (int)clock.ElapsedMilliseconds);
                    if (child.WaitForExit(remaining))
                    {
                        remaining = Math.Max(0, deadline - (int)clock.ElapsedMilliseconds);
                        bool outDrained = output.Join(remaining);
                        remaining = Math.Max(0, deadline - (int)clock.ElapsedMilliseconds);
                        bool errDrained = error.Join(remaining);
                        if (quiet && outDrained && errDrained)
                        {
                            byte[] bytes = statusOutput.ToArray();
                            using (var stdout = Console.OpenStandardOutput()) { stdout.Write(bytes, 0, bytes.Length); stdout.Flush(); }
                        }
                        if ((!outDrained || !errDrained) && !quiet) NoteAsync("Branchglance hook output may be incomplete");
                    }
                    else
                    {
                        if (!quiet) Note("Branchglance hook diagnostic: timeout");
                        try { Console.Out.Flush(); } catch { }
                        try { Console.Error.Flush(); } catch { }
                        HookDiagnosticCategory = "timeout";
                        try { TerminateJobObject(job, 0); } catch { }
                        return 0;
                    }
                }
            }
            finally
            {
                // A launcher assigned to its own kill-on-close job leaves the handle
                // open until process exit; the OS then closes it and kills descendants.
                if (!launcherInJob) CloseHandle(job);
            }
        }
        catch (Exception e)
        {
            string message = (e.Message + " " + (e.InnerException == null ? "" : e.InnerException.Message)).ToLowerInvariant();
            if (e is TimeoutException) HookDiagnosticCategory = "timeout";
            else if (e is FileNotFoundException || e is DirectoryNotFoundException
                    || e.InnerException is FileNotFoundException || e.InnerException is DirectoryNotFoundException)
                HookDiagnosticCategory = "missing-release";
            else if (message.Contains("stamp") || message.Contains("release file changed")
                    || message.Contains("reparse") || message.Contains("redirected"))
                HookDiagnosticCategory = "stamp-refusal";
            else if (HookDiagnosticCategory.Length == 0) HookDiagnosticCategory = "hook-error";
            if (!quiet) NoteAsync("Branchglance hook skipped: " + e.Message);
        }
        return 0;
    }

    public static string HookDiagnosticCategory = "";

    static void NoteAsync(string text)
    {
        try
        {
            var thread = new Thread(() => Note(text));
            thread.IsBackground = true;
            thread.Start();
        }
        catch { }
    }

    /// Same construction as token_tracker.product.control_mac (protocol 2).
    public static string ControlMac(string nonce, string role, params string[] parts)
    {
        var all = new List<string> { "branchglance-control", "2", role };
        all.AddRange(parts);
        using (var mac = new HMACSHA256(Encoding.ASCII.GetBytes(nonce)))
            return Hex(mac.ComputeHash(Encoding.UTF8.GetBytes(String.Join("\n", all.ToArray()))));
    }

    static bool FixedTimeEquals(string a, string b)
    {
        if (a == null || b == null || a.Length != b.Length) return false;
        int diff = 0;
        for (int i = 0; i < a.Length; i++) diff |= a[i] ^ b[i];
        return diff == 0;
    }

    static string ReadLine(Stream stream, int limit)
    {
        var bytes = new List<byte>();
        while (bytes.Count < limit)
        {
            int value = stream.ReadByte();
            if (value < 0) return null;
            if (value == '\n') return Encoding.UTF8.GetString(bytes.ToArray()).Trim();
            bytes.Add((byte)value);
        }
        return null;
    }

    /// Asks a running Branchglance to exit for maintenance. The listener must first
    /// prove it holds the nonce for this exchange; an unverified listener gets the
    /// hello line only, never the nonce or a command.
    public static bool AskMaintenanceExit(string noncePath, int port)
    {
        if (!File.Exists(noncePath)) return false;
        string nonce = File.ReadAllText(noncePath).Trim();
        if (nonce.Length < 32 || nonce.Length > 128 || !Regex.IsMatch(nonce, @"\A[0-9A-Za-z]+\z")) return false;
        try
        {
            using (var client = new TcpClient())
            {
                var pending = client.BeginConnect("127.0.0.1", port, null, null);
                if (!pending.AsyncWaitHandle.WaitOne(2000)) return false;
                client.EndConnect(pending); client.ReceiveTimeout = 2000; client.SendTimeout = 2000;
                using (var stream = client.GetStream())
                {
                    byte[] random = new byte[32];
                    using (var rng = RandomNumberGenerator.Create()) rng.GetBytes(random);
                    string clientChallenge = Hex(random);
                    byte[] hello = Encoding.ASCII.GetBytes("hello " + clientChallenge + "\n");
                    stream.Write(hello, 0, hello.Length);
                    var who = Json.DeserializeObject(ReadLine(stream, 16384) ?? "null") as Dictionary<string, object>;
                    if (who == null) return false;
                    object product, challenge, proof;
                    if (!who.TryGetValue("product", out product) || !"Branchglance".Equals(product)) return false;
                    if (!who.TryGetValue("challenge", out challenge) || !(challenge is string)
                        || !Regex.IsMatch((string)challenge, @"\A[0-9a-f]{32,128}\z")) return false;
                    if (!who.TryGetValue("proof", out proof) || !(proof is string)) return false;
                    string serverChallenge = (string)challenge;
                    if (!FixedTimeEquals(ControlMac(nonce, "server", clientChallenge, serverChallenge), (string)proof)) return false;
                    string command = "maintenance-exit";
                    byte[] request = Encoding.ASCII.GetBytes(command + " " + ControlMac(nonce, "client", clientChallenge, serverChallenge, command) + "\n");
                    stream.Write(request, 0, request.Length);
                    return ReadLine(stream, 128) == "ok";
                }
            }
        }
        catch { return false; }
    }
}
