"""Exam profiles: how to write questions in the style of a specific certification exam.

`video-study --exam istqb` uses these to generate exam-style questions, and
`video-quiz --exam istqb` uses them to run a mock exam with the real pass mark.
Any other name (e.g. --exam "AWS SAA-C03") gets a generic exam-style prompt.
"""
from __future__ import annotations

import re

PROFILES: dict[str, dict] = {
    "istqb": {
        "name": "ISTQB Certified Tester Foundation Level (CTFL v4.0)",
        # 40 questions, 60 minutes, pass with 26 (65%): istqb.org CTFL v4.0 page.
        "questions": 40,
        "minutes": 60,
        "pass_percent": 65,
        "levels": ["K1", "K2", "K3"],
        "style": """Write questions exactly as the ISTQB CTFL v4.0 exam does:
- Each question is tagged with its cognitive level:
  - K1 (remember): recall a term or fact. Example stem: "Which of the following is a typical test objective?"
  - K2 (understand): explain, compare, classify, give the reason. Example stem: "Which of the following statements BEST describes the difference between X and Y?"
  - K3 (apply): apply a technique or practice to a short scenario, e.g. equivalence partitioning, boundary value analysis, decision tables, state transitions, statement/branch coverage, or estimation. Give the concrete scenario data in the stem and make the answer computable from it.
- Mix: mostly K2, with some K1 and some K3. Only write K3 questions where the transcript teaches something that can be applied.
- Use the ISTQB glossary terms and the syllabus wording (test basis, test object, test condition, test item, defect / failure / error, root cause, confirmation testing vs regression testing, static vs dynamic testing...). Do not use informal synonyms where ISTQB has a defined term.
- Exactly 4 options (a-d), exactly one correct. Distractors are the classic confusions between ISTQB terms, not silly answers.
- Use the exam's emphasis words in capitals where they apply: "BEST", "MOST likely", "NOT", "TRUE", "FALSE".
- Some questions use the "Which TWO of the following..." or "Given the following statements... which combination is correct?" formats, still with 4 options and one correct answer.
- The explanation says why the right answer is right according to the syllabus and why each tempting wrong option is wrong.""",
    },
}


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "exam"


def profile(name: str) -> dict:
    """The profile for a known exam, or a generic one for any other exam name."""
    key = slug(name)
    if key in PROFILES:
        return {"key": key, **PROFILES[key]}
    return {
        "key": key,
        "name": name,
        "questions": 0,
        "minutes": 0,
        "pass_percent": 0,
        "levels": ["Remember", "Understand", "Apply"],
        "style": f"""Write questions in the style, difficulty and terminology of the "{name}" exam.
- Tag each question with a level: Remember (recall a fact or term), Understand (explain or compare), Apply (use it in a short scenario). Mostly Understand and Apply.
- Use the exam's official terminology where the transcript uses it.
- Scenario-based stems where the exam uses them, 4 options with exactly one correct, plausible distractors.
- The explanation says why the answer is right and why the tempting wrong option is wrong.""",
    }


def exam_tool(levels: list[str]) -> dict:
    return {
        "name": "save_exam_questions",
        "description": "Save the exam-style practice questions.",
        "input_schema": {
            "type": "object",
            "properties": {
                "questions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "question": {"type": "string"},
                            "options": {"type": "array", "items": {"type": "string"}, "minItems": 4, "maxItems": 4},
                            "answer_index": {"type": "integer", "minimum": 0, "maximum": 3},
                            "explanation": {"type": "string"},
                            "level": {"type": "string", "enum": levels},
                            "section": {
                                "type": "string",
                                "description": "Syllabus section this tests, e.g. '1.2', only if the lesson title or transcript makes it clear; otherwise ''",
                            },
                        },
                        "required": ["question", "options", "answer_index", "explanation", "level"],
                    },
                }
            },
            "required": ["questions"],
        },
    }
