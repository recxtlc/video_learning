import json

from video_learning import exams, quiz, study

PACK = {
    "title": "Fundamentals", "summary": "s", "notes_markdown": "n",
    "key_concepts": [{"term": "Defect", "explanation": "a flaw"}],
    "flashcards": [{"front": "f", "back": "b"}],
    "quiz": [{"question": "plain", "options": ["a", "b", "c", "d"], "answer_index": 0, "explanation": "e"}],
}


def exam_qs(_kwargs):
    return {"questions": [
        {"question": "K1 q", "options": ["right", "w1", "w2", "w3"], "answer_index": 0, "explanation": "e", "level": "K1", "section": "1.1"},
        {"question": "K2 q", "options": ["right", "w1", "w2", "w3"], "answer_index": 0, "explanation": "e", "level": "K2"},
        {"question": "broken", "options": ["only"], "answer_index": 3, "explanation": "e", "level": "K2"},
    ]}


def test_profiles():
    p = exams.profile("ISTQB")
    assert p["key"] == "istqb" and p["pass_percent"] == 65 and p["questions"] == 40
    g = exams.profile("AWS SAA-C03")
    assert g["key"] == "aws-saa-c03" and "AWS SAA-C03" in g["style"]


def test_study_exam_adds_questions_and_keeps_pack(transcripts, fake_claude, capsys):
    fake = fake_claude({"save_study_pack": PACK, "save_exam_questions": exam_qs})
    study.main([str(transcripts), "--exam", "istqb", "--questions", "3"])
    out = transcripts.parent / "study" / "Module 1"
    data = json.loads((out / "study_pack.json").read_text(encoding="utf-8"))
    qs = data["exams"]["istqb"]["questions"]
    assert [q["question"] for q in qs] == ["K1 q", "K2 q"]  # malformed one dropped
    assert all(q["options"][q["answer_index"]] == "right" for q in qs)
    md = (out / "exam_istqb.md").read_text(encoding="utf-8")
    assert "[K1, 1.1] K1 q" in md
    prompt = fake.calls[-1]["messages"][0]["content"]
    assert "K3 (apply)" in prompt and "ISTQB glossary" in prompt
    assert "K1 1, K2 1, K3 0" in capsys.readouterr().out

    # Second run: nothing to do. --force on the pack alone keeps the exam questions.
    n = len(fake.calls)
    study.main([str(transcripts), "--exam", "istqb"])
    assert len(fake.calls) == n
    study.main([str(transcripts), "--force"])
    data = json.loads((out / "study_pack.json").read_text(encoding="utf-8"))
    assert "istqb" in data["exams"]


def test_quiz_exam_mode_reports_pass_mark(transcripts, fake_claude, answers, capsys):
    fake_claude({"save_study_pack": PACK, "save_exam_questions": exam_qs})
    study.main([str(transcripts), "--exam", "istqb"])
    capsys.readouterr()

    # Work out which letter is "right" for each question in the order asked.
    qs = json.loads((transcripts.parent / "study" / "Module 1" / "study_pack.json").read_text(encoding="utf-8"))["exams"]["istqb"]["questions"]
    letters = ["abcd"[q["answer_index"]] for q in qs]
    answers(letters[0], "a" if letters[1] != "a" else "b")  # right, then wrong
    quiz.main([str(transcripts.parent / "study"), "--exam", "istqb", "--in-order"])
    out = capsys.readouterr().out
    assert "[K1, 1.1]" in out
    assert "Score: 1/2 (50%)" in out and "K1: 1/1" in out and "K2: 0/1" in out
    assert "pass mark is 65%: not yet a pass" in out
    progress = json.loads((transcripts.parent / "study" / "progress.json").read_text(encoding="utf-8"))
    assert set(progress["exam-istqb"]) == {"K1 q", "K2 q"}


def test_quiz_exam_without_questions_explains(study):
    try:
        quiz.main([str(study), "--exam", "istqb"])
    except SystemExit as e:
        assert "video-study <transcripts> --exam istqb" in str(e)
