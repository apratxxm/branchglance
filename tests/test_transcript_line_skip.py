"""Totals skip transcript lines unparsed only when the line cannot matter."""

import json

import pytest

from token_tracker import claude_provider, providers


def _response(number, **extra):
    return json.dumps({"type": "assistant", "timestamp": "2026-01-01T00:00:00Z", "message": {
        "id": f"m{number}", "model": "claude-opus-4-1", "usage": {"input_tokens": number, "output_tokens": 1}},
        **extra}).encode()


TOOL = json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "content": "é" * 40}]}},
                  ensure_ascii=False).encode()
ESCAPED = _response(5).replace(b'"usage"', b'"\\u0075sage"')
SPLIT = _response(7).replace(b'"usage"', b'"us\xffage"')
TITLES = (b'{"type":"ai-title","aiTitle":"First name"}', b'{"type":"custom-title","customTitle":"Chosen name"}',
          b'{"type":"custom-title","customTitle":""}', b'{"type":"\\u0061i-title","aiTitle":"Later name"}')


def _group(path, specs):
    return providers._incremental_jsonl_reduce_group(path, specs)


def _parse_everything():
    """The same reducers with no needles, so every line is parsed."""
    return [{**{name: value for name, value in spec.items() if name != "needles"}, "kind": spec["kind"] + "-parsed"}
            for spec in claude_provider._claude_totals_reducer_specs()]


def _assert_same_as_parsing_everything(path):
    skipped, parsed = _group(path, claude_provider._claude_totals_reducer_specs()), _group(path, _parse_everything())
    assert skipped == {kind.removesuffix("-parsed"): value for kind, value in parsed.items()}
    return skipped


def test_skipping_matches_parsing_for_awkward_lines_and_appends(tmp_path):
    path = tmp_path / "chat.jsonl"
    lines = [TOOL, _response(3), b"", b"not json", b"[1]", b"null", ESCAPED, b"\xff\xfe broken", SPLIT, *TITLES, TOOL]
    path.write_bytes(b"\n".join(lines) + b"\n")
    first = _assert_same_as_parsing_everything(path)
    # The escaped and the split key are both read, as they were when every line was parsed.
    assert len(first[claude_provider._USAGE_KIND]["ids"]) == 3
    assert first[claude_provider._TITLE_KIND] == {"title": "Chosen name", "ai_title": "Later name"}

    torn = _response(11)
    with path.open("ab") as handle:
        handle.write(TOOL + b"\n" + TOOL + b"\n" + torn[:40])
    assert len(_assert_same_as_parsing_everything(path)[claude_provider._USAGE_KIND]["ids"]) == 3
    with path.open("ab") as handle:
        handle.write(torn[40:] + b"\n")
    assert len(_assert_same_as_parsing_everything(path)[claude_provider._USAGE_KIND]["ids"]) == 4


def test_title_matches_the_full_chat_summary(tmp_path):
    path = tmp_path / "chat.jsonl"
    path.write_bytes(b"\n".join([*TITLES, _response(1)]) + b"\n")
    short = _group(path, claude_provider._claude_totals_reducer_specs())[claude_provider._TITLE_KIND]
    assert claude_provider.row_title(short) == claude_provider.row_title(claude_provider.transcript_summary(path))


@pytest.mark.parametrize("with_plain_reducer", [False, True])
def test_lines_are_parsed_only_when_a_reducer_may_need_them(tmp_path, monkeypatch, with_plain_reducer):
    path = tmp_path / "chat.jsonl"
    path.write_bytes(b"\n".join([TOOL] * 50 + [_response(1)]) + b"\n")
    parsed = []
    monkeypatch.setattr(providers.json, "loads", lambda text, _real=json.loads: parsed.append(1) or _real(text))
    specs = list(claude_provider._claude_totals_reducer_specs())
    if with_plain_reducer:
        specs.append({"kind": "every-line", "initial_state": dict, "reduce_record": lambda state, item: None,
                      "unavailable": None})
    _group(path, specs)
    assert len(parsed) == (51 if with_plain_reducer else 1)
