# services/experiments.py

import re
import threading

from services.ai import call_ai_json
from services.experiment_session import (
    clear_session,
    session_for_user,
    set_session,
)
from services.logs import save_log
from services.experiment_audio import (
    cleanup_experiment_audio,
    ensure_step_wav,
    play_experiment_step,
    prefetch_remaining_steps,
)
from services.output import speak_response, update_oled_display
from services.face_state import set_face
from services.quiz import (
    normalize_mcq_questions,
    public_quiz_questions,
    score_mcq_answers,
    _normalize_choice,
)
from services.volume_scale import (
    materials_as_texts,
    normalize_material_item,
    scale_materials,
    scale_steps,
)

SCALE_FACTOR_MIN = 0.2
SCALE_FACTOR_MAX = 5.0
EXPERIMENT_MIN_STEPS = 3
EXPERIMENT_MAX_STEPS = 15

EXPERIMENT_SYSTEM_PROMPT = """
You are HELIX, a genetics laboratory assistant at Bahcesehir University.

You write concise lab protocols like a bench supervisor speaking to a student.
HELIX does not operate equipment — it tells the student exactly what to do, with volumes and times.

Output rules:
- Genetics / molecular biology lab only. Otherwise set rejected: true.
- overview: max 3 short sentences — what the experiment does and the goal.

MATERIALS LIST (most important):
- The materials array is a shopping/prep list. Every reagent, buffer, solution, and water line MUST show how much to prepare.
- Format: "<amount> <name>" — e.g. "250 µL Lysis Buffer", "500 µL Wash Buffer", "50 µL RNase-free Water".
- NEVER output a reagent with only its name (forbidden: "Lysis Buffer", "Wash Buffer", "RNase-free Water" with no µL/mL/mg).
- Ethanol/solutions: include volume AND concentration when needed, e.g. "700 µL 70% Ethanol" or "1 mL 70% Ethanol".
- Equipment (no prep volume): "Microcentrifuge", "Vortex mixer", "Pipettes and RNase-free tips" — OK without µL.
- Consumables: use counts, e.g. "2 × 1.5 mL microcentrifuge tubes", "RNA purification spin columns (1)".
- Amounts in materials MUST match the volumes you state in the steps.
- scalable=true: reagents, solutions, AND sample input masses (e.g. "50 g Ripe Banana", "10 g NaCl", "50 mL dish soap").
- scalable=false: equipment and fixed counts only ("2 × 250 mL Beakers", "1 piece Cheesecloth", "Microcentrifuge").

- steps: 3 to 15 actions. Prefer the shortest valid protocol for the requested experiment.
- Simple workflows can be 3-5 steps; only use many steps when truly necessary.
- Start each step with a verb: Add, Pipette, Mix, Incubate, Centrifuge, Transfer, Wash, Vortex, etc.
- Max ~20 words per step. No line breaks inside JSON strings.
- safety: only if needed, one short phrase, else "".
"""

EXPERIMENT_JSON_PROMPT = """
Create a guided bench protocol for:

Experiment: {name}

Checklist before you output JSON:
1) Every buffer/solution/water in materials[] has µL, mL, or mg in that same line.
2) No bare reagent names without amount in materials[].
3) materials[] amounts are consistent with steps[].

Return ONLY valid JSON:
{{
  "rejected": false,
  "rejection_reason": "",
  "title": "short experiment name",
  "overview": "2-3 sentences: what this experiment is and the goal",
  "materials": [
    {{"text": "250 µL Lysis Buffer", "scalable": true}},
    {{"text": "500 µL Wash Buffer", "scalable": true}},
    {{"text": "50 µL RNase-free Water", "scalable": true}},
    {{"text": "1 mL 70% Ethanol", "scalable": true}},
    {{"text": "2 × 1.5 mL microcentrifuge tubes", "scalable": false}},
    {{"text": "Microcentrifuge", "scalable": false}}
  ],
  "estimated_minutes": 45,
  "steps": [
    {{
      "step": 1,
      "instruction": "Add 10 µL of lysis buffer to the sample tube.",
      "safety": ""
    }}
  ]
  {quiz_block}
}}
"""

QUIZ_BLOCK = """,
  "quiz": [
    {{
      "id": 1,
      "question": "Why is lysis buffer added in step 1?",
      "options": ["A) To break cell membranes", "B) To cool the sample", "C) To stain DNA", "D) To stop PCR"],
      "correct": "A",
      "explanation": "Lysis buffer disrupts membranes to release DNA."
    }}
  ]

Include exactly 4 multiple-choice questions about WHY steps matter, safety, or key concepts.
Each question must have exactly 4 options labeled A), B), C), D).
"correct" must be a single letter A, B, C, or D matching the right option.
"""


def _build_prompt(name, with_quiz):
    quiz_block = QUIZ_BLOCK if with_quiz else ""
    return (
        EXPERIMENT_JSON_PROMPT.format(name=name, quiz_block=quiz_block)
        + "\nRemember: materials[] must list volumes for Lysis Buffer, Wash Buffer, water, ethanol, etc. "
        "— not only in steps."
    )


def _strip_step_prefix(text):
    return re.sub(r"^step\s*\d+\s*[:\.\-\)]\s*", "", text.strip(), flags=re.IGNORECASE)


def _format_step_line(step_num, instruction):
    body = _strip_step_prefix(instruction)
    if not body:
        return f"Step {step_num}"
    return f"Step {step_num}: {body}"


def _normalize_plan(raw, name, with_quiz=False):
    if raw.get("rejected"):
        reason = raw.get("rejection_reason") or "This is not a genetics lab experiment."
        return None, reason

    steps = raw.get("steps") or []
    if not steps:
        return None, "AI did not return experiment steps. Please try again."

    normalized_steps = []
    for i, step in enumerate(steps, start=1):
        instruction = (step.get("instruction") or step.get("title") or "").strip()
        if not instruction:
            continue
        normalized_steps.append({
            "step": step.get("step", i),
            "instruction": _strip_step_prefix(instruction),
            "line": _format_step_line(i, instruction),
            "safety": (step.get("safety") or "").strip(),
        })

    if not normalized_steps:
        return None, "AI steps were empty. Please try again."

    if len(normalized_steps) < EXPERIMENT_MIN_STEPS:
        return None, f"Experiment must have at least {EXPERIMENT_MIN_STEPS} steps."
    if len(normalized_steps) > EXPERIMENT_MAX_STEPS:
        normalized_steps = normalized_steps[:EXPERIMENT_MAX_STEPS]

    for i, step in enumerate(normalized_steps, start=1):
        step["step"] = i
        step["line"] = _format_step_line(i, step["instruction"])

    materials = []
    for m in raw.get("materials") or []:
        item = normalize_material_item(m)
        if item:
            materials.append(item)

    quiz_full = []
    if with_quiz:
        try:
            quiz_full = normalize_mcq_questions(raw.get("quiz") or [])
        except (RuntimeError, ValueError) as e:
            return None, str(e)

    return {
        "name": name,
        "title": (raw.get("title") or name).strip(),
        "overview": (raw.get("overview") or raw.get("summary") or "").strip(),
        "materials": materials,
        "estimated_minutes": raw.get("estimated_minutes"),
        "steps": normalized_steps,
        "current_step_index": 0,
        "total_steps": len(normalized_steps),
        "with_quiz": with_quiz,
        "phase": "steps",
        "quiz_full": quiz_full,
    }, None


def _format_intro_text(session):
    lines = [f"📋 {session['title']}", "", session.get("overview", "")]
    if session.get("materials"):
        lines.extend(["", "Materials:"])
        for item in materials_as_texts(session["materials"]):
            lines.append(f"  • {item}")
    if session.get("estimated_minutes"):
        lines.append(f"\nEstimated time: ~{session['estimated_minutes']} min")
    return "\n".join(line for line in lines if line is not None).strip()


def _announce_step(username, session, step, step_num):
    """Play step audio in background so HTTP/voice handlers return immediately."""
    total = session["total_steps"]
    short = step["instruction"][:16] if step["instruction"] else f"Step {step_num}"
    update_oled_display(f"{step_num}/{total}: {short}")

    def _speak_and_prefetch():
        # Build remaining step WAVs while the current step plays.
        prefetch_remaining_steps(username, session, step_num)
        play_experiment_step(username, step, step_num)

    threading.Thread(
        target=_speak_and_prefetch,
        daemon=True,
        name=f"exp-step-{step_num}",
    ).start()


def _format_step_message(session, step, step_num):
    lines = [_format_intro_text(session), "", "—", "", step["line"]]
    if step.get("safety"):
        lines.append(f"⚠ {step['safety']}")
    return "\n".join(lines)


def _format_step_only_message(session, step, step_num):
    lines = [f"Step {step_num} of {session['total_steps']}", "", step["line"]]
    if step.get("safety"):
        lines.append(f"⚠ {step['safety']}")
    return "\n".join(lines)


def _steps_payload(session, step, step_num, **extra):
    payload = {
        "success": True,
        "phase": "steps",
        "mode": "guided",
        "title": session["title"],
        "overview": session.get("overview", ""),
        "materials": materials_as_texts(session.get("materials", [])),
        "with_quiz": session.get("with_quiz", False),
        "total_steps": session["total_steps"],
        "current_step": step_num,
        "step": step,
        "intro": _format_intro_text(session),
        "message": _format_step_only_message(session, step, step_num)
        if step_num > 1
        else _format_step_message(session, step, step_num),
    }
    payload.update(extra)
    return payload


def _preview_payload(session, **extra):
    steps_preview = [
        {"step": s["step"], "line": s["line"], "instruction": s["instruction"], "safety": s.get("safety", "")}
        for s in session.get("steps") or []
    ]
    payload = {
        "success": True,
        "phase": "preview",
        "title": session["title"],
        "overview": session.get("overview", ""),
        "materials": materials_as_texts(session.get("materials", [])),
        "steps_preview": steps_preview,
        "total_steps": session["total_steps"],
        "with_quiz": session.get("with_quiz", False),
        "scale_factor": session.get("scale_factor", 1.0),
        "message": (
            "Protocol generated. Adjust scale if needed, press Change amounts, "
            "then Start experiment."
        ),
    }
    payload.update(extra)
    return payload


def _attach_base_amounts(plan):
    plan["base_materials"] = [dict(m) for m in (plan.get("materials") or [])]
    plan["base_steps"] = [
        {"step": s["step"], "instruction": s["instruction"], "safety": s.get("safety", "")}
        for s in plan["steps"]
    ]
    plan["scale_factor"] = 1.0
    plan["phase"] = "preview"
    plan["current_step_index"] = 0
    return plan


def _persist_completed(session, username, *, grade=None):
    from services.users import get_current_uid
    from services.firestore_db import save_completed_experiment

    try:
        save_completed_experiment(get_current_uid(), username, session, grade=grade)
    except Exception as e:
        print(f"[HELIX] Could not save experiment history: {e}")


def _quiz_payload(session, **extra):
    public = public_quiz_questions(session.get("quiz_full") or [])
    payload = {
        "success": True,
        "phase": "quiz",
        "steps_completed": True,
        "title": session["title"],
        "quiz_questions": public,
        "quiz_total": len(public),
        "message": (
            "All steps completed.\n\n"
            "Answer all multiple-choice questions below, then press Save answers."
        ),
    }
    payload.update(extra)
    return payload


def _start_quiz_phase(session, username):
    if not session.get("quiz_full"):
        return {
            "success": True,
            "phase": "finished",
            "completed": True,
            "message": "Steps complete, but no quiz was generated for this experiment.",
        }

    session["phase"] = "quiz"
    set_session(session)
    cleanup_experiment_audio(username)

    speak_response(
        "Experiment steps complete. Answer the four quiz questions on screen, "
        "then press Save answers."
    )
    save_log(f"{username} started MCQ quiz: {session['title']}", username)
    set_face("done", 5)
    return _quiz_payload(session)


def _finish_without_quiz(session, username):
    speak_response(
        f"Experiment complete. All {session['total_steps']} steps are done. Well done."
    )
    update_oled_display("Experiment done")
    save_log(f"{username} completed experiment: {session['title']}", username)
    _persist_completed(session, username)
    title = session["title"]
    total = session["total_steps"]
    cleanup_experiment_audio(username)
    clear_session()
    set_face("done", 5)
    return {
        "success": True,
        "phase": "finished",
        "completed": True,
        "steps_completed": True,
        "title": title,
        "total_steps": total,
        "message": f"All {total} steps completed for \"{title}\". Session ended.",
    }


def generate_experiment(name, username, with_quiz=False):
    if not name or not str(name).strip():
        return {"success": False, "message": "No experiment selected."}

    name = str(name).strip()
    username = username or "Guest"

    try:
        raw = call_ai_json(
            _build_prompt(name, with_quiz),
            system_prompt=EXPERIMENT_SYSTEM_PROMPT,
            max_output_tokens=8192,
            retries=2,
        )
    except RuntimeError as e:
        return {"success": False, "message": str(e)}

    plan, reject_reason = _normalize_plan(raw, name, with_quiz=with_quiz)
    if plan is None:
        return {"success": False, "message": reject_reason}

    plan["user"] = username
    plan = _attach_base_amounts(plan)
    cleanup_experiment_audio(username)
    set_session(plan)
    save_log(
        f"{username} generated experiment: {plan['title']} (quiz={'on' if with_quiz else 'off'})",
        username,
    )
    update_oled_display("Protocol ready")
    return _preview_payload(plan)


def rescale_experiment(username, scale_factor):
    session = session_for_user(username)
    if not session:
        return {"success": False, "message": "Generate a protocol first."}
    if session.get("phase") != "preview":
        return {"success": False, "message": "Scaling only works before Start experiment."}

    try:
        factor = float(scale_factor)
    except (TypeError, ValueError):
        return {"success": False, "message": "Invalid scale factor."}

    if factor < SCALE_FACTOR_MIN or factor > SCALE_FACTOR_MAX:
        return {
            "success": False,
            "message": f"Scale factor must be between ×{SCALE_FACTOR_MIN} and ×{SCALE_FACTOR_MAX}.",
        }

    session["scale_factor"] = factor
    session["materials"] = scale_materials(session["base_materials"], factor)
    session["steps"] = scale_steps(session["base_steps"], factor)
    session["total_steps"] = len(session["steps"])
    set_session(session)
    cleanup_experiment_audio(username)
    save_log(f"{username} scaled experiment {session['title']} to x{factor}", username)
    return _preview_payload(session, message=f"Amounts updated to ×{factor}.")


def begin_experiment_run(username):
    session = session_for_user(username)
    if not session:
        return {"success": False, "message": "Generate a protocol first."}
    if session.get("phase") != "preview":
        return {"success": False, "message": "Experiment already running or finished."}

    session["phase"] = "steps"
    session["current_step_index"] = 0
    set_session(session)
    save_log(f"{username} started bench run: {session['title']}", username)

    # WAVs from final scaled steps only — not at generate (multiplier may change).
    cleanup_experiment_audio(username)
    current = session["steps"][0]
    ensure_step_wav(username, current, 1)
    _announce_step(username, session, current, 1)
    return _steps_payload(session, current, 1)


def process_experiment(name, username, with_quiz=False):
    return generate_experiment(name, username, with_quiz=with_quiz)


def get_experiment_status(username):
    session = session_for_user(username)
    if not session:
        return {
            "success": False,
            "message": "No active experiment. Use Today's Experiment to start.",
        }

    if session.get("phase") == "quiz":
        return _quiz_payload(session)

    if session.get("phase") == "preview":
        return _preview_payload(session)

    idx = session["current_step_index"]
    step = session["steps"][idx]
    return _steps_payload(session, step, idx + 1)


def retreat_experiment_step(username):
    session = session_for_user(username)
    if not session:
        return {
            "success": False,
            "message": "No active experiment to go back in.",
        }

    if session.get("phase") != "steps":
        return {
            "success": False,
            "message": "Previous step only works during the guided run.",
        }

    idx = session["current_step_index"]
    if idx <= 0:
        return {
            "success": False,
            "message": "You are already on step 1.",
        }

    session["current_step_index"] = idx - 1
    set_session(session)
    new_idx = session["current_step_index"]
    step = session["steps"][new_idx]
    _announce_step(username, session, step, new_idx + 1)
    save_log(
        f"{username} back to step {new_idx + 1}/{session['total_steps']}",
        username,
    )
    return _steps_payload(session, step, new_idx + 1)


def finish_experiment_early(username):
    """User says the experiment is finished — jump to quiz or completion."""
    session = session_for_user(username)
    if not session:
        return {
            "success": False,
            "message": "No active experiment to finish.",
        }

    if session.get("phase") == "preview":
        return {
            "success": False,
            "message": "Start the experiment first, then say finish when you are done.",
        }

    if session.get("phase") == "quiz":
        return {
            "success": False,
            "message": "Complete the quiz on screen, then press Save answers.",
        }

    if session.get("phase") != "steps":
        return {
            "success": False,
            "message": "No experiment steps are running right now.",
        }

    session["current_step_index"] = session["total_steps"] - 1
    set_session(session)
    return advance_experiment_step(username)


def advance_experiment_step(username):
    session = session_for_user(username)
    if not session:
        return {
            "success": False,
            "message": "No active experiment to continue.",
        }

    if session.get("phase") == "preview":
        return {"success": False, "message": "Press Start experiment first."}

    if session.get("phase") == "quiz":
        return {
            "success": False,
            "message": "Complete the quiz below and press Save answers.",
        }

    idx = session["current_step_index"]
    if idx + 1 >= session["total_steps"]:
        if session.get("with_quiz"):
            return _start_quiz_phase(session, username)
        return _finish_without_quiz(session, username)

    session["current_step_index"] = idx + 1
    set_session(session)
    new_idx = session["current_step_index"]
    step = session["steps"][new_idx]
    _announce_step(username, session, step, new_idx + 1)
    save_log(
        f"{username} step {new_idx + 1}/{session['total_steps']}: {step['instruction'][:60]}",
        username,
    )
    return _steps_payload(session, step, new_idx + 1)


def submit_quiz_answers(username, answers):
    session = session_for_user(username)
    if not session or session.get("phase") != "quiz":
        return {
            "success": False,
            "message": "No quiz in progress.",
        }

    questions = session.get("quiz_full") or []
    if not questions:
        return {"success": False, "message": "Quiz data missing."}

    if not isinstance(answers, list) or len(answers) != len(questions):
        return {
            "success": False,
            "message": f"Please answer all {len(questions)} questions.",
        }

    if any(not _normalize_choice(a) for a in answers):
        return {
            "success": False,
            "message": "Please select an option for every question.",
        }

    scored = score_mcq_answers(questions, answers)
    title = session["title"]
    _persist_completed(session, username, grade=scored)
    cleanup_experiment_audio(username)
    clear_session()

    if scored["quiz_score"] >= 75:
        set_face("happy", 5)
    else:
        set_face("sad", 5)

    speak_response(
        f"Quiz complete. You scored {scored['quiz_score']} out of "
        f"{scored['max_quiz_score']}."
    )
    save_log(
        f"{username} quiz: {scored['correct_count']}/{scored['total_questions']} "
        f"({scored['quiz_score']}/100) on {title}",
        username,
    )

    lines = [
        f"Quiz results — {title}",
        f"Score: {scored['quiz_score']}/{scored['max_quiz_score']} "
        f"({scored['correct_count']}/{scored['total_questions']} correct)",
        "",
    ]
    for i, r in enumerate(scored["quiz_results"], start=1):
        mark = "✓" if r["correct"] else "✗"
        lines.append(f"{mark} Q{i}: Your answer {r['your_answer']} — Correct {r['correct_answer']}")
        if r.get("explanation"):
            lines.append(f"   {r['explanation']}")
        lines.append("")

    return {
        "success": True,
        "phase": "finished",
        "quiz_completed": True,
        "title": title,
        "quiz_score": scored["quiz_score"],
        "max_quiz_score": scored["max_quiz_score"],
        "correct_count": scored["correct_count"],
        "total_questions": scored["total_questions"],
        "quiz_results": scored["quiz_results"],
        "message": "\n".join(lines).strip(),
    }


def cancel_experiment(username):
    session = session_for_user(username)
    if not session:
        return {"success": False, "message": "No active experiment to cancel."}

    title = session["title"]
    cleanup_experiment_audio(username)
    clear_session()
    speak_response("Experiment cancelled.")
    update_oled_display("Experiment cancelled")
    save_log(f"{username} cancelled experiment: {title}", username)
    return {"success": True, "message": f"Cancelled experiment: {title}"}
