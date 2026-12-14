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
