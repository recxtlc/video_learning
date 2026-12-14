import json

from video_learning import chapters


def respond(kwargs):
    prompt = kwargs["messages"][0]["content"]
    if "01 - What is testing" in prompt.split("Now the lesson")[1]:
        return {"lesson_summary": "Defects and failures.", "chapters": [
            {"start": "00:00", "title": "Testing finds defects", "summary": "Why we test.", "repeats": "", "skip": False},
            {"start": "01:05", "title": "Defects vs failures", "summary": "A defect causes a failure.", "repeats": "", "skip": False},
        ]}
    return {"lesson_summary": "Why testing matters.", "chapters": [
        {"start": "00:03", "title": "Recap", "summary": "Testing finds defects again.",
         "repeats": "01 - What is testing: Testing finds defects", "skip": True, "skip_reason": "Same definition, nothing new."},
        {"start": "00:40", "title": "Testing reduces risk", "summary": "Risk.", "repeats": "", "skip": False},
    ]}


def test_chapters_and_skip_list(transcripts, fake_claude, capsys):
    fake = fake_claude({"save_chapters": respond})
    chapters.main([str(transcripts)])
    out = transcripts.parent / "chapters"

    # Lesson 2 was asked with lesson 1's outline as context.
    second = fake.calls[1]["messages"][0]["content"]
    assert "Defects vs failures: A defect causes a failure." in second.split("Now the lesson")[0]
    assert "(this is the first lesson)" in fake.calls[0]["messages"][0]["content"]

    l1 = (out / "Module 1 - 01 - What is testing.md").read_text(encoding="utf-8")
    assert "```\n00:00 Testing finds defects\n01:10 Defects vs failures\n```" in l1  # 01:05 snapped to the real 01:10
    skip = (out / "SKIP_LIST.md").read_text(encoding="utf-8")
    assert "02 - Why testing** 00:00-00:40" in skip and "Same definition" in skip
    assert "*(skip: repeat)*" in (out / "CHAPTERS.md").read_text(encoding="utf-8")
    assert "1 skippable section(s)" in capsys.readouterr().out

    # Re-running does nothing new.
    chapters.main([str(transcripts)])
    assert len(fake.calls) == 2
    assert len(json.loads((out / "chapters.json").read_text(encoding="utf-8"))) == 2


def test_clean_chapters_orders_and_snaps():
    got = chapters.clean_chapters(
        [{"start": "00:20", "title": "a", "summary": "", "repeats": "", "skip": False},
         {"start": "00:10", "title": "out of order", "summary": "", "repeats": "", "skip": False},
         {"start": "bad", "title": "x"},
         {"start": "1:02:59", "title": "late", "summary": "", "repeats": "", "skip": False}],
        stamps=[0, 30, 3780])
    assert [(c["start"], c["title"]) for c in got] == [("00:00", "a"), ("1:03:00", "late")]
