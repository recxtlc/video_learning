import json
from pathlib import Path

import pytest


@pytest.fixture
def study(tmp_path: Path) -> Path:
    """A tiny study folder like the one video-study writes."""
    unit = tmp_path / "study" / "Module 1"
    unit.mkdir(parents=True)
    pack = {
        "unit": "Module 1",
        "sources": ["01 - Intro.md"],
        "title": "Intro",
        "summary": "s",
        "key_concepts": [{"term": "Testing", "explanation": "Checking software"}],
        "notes_markdown": "n",
        "flashcards": [{"front": f"Q{i}", "back": f"A{i}"} for i in range(5)],
        "quiz": [
            {"question": f"MC{i}", "options": ["w", "x", "y", "z"], "answer_index": 0, "explanation": "e"}
            for i in range(3)
        ],
    }
    (unit / "study_pack.json").write_text(json.dumps(pack), encoding="utf-8")
    return tmp_path / "study"


@pytest.fixture
def answers(monkeypatch):
    """Feed answers to input() in order."""
    def feed(*values):
        it = iter(values)
        monkeypatch.setattr("builtins.input", lambda prompt="": next(it))
    return feed


class FakeClaude:
    """Stands in for anthropic.Anthropic: answers each structured-output request with canned JSON.
    The request is matched to a response by the result name llm.call_tool puts in the system prompt."""

    def __init__(self, responses: dict):
        self.responses = responses  # tool name -> dict, or callable(kwargs) -> dict
        self.calls: list[dict] = []
        self.messages = self

    def create(self, **kwargs):
        from types import SimpleNamespace as NS

        import json

        self.calls.append(kwargs)
        assert "tool_choice" not in kwargs and "tools" not in kwargs  # forced tools 400 on Sonnet 5.5
        schema = kwargs["output_config"]["format"]["schema"]
        assert schema["additionalProperties"] is False
        name = next(n for n in self.responses if f"({n})" in kwargs["system"])
        out = self.responses[name]
        data = out(kwargs) if callable(out) else out
        return NS(
            stop_reason="end_turn",
            content=[NS(type="text", text=json.dumps(data))],
            usage=NS(input_tokens=100, output_tokens=50),
        )


@pytest.fixture
def fake_claude(monkeypatch):
    import anthropic

    def install(responses: dict) -> FakeClaude:
        fake = FakeClaude(responses)
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
        monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: fake)
        return fake

    return install


@pytest.fixture
def transcripts(tmp_path: Path) -> Path:
    root = tmp_path / "transcripts" / "Module 1"
    root.mkdir(parents=True)
    (root / "01 - What is testing.md").write_text(
        "# 01 - What is testing\n\n**[00:00]** Testing finds defects. **[01:10]** A failure is caused by a defect.\n",
        encoding="utf-8",
    )
    (root / "02 - Why testing.md").write_text(
        "# 02 - Why testing\n\n**[00:00]** Recap: testing finds defects. **[00:40]** Testing reduces risk.\n",
        encoding="utf-8",
    )
    return tmp_path / "transcripts"
