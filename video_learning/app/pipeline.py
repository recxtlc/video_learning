"""The processing pipeline for one course, run step by step from a queue.

    transcripts -> (Amazon Transcribe / Whisper for videos with no captions) -> study -> exam -> chapters -> ready

Each step is resumable: it skips work whose output already exists in the store, and
when time is running out (Lambda has 15 minutes) it re-queues itself and stops.
Everything a step needs is read from the store and everything it makes is written
back, so any worker can pick up any step.

Store layout for a course (prefix courses/<id>/):
    uploads/...            what the user uploaded (videos, .srt/.vtt, .txt/.md transcripts)
    transcripts/...        one .md per lesson
    aws-transcribe/...     raw Amazon Transcribe output
    study/...              study packs (as video-study writes them), STUDY_GUIDE.md, progress.json
    chapters/...           as video-chapters writes them
"""
from __future__ import annotations

import hashlib
import shutil
import tempfile
import time
import traceback
from pathlib import Path, PurePosixPath

from .. import chapters as chap
from .. import study
from ..exams import profile
from ..llm import DEFAULT_MODEL, get_client
from ..transcribe import (
    SUB_EXTS, TEXT_EXTS, VIDEO_EXTS, cues_to_paragraphs, lesson_body, lesson_stem, natural_key,
    parse_subtitles, parse_text_transcript, render,
)

# Stop and re-queue when less than this many seconds are left (one Claude call can take minutes).
RESERVE_SECONDS = 240
TRANSCRIBE_FORMATS = {".mp3", ".mp4", ".wav", ".flac", ".ogg", ".amr", ".webm", ".m4a"}


def fatal(e: Exception) -> bool:
    """Errors that will fail for every unit too (no credentials, no model access): stop the step."""
    try:
        import anthropic
    except ImportError:
        return False
    if isinstance(e, (anthropic.AuthenticationError, anthropic.PermissionDeniedError, anthropic.NotFoundError)):
        return True
    if isinstance(e, anthropic.BadRequestError) and "credit balance" in str(e).lower():
        return True  # no API credits left
    return isinstance(e, TypeError) and "authentication" in str(e).lower()  # client built without credentials


def prefix(course_id: str) -> str:
    return f"courses/{course_id}/"


def plan_lessons(rels: list[str]) -> list[tuple[str, str, str]]:
    """From uploaded file paths, the lessons in course order: (lesson path, kind, file path).
    kind is "sub" (subtitle file), "text" (.txt/.md transcript) or "media" (needs speech-to-text)."""
    paths = [PurePosixPath(r) for r in rels]
    media = [p for p in paths if p.suffix.lower() in VIDEO_EXTS]
    have_media = {(p.parent, p.stem) for p in media}
    subs: dict = {}
    for s in sorted((p for p in paths if p.suffix.lower() in SUB_EXTS), key=lambda p: (".en" not in p.name.lower(), p.name)):
        subs.setdefault((s.parent, lesson_stem(Path(s.name))), s)
    lessons = []
    for m in media:
        sub = subs.get((m.parent, m.stem))
        lessons.append((str(m.parent / m.stem), "sub", str(sub)) if sub else (str(m.parent / m.stem), "media", str(m)))
    for (parent, stem), s in subs.items():
        if (parent, stem) not in have_media:
            lessons.append((str(parent / stem), "sub", str(s)))
    for t in (p for p in paths if p.suffix.lower() in TEXT_EXTS | {".md"}):
        if (t.parent, t.stem) not in have_media:
            lessons.append((str(t.parent / t.stem), "text", str(t)))
    return sorted(lessons, key=lambda x: natural_key(Path(x[0])))


def transcribe_json_to_cues(data: dict) -> list[tuple[float, str]]:
    """Amazon Transcribe output -> (start seconds, sentence) cues."""
    cues, words, start = [], [], None
    for item in data.get("results", {}).get("items", []):
        word = item["alternatives"][0]["content"]
        if item["type"] == "pronunciation":
            if start is None:
                start = float(item["start_time"])
            words.append(word)
        elif words:
            words[-1] += word
            if word in ".?!":
                cues.append((start, " ".join(words)))
                words, start = [], None
    if words:
        cues.append((start or 0.0, " ".join(words)))
    return cues


def lesson_md(lesson: str, source: str, body: str) -> bytes:
    return f"# {PurePosixPath(lesson).name}\n\n_Source: {source}_\n\n{body}\n".encode("utf-8")


class LocalTranscriber:
    """Speech-to-text on this machine with faster-whisper (synchronous)."""

    def __init__(self, model: str = "small"):
        self.model = model

    def run(self, store, course_id: str, key: str, work: Path) -> str:
        path = work / "media" / PurePosixPath(key).name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(store.get(key))
        body, _ = lesson_body(path, force_whisper=True, whisper_model=self.model)
        path.unlink()
        return body


class AWSTranscriber:
    """Amazon Transcribe (asynchronous). The job reads the video straight from S3 and writes
    JSON back to the bucket; an EventBridge rule calls the worker when it finishes."""

    def __init__(self, bucket: str, language: str = "en-US", client=None):
        import boto3

        self.bucket = bucket
        self.language = language
        self.client = client or boto3.client("transcribe")

    @staticmethod
    def job_name(course_id: str, key: str) -> str:
        return f"vl-{course_id}-{hashlib.sha1(key.encode()).hexdigest()[:16]}"

    def start(self, course_id: str, key: str) -> str:
        name = self.job_name(course_id, key)
        ext = PurePosixPath(key).suffix.lower()
        try:
            self.client.start_transcription_job(
                TranscriptionJobName=name,
                Media={"MediaFileUri": f"s3://{self.bucket}/{key}"},
                MediaFormat=ext.lstrip("."),
                LanguageCode=self.language,
                OutputBucketName=self.bucket,
                OutputKey=f"{prefix(course_id)}aws-transcribe/{name}.json",
            )
        except self.client.exceptions.ConflictException:
            pass  # already started by an earlier run
        return name


class Pipeline:
    def __init__(self, store, db, enqueue, transcriber, model: str = DEFAULT_MODEL,
                 client_factory=get_client, cards: int = 20, questions: int = 10, log=print):
        self.store, self.db, self.enqueue, self.transcriber = store, db, enqueue, transcriber
        self.model, self.client_factory = model, client_factory
        self.cards, self.questions, self.log = cards, questions, log
        self._client = None

    @property
    def client(self):
        if self._client is None:
            self._client = self.client_factory()
        return self._client

    # ------------------------------------------------------------ entry points

    def run(self, course_id: str, step: str, time_left=lambda: 1e9) -> None:
        course = self.db.get(course_id)
        if not course:
            self.log(f"course {course_id} not found")
            return
        work = Path(tempfile.mkdtemp(prefix="vl-"))
        try:
            getattr(self, f"_{step}")(course, work, time_left)
        except (Exception, SystemExit) as e:  # record it on the course; pressing Process again resumes
            self.log(traceback.format_exc())
            msg = f"{step} failed: {e}"
            if isinstance(e, Exception) and "credit balance" in str(e).lower():
                msg = (f"{step} failed: the Anthropic account has no API credits. Add credits at "
                       "console.anthropic.com (Billing), then press Process again.")
            elif isinstance(e, Exception) and fatal(e):
                msg = (f"{step} failed: Claude can't be reached ({e}). Locally: set ANTHROPIC_API_KEY or run "
                       "`ant auth login`, restart video-web, then press Process again. On AWS: check Bedrock model access.")
            self.db.update(course_id, status="error", message=msg)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def transcribe_done(self, job_name: str, succeeded: bool, reason: str = "") -> None:
        """Called (via EventBridge) when an Amazon Transcribe job ends."""
        if not job_name.startswith("vl-"):
            return
        course_id = job_name.split("-")[1]
        course = self.db.get(course_id)
        if not course or job_name not in course.get("pending", {}):
            return
        lesson = course["pending"][job_name]
        p = prefix(course_id)
        if succeeded:
            data = self.store.get_json(f"{p}aws-transcribe/{job_name}.json", {})
            body = render(cues_to_paragraphs(transcribe_json_to_cues(data)))
            self.store.put(f"{p}transcripts/{lesson}.md", lesson_md(lesson, "Amazon Transcribe", body), "text/markdown; charset=utf-8")
        else:
            self._warn(course_id, f"Speech-to-text failed for {lesson}: {reason}")
        left = self.db.remove_pending(course_id, job_name)
        if left:
            self.db.update(course_id, message=f"Transcribing videos: {left} still running")
        else:
            self._next(course_id, "study")

    # ------------------------------------------------------------ steps

    def _transcripts(self, course, work, time_left):
        cid, p = course["id"], prefix(course["id"])
        self.db.update(cid, status="transcribing", message="Reading uploads", warnings=[])
        uploads = [k[len(p) + len("uploads/"):] for k, _ in self.store.list(p + "uploads/")]
        lessons = plan_lessons(uploads)
        if not lessons:
            self.db.update(cid, status="error", message="No videos, subtitles or transcripts uploaded yet.")
            return
        done = {k[len(p) + len("transcripts/"):-3] for k, _ in self.store.list(p + "transcripts/")}
        pending = {}
        for i, (lesson, kind, rel) in enumerate(lessons, 1):
            if lesson in done:
                continue
            key = f"{p}uploads/{rel}"
            if kind in ("sub", "text"):
                path = work / "in" / PurePosixPath(rel).name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(self.store.get(key))
                if kind == "sub":
                    body = render(cues_to_paragraphs(parse_subtitles(path)))
                else:
                    body = render(parse_text_transcript(path))
                self.store.put(f"{p}transcripts/{lesson}.md", lesson_md(lesson, rel, body), "text/markdown; charset=utf-8")
            elif isinstance(self.transcriber, AWSTranscriber):
                if PurePosixPath(rel).suffix.lower() not in TRANSCRIBE_FORMATS:
                    self._warn(cid, f"{rel}: Amazon Transcribe can't read this format; convert it to .mp4 or upload subtitles.")
                    continue
                pending[self.transcriber.start(cid, key)] = lesson
            else:
                if time_left() < RESERVE_SECONDS:
                    return self._next(cid, "transcripts")
                self.db.update(cid, message=f"Transcribing {lesson} ({i}/{len(lessons)})")
                body = self.transcriber.run(self.store, cid, key, work)
                self.store.put(f"{p}transcripts/{lesson}.md", lesson_md(lesson, rel, body), "text/markdown; charset=utf-8")
        if pending:
            self.db.update(cid, pending=pending, message=f"Transcribing videos: {len(pending)} running")
        else:
            self._next(cid, "study")

    def _study(self, course, work, time_left):
        cid, p = course["id"], prefix(course["id"])
        tdir, sdir = work / "transcripts", work / "study"
        self.store.download_prefix(p + "transcripts", tdir, {".md"})
        self.store.download_prefix(p + "study", sdir, {".json"})
        units = study.find_units(tdir, sdir, course.get("per", "module"))
        for i, (name, files) in enumerate(units, 1):
            dest = sdir / study.safe_dirname(name)
            if (dest / "study_pack.json").exists():
                continue
            if time_left() < RESERVE_SECONDS:
                return self._next(cid, "study")
            self.db.update(cid, status="studying", message=f"Writing notes, flashcards and quiz: {name} ({i}/{len(units)})")
            text = "\n\n".join(f.read_text(encoding="utf-8") for f in files)
            if len(text) > study.MAX_CHARS:
                self._warn(cid, f"{name} is too long for one request; create the course with 'one pack per lesson'.")
                continue
            try:
                pack, _ = study.generate_pack(self.client, self.model, name, text, self.cards, self.questions)
            except Exception as e:
                if fatal(e):
                    raise
                self._warn(cid, f"Study pack for {name} failed: {e}")
                continue
            study.write_pack(dest, name, files, study.clean_pack(pack, seed=name))
            self.store.upload_dir(dest, f"{p}study/{dest.name}")
        if any(sdir.rglob("study_pack.json")):
            study.write_course_files(sdir)
            for f in ("STUDY_GUIDE.md", "all_flashcards.csv"):
                self.store.put(f"{p}study/{f}", (sdir / f).read_bytes())
        self._next(cid, "exam" if course.get("exam") else "chapters")

    def _exam(self, course, work, time_left):
        cid, p = course["id"], prefix(course["id"])
        prof = profile(course["exam"])
        tdir, sdir = work / "transcripts", work / "study"
        self.store.download_prefix(p + "transcripts", tdir, {".md"})
        self.store.download_prefix(p + "study", sdir, {".json"})
        units = study.find_units(tdir, sdir, course.get("per", "module"))
        for i, (name, files) in enumerate(units, 1):
            dest = sdir / study.safe_dirname(name)
            if not (dest / "study_pack.json").exists() or study.has_exam(dest, prof["key"]):
                continue
            if time_left() < RESERVE_SECONDS:
                return self._next(cid, "exam")
            self.db.update(cid, status="exams", message=f"Writing {prof['name']} questions: {name} ({i}/{len(units)})")
            text = "\n\n".join(f.read_text(encoding="utf-8") for f in files)
            try:
                qs, _ = study.generate_exam(self.client, self.model, name, text, prof, self.questions)
            except Exception as e:
                if fatal(e):
                    raise
                self._warn(cid, f"Exam questions for {name} failed: {e}")
                continue
            title = self.store.get_json(f"{p}study/{dest.name}/study_pack.json", {}).get("title", name)
            study.write_exam(dest, prof, title, qs)
            self.store.upload_dir(dest, f"{p}study/{dest.name}")
        self._next(cid, "chapters")

    def _chapters(self, course, work, time_left):
        cid, p = course["id"], prefix(course["id"])
        tdir, cdir = work / "transcripts", work / "chapters"
        self.store.download_prefix(p + "transcripts", tdir, {".md"})
        cdir.mkdir(parents=True, exist_ok=True)
        done = self.store.get_json(f"{p}chapters/chapters.json", {})
        lessons = study.find_units(tdir, cdir, "lesson")
        order = [n for n, _ in lessons]
        for i, (name, files) in enumerate(lessons, 1):
            if name in done:
                continue
            if time_left() < RESERVE_SECONDS:
                return self._next(cid, "chapters")
            self.db.update(cid, status="chapters", message=f"Chapters and skip list: {name} ({i}/{len(lessons)})")
            try:
                chap.chapter_lesson(self.client, self.model, name, files[0], done, order)
            except Exception as e:
                if fatal(e):
                    raise
                self._warn(cid, f"Chapters for {name} failed: {e}")
                continue
            chap.write_outputs(cdir, order, done)
            self.store.upload_dir(cdir, f"{p}chapters")
        if done:
            chap.write_outputs(cdir, order, done)
            self.store.upload_dir(cdir, f"{p}chapters")
        n_warn = len((self.db.get(cid) or {}).get("warnings", []))
        self.db.update(cid, status="ready", message="Ready." + (f" {n_warn} warning(s)." if n_warn else ""))

    # ------------------------------------------------------------ helpers

    def _next(self, course_id: str, step: str) -> None:
        self.db.update(course_id, status="queued" if step != "transcripts" else "transcribing", message=f"Queued: {step}")
        self.enqueue(course_id, step)

    def _warn(self, course_id: str, text: str) -> None:
        warnings = list((self.db.get(course_id) or {}).get("warnings", []))
        self.db.update(course_id, warnings=warnings + [text])
        self.log(f"[{course_id}] {text}")


def deadline_from(seconds: float):
    end = time.monotonic() + seconds
    return lambda: end - time.monotonic()
