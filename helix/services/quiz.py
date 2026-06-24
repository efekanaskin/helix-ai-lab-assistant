# services/quiz.py — multiple-choice quiz helpers (scoring is local, no AI)

import re


def _normalize_choice(choice):
    if choice is None:
        return ""
    c = str(choice).strip().upper()
    m = re.match(r"^([A-D])", c)
    return m.group(1) if m else ""


def _option_letter(option_text):
    m = re.match(r"^([A-D])\)", str(option_text).strip(), re.I)
    return m.group(1).upper() if m else ""


def normalize_mcq_questions(raw_questions):
    """
    Validates AI-generated MCQ list. Returns questions with correct answers
    (kept server-side only; strip before sending to browser).
    """
    normalized = []
    for i, q in enumerate(raw_questions[:4], start=1):
        question = (q.get("question") or "").strip()
        if not question:
            continue

        options = [str(o).strip() for o in (q.get("options") or []) if str(o).strip()]
        if len(options) < 4:
            continue

        options = options[:4]
        option_letters = [_option_letter(o) for o in options]
        if not all(option_letters):
            for j, opt in enumerate(options):
                if not _option_letter(opt):
                    options[j] = f"{chr(65 + j)}) {opt.lstrip('ABCD) ')}"

        correct = _normalize_choice(q.get("correct"))
        if correct not in "ABCD":
            correct = _option_letter(options[0]) or "A"

        letters = [_option_letter(o) for o in options]
        if correct not in letters:
            correct = letters[0] or "A"

        normalized.append({
            "id": q.get("id", i),
            "question": question,
            "options": options,
            "correct": correct,
            "explanation": (q.get("explanation") or "").strip(),
        })

    if len(normalized) < 4:
        raise RuntimeError(
            f"AI returned {len(normalized)} valid quiz questions; need exactly 4."
        )
    return normalized


def public_quiz_questions(questions):
    """Questions safe to send to the browser (no correct answers)."""
    return [
        {
            "id": q["id"],
            "question": q["question"],
            "options": q["options"],
        }
        for q in questions
    ]


def score_mcq_answers(questions, user_answers):
    """
    Compares user choices to stored correct letters.
    Returns score out of 100 and per-question breakdown.
    """
    if len(user_answers) != len(questions):
        raise ValueError("Answer count does not match question count.")

    points_each = 100 // len(questions)
    results = []
    total = 0

    for q, chosen in zip(questions, user_answers):
        picked = _normalize_choice(chosen)
        correct = q["correct"]
        is_correct = picked == correct
        pts = points_each if is_correct else 0
        total += pts

        results.append({
            "question": q["question"],
            "your_answer": picked or "—",
            "correct_answer": correct,
            "correct": is_correct,
            "points": pts,
            "max_points": points_each,
            "explanation": q.get("explanation", ""),
        })

    remainder = 100 - points_each * len(questions)
    if remainder > 0 and results:
        for r in results:
            if r["correct"]:
                r["points"] += remainder
                total += remainder
                break

    return {
        "quiz_score": total,
        "max_quiz_score": 100,
        "correct_count": sum(1 for r in results if r["correct"]),
        "total_questions": len(questions),
        "quiz_results": results,
    }
