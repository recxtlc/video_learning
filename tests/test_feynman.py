import json

from video_learning import feynman, study

PACK = {
    "title": "Fundamentals", "summary": "s", "notes_markdown": "n",
    "key_concepts": [{"term": "Defect", "explanation": "a flaw"}, {"term": "Failure", "explanation": "visible wrong behaviour"}],
    "flashcards": [], "quiz": [],
}
FEEDBACK = {
    "score": 6, "verdict": "The gist, but you mixed up defect and failure.",
    "correct": ["Testing finds defects"],
    "wrong": [{"claim": "A defect is what the user sees", "correction": "That is a failure; a defect is the flaw in the code", "timestamp": "01:10"}],
    "missing": ["Defects cause failures"], "jargon": ["SUT"],
    "better_explanation": "A defect is a mistake in the code. When it runs and goes wrong, that's a failure.",
    "follow_up_question": "Can a defect exist without a failure?",
}


def test_feynman_checks_explanation_against_transcript(transcripts, fake_claude, answers, capsys):
    fake = fake_claude({"save_study_pack": PACK, "feynman_feedback": FEEDBACK})
    study.main([str(transcripts)])
    st = transcripts.parent / "study"

    answers("A defect is what the user sees", "when the app breaks", "", "y",   # first try, then try again
            "A defect is a flaw in the code", "", "n")
    feynman.main([str(st), "--concept", "defect"])
    out = capsys.readouterr().out
    assert "Explain: Defect" in out and "Score: 6/10" in out
    assert "(rewatch 01:10)" in out and "Jargon you didn't explain" in out

    # The transcript of both lessons and the student's own words reach Claude.
    prompt = fake.calls[-2]["messages"][0]["content"]
    assert "A failure is caused by a defect" in prompt and "Testing reduces risk" in prompt
    assert "A defect is what the user sees\nwhen the app breaks" in prompt

    log = json.loads((st / "feynman_log.json").read_text(encoding="utf-8"))
    assert len(log) == 2 and log[0]["term"] == "Defect"
    progress = json.loads((st / "progress.json").read_text(encoding="utf-8"))["feynman"]
    assert list(progress) == ["Module 1 :: Defect"]

    feynman.main([str(st), "--list"])
    listing = capsys.readouterr().out
    assert "Defect  (last 6/10" in listing and "Failure  (not tried)" in listing


def test_feynman_unknown_concept(transcripts, fake_claude):
    fake_claude({"save_study_pack": PACK})
    study.main([str(transcripts)])
    try:
        feynman.main([str(transcripts.parent / "study"), "--concept", "zzz"])
    except SystemExit as e:
        assert "No concept matches" in str(e)
    else:
        raise AssertionError
