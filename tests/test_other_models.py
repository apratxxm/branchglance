"""Names, windows and prices for models from other vendors."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from token_tracker import claude_provider, debug_report, insights, ledger_model, other_models, providers

ROOT = Path(__file__).resolve().parents[1]
TIERED = sorted(other_models.OTHER_LOW)


def _usage(**fields):
    base = {"input_tokens": 0, "cached_tokens": 0, "cache_5m_tokens": 0, "cache_1h_tokens": 0, "output_tokens": 0}
    base.update(fields)
    base["total_tokens"] = sum(base.values())
    return base


@pytest.mark.parametrize("raw,expected", [
    ("claude-opus-5-6", "claude-opus-5-6"),
    ("anthropic/claude-opus-5-6", "claude-opus-5-6"),
    ("Anthropic/Claude-Opus-5-6[1m]", "claude-opus-5-6"),
    ("glm-5.3", "glm-5.3"),
    ("z-ai/GLM-5.3", "glm-5.3"),
    ("GLM-5.3[1m]", "glm-5.3"),
    ("MiniMax-M4", "minimax-m4"),
    ("meta-llama/Llama-3.3-70B-Instruct", "llama-3.3-70b-instruct"),
    ("mistral-large-latest", "mistral-large-4"),
    ("C:/Users/someone/secret/glm-5.3", "glm-5.3"),
    ("GPT-6.2-Sol", "gpt-6.2-sol"),
    ("openai/gpt-5.6", "gpt-5.6-sol"),
])
def test_public_model_returns_the_table_id(raw, expected):
    assert claude_provider.public_model(raw) == expected


@pytest.mark.parametrize("raw", [
    "claude-opus-5-6[1m]", "Claude-Opus-5-6", "anthropic/notes", "anthropic/claude-a/b",
    "glm-5.3:cloud", "qwen3.8-27b:latest", "C:\\Users\\someone\\glm-5.3", "/home/someone/secret",
    "my private model", "glm-99", "vendor/unknown", "gpt-99", "", None, 7, "glm-5.3" + " " * 200,
])
def test_public_model_never_echoes_an_unknown_input(raw):
    assert claude_provider.public_model(raw) is None


def test_every_entry_is_a_full_rate_tuple_or_none():
    for model, (label, window, rates) in other_models.OTHER_MODELS.items():
        assert model == model.lower() and providers._normalise_model_id(model) == model, model
        assert label and (window is None or window > 0), model
        assert rates is None or (len(rates) == 5 and all(isinstance(v, (int, float)) and v >= 0 for v in rates)), model
        assert providers._price_for(model, providers.CLAUDE_PRICING) is None, model
        assert providers._price_for(model, providers.CODEX_PRICING) is None, model
    assert set(other_models.OTHER_ALIASES.values()) <= set(other_models.OTHER_MODELS)
    assert not set(other_models.OTHER_ALIASES) & set(other_models.OTHER_MODELS)
    assert other_models.OTHER_LOW <= set(other_models.OTHER_MODELS)


def test_rates_for_takes_the_table_shape_of_the_provider():
    five = other_models.OTHER_MODELS["kimi-k3"][2]
    assert providers.rates_for("Claude", "moonshot/Kimi-K3") == five
    assert providers.rates_for("Codex", "kimi-k3") == (five[0], five[1], five[4])
    base, cached, output = providers.CODEX_PRICING["gpt-6.2-sol"]
    assert providers.rates_for("Claude", "gpt-6.2-sol") == (base, cached, base, base, output)
    assert providers.rates_for("Codex", "claude-opus-5-6") is None
    assert providers.rates_for("Claude", "claude-opus-5-6") == providers.CLAUDE_PRICING["opus-5.6"]
    assert providers.rates_for("Claude", "gemma-4-31b-it") is None
    assert providers.rates_for("Codex", "unknown") is None


@pytest.mark.parametrize("model", TIERED)
def test_tiered_model_is_marked_low_and_not_priced_with_haiku_arithmetic(model):
    rates = providers.rates_for("Claude", model)
    usage = _usage(input_tokens=300_000, output_tokens=1_000)
    assert providers._claude_request_pricing_fields(model, usage) == {}
    assert ledger_model.claude_price_tier(model, 300_000) == ledger_model.STANDARD_TIER
    sized = {**usage, "sized_total_tokens": usage["total_tokens"],
             **{"long_prompt_" + key: value for key, value in usage.items() if key != "total_tokens"}}
    for sample in (None, usage, sized):
        assert providers._price_estimate(model, sample) == "low"
    if rates is None:
        return
    expected = round((300_000 * rates[0] + 1_000 * rates[4]) / 1_000_000, 4)
    for sample in (usage, sized):
        cost = providers._costs(sample, {model: sample}, providers.CLAUDE_PRICING, claude=True)
        assert cost["apiEquivalentCost"] == expected


def test_haiku_marker_still_follows_request_sizes():
    assert providers._price_estimate("claude-haiku-5-5") == "low"
    assert providers._price_estimate("claude-haiku-5-5", {"sized_total_tokens": 5, "total_tokens": 5}) is None
    assert providers._price_estimate("gpt-6.2-sol") is None
    assert providers._price_estimate("gpt-6.2-sol", provider="Claude") == "low"
    assert providers._price_estimate("gpt-6.2-sol", provider="Codex") is None


@pytest.mark.parametrize("provider,model", [
    ("Claude", "glm-5.3"), ("Claude", "kimi-k3"), ("Claude", "gpt-6.2-sol"), ("Claude", "grok-4.5"),
    ("Codex", "glm-5.3"), ("Codex", "deepseek-v4-pro"),
])
def test_ledger_and_provider_paths_give_the_same_cost(provider, model):
    claude = provider == "Claude"
    writes = (30_000, 20_000) if claude else (0, 0)
    sums = {"input_total": 100_000 + sum(writes) + 400_000, "cached_read": 400_000, "cache_write_5m": writes[0],
            "cache_write_1h": writes[1], "cache_write_unknown": 0, "output_total": 7_000}
    usage = {"input_tokens": 100_000 if claude else sums["input_total"], "cached_tokens": 400_000,
             "cache_5m_tokens": writes[0], "cache_1h_tokens": writes[1], "output_tokens": 7_000,
             "total_tokens": sums["input_total"] + 7_000}
    table = providers.CLAUDE_PRICING if claude else providers.CODEX_PRICING
    cost = providers._costs(usage, {model: usage}, table, claude=claude)
    assert cost["pricingCoverage"] == 100 and cost["unpricedModels"] == []
    price = ledger_model.price_usd(provider, model, ledger_model.STANDARD_TIER, sums)
    assert cost["apiEquivalentCost"] == round(price, 4)
    assert insights._cost_for(provider, {model: usage}) == (cost["apiEquivalentCost"], [])


def test_model_without_a_list_price_is_unpriced_everywhere():
    usage = _usage(input_tokens=10)
    cost = providers._costs(usage, {"gemma-4-31b-it": usage}, providers.CLAUDE_PRICING, claude=True)
    assert cost["apiEquivalentCost"] is None and cost["pricingCoverage"] == 0
    assert insights._cost_for("Claude", {"gemma-4-31b-it": usage}) == (None, ["gemma-4-31b-it"])


def test_windows_come_from_the_table():
    assert providers._claude_context_window("z-ai/glm-5.3") == 1_000_000
    assert providers._claude_context_window("grok-4.5") == 500_000
    assert providers._claude_context_window("glm-4.5") is None
    assert providers._claude_context_window("claude-haiku-4-5") == 200_000


def test_ledger_stores_the_table_id():
    assert ledger_model.raw_model("z-ai/GLM-5.3") == "glm-5.3"
    assert ledger_model.raw_model("gpt-6.2-sol") == "gpt-6.2-sol"
    assert ledger_model.raw_model("some free text") == "unknown"


@pytest.mark.parametrize("name,value", [
    ("OTHER_MODELS", {}), ("OTHER_ALIASES", {}), ("OTHER_LOW", frozenset()),
])
def test_pricing_version_covers_other_model_data(monkeypatch, name, value):
    before = ledger_model.pricing_version()
    monkeypatch.setattr(providers, name, value)
    assert ledger_model.pricing_version() != before


def test_pricing_version_is_the_same_in_another_process():
    code = "from token_tracker import ledger_model; print(ledger_model.pricing_version())"
    for seed in ("1", "2"):
        out = subprocess.run([sys.executable, "-B", "-c", code], cwd=ROOT, capture_output=True, text=True,
                             check=True, env={**os.environ, "PYTHONHASHSEED": seed})
        assert out.stdout.strip() == ledger_model.pricing_version()


def test_debug_report_names_other_models_and_round_trips():
    snapshot = {"providers": [{"name": "Claude", "chats": [
        {"id": "a", "model": "z-ai/glm-5.3", "status": "running"},
        {"id": "b", "model": "private-model", "status": "running"}]}]}
    report = debug_report.build_report(snapshot, now=1_800_000_000.0)
    text = debug_report.serialize(report)
    assert '"GLM-5.3"' in text and "custom/unknown" in text and "private-model" not in text
    wire = json.loads(json.dumps(debug_report.report_to_dict(report)))
    assert debug_report.serialize(debug_report.report_from_dict(wire)) == text


def test_generator_reproduces_the_rate_rules(tmp_path):
    rows = [
        {"vendor": "V", "id": "org/Model-B", "label": "B", "aliases": ["b-latest"], "context_window": None,
         "input": 2, "output": 6, "cached_input": None, "long_prompt": {"threshold": 1}, "price_status": "verified", "source_url": "https://v/p"},
        {"vendor": "V", "id": "model-a", "label": "A", "input": 1, "output": None, "source_url": "https://v/p"},
        {"vendor": "V", "id": "x", "label": "X (V-hosted)", "input": 1, "output": 1, "source_url": "https://v/p"},
        {"vendor": "OpenAI", "id": "gpt-x", "label": "X", "input": 1, "output": 1, "source_url": "https://o/p"},
        {"vendor": "V", "id": "model-c", "label": "C", "input": 1, "output": 1, "price_status": "unverified", "source_url": "https://v/p"},
        {"vendor": "V", "id": "model-d", "label": "D", "input": 1, "output": 1, "price_status": "unverified",
         "notes": "id here is a guess", "source_url": "https://v/p"},
    ]
    source, output = tmp_path / "models.json", tmp_path / "out.py"
    source.write_text(json.dumps(rows), encoding="utf-8")
    subprocess.run([sys.executable, "-B", str(ROOT / "scripts/models/build_other_models.py"), str(source), str(output)],
                   check=True, capture_output=True)
    built: dict = {}
    exec(output.read_text(encoding="utf-8"), built)
    assert built["OTHER_MODELS"] == {"model-a": ("A", None, None), "model-c": ("C", None, None), "model-b": ("B", None, (2, 2, 2, 2, 6))}
    assert built["OTHER_ALIASES"] == {"b-latest": "model-b"}
    assert built["OTHER_LOW"] == frozenset({"model-b"})


@pytest.mark.parametrize("field", ["vendor", "source_url"])
def test_generator_rejects_metadata_that_would_leave_its_comment(tmp_path, field):
    row = {"vendor": "V", "id": "model-a", "label": "A", "input": 1, "output": 1, "source_url": "https://v/p"}
    row[field] += "\nraise SystemExit('ran')"
    source, output = tmp_path / "models.json", tmp_path / "out.py"
    source.write_text(json.dumps([row]), encoding="utf-8")
    result = subprocess.run([sys.executable, "-B", str(ROOT / "scripts/models/build_other_models.py"), str(source), str(output)],
                            capture_output=True, text=True)
    assert result.returncode != 0 and f"bad {field}" in result.stderr and not output.exists()


def test_widget_names_match_the_table():
    page = (ROOT / "token_tracker" / "static" / "app.js").read_text(encoding="utf-8")
    line = next(line for line in page.splitlines() if line.startswith("const MODEL_NAMES="))
    names = json.loads(line.removeprefix("const MODEL_NAMES=").removesuffix(";"))
    assert names == {model: row[0] for model, row in other_models.OTHER_MODELS.items()}


@pytest.mark.parametrize("model", ["gemini-2.5-pro", "gemini-3.7-flash", "gemini-4-argon"])
def test_retired_ids_do_not_borrow_a_newer_models_price(model):
    assert providers.rates_for("Claude", model) is None


def test_guessed_ids_and_unverified_prices_are_left_out():
    assert not {"magistral-medium-latest", "magistral-small-latest", "amazon-ergo"} & set(other_models.OTHER_MODELS)
    assert providers.rates_for("Claude", "command-a-plus-05-2026") is None
