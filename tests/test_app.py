import json

import pytest

from video_learning.app.api import API
from video_learning.app.db import LocalDB
from video_learning.app.pipeline import LocalTranscriber, Pipeline, plan_lessons, transcribe_json_to_cues
from video_learning.app.store import LocalStore

PACK = {
    "title": "Fundamentals", "summary": "Why we test.", "notes_markdown": "### Testing\n- finds defects",
    "key_concepts": [{"term": "Defect", "explanation": "a flaw"}],
    "flashcards": [{"front": f"Q{i}", "back": f"A{i}"} for i in range(3)],
    "quiz": [{"question": "MC", "options": ["r", "w", "x", "y"], "answer_index": 0, "explanation": "e"}],
}
EXAM = {"questions": [{"question": "K2 q", "options": ["r", "w", "x", "y"], "answer_index": 0,
                       "explanation": "e", "level": "K2", "section": "1.1"}]}
CHAPTERS = {"lesson_summary": "s", "chapters": [
    {"start": "00:00", "title": "Intro", "summary": "s", "repeats": "", "skip": False, "skip_reason": ""}]}
FEEDBACK = {"score": 8, "verdict": "Good.", "correct": ["x"], "wrong": [], "missing": [], "jargon": [],
            "better_explanation": "b", "follow_up_question": "f"}

VTT = b"WEBVTT\n\n00:00:01.000 --> 00:00:03.000\nTesting finds defects.\n"


class Queue(list):
    def __call__(self, course_id, step):
        self.append((course_id, step))


@pytest.fixture
def app(tmp_path, fake_claude):
    fake = fake_claude({"save_study_pack": PACK, "save_exam_questions": EXAM, "save_chapters": CHAPTERS,
                        "feynman_feedback": FEEDBACK})
    store, db, q = LocalStore(tmp_path / "files"), LocalDB(tmp_path / "courses.json"), Queue()
    api = API(store, db, q, access_token="secret", local_uploads=True)
    pipe = Pipeline(store, db, q, LocalTranscriber(), log=lambda *a: None)

    def call(method, path, body=None, query=""):
        status, ctype, data = api.handle(method, path, query, json.dumps(body).encode() if body is not None else b"",
                                         {"X-Access-Token": "secret"})
        return status, (json.loads(data) if ctype == "application/json" else data.decode())

    call.api = api

    def drain():
        while q:
            pipe.run(*q.pop(0))

    return call, drain, fake, store


def test_plan_lessons():
    got = plan_lessons(["M1/02 - B.mp4", "M1/02 - B.en.srt", "M1/01 - A.en.vtt", "M1/10 - C.mov", "M2/01 - D.txt", "x.pdf"])
    assert got == [("M1/01 - A", "sub", "M1/01 - A.en.vtt"), ("M1/02 - B", "sub", "M1/02 - B.en.srt"),
                   ("M1/10 - C", "media", "M1/10 - C.mov"), ("M2/01 - D", "text", "M2/01 - D.txt")]


def test_transcribe_json_to_cues():
    data = {"results": {"items": [
        {"type": "pronunciation", "start_time": "0.5", "alternatives": [{"content": "Hello"}]},
        {"type": "punctuation", "alternatives": [{"content": ","}]},
        {"type": "pronunciation", "start_time": "0.9", "alternatives": [{"content": "world"}]},
        {"type": "punctuation", "alternatives": [{"content": "."}]},
        {"type": "pronunciation", "start_time": "2.0", "alternatives": [{"content": "Next"}]},
    ]}}
    assert transcribe_json_to_cues(data) == [(0.5, "Hello, world."), (2.0, "Next")]


def test_token_required(app, tmp_path):
    api = API(LocalStore(tmp_path / "f"), LocalDB(tmp_path / "c.json"), Queue(), access_token="secret")
    status, _, _ = api.handle("GET", "/api/courses", "", b"", {})
    assert status == 401


def test_full_flow(app):
    call, drain, fake, store = app
    api = call.api
    status, course = call("POST", "/api/courses", {"name": "ISTQB", "exam": "ISTQB"})
    assert status == 200 and course["exam"] == "istqb"
    cid = course["id"]

    # Upload: get URLs, PUT the files to them.
    _, ups = call("POST", f"/api/courses/{cid}/uploads", {"files": [
        {"path": "Module 1/01 - What is testing.en.vtt", "type": "text/vtt"},
        {"path": "Module 1/02 - Why.txt", "type": "text/plain"},
        {"path": "../../evil.txt", "type": "text/plain"}]})
    urls = {u["path"]: u["url"] for u in ups["uploads"]}
    assert "evil.txt" in urls  # ".." parts are dropped, so it stays inside the course
    for path, data in [("Module 1/01 - What is testing.en.vtt", VTT), ("Module 1/02 - Why.txt", b"0:10 Testing reduces risk.")]:
        url, query = urls[path].split("?", 1)
        status, _, _ = api.handle("PUT", url, query, data, {"x-access-token": "secret"})
        assert status == 200
    status, _, _ = api.handle("PUT", "/api/local-upload", "key=courses/x/../../y", b"", {"x-access-token": "secret"})
    assert status == 400

    status, course = call("POST", f"/api/courses/{cid}/process", {})
    assert course["status"] == "queued"
    drain()
    _, course = call("GET", f"/api/courses/{cid}")
    assert course["status"] == "ready", course
    assert course["transcripts"] == 2 and course["units"][0]["exams"] == {"istqb": 1}

    _, guide = call("GET", f"/api/courses/{cid}/guide")
    assert "Fundamentals" in guide

    # Practice: due flashcards, answer one, it leaves today's review list.
    _, pr = call("GET", f"/api/courses/{cid}/practice", query="mode=cards&review=1")
    assert len(pr["items"]) == 3
    status, st = call("POST", f"/api/courses/{cid}/answers", {"kind": pr["kind"], "key": pr["items"][0]["key"], "quality": "good"})
    assert status == 200 and st["reps"] == 1
    _, stats = call("GET", f"/api/courses/{cid}/stats")
    assert stats["cards"]["new"] == 2

    _, ex = call("GET", f"/api/courses/{cid}/practice", query="mode=exam")
    assert ex["exam"]["pass_percent"] == 65 and ex["items"][0]["level"] == "K2"

    # Feynman reads the unit's transcripts.
    _, concepts = call("GET", f"/api/courses/{cid}/concepts")
    status, fb = call("POST", f"/api/courses/{cid}/feynman", {"concept": concepts[0]["id"], "explanation": "A defect is a bug."})
    assert status == 200 and fb["score"] == 8 and fb["next_review"]
    assert "Testing reduces risk" in fake.calls[-1]["messages"][0]["content"]

    _, ch = call("GET", f"/api/courses/{cid}/chapters")
    assert len(ch["lessons"]) == 2 and "00:00 Intro" in ch["chapters_md"]

    status, _ = call("DELETE", f"/api/courses/{cid}")
    assert status == 200 and not store.list(f"courses/{cid}/")


def test_process_twice_is_rejected(app):
    call, drain, fake, store = app
    _, course = call("POST", "/api/courses", {"name": "x"})
    call("POST", f"/api/courses/{course['id']}/process", {})
    status, _ = call("POST", f"/api/courses/{course['id']}/process", {})
    assert status == 409


def test_no_uploads_is_an_error(app):
    call, drain, fake, store = app
    _, course = call("POST", "/api/courses", {"name": "x"})
    call("POST", f"/api/courses/{course['id']}/process", {})
    drain()
    _, course = call("GET", f"/api/courses/{course['id']}")
    assert course["status"] == "error" and "No videos" in course["message"]


def test_answers_in_parallel_and_in_a_batch(app):
    from concurrent.futures import ThreadPoolExecutor

    call, drain, fake, store = app
    _, course = call("POST", "/api/courses", {"name": "x"})
    cid = course["id"]
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda i: call("POST", f"/api/courses/{cid}/answers", {"kind": "cards", "key": f"k{i}", "quality": 4}), range(20)))
    status, _ = call("POST", f"/api/courses/{cid}/answers", {"answers": [{"kind": "exam-istqb", "key": "q1", "quality": 4},
                                                                         {"kind": "exam-istqb", "key": "q2", "quality": 1}]})
    progress = store.get_json(f"courses/{cid}/study/progress.json")
    assert status == 200 and len(progress["cards"]) == 20 and set(progress["exam-istqb"]) == {"q1", "q2"}
    assert call("POST", f"/api/courses/{cid}/answers", {"answers": [{"kind": "cards", "key": "a", "quality": 9}]})[0] == 400


def test_missing_credentials_stop_with_a_clear_error(tmp_path):
    def no_key():
        raise TypeError("Could not resolve authentication method. Expected one of api_key ...")

    store, db, q = LocalStore(tmp_path / "files"), LocalDB(tmp_path / "c.json"), Queue()
    api = API(store, db, q)
    pipe = Pipeline(store, db, q, LocalTranscriber(), client_factory=no_key, log=lambda *a: None)
    cid = json.loads(api.handle("POST", "/api/courses", "", b'{"name": "x"}')[2])["id"]
    store.put(f"courses/{cid}/uploads/a.txt", b"Hello there.")
    api.handle("POST", f"/api/courses/{cid}/process", "", b"{}")
    while q:
        pipe.run(*q.pop(0))
    course = db.get(cid)
    assert course["status"] == "error" and "ANTHROPIC_API_KEY" in course["message"] and not course.get("warnings")
