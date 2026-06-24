# User experiments, grades, notes (Firestore + local fallback)

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

FALLBACK_DIR = Path(__file__).parent.parent / "helix_user_data"


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _user_key(uid, email):
    if uid:
        return uid
    safe = (email or "unknown").replace("@", "_at_").replace(".", "_")
    return f"legacy_{safe}"


def _fallback_path(user_key, kind):
    FALLBACK_DIR.mkdir(parents=True, exist_ok=True)
    return FALLBACK_DIR / f"{user_key}_{kind}.json"


def _fallback_read(user_key, kind):
    path = _fallback_path(user_key, kind)
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []


def _fallback_write_all(user_key, kind, items):
    _fallback_path(user_key, kind).write_text(
        json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _fallback_append(user_key, kind, doc):
    items = _fallback_read(user_key, kind)
    items.insert(0, doc)
    _fallback_write_all(user_key, kind, items)


def _get_firestore():
    from services.firebase_app import init_firebase_admin

    if not init_firebase_admin():
        return None
    from firebase_admin import firestore

    return firestore.client()


def _serialize_step(step):
    return {
        "step": step.get("step"),
        "instruction": step.get("instruction", ""),
        "line": step.get("line", ""),
        "safety": step.get("safety", ""),
    }


def _materials_for_store(materials):
    from services.volume_scale import materials_as_texts

    return materials_as_texts(materials)


def save_completed_experiment(uid, email, session, *, grade=None):
    user_key = _user_key(uid, email)
    doc_id = str(uuid.uuid4())
    completed_at = _now_iso()
    record = {
        "id": doc_id,
        "uid": uid,
        "email": email,
        "title": session.get("title") or session.get("name", "Experiment"),
        "name": session.get("name", ""),
        "overview": session.get("overview", ""),
        "materials": _materials_for_store(session.get("materials") or []),
        "steps": [_serialize_step(s) for s in (session.get("steps") or [])],
        "total_steps": session.get("total_steps", 0),
        "with_quiz": bool(session.get("with_quiz")),
        "estimated_minutes": session.get("estimated_minutes"),
        "completed_at": completed_at,
        "status": "completed",
    }
    if grade:
        record["grade"] = {
            "quiz_score": grade.get("quiz_score"),
            "max_quiz_score": grade.get("max_quiz_score", 100),
            "correct_count": grade.get("correct_count"),
            "total_questions": grade.get("total_questions"),
            "quiz_results": grade.get("quiz_results") or [],
        }
    db = _get_firestore()
    if db is not None:
        try:
            db.collection("users").document(user_key).collection("experiments").document(
                doc_id
            ).set(record)
            return doc_id
        except Exception as e:
            print(f"[HELIX] Firestore save experiment failed: {e}")
    _fallback_append(user_key, "experiments", record)
    return doc_id


def save_note(uid, email, body, title=None):
    user_key = _user_key(uid, email)
    doc_id = str(uuid.uuid4())
    created = _now_iso()
    record = {
        "id": doc_id,
        "uid": uid,
        "email": email,
        "title": (title or "").strip() or f"Note {created[:10]}",
        "body": (body or "").strip(),
        "created_at": created,
        "updated_at": created,
    }
    db = _get_firestore()
    if db is not None:
        try:
            db.collection("users").document(user_key).collection("notes").document(
                doc_id
            ).set(record)
            return record
        except Exception as e:
            print(f"[HELIX] Firestore save note failed: {e}")
    _fallback_append(user_key, "notes", record)
    return record


def _experiment_summary(d):
    grade = d.get("grade") or {}
    return {
        "id": d.get("id"),
        "title": d.get("title"),
        "completed_at": d.get("completed_at"),
        "total_steps": d.get("total_steps", 0),
        "with_quiz": d.get("with_quiz", False),
        "has_grade": bool(grade),
        "quiz_score": grade.get("quiz_score"),
        "max_quiz_score": grade.get("max_quiz_score", 100),
        "correct_count": grade.get("correct_count"),
        "total_questions": grade.get("total_questions"),
    }


def list_experiments(uid, email, limit=50):
    user_key = _user_key(uid, email)
    db = _get_firestore()
    if db is not None:
        try:
            items = []
            for s in (
                db.collection("users")
                .document(user_key)
                .collection("experiments")
                .limit(limit)
                .stream()
            ):
                d = s.to_dict()
                d["id"] = s.id
                items.append(_experiment_summary(d))
            items.sort(key=lambda x: x.get("completed_at") or "", reverse=True)
            return items
        except Exception as e:
            print(f"[HELIX] Firestore list experiments failed: {e}")
    return [_experiment_summary(d) for d in _fallback_read(user_key, "experiments")[:limit]]


def get_experiment(uid, email, doc_id):
    user_key = _user_key(uid, email)
    db = _get_firestore()
    if db is not None:
        try:
            snap = (
                db.collection("users")
                .document(user_key)
                .collection("experiments")
                .document(doc_id)
                .get()
            )
            if snap.exists:
                d = snap.to_dict()
                d["id"] = snap.id
                return d
        except Exception as e:
            print(f"[HELIX] Firestore get experiment failed: {e}")
    for d in _fallback_read(user_key, "experiments"):
        if d.get("id") == doc_id:
            return d
    return None


def list_grades(uid, email, limit=50):
    return [
        {
            "id": e["id"],
            "experiment_id": e["id"],
            "title": e["title"],
            "quiz_score": e.get("quiz_score"),
            "max_quiz_score": e.get("max_quiz_score", 100),
            "correct_count": e.get("correct_count"),
            "total_questions": e.get("total_questions"),
            "completed_at": e.get("completed_at"),
        }
        for e in list_experiments(uid, email, limit=limit)
        if e.get("has_grade")
    ]


def get_grade_detail(uid, email, doc_id):
    exp = get_experiment(uid, email, doc_id)
    if not exp or not exp.get("grade"):
        return None
    return {"id": exp["id"], "title": exp.get("title"), "completed_at": exp.get("completed_at"), **exp["grade"]}


def list_notes(uid, email, limit=50):
    user_key = _user_key(uid, email)
    db = _get_firestore()
    if db is not None:
        try:
            notes = [{**s.to_dict(), "id": s.id} for s in db.collection("users").document(user_key).collection("notes").limit(limit).stream()]
            notes.sort(key=lambda x: x.get("created_at") or "", reverse=True)
            return notes
        except Exception as e:
            print(f"[HELIX] Firestore list notes failed: {e}")
    return _fallback_read(user_key, "notes")[:limit]


def get_note(uid, email, doc_id):
    user_key = _user_key(uid, email)
    db = _get_firestore()
    if db is not None:
        try:
            snap = db.collection("users").document(user_key).collection("notes").document(doc_id).get()
            if snap.exists:
                d = snap.to_dict()
                d["id"] = snap.id
                return d
        except Exception as e:
            print(f"[HELIX] Firestore get note failed: {e}")
    for d in _fallback_read(user_key, "notes"):
        if d.get("id") == doc_id:
            return d
    return None
