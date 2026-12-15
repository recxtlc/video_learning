import json

from video_learning import strategy

LESSON1 = {"summary": "The CRT setup.", "rules": [
    {"setup": "CRT", "category": "entry", "rule": "Enter when price closes back inside the range.",
     "condition": "close[1] < range_low AND close[0] > range_low", "vague_terms": [], "timestamp": "00:05", "quote": "we enter on the close back in"},
    {"setup": "CRT", "category": "stop_loss", "rule": "Stop above the sweep wick.", "condition": "", "vague_terms": [], "timestamp": "00:40", "quote": "stop above the wick"},
], "definitions": [{"term": "Range", "definition": "The previous H4 candle's high and low.", "timestamp": "00:01"}]}
LESSON2 = {"summary": "Motivation only.", "rules": [], "definitions": []}
SPEC = {"overview": "One setup: CRT.", "setups": [{"name": "Candle Range Theory", "summary": "Sweep then close back in.", "rules": [
    {"category": "stop_loss", "rule": "Stop above the sweep wick.", "condition": "", "status": "conflicting", "vague_terms": [],
     "sources": ["01 @ 00:40", "02 @ 00:10"]},
    {"category": "entry", "rule": "Enter on the close back inside the range.", "condition": "close[0] > range_low", "status": "clear",
     "vague_terms": [], "sources": ["01 @ 00:05"]},
    {"category": "entry", "rule": "Only after a strong displacement candle.", "condition": "", "status": "needs_number",
     "vague_terms": ["strong"], "sources": ["01 @ 00:20"]},
], "conflicts": [{"description": "Stop above wick vs above body.", "sources": ["01 @ 00:40", "02 @ 00:10"]}],
    "open_questions": [{"question": "What counts as a strong candle?", "why": "Needed to code E2.", "suggested_default": ""}]}],
    "glossary": [{"term": "Range", "definition": "Previous H4 candle.", "sources": ["01 @ 00:01"]}]}


def respond(kwargs):
    return LESSON1 if "01 - What is testing" in kwargs["messages"][0]["content"] else LESSON2


def test_rules_spec(transcripts, fake_claude):
    fake = fake_claude({"save_lesson_rules": respond, "save_strategy_spec": SPEC})
    strategy.main([str(transcripts)])
    out = transcripts.parent / "strategy"

    assert len(fake.calls) == 3  # two lessons, one merge
    merge_prompt = fake.calls[-1]["messages"][0]["content"]
    assert "[CRT | entry] Enter when price closes back inside the range." in merge_prompt
    assert "source: Module 1/01 - What is testing @ 00:05" in merge_prompt.replace("\\", "/")
    assert "<transcript>" not in merge_prompt  # the merge sees rules, not transcripts

    spec = json.loads((out / "strategy.json").read_text(encoding="utf-8"))
    ids = [r["id"] for r in spec["setups"][0]["rules"]]
    assert ids == ["CRT-E1", "CRT-E2", "CRT-S1"]  # numbered in category order

    md = (out / "STRATEGY_RULES.md").read_text(encoding="utf-8")
    assert "**CRT-E2** Only after a strong displacement candle. ⚠ needs a number" in md
    assert "⚠ lessons disagree" in md and "Contradictions between lessons" in md
    assert "1. **What counts as a strong candle?**" in md and "`close[0] > range_low`" in md

    # Re-run: lessons are cached, only the merge is asked again.
    strategy.main([str(transcripts)])
    assert len(fake.calls) == 4


def test_no_rules_found(transcripts, fake_claude):
    fake_claude({"save_lesson_rules": LESSON2})
    try:
        strategy.main([str(transcripts)])
    except SystemExit as e:
        assert "No trading rules" in str(e)
    else:
        raise AssertionError("expected exit")


def test_prefixes_are_unique():
    spec = strategy.number_rules({"setups": [
        {"name": "Break and retest", "rules": [{"category": "risk", "rule": "1% per trade"}]},
        {"name": "Bullish range", "rules": [{"category": "weird", "rule": "x"}, {"category": "entry", "rule": ""}]}]})
    assert spec["setups"][0]["rules"][0]["id"] == "BR-R1"
    assert spec["setups"][1]["rules"] == [{"category": "context", "rule": "x", "id": "BR2-C1"}]
