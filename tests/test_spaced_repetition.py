import json
from datetime import date, timedelta

from video_learning import quiz

D = date(2026, 12, 14)


def test_forgotten_card_comes_back_tomorrow():
    s = quiz.schedule(None, 1, D)
    assert s["due"] == "2026-12-15" and s["reps"] == 0 and s["lapses"] == 1


def test_known_card_drifts_out_to_weeks():
    s = None
    intervals = []
    for _ in range(4):
        s = quiz.schedule(s, 5, D)
        intervals.append(s["interval"])
    assert intervals[:2] == [1, 6]
    assert intervals[2] > 14 and intervals[3] > 40


def test_ease_never_drops_below_floor():
    s = None
    for _ in range(20):
        s = quiz.schedule(s, 3, D)
    assert s["ease"] == 1.3


def test_pick_review_due_first_then_new():
    items = [{"front": k} for k in "abcd"]
    states = {
        "a": {"due": (D + timedelta(days=3)).isoformat()},  # not due
        "b": {"due": (D - timedelta(days=1)).isoformat()},
        "c": {"due": (D - timedelta(days=5)).isoformat()},
    }
    picked = [it["front"] for it in quiz.pick_review(items, "front", states, D, new_limit=1)]
    assert picked == ["c", "b", "d"]


def test_review_session_writes_schedule(study, answers, capsys):
    # 5 new cards: reveal + grade each. Forget Q0..Q1 (grade 1), know the rest (grade 4).
    answers(*sum((("", "1") if i < 2 else ("", "4") for i in range(5)), ()))
    quiz.main([str(study), "--cards", "--review", "--in-order"])
    progress = json.loads((study / "progress.json").read_text(encoding="utf-8"))["cards"]
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    assert {k for k, v in progress.items() if v["lapses"]} == {"Q0", "Q1"}
    assert all(v["due"] == tomorrow for v in progress.values())  # first review is 1 day either way
    assert "5 of these come back tomorrow" in capsys.readouterr().out

    # Nothing is due again today.
    try:
        quiz.main([str(study), "--cards", "--review", "--new", "0"])
    except SystemExit as e:
        assert "Nothing due today" in str(e)
    else:
        raise AssertionError("expected nothing due")


def test_quiz_answers_feed_the_schedule(study, answers):
    answers("a", "b", "a")  # right, wrong, right (answer is always 'a')
    quiz.main([str(study), "--in-order"])
    progress = json.loads((study / "progress.json").read_text(encoding="utf-8"))["questions"]
    assert progress["MC1"]["lapses"] == 1 and progress["MC0"]["reps"] == 1


def test_stats(study, capsys):
    quiz.main([str(study), "--cards", "--stats"])
    assert "5 total, 5 new, 0 due today" in capsys.readouterr().out
