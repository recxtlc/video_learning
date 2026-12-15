"""
video-strategy - turn a trading educator's videos into a strict, numbered rules spec:
context, entry, confirmation, stop, target, invalidation, risk and trade management,
each rule linked to the lesson and timestamp it came from. Vague rules ("a strong
candle", "near the level") are flagged with the question you need to answer before
the rule can be coded (e.g. into an MT5 EA), and rules that contradict each other
across lessons are listed.

  video-strategy "C:\\course\\transcripts"
  video-strategy "C:\\course\\transcripts" --only "CRT" --force
  video-strategy "C:\\course\\transcripts" --dry-run

How it works:
  1. Each lesson, one request: every rule the educator states, with timestamp and a short quote.
     Cached in rules_by_lesson.json, so re-runs only do new lessons.
  2. One request over all those rules (not the transcripts): group them by setup, merge
     duplicates, number them, flag vague and conflicting ones, list open questions.

Output (default: <transcripts>/../strategy):
  STRATEGY_RULES.md   the spec, one section per setup, numbered rules (e.g. CRT-E2)
  strategy.json       the same as data, for code (EA generators, backtests, checklists)
  rules_by_lesson.json  the raw per-lesson extraction

This extracts what the videos say. It does not judge whether a strategy works:
backtest it before risking money.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from .llm import DEFAULT_MODEL, call_tool, get_client
from .study import find_units

CATEGORIES = ["context", "timeframe", "entry", "confirmation", "stop_loss", "take_profit",
              "invalidation", "risk", "management", "filter"]
CODE = {"context": "C", "timeframe": "TF", "entry": "E", "confirmation": "K", "stop_loss": "S",
        "take_profit": "T", "invalidation": "X", "risk": "R", "management": "M", "filter": "F"}
TITLE = {"context": "Market context", "timeframe": "Timeframes and sessions", "entry": "Entry",
         "confirmation": "Confirmation", "stop_loss": "Stop loss", "take_profit": "Take profit / targets",
         "invalidation": "Invalidation (don't take / exit the idea)", "risk": "Risk and position size",
         "management": "Trade management", "filter": "Filters (when not to trade)"}

LESSON_SYSTEM = """You extract trading rules from a trading educator's video lesson transcript, so they can be written down as a strict, testable spec.

Rules:
- Extract only what the educator says or clearly demonstrates. Never add rules, numbers or indicators that are not in the transcript, even if they are common practice.
- One rule per item, written as a precise instruction ("Enter on the close of the first candle that closes back inside the range"), using the educator's own terms.
- condition: the rule as testable pseudo-code when it can be measured from price data (e.g. "close[1] < range_low AND close[0] > range_low"); '' when it can't.
- vague_terms: words that must be turned into numbers before the rule can be coded ("strong candle", "near", "big wick", "clean level"). Empty if the rule is already precise.
- setup: the name of the setup/strategy the rule belongs to, as the educator calls it (e.g. "CRT", "Break and retest"). Use "General" for rules that apply to all setups.
- Definitions of terms (what a "liquidity sweep" or "range" means to this educator) go in definitions, not rules.
- timestamp: the [mm:ss] where the rule is said. quote: the educator's words, at most 20 words.
- Skip motivation, marketing, and stories that contain no rule. If the lesson has no rules, return empty lists."""

LESSON_TOOL = {
    "name": "save_lesson_rules",
    "description": "Save the trading rules and definitions stated in this lesson.",
    "input_schema": {
        "type": "object",
        "properties": {
            "summary": {"type": "string", "description": "One sentence: what this lesson teaches"},
            "rules": {"type": "array", "items": {"type": "object", "properties": {
                "setup": {"type": "string"},
                "category": {"type": "string", "enum": CATEGORIES},
                "rule": {"type": "string"},
                "condition": {"type": "string"},
                "vague_terms": {"type": "array", "items": {"type": "string"}},
                "timestamp": {"type": "string"},
                "quote": {"type": "string"},
            }}},
            "definitions": {"type": "array", "items": {"type": "object", "properties": {
                "term": {"type": "string"}, "definition": {"type": "string"}, "timestamp": {"type": "string"},
            }}},
        },
    },
}

MERGE_SYSTEM = """You turn rules extracted from a trading course (lesson by lesson, with sources) into one strict rules spec per setup.

Rules:
- Group by setup. Merge rules that say the same thing and keep every source. Keep "General" rules as their own setup only if they don't belong to one setup.
- Do not add rules, numbers or indicators that are not in the extracted rules. Do not "improve" the strategy.
- status: "clear" when the rule can be coded or followed as written; "needs_number" when it has vague terms; "conflicting" when lessons disagree about it.
- conflicts: rules from different lessons that contradict each other (e.g. stop above the wick vs above the candle body), with both sources.
- open_questions: what a developer coding this as an EA would still have to ask the educator. Give a suggested_default only when the course itself hints at one (say which lesson); otherwise ''.
- Keep rule text precise and in the educator's terms. sources are given as "<lesson> @ <mm:ss>"."""

MERGE_TOOL = {
    "name": "save_strategy_spec",
    "description": "Save the merged rules spec.",
    "input_schema": {
        "type": "object",
        "properties": {
            "overview": {"type": "string", "description": "Two or three sentences: what the course teaches and how the setups relate"},
            "setups": {"type": "array", "items": {"type": "object", "properties": {
                "name": {"type": "string"},
                "summary": {"type": "string", "description": "The setup in two sentences"},
                "rules": {"type": "array", "items": {"type": "object", "properties": {
                    "category": {"type": "string", "enum": CATEGORIES},
                    "rule": {"type": "string"},
                    "condition": {"type": "string"},
                    "status": {"type": "string", "enum": ["clear", "needs_number", "conflicting"]},
                    "vague_terms": {"type": "array", "items": {"type": "string"}},
                    "sources": {"type": "array", "items": {"type": "string"}},
                }}},
                "conflicts": {"type": "array", "items": {"type": "object", "properties": {
                    "description": {"type": "string"}, "sources": {"type": "array", "items": {"type": "string"}},
                }}},
                "open_questions": {"type": "array", "items": {"type": "object", "properties": {
                    "question": {"type": "string"}, "why": {"type": "string"}, "suggested_default": {"type": "string"},
                }}},
            }}},
            "glossary": {"type": "array", "items": {"type": "object", "properties": {
                "term": {"type": "string"}, "definition": {"type": "string"}, "sources": {"type": "array", "items": {"type": "string"}},
            }}},
        },
    },
}


def prefix_for(setup: str) -> str:
    """Short rule-ID prefix for a setup: "CRT" -> CRT, "Break and retest" -> BR."""
    words = re.findall(r"[A-Za-z0-9]+", setup)
    if len(words) == 1:
        return words[0][:4].upper()
    caps = "".join(w[0] for w in words if w.lower() not in ("and", "the", "of", "a", "&"))
    return (caps or "G")[:4].upper()


def number_rules(spec: dict) -> dict:
    """Give every rule a stable ID like CRT-E2, in category order; return the spec."""
    used: set[str] = set()
    for setup in spec.get("setups", []):
        pre = base = prefix_for(setup.get("name", "General"))
        n = 2
        while pre in used:
            pre, n = f"{base}{n}", n + 1
        used.add(pre)
        rules = [r for r in setup.get("rules", []) if r.get("rule")]
        rules.sort(key=lambda r: CATEGORIES.index(r["category"]) if r.get("category") in CATEGORIES else len(CATEGORIES))
        counts: dict[str, int] = {}
        for r in rules:
            cat = r.get("category") if r.get("category") in CATEGORIES else "context"
            counts[cat] = counts.get(cat, 0) + 1
            r["category"], r["id"] = cat, f"{pre}-{CODE[cat]}{counts[cat]}"
        setup["rules"] = rules
    return spec


def lesson_digest(by_lesson: dict, order: list[str]) -> str:
    """The per-lesson rules as compact text for the merge request."""
    out = []
    for name in order:
        d = by_lesson.get(name)
        if not d:
            continue
        out.append(f"## {name}\n{d.get('summary', '')}")
        for r in d.get("rules", []):
            line = f"- [{r.get('setup') or 'General'} | {r.get('category')}] {r.get('rule')}"
            if r.get("condition"):
                line += f"  {{condition: {r['condition']}}}"
            if r.get("vague_terms"):
                line += f"  {{vague: {', '.join(r['vague_terms'])}}}"
            out.append(line + f"  (source: {name} @ {r.get('timestamp', '?')})")
        for dfn in d.get("definitions", []):
            out.append(f"- DEFINITION {dfn.get('term')}: {dfn.get('definition')}  (source: {name} @ {dfn.get('timestamp', '?')})")
    return "\n".join(out)


def render(spec: dict) -> str:
    lines = ["# Strategy rules\n", spec.get("overview", ""), "",
             "_Extracted from the course videos: what the educator says, not a judgement of whether it works. "
             "Backtest before trading it. Rules marked ⚠ need a number or a decision before they can be coded._\n"]
    n_rules = sum(len(s.get("rules", [])) for s in spec.get("setups", []))
    n_vague = sum(r.get("status") != "clear" for s in spec.get("setups", []) for r in s.get("rules", []))
    lines.append(f"{len(spec.get('setups', []))} setup(s), {n_rules} rules, {n_vague} need attention.\n")
    for s in spec.get("setups", []):
        lines += [f"## {s['name']}\n", s.get("summary", ""), ""]
        for cat in CATEGORIES:
            rules = [r for r in s.get("rules", []) if r["category"] == cat]
            if not rules:
                continue
            lines.append(f"### {TITLE[cat]}\n")
            for r in rules:
                flag = {"needs_number": " ⚠ needs a number", "conflicting": " ⚠ lessons disagree"}.get(r.get("status"), "")
                lines.append(f"- **{r['id']}** {r['rule']}{flag}")
                if r.get("condition"):
                    lines.append(f"  - Condition: `{r['condition']}`")
                if r.get("vague_terms"):
                    lines.append(f"  - Define: {', '.join(r['vague_terms'])}")
                if r.get("sources"):
                    lines.append(f"  - Source: {'; '.join(r['sources'])}")
            lines.append("")
        if s.get("conflicts"):
            lines.append("### Contradictions between lessons\n")
            lines += [f"- {c['description']} ({'; '.join(c.get('sources', []))})" for c in s["conflicts"]]
            lines.append("")
        if s.get("open_questions"):
            lines.append("### Open questions before coding this\n")
            for i, q in enumerate(s["open_questions"], 1):
                default = f" Suggested default: {q['suggested_default']}." if q.get("suggested_default") else ""
                lines.append(f"{i}. **{q['question']}** {q.get('why', '')}{default}")
            lines.append("")
    if spec.get("glossary"):
        lines.append("## Glossary\n")
        lines += [f"- **{g['term']}**: {g['definition']}" + (f" ({'; '.join(g['sources'])})" if g.get("sources") else "")
                  for g in spec["glossary"]]
    return "\n".join(lines).rstrip() + "\n"


def extract_lesson(client, model: str, name: str, file: Path) -> tuple[dict, object]:
    text = file.read_text(encoding="utf-8")
    data, usage = call_tool(client, model, LESSON_SYSTEM, f"Lesson: {name}\n\n<transcript>\n{text}\n</transcript>", LESSON_TOOL)
    data.setdefault("rules", [])
    data.setdefault("definitions", [])
    data["rules"] = [r for r in data["rules"] if r.get("rule")]
    return data, usage


def merge(client, model: str, by_lesson: dict, order: list[str]) -> tuple[dict, object]:
    prompt = f"Rules extracted from each lesson, in course order:\n\n{lesson_digest(by_lesson, order)}"
    spec, usage = call_tool(client, model, MERGE_SYSTEM, prompt, MERGE_TOOL, max_tokens=32000)
    return number_rules(spec), usage


def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="video-strategy", description="Turn trading course videos into a strict, numbered rules spec.")
    ap.add_argument("transcripts", type=Path, help="transcripts folder (or one .md) from video-transcript")
    ap.add_argument("--out", type=Path, help="output folder (default: <transcripts>/../strategy)")
    ap.add_argument("--only", help="only lessons whose name contains this text")
    ap.add_argument("--model", default=DEFAULT_MODEL, help=f"Claude model (default {DEFAULT_MODEL})")
    ap.add_argument("--force", action="store_true", help="re-extract lessons that were already done")
    ap.add_argument("--dry-run", action="store_true", help="list the lessons, without calling Claude")
    args = ap.parse_args(argv)

    root = args.transcripts.resolve()
    if not root.exists():
        sys.exit(f"Not found: {root}")
    out = (args.out or (root.parent if root.is_dir() else root.parent.parent) / "strategy").resolve()
    lessons = [(n, f) for n, f in find_units(root, out, "lesson") if not args.only or args.only.lower() in n.lower()]
    if not lessons:
        sys.exit("No transcript .md files found. Run video-transcript first.")
    order = [n for n, _ in lessons]
    cache = out / "rules_by_lesson.json"
    by_lesson: dict = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
    todo = [(n, f[0]) for n, f in lessons if args.force or n not in by_lesson]
    print(f"{len(lessons)} lesson(s), {len(todo)} to read -> {out}")
    if args.dry_run:
        for name, _ in todo:
            print(f"  {name}")
        return

    out.mkdir(parents=True, exist_ok=True)
    client = get_client()
    failures = 0
    for i, (name, file) in enumerate(todo, 1):
        print(f"[{i}/{len(todo)}] {name}", flush=True)
        try:
            data, usage = extract_lesson(client, args.model, name, file)
        except Exception as e:  # keep going; a re-run retries just this lesson
            print(f"  FAILED: {e}")
            failures += 1
            continue
        by_lesson[name] = data
        cache.write_text(json.dumps(by_lesson, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"  {len(data['rules'])} rules, {len(data['definitions'])} definitions "
              f"({usage.input_tokens:,} in / {usage.output_tokens:,} out tokens)")

    if not any(by_lesson.get(n, {}).get("rules") for n in order):
        sys.exit("No trading rules found in these lessons." + (f" {failures} lesson(s) failed; re-run to retry." if failures else ""))
    print("Merging into one spec...", flush=True)
    spec, usage = merge(client, args.model, by_lesson, order)
    (out / "strategy.json").write_text(json.dumps(spec, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "STRATEGY_RULES.md").write_text(render(spec), encoding="utf-8")
    n_rules = sum(len(s["rules"]) for s in spec.get("setups", []))
    n_q = sum(len(s.get("open_questions", [])) for s in spec.get("setups", []))
    print(f"  {len(spec.get('setups', []))} setup(s), {n_rules} rules, {n_q} open questions "
          f"({usage.input_tokens:,} in / {usage.output_tokens:,} out tokens)")
    print(f"\nRules spec: {out / 'STRATEGY_RULES.md'}")
    if failures:
        sys.exit(f"{failures} lesson(s) failed; re-run the same command to retry just those.")


if __name__ == "__main__":
    main()
