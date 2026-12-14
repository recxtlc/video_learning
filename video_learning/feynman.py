"""
video-feynman - learn by explaining. Pick a concept from the course, explain it in
your own words, and Claude checks your explanation against the lesson transcript:
what you got right, what's wrong (with the timestamp to rewatch), what's missing,
and which jargon you used without explaining. Then try again until it's solid.

  video-feynman "C:\\course\\study"                       a concept that's due (or a new one)
  video-feynman "C:\\course\\study" --concept "regression" a specific concept
  video-feynman "C:\\course\\study" --only "Module 2" -n 3 three concepts from Module 2
  video-feynman "C:\\course\\study" --list                 show all concepts and their scores

Concepts are the "key concepts" video-study found for each unit. Scores feed the
same spaced-repetition schedule as video-quiz (progress.json, under "feynman"),
so concepts you explain badly come back sooner. Every attempt is saved in
feynman_log.json.

The transcripts are looked up in <study>/../transcripts (change with --transcripts).
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import textwrap
from datetime import date, datetime
from pathlib import Path

from .llm import DEFAULT_MODEL, call_tool, get_client
from .quiz import pick_review, schedule

SYSTEM = """You are a patient, exacting tutor running the Feynman technique.
The student explains a concept in their own words. You check the explanation against the course transcript.

Rules:
- Judge only against what the transcript teaches. If the student says something true that the transcript doesn't cover, don't count it wrong; you may note it is beyond the lesson.
- Be specific: quote or paraphrase the student's exact claim when you correct it, and give the transcript timestamp (like 03:15) where the right version is taught, when the transcript has one.
- "Missing" means important points from the transcript the student left out, most important first. Don't list trivia.
- "Jargon" means technical terms the student used without explaining them in plain words.
- The better explanation is short and plain, the way you'd explain it to a smart 12-year-old, and stays true to the transcript.
- Score 0-10: 9-10 accurate and complete in plain words; 7-8 accurate with small gaps; 5-6 the gist but real gaps or vagueness; 0-4 wrong or mostly missing.
- Address the student as "you". No praise padding."""

TOOL = {
    "name": "feynman_feedback",
    "description": "Feedback on the student's explanation.",
    "input_schema": {
        "type": "object",
        "properties": {
            "score": {"type": "integer", "minimum": 0, "maximum": 10},
            "verdict": {"type": "string", "description": "One sentence overall verdict"},
            "correct": {"type": "array", "items": {"type": "string"}, "description": "What they got right"},
            "wrong": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "claim": {"type": "string"},
                        "correction": {"type": "string"},
                        "timestamp": {"type": "string", "description": "Where the transcript covers it, e.g. 03:15, or ''"},
                    },
                    "required": ["claim", "correction"],
                },
            },
            "missing": {"type": "array", "items": {"type": "string"}},
            "jargon": {"type": "array", "items": {"type": "string"}},
            "better_explanation": {"type": "string"},
            "follow_up_question": {"type": "string", "description": "One question that probes the weakest spot"},
        },
        "required": ["score", "verdict", "correct", "wrong", "missing", "jargon", "better_explanation", "follow_up_question"],
    },
}


def wrap(text: str, indent: str = "  ") -> str:
    return textwrap.fill(text, width=90, initial_indent=indent, subsequent_indent=indent + "  ")


def load_concepts(study: Path, only: str | None) -> list[dict]:
    concepts = []
    for f in sorted(study.rglob("study_pack.json")):
        data = json.loads(f.read_text(encoding="utf-8"))
        if only and only.lower() not in data["unit"].lower():
            continue
        for c in data.get("key_concepts", []):
            concepts.append({**c, "unit": data["unit"], "sources": data.get("sources", []),
                             "id": f"{data['unit']} :: {c['term']}"})
    return concepts


def find_transcript(transcripts: Path, unit: str, sources: list[str]) -> str:
    parts = []
    for name in sources:
        direct = transcripts / unit / name
        hits = [direct] if direct.exists() else sorted(transcripts.rglob(name))
        if not hits and (transcripts / name).exists():
            hits = [transcripts / name]
        if hits:
            parts.append(hits[0].read_text(encoding="utf-8"))
    return "\n\n".join(parts)


def read_explanation() -> str:
    print("Type your explanation. Press Enter on an empty line to finish (q to quit).")
    lines = []
    while True:
        try:
            line = input("> " if not lines else "  ")
        except (EOFError, KeyboardInterrupt):
            print("\nStopped.")
            raise SystemExit(0)
        if not lines and line.strip().lower() == "q":
            raise SystemExit(0)
        if not line.strip():
            if lines:
                return "\n".join(lines)
            continue
        lines.append(line)


def show(fb: dict) -> None:
    print(f"\nScore: {fb['score']}/10. {fb['verdict']}")
    sections = [
        ("Right", fb.get("correct", [])),
        ("Wrong", [f"{w['claim']} -> {w['correction']}" + (f"  (rewatch {w['timestamp']})" if w.get("timestamp") else "")
                   for w in fb.get("wrong", [])]),
        ("Missing", fb.get("missing", [])),
        ("Jargon you didn't explain", fb.get("jargon", [])),
    ]
    for title, items in sections:
        if items:
            print(f"\n{title}:")
            for it in items:
                print(wrap(f"- {it}"))
    print("\nA plainer way to say it:")
    print(wrap(fb["better_explanation"]))
    print("\nTo test yourself next:")
    print(wrap(fb["follow_up_question"]))


def quality(score: int) -> int:
    return 5 if score >= 9 else 4 if score >= 7 else 3 if score >= 5 else 1


def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    ap = argparse.ArgumentParser(prog="video-feynman", description="Explain a concept in your own words; Claude checks it against the transcript.")
    ap.add_argument("study", type=Path, help="study folder from video-study")
    ap.add_argument("--concept", help="pick the concept whose name contains this text")
    ap.add_argument("--only", help="only units whose name contains this text")
    ap.add_argument("-n", "--number", type=int, default=1, help="how many concepts this session (default 1)")
    ap.add_argument("--transcripts", type=Path, help="transcripts folder (default: <study>/../transcripts)")
    ap.add_argument("--list", action="store_true", help="list concepts with your last score and next review date")
    ap.add_argument("--model", default=DEFAULT_MODEL, help=f"Claude model (default {DEFAULT_MODEL})")
    args = ap.parse_args(argv)

    study = args.study.resolve()
    if not study.is_dir():
        sys.exit(f"Not a folder: {study}")
    transcripts = (args.transcripts or study.parent / "transcripts").resolve()
    concepts = load_concepts(study, args.only)
    if not concepts:
        sys.exit("No key concepts found. Run video-study first.")

    progress_file = study / "progress.json"
    progress = json.loads(progress_file.read_text(encoding="utf-8")) if progress_file.exists() else {}
    states = progress.setdefault("feynman", {})
    log_file = study / "feynman_log.json"
    log = json.loads(log_file.read_text(encoding="utf-8")) if log_file.exists() else []
    today = date.today()

    if args.list:
        last = {e["id"]: e["score"] for e in log}
        for c in concepts:
            st = states.get(c["id"])
            info = f"last {last[c['id']]}/10, next {st['due']}" if st and c["id"] in last else "not tried"
            print(f"{c['unit']}: {c['term']}  ({info})")
        return

    if args.concept:
        picked = [c for c in concepts if args.concept.lower() in c["term"].lower()]
        if not picked:
            sys.exit(f'No concept matches "{args.concept}". See them all with --list.')
    else:
        random.shuffle(concepts)
        picked = pick_review(concepts, "id", states, today, new_limit=len(concepts)) or concepts
    picked = picked[: args.number]

    client = get_client()
    for i, c in enumerate(picked, 1):
        text = find_transcript(transcripts, c["unit"], c["sources"])
        if not text:
            sys.exit(f"Couldn't find the transcript for {c['unit']} in {transcripts}. Use --transcripts.")
        while True:
            print(f"\n=== [{i}/{len(picked)}] Explain: {c['term']}   ({c['unit']})")
            print("Explain it as if to someone new to the subject, in plain words.")
            explanation = read_explanation()
            prompt = (
                f"Concept: {c['term']}\nCourse unit: {c['unit']}\n\n"
                f"<transcript>\n{text}\n</transcript>\n\n"
                f"<student_explanation>\n{explanation}\n</student_explanation>"
            )
            print("Checking against the transcript...")
            fb, _usage = call_tool(client, args.model, SYSTEM, prompt, TOOL)
            show(fb)
            states[c["id"]] = schedule(states.get(c["id"]), quality(int(fb["score"])), today)
            log.append({"id": c["id"], "term": c["term"], "unit": c["unit"], "when": datetime.now().isoformat(timespec="seconds"),
                        "explanation": explanation, "score": fb["score"], "feedback": fb})
            progress_file.write_text(json.dumps(progress, indent=2, ensure_ascii=False), encoding="utf-8")
            log_file.write_text(json.dumps(log, indent=2, ensure_ascii=False), encoding="utf-8")
            try:
                again = input("\nTry explaining it again? [y/N]: ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                again = ""
            if again != "y":
                break
        print(f"Next review of '{c['term']}': {states[c['id']]['due']}")


if __name__ == "__main__":
    main()
