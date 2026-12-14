"""
video-quiz - practise in the terminal with the material made by `video-study`.

  video-quiz "C:\\course\\study"                  10 random quiz questions from the whole course
  video-quiz "C:\\course\\study" --only "Module 3" -n 20
  video-quiz "C:\\course\\study" --cards          flip through flashcards instead
  video-quiz "C:\\course\\study" --retry          only questions/cards you got wrong before
  video-quiz "C:\\course\\study" --cards --review spaced repetition: what's due today, plus new cards
  video-quiz "C:\\course\\study" --stats          how many cards/questions are due, learning, new
  video-quiz "C:\\course\\study" --exam istqb     mock exam from `video-study --exam istqb` questions

Wrong answers are remembered in <study folder>/missed.json so --retry can drill them.

Every answer also updates a spaced-repetition schedule in <study folder>/progress.json
(SM-2, the algorithm Anki started from). Cards you miss come back the next day; cards
you know well are pushed out to days, then weeks, then months. --review asks only
what is due, so a few minutes a day keeps the whole course fresh.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import textwrap
import time
from datetime import date, timedelta
from pathlib import Path

from .exams import profile

LETTERS = "abcd"

# Card grades -> SM-2 quality (0-5). Below 3 counts as forgotten.
GRADES = {"1": 1, "2": 3, "3": 4, "4": 5, "n": 1, "y": 4}
QUIZ_RIGHT, QUIZ_WRONG = 4, 1


# ---------------------------------------------------------------- spaced repetition (SM-2)

def new_state() -> dict:
    return {"ease": 2.5, "interval": 0, "reps": 0, "lapses": 0, "due": None, "last": None}


def schedule(state: dict | None, quality: int, today: date | None = None) -> dict:
    """Return the updated SM-2 state after answering with quality 0-5."""
    today = today or date.today()
    s = {**new_state(), **(state or {})}
    if quality < 3:
        s["reps"], s["interval"] = 0, 1
        s["lapses"] += 1
    else:
        s["reps"] += 1
        if s["reps"] == 1:
            s["interval"] = 1
        elif s["reps"] == 2:
            s["interval"] = 6
        else:
            s["interval"] = max(1, round(s["interval"] * s["ease"]))
    s["ease"] = round(max(1.3, s["ease"] + 0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02)), 3)
    s["due"] = (today + timedelta(days=s["interval"])).isoformat()
    s["last"] = today.isoformat()
    return s


def is_due(state: dict | None, today: date) -> bool:
    return bool(state and state.get("due") and date.fromisoformat(state["due"]) <= today)


def pick_review(items: list[dict], key: str, states: dict, today: date, new_limit: int) -> list[dict]:
    """Items due today (most overdue first), then up to new_limit never-seen items."""
    due = sorted((it for it in items if is_due(states.get(it[key]), today)), key=lambda it: states[it[key]]["due"])
    new = [it for it in items if it[key] not in states][:new_limit]
    return due + new


def show_stats(items: list[dict], key: str, states: dict, kind: str, today: date) -> None:
    seen = [states[it[key]] for it in items if it[key] in states]
    due = sum(is_due(s, today) for s in seen)
    tomorrow = sum(1 for s in seen if s.get("due") == (today + timedelta(days=1)).isoformat())
    mature = sum(1 for s in seen if s["interval"] >= 21)
    print(f"{kind.capitalize()}: {len(items)} total, {len(items) - len(seen)} new, {due} due today, "
          f"{tomorrow} due tomorrow, {mature} known well (21+ day interval)")


def load(path: Path, only: str | None, exam: str | None = None) -> tuple[list[dict], list[dict]]:
    files = [path] if path.is_file() else sorted(path.rglob("study_pack.json"))
    questions, cards = [], []
    for f in files:
        data = json.loads(f.read_text(encoding="utf-8"))
        if only and only.lower() not in data["unit"].lower():
            continue
        quiz = data.get("exams", {}).get(exam, {}).get("questions", []) if exam else data.get("quiz", [])
        questions += [{**q, "unit": data["unit"]} for q in quiz]
        cards += [{**c, "unit": data["unit"]} for c in data.get("flashcards", [])]
    return questions, cards


def wrap(text: str, indent: str = "") -> str:
    return textwrap.fill(text, width=90, initial_indent=indent, subsequent_indent=indent)


def ask(prompt: str) -> str:
    try:
        return input(prompt).strip().lower()
    except (EOFError, KeyboardInterrupt):
        print("\nStopped.")
        raise SystemExit(0)


def run_quiz(items: list[dict], grades: dict[str, int], exam: dict | None = None) -> tuple[list[str], list[str]]:
    answered, missed, score = [], [], 0
    started = time.monotonic()

    def done():
        return finish(score, answered, missed, items, exam, time.monotonic() - started)

    for i, q in enumerate(items, 1):
        tag = f"  [{q['level']}{', ' + q['section'] if q.get('section') else ''}]" if q.get("level") else ""
        print(f"\n--- Question {i}/{len(items)}  ({q['unit']}){tag}")
        print(wrap(q["question"]))
        for j, opt in enumerate(q["options"]):
            print(wrap(f"{LETTERS[j]}) {opt}", "  "))
        valid = list(LETTERS[: len(q["options"])])
        ans = None
        while ans not in valid:
            ans = ask(f"Your answer [{'/'.join(valid)}, q to quit]: ")
            if ans == "q":
                return done()
        correct = LETTERS[q["answer_index"]]
        answered.append(q["question"])
        if ans == correct:
            score += 1
            print("Correct.")
            grades[q["question"]] = QUIZ_RIGHT
        else:
            print(f"Not quite. The answer is {correct}).")
            missed.append(q["question"])
            grades[q["question"]] = QUIZ_WRONG
        print(wrap(q["explanation"], "  "))
    return done()


def finish(score: int, answered: list[str], missed: list[str], items: list[dict] | None = None,
           exam: dict | None = None, seconds: float = 0) -> tuple[list[str], list[str]]:
    if not answered:
        return answered, missed
    pct = score * 100 // len(answered)
    print(f"\nScore: {score}/{len(answered)} ({pct}%)")
    if exam:
        by_q = {q["question"]: q for q in items or []}
        for level in exam["levels"]:
            asked = [a for a in answered if by_q.get(a, {}).get("level") == level]
            if asked:
                right = sum(a not in missed for a in asked)
                print(f"  {level}: {right}/{len(asked)}")
        if exam["pass_percent"]:
            verdict = "PASS" if pct >= exam["pass_percent"] else "not yet a pass"
            print(f"{exam['name']} pass mark is {exam['pass_percent']}%: {verdict}.")
        if exam["minutes"] and exam["questions"]:
            budget = exam["minutes"] * 60 / exam["questions"] * len(answered)
            print(f"Time: {seconds / 60:.1f} min (the real exam allows {budget / 60:.1f} min for {len(answered)} questions).")
    return answered, missed


def run_cards(items: list[dict], grades: dict[str, int]) -> tuple[list[str], list[str]]:
    answered, missed = [], []
    for i, c in enumerate(items, 1):
        print(f"\n--- Card {i}/{len(items)}  ({c['unit']})")
        print(wrap(c["front"]))
        if ask("[Enter] to reveal, q to quit: ") == "q":
            break
        print(wrap(c["back"], "  "))
        grade = ""
        while grade not in GRADES:
            grade = ask("How well did you know it? 1 forgot / 2 hard / 3 good / 4 easy: ")
        answered.append(c["front"])
        grades[c["front"]] = GRADES[grade]
        if GRADES[grade] < 3:
            missed.append(c["front"])
    print(f"\n{len(missed)} card(s) to review again.")
    return answered, missed


def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    ap = argparse.ArgumentParser(prog="video-quiz", description="Practise with quizzes and flashcards made by video-study.")
    ap.add_argument("study", type=Path, help="study folder from video-study (or one study_pack.json)")
    ap.add_argument("--cards", action="store_true", help="flashcards instead of multiple choice")
    ap.add_argument("--only", help="only units whose name contains this text, e.g. \"Module 3\"")
    ap.add_argument("-n", "--number", type=int, help="how many to ask (default 10, or all due items with --review; 0 = all)")
    ap.add_argument("--retry", action="store_true", help="only items you got wrong in earlier sessions")
    ap.add_argument("--review", action="store_true", help="spaced repetition: only items due today, plus some new ones")
    ap.add_argument("--new", type=int, default=10, help="with --review: most new (never seen) items to add (default 10)")
    ap.add_argument("--stats", action="store_true", help="show how many items are due / new / known, then exit")
    ap.add_argument("--exam", help="use exam-style questions from `video-study --exam NAME`, e.g. istqb (default number = a full exam)")
    ap.add_argument("--in-order", action="store_true", help="don't shuffle")
    args = ap.parse_args(argv)

    path = args.study.resolve()
    if not path.exists():
        sys.exit(f"Not found: {path}")
    exam = profile(args.exam) if args.exam and not args.cards else None
    questions, cards = load(path, args.only, exam["key"] if exam else None)
    items, key, kind = (cards, "front", "cards") if args.cards else (questions, "question", "questions")
    if exam:
        kind = f"exam-{exam['key']}"
        if not items:
            sys.exit(f'No {exam["name"]} questions yet. Make them with:  video-study <transcripts> --exam {args.exam}')

    folder = path if path.is_dir() else path.parent
    missed_file = folder / "missed.json"
    missed_store = json.loads(missed_file.read_text(encoding="utf-8")) if missed_file.exists() else {}
    previously = set(missed_store.get(kind, []))
    progress_file = folder / "progress.json"
    progress = json.loads(progress_file.read_text(encoding="utf-8")) if progress_file.exists() else {}
    states = progress.setdefault(kind, {})
    today = date.today()

    if args.stats:
        show_stats(items, key, states, kind, today)
        return
    if not args.in_order:
        random.shuffle(items)
    if args.retry:
        items = [it for it in items if it[key] in previously]
    if args.review:
        items = pick_review(items, key, states, today, args.new)
    if not items:
        if args.review:
            seen = [s["due"] for s in states.values() if s.get("due")]
            nxt = f" Next one is due {min(seen)}." if seen else ""
            sys.exit(f"Nothing due today - nice.{nxt}")
        sys.exit("Nothing to practise." + (" No missed items left - nice." if args.retry else " Run video-study first."))

    number = args.number if args.number is not None else (0 if args.review else (exam or {}).get("questions") or 10)
    if number:
        items = items[:number]

    grades: dict[str, int] = {}
    answered, missed_now = run_cards(items, grades) if args.cards else run_quiz(items, grades, exam)

    for k, quality in grades.items():
        states[k] = schedule(states.get(k), quality, today)
    progress_file.write_text(json.dumps(progress, indent=2, ensure_ascii=False), encoding="utf-8")
    if grades:
        tomorrow = (today + timedelta(days=1)).isoformat()
        back = sum(1 for k in grades if states[k]["due"] == tomorrow)
        print(f"{back} of these come back tomorrow; the rest are scheduled further out.")

    # Items answered correctly drop off the missed list; new misses are added.
    answered_ok = set(answered) - set(missed_now)
    missed_store[kind] = sorted((previously - answered_ok) | set(missed_now))
    missed_file.write_text(json.dumps(missed_store, indent=2, ensure_ascii=False), encoding="utf-8")
    if missed_store[kind]:
        print(f"{len(missed_store[kind])} {kind} on your retry list (use --retry).")


if __name__ == "__main__":
    main()
