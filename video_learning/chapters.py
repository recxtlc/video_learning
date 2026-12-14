"""
video-chapters - chapter markers for every lesson, plus a skip list of sections
that only repeat earlier lessons (handy when you rewatch a course).

  video-chapters "C:\\course\\transcripts"
  video-chapters "C:\\course\\transcripts" --only "Module 2" --force
  video-chapters "C:\\course\\transcripts" --dry-run

Lessons are done in course order, one request each. Each request sees a short
outline of the earlier lessons, so Claude can flag a section as a repeat
("recap of 1.2 Why testing is necessary") and say whether it is safe to skip.

Output (default: <transcripts>/../chapters):
  <lesson>.md     chapter list (paste the first block into a YouTube description)
                  and a table with what each chapter covers and what you can skip
  CHAPTERS.md     every lesson's chapters in one file
  SKIP_LIST.md    every skippable section with its time range and the lesson it repeats
  chapters.json   the raw data; lessons already in it are skipped on re-runs
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from .llm import DEFAULT_MODEL, call_tool, get_client
from .study import find_units, natural_key, safe_dirname

TS_RE = re.compile(r"\*\*\[(\d+:)?(\d{1,2}):(\d{2})\]\*\*")

SYSTEM = """You split a video lesson transcript into chapters, like YouTube chapter markers, and spot sections that only repeat earlier lessons.

Rules:
- Chapters follow topic changes, not a fixed length. Typically one chapter per 2-6 minutes; never more than one per minute.
- The first chapter starts at 00:00. Every start time must be one of the [mm:ss] timestamps in the transcript, in increasing order.
- Titles are short (2-7 words) and say what is taught, e.g. "Defects vs failures", not "Part 2".
- Mark a chapter as a repeat only when it re-teaches material that an earlier lesson in the outline already covered (a recap, the same definition again, the same example). Name the earlier lesson and chapter.
- skip = true only when a viewer who watched the earlier lessons would lose nothing by skipping it: recaps, repeated definitions, intros/outros, channel plugs, exam logistics repeated from before. If the repeat also adds something new, skip = false and say what is new.
- Do not invent content that is not in the transcript."""

TOOL = {
    "name": "save_chapters",
    "description": "Save the chapters for this lesson.",
    "input_schema": {
        "type": "object",
        "properties": {
            "lesson_summary": {"type": "string", "description": "One sentence: what this lesson teaches"},
            "chapters": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "start": {"type": "string", "description": "mm:ss or h:mm:ss, one of the transcript's timestamps"},
                        "title": {"type": "string"},
                        "summary": {"type": "string", "description": "One sentence on what this chapter covers"},
                        "repeats": {"type": "string", "description": "Earlier lesson and chapter this repeats, or ''"},
                        "skip": {"type": "boolean"},
                        "skip_reason": {"type": "string", "description": "Why it is safe to skip, or what is new despite the repeat; '' if not a repeat"},
                    },
                    "required": ["start", "title", "summary", "repeats", "skip"],
                },
            },
        },
        "required": ["lesson_summary", "chapters"],
    },
}


def to_sec(ts: str) -> int:
    parts = [int(p) for p in ts.strip().split(":")]
    sec = 0
    for p in parts:
        sec = sec * 60 + p
    return sec


def fmt(sec: int) -> str:
    h, rem = divmod(int(sec), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def timestamps(text: str) -> list[int]:
    return [to_sec(f"{h or ''}{m}:{s}") for h, m, s in TS_RE.findall(text)]


def clean_chapters(chapters: list[dict], stamps: list[int]) -> list[dict]:
    """Keep chapters in time order, snap starts to real timestamps, first one at 00:00."""
    out, last = [], -1
    for c in chapters:
        try:
            sec = to_sec(c["start"])
        except (ValueError, KeyError):
            continue
        if stamps:
            sec = min(stamps, key=lambda t: abs(t - sec))
        if sec <= last:
            continue
        out.append({**c, "start": fmt(sec), "start_sec": sec,
                    "skip": bool(c.get("skip")), "repeats": c.get("repeats") or "", "skip_reason": c.get("skip_reason") or ""})
        last = sec
    if out:
        out[0]["start"], out[0]["start_sec"] = fmt(0), 0
    return out


def outline(done: dict, before: list[str]) -> str:
    lines = []
    for name in before:
        d = done.get(name)
        if d:
            lines.append(f"- {name}: {d['lesson_summary']}")
            lines += [f"    - {c['start']} {c['title']}: {c['summary']}" for c in d["chapters"]]
    return "\n".join(lines) or "(this is the first lesson)"


def end_of(d: dict, i: int) -> int:
    ch = d["chapters"]
    return ch[i + 1]["start_sec"] if i + 1 < len(ch) else d.get("end_sec", ch[i]["start_sec"] + 60)


def write_outputs(out: Path, order: list[str], done: dict) -> tuple[int, int]:
    (out / "chapters.json").write_text(json.dumps(done, indent=2, ensure_ascii=False), encoding="utf-8")
    course = ["# Chapters\n"]
    skips = ["# Skip list\n", "Sections that only repeat earlier lessons. Safe to skip if you've watched those.\n"]
    total_skip = 0
    for name in order:
        d = done.get(name)
        if not d:
            continue
        yt = "\n".join(f"{c['start']} {c['title']}" for c in d["chapters"])
        rows = ["| Start | Chapter | What it covers | Repeat / skip |", "|---|---|---|---|"]
        for i, c in enumerate(d["chapters"]):
            flag = ""
            if c["repeats"]:
                flag = ("**Skip.** " if c["skip"] else "Partly repeats. ") + f"Repeats {c['repeats']}. {c['skip_reason']}".strip()
            rows.append(f"| {c['start']} | {c['title']} | {c['summary']} | {flag} |".replace("\n", " "))
            if c["skip"]:
                secs = end_of(d, i) - c["start_sec"]
                total_skip += secs
                skips.append(f"- **{name}** {c['start']}-{fmt(end_of(d, i))} ({max(1, round(secs / 60))} min) "
                             f"*{c['title']}*: repeats {c['repeats'] or 'earlier material'}. {c['skip_reason']}".rstrip())
        body = f"# {name}\n\n{d['lesson_summary']}\n\n## Chapters\n\n```\n{yt}\n```\n\n" + "\n".join(rows) + "\n"
        dest = out / (safe_dirname(name) + ".md")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(body, encoding="utf-8")
        course.append(f"## {name}\n\n{d['lesson_summary']}\n\n" + "\n".join(
            f"- {c['start']} {c['title']}" + (" *(skip: repeat)*" if c["skip"] else "") for c in d["chapters"]) + "\n")
    n_skips = len(skips) - 2
    if n_skips == 0:
        skips.append("Nothing to skip: no section only repeats an earlier lesson.")
    else:
        skips.insert(2, f"{n_skips} section(s), about {round(total_skip / 60)} min in total.\n")
    (out / "CHAPTERS.md").write_text("\n".join(course), encoding="utf-8")
    (out / "SKIP_LIST.md").write_text("\n".join(skips) + "\n", encoding="utf-8")
    return n_skips, total_skip


def chapter_lesson(client, model: str, name: str, file: Path, done: dict, order: list[str]):
    """Chapter one lesson, using the earlier lessons in `done` as context; store it in `done`."""
    text = file.read_text(encoding="utf-8")
    stamps = timestamps(text)
    prompt = (
        f"Outline of the earlier lessons in this course:\n{outline(done, order[: order.index(name)])}\n\n"
        f"Now the lesson to chapter: {name}\n\n<transcript>\n{text}\n</transcript>"
    )
    data, usage = call_tool(client, model, SYSTEM, prompt, TOOL)
    chapters = clean_chapters(data.get("chapters", []), stamps)
    if not chapters:
        raise RuntimeError("no usable chapters returned")
    end = (max(stamps) + 60) if stamps else chapters[-1]["start_sec"] + 60
    done[name] = {"lesson_summary": data.get("lesson_summary", ""), "chapters": chapters, "end_sec": end}
    return usage


def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    ap = argparse.ArgumentParser(prog="video-chapters", description="Chapter markers per lesson and a skip list of repeated sections.")
    ap.add_argument("transcripts", type=Path, help="transcripts folder from video-transcript")
    ap.add_argument("--out", type=Path, help="output folder (default: <transcripts>/../chapters)")
    ap.add_argument("--only", help="only lessons whose name contains this text (earlier lessons are still used as context if done)")
    ap.add_argument("--model", default=DEFAULT_MODEL, help=f"Claude model (default {DEFAULT_MODEL})")
    ap.add_argument("--force", action="store_true", help="redo lessons that already have chapters")
    ap.add_argument("--dry-run", action="store_true", help="list the lessons, without calling Claude")
    args = ap.parse_args(argv)

    root = args.transcripts.resolve()
    if not root.is_dir():
        sys.exit(f"Not a folder: {root}")
    out = (args.out or root.parent / "chapters").resolve()
    lessons = find_units(root, out, "lesson")
    if not lessons:
        sys.exit("No transcript .md files found. Run video-transcript first.")
    order = [name for name, _ in lessons]
    cache = out / "chapters.json"
    done: dict = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
    todo = [(n, f) for n, f in lessons
            if (not args.only or args.only.lower() in n.lower()) and (args.force or n not in done)]
    print(f"{len(lessons)} lesson(s), {len(todo)} to do -> {out}")
    if args.dry_run:
        for name, _ in todo:
            print(f"  {name}")
        return

    out.mkdir(parents=True, exist_ok=True)
    client = get_client() if todo else None
    failures = 0
    for i, (name, files) in enumerate(todo, 1):
        print(f"[{i}/{len(todo)}] {name}", flush=True)
        try:
            usage = chapter_lesson(client, args.model, name, files[0], done, order)
        except Exception as e:  # keep going with the other lessons
            print(f"  FAILED: {e}")
            failures += 1
            continue
        chapters = done[name]["chapters"]
        n_skip = sum(c["skip"] for c in chapters)
        print(f"  {len(chapters)} chapters" + (f", {n_skip} skippable" if n_skip else "")
              + f" ({usage.input_tokens:,} in / {usage.output_tokens:,} out tokens)")
        write_outputs(out, order, done)  # save as we go

    n_skips, secs = write_outputs(out, order, done) if done else (0, 0)
    print(f"\nDone. {n_skips} skippable section(s), about {round(secs / 60)} min.")
    print(f"Chapters:  {out / 'CHAPTERS.md'}")
    print(f"Skip list: {out / 'SKIP_LIST.md'}")
    if failures:
        sys.exit(f"{failures} lesson(s) failed; re-run the same command to retry just those.")


if __name__ == "__main__":
    main()
