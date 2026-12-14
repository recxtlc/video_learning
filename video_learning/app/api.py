"""The HTTP API, independent of the server it runs in (Lambda function URL or `video-web`).

All routes are under /api and, when an access token is configured, need the header
    x-access-token: <token>

    GET    /api/courses                                   list courses
    POST   /api/courses            {name, exam, per}      create a course
    GET    /api/courses/{id}                              course, status, units, warnings
    DELETE /api/courses/{id}                              delete a course and its files
    POST   /api/courses/{id}/uploads  {files:[{path,type}]} upload URLs (PUT each file there)
    POST   /api/courses/{id}/process                      start / resume processing
    GET    /api/courses/{id}/guide                        STUDY_GUIDE.md
    GET    /api/courses/{id}/units/{n}                    one unit's study pack
    GET    /api/courses/{id}/practice?mode=cards|quiz|exam&review=1&n=10&only=...
    POST   /api/courses/{id}/answers  {mode, key, quality}  record an answer (SM-2)
    GET    /api/courses/{id}/stats
    GET    /api/courses/{id}/concepts                     key concepts for Feynman mode
    POST   /api/courses/{id}/feynman  {concept, explanation}
    GET    /api/courses/{id}/chapters                     chapters.json, CHAPTERS.md, SKIP_LIST.md
"""
from __future__ import annotations

import hmac
import threading
import json
import random
import re
from datetime import date, datetime
from urllib.parse import parse_qs, unquote

from .. import feynman as fey
from ..exams import PROFILES, profile
from ..llm import DEFAULT_MODEL, call_tool, get_client
from ..quiz import is_due, pick_review, schedule
from .db import new_course
from .pipeline import prefix

GRADE = {"forgot": 1, "hard": 3, "good": 4, "easy": 5}


class HTTPError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class API:
    def __init__(self, store, db, enqueue, access_token: str = "", model: str = DEFAULT_MODEL,
                 client_factory=get_client, local_uploads: bool = False):
        self.store, self.db, self.enqueue = store, db, enqueue
        self.token, self.model, self.client_factory = access_token, model, client_factory
        self.local_uploads = local_uploads
        self._client = None
        self._progress_lock = threading.Lock()  # read-modify-write of progress.json

    # ------------------------------------------------------------ plumbing

    def handle(self, method: str, path: str, query: str = "", body: bytes = b"", headers: dict | None = None):
        """Return (status, content_type, body bytes)."""
        headers = {k.lower(): v for k, v in (headers or {}).items()}
        try:
            if not path.startswith("/api/"):
                raise HTTPError(404, "not found")
            if self.token and not hmac.compare_digest(headers.get("x-access-token", ""), self.token):
                raise HTTPError(401, "wrong or missing access token")
            q = {k: v[-1] for k, v in parse_qs(query).items()}
            if path == "/api/local-upload" and method == "PUT" and self.local_uploads:
                key = q.get("key", "")
                if not re.match(r"^courses/[0-9a-f]+/uploads/", key) or ".." in key:
                    raise HTTPError(400, "bad upload key")
                self.store.put(key, body)
                return 200, "application/json", b"{}"
            data = json.loads(body or b"{}") if method in ("POST", "PUT") else {}
            result = self.route(method, [unquote(p) for p in path.strip("/").split("/")[1:]], q, data)
            if isinstance(result, str):
                return 200, "text/markdown; charset=utf-8", result.encode("utf-8")
            return 200, "application/json", json.dumps(result, default=str).encode("utf-8")
        except HTTPError as e:
            return e.status, "application/json", json.dumps({"error": str(e)}).encode()
        except json.JSONDecodeError:
            return 400, "application/json", b'{"error": "body is not JSON"}'

    def route(self, method, parts, q, data):
        if parts == ["config"] and method == "GET":
            return {"exams": [{"key": k, "name": v["name"]} for k, v in PROFILES.items()], "model": self.model}
        if parts == ["courses"]:
            if method == "GET":
                return self.db.list()
            if method == "POST":
                exam = (data.get("exam") or "").strip()
                course = new_course(data.get("name", ""), profile(exam)["key"] if exam else "", data.get("per", "module"))
                return self.db.create(course)
        if len(parts) >= 2 and parts[0] == "courses":
            course = self.db.get(parts[1])
            if not course:
                raise HTTPError(404, "no such course")
            action = parts[2] if len(parts) > 2 else ""
            handler = getattr(self, f"{method.lower()}_{action or 'course'}", None)
            if handler:
                return handler(course, parts[3:], q, data)
        raise HTTPError(404, "not found")

    @property
    def client(self):
        if self._client is None:
            self._client = self.client_factory()
        return self._client

    def packs(self, course, only: str = "") -> list[dict]:
        p = prefix(course["id"]) + "study/"
        keys = sorted(k for k, _ in self.store.list(p) if k.endswith("/study_pack.json"))
        packs = [self.store.get_json(k) for k in keys]
        return [pk for pk in packs if pk and (not only or only.lower() in pk["unit"].lower())]

    def progress(self, course) -> dict:
        return self.store.get_json(prefix(course["id"]) + "study/progress.json", {})

    # ------------------------------------------------------------ courses

    def get_course(self, course, rest, q, data):
        packs = self.packs(course)
        p = prefix(course["id"])
        uploads = self.store.list(p + "uploads/")
        transcripts = [k for k, _ in self.store.list(p + "transcripts/") if k.endswith(".md")]
        return {
            **course,
            "uploads": len(uploads),
            "upload_bytes": sum(s for _, s in uploads),
            "transcripts": len(transcripts),
            "has_chapters": bool(self.store.list(p + "chapters/chapters.json")),
            "units": [
                {"index": i, "unit": pk["unit"], "title": pk["title"], "summary": pk["summary"],
                 "cards": len(pk.get("flashcards", [])), "questions": len(pk.get("quiz", [])),
                 "exams": {k: len(v["questions"]) for k, v in pk.get("exams", {}).items()}}
                for i, pk in enumerate(packs)
            ],
        }

    def delete_course(self, course, rest, q, data):
        self.store.delete_prefix(prefix(course["id"]))
        self.db.delete(course["id"])
        return {"deleted": course["id"]}

    def post_uploads(self, course, rest, q, data):
        out = []
        for f in data.get("files", []):
            rel = "/".join(part for part in str(f.get("path", "")).replace("\\", "/").split("/") if part not in ("", ".", ".."))
            if not rel:
                continue
            ctype = f.get("type") or "application/octet-stream"
            key = f"{prefix(course['id'])}uploads/{rel}"
            out.append({"path": rel, "url": self.store.upload_url(key, ctype), "type": ctype})
        return {"uploads": out}

    def post_process(self, course, rest, q, data):
        if course["status"] in ("queued", "studying", "exams", "chapters") and not data.get("force"):
            raise HTTPError(409, "already processing")
        self.db.update(course["id"], status="queued", message="Queued: transcripts", pending={})
        self.enqueue(course["id"], "transcripts")
        return self.db.get(course["id"])

    def get_guide(self, course, rest, q, data):
        return self.store.get_text(prefix(course["id"]) + "study/STUDY_GUIDE.md") or ""

    def get_units(self, course, rest, q, data):
        packs = self.packs(course)
        try:
            return packs[int(rest[0])]
        except (IndexError, ValueError):
            raise HTTPError(404, "no such unit")

    def get_chapters(self, course, rest, q, data):
        p = prefix(course["id"]) + "chapters/"
        return {
            "lessons": self.store.get_json(p + "chapters.json", {}),
            "chapters_md": self.store.get_text(p + "CHAPTERS.md") or "",
            "skip_md": self.store.get_text(p + "SKIP_LIST.md") or "",
        }

    # ------------------------------------------------------------ practice

    def _items(self, course, mode: str, only: str) -> tuple[list[dict], str, str]:
        """(items, key field, progress kind) for a practice mode."""
        packs = self.packs(course, only)
        if mode == "cards":
            return [{**c, "unit": pk["unit"]} for pk in packs for c in pk.get("flashcards", [])], "front", "cards"
        if mode == "exam":
            ex = course.get("exam") or "istqb"
            items = [{**qq, "unit": pk["unit"]} for pk in packs for qq in pk.get("exams", {}).get(ex, {}).get("questions", [])]
            return items, "question", f"exam-{ex}"
        return [{**qq, "unit": pk["unit"]} for pk in packs for qq in pk.get("quiz", [])], "question", "questions"

    def get_practice(self, course, rest, q, data):
        mode = q.get("mode", "cards")
        items, key, kind = self._items(course, mode, q.get("only", ""))
        states = self.progress(course).get(kind, {})
        random.shuffle(items)
        if q.get("review") == "1":
            items = pick_review(items, key, states, date.today(), int(q.get("new", 10)))
        exam = profile(course.get("exam") or "istqb") if mode == "exam" else None
        if "n" in q:
            n = int(q["n"])
        elif q.get("review") == "1":
            n = 0  # everything due
        else:
            n = (exam or {}).get("questions") or 10
        if n:
            items = items[:n]
        for it in items:
            it["key"] = it[key]
        info = {k: exam[k] for k in ("name", "pass_percent", "minutes", "questions", "levels")} if exam else None
        return {"mode": mode, "kind": kind, "items": items, "exam": info}

    def post_answers(self, course, rest, q, data):
        """Record one answer ({kind, key, quality}) or several ({answers: [...]}) in one write."""
        answers = data.get("answers") if isinstance(data.get("answers"), list) else [data]
        for a in answers:
            a["quality"] = GRADE.get(a.get("quality"), a.get("quality"))
            if not a.get("kind") or not a.get("key") or not isinstance(a["quality"], int) or not 0 <= a["quality"] <= 5:
                raise HTTPError(400, "need kind, key and quality (0-5 or forgot/hard/good/easy)")
        pkey = prefix(course["id"]) + "study/progress.json"
        with self._progress_lock:
            progress = self.store.get_json(pkey, {})
            for a in answers:
                states = progress.setdefault(a["kind"], {})
                states[a["key"]] = schedule(states.get(a["key"]), a["quality"], date.today())
            self.store.put_json(pkey, progress)
        last = answers[-1]
        return progress[last["kind"]][last["key"]]

    def get_stats(self, course, rest, q, data):
        progress, today = self.progress(course), date.today()
        out = {}
        for mode in ("cards", "quiz", "exam"):
            items, key, kind = self._items(course, mode, "")
            if not items:
                continue
            states = progress.get(kind, {})
            seen = [states[i[key]] for i in items if i[key] in states]
            out[mode] = {"total": len(items), "new": len(items) - len(seen), "due": sum(is_due(s, today) for s in seen),
                         "known": sum(1 for s in seen if s.get("interval", 0) >= 21)}
        return out

    # ------------------------------------------------------------ Feynman

    def get_concepts(self, course, rest, q, data):
        states = self.progress(course).get("feynman", {})
        log = self.store.get_json(prefix(course["id"]) + "study/feynman_log.json", [])
        last = {e["id"]: e["score"] for e in log}
        today = date.today()
        out = []
        for pk in self.packs(course):
            for c in pk.get("key_concepts", []):
                cid = f"{pk['unit']} :: {c['term']}"
                st = states.get(cid)
                out.append({"id": cid, "term": c["term"], "unit": pk["unit"], "explanation": c["explanation"],
                            "last_score": last.get(cid), "due": st["due"] if st else None,
                            "is_due": is_due(st, today) if st else None})
        return out

    def post_feynman(self, course, rest, q, data):
        cid, explanation = data.get("concept", ""), (data.get("explanation") or "").strip()
        if not explanation:
            raise HTTPError(400, "write an explanation first")
        concept = next((c for c in self.get_concepts(course, [], {}, {}) if c["id"] == cid), None)
        if not concept:
            raise HTTPError(404, "no such concept")
        pack = next(pk for pk in self.packs(course) if pk["unit"] == concept["unit"])
        p = prefix(course["id"]) + "transcripts/"
        keys = [k for k, _ in self.store.list(p)]
        texts = []
        for name in pack.get("sources", []):
            match = next((k for k in keys if k.endswith("/" + name) or k == p + name), None)
            if match:
                texts.append(self.store.get_text(match))
        if not texts:
            raise HTTPError(500, "transcript not found for this unit")
        prompt = (
            f"Concept: {concept['term']}\nCourse unit: {concept['unit']}\n\n"
            f"<transcript>\n{chr(10).join(texts)}\n</transcript>\n\n"
            f"<student_explanation>\n{explanation}\n</student_explanation>"
        )
        fb, _ = call_tool(self.client, self.model, fey.SYSTEM, prompt, fey.TOOL)
        sp = prefix(course["id"]) + "study/"
        with self._progress_lock:
            progress = self.store.get_json(sp + "progress.json", {})
            states = progress.setdefault("feynman", {})
            states[cid] = schedule(states.get(cid), fey.quality(int(fb["score"])), date.today())
            self.store.put_json(sp + "progress.json", progress)
            log = self.store.get_json(sp + "feynman_log.json", [])
            log.append({"id": cid, "term": concept["term"], "unit": concept["unit"],
                    "when": datetime.now().isoformat(timespec="seconds"),
                        "explanation": explanation, "score": fb["score"], "feedback": fb})
            self.store.put_json(sp + "feynman_log.json", log)
        return {**fb, "next_review": progress["feynman"][cid]["due"]}
