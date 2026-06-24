# services/firebase_app.py — Firebase Admin (token verification on Raspberry Pi / laptop)

import os
from pathlib import Path

_admin_initialized = False


def _credentials_path():
    path = os.environ.get("FIREBASE_CREDENTIALS_PATH", "").strip()
    if path and Path(path).is_file():
        return path
    root = Path(__file__).resolve().parent.parent.parent
    for candidate in (
        root / "connect-helix-firebase-adminsdk.json",
        root / "firebase-adminsdk.json",
        Path(__file__).resolve().parent.parent / "connect-helix-firebase-adminsdk.json",
    ):
        if candidate.is_file():
            return str(candidate)
    return None


def init_firebase_admin():
    global _admin_initialized
    if _admin_initialized:
        return True

    cred_path = _credentials_path()
    if not cred_path:
        return False

    import firebase_admin
    from firebase_admin import credentials

    if not firebase_admin._apps:
        firebase_admin.initialize_app(credentials.Certificate(cred_path))
    _admin_initialized = True
    return True


def verify_id_token(id_token):
    """
    Verifies Firebase Auth ID token from the browser.
    Returns {uid, email} or None if invalid.
    """
    if not id_token:
        return None

    if not init_firebase_admin():
        raise RuntimeError(
            "Firebase Admin is not configured. Set FIREBASE_CREDENTIALS_PATH in .env "
            "to your service account JSON file (Firebase Console → Project settings "
            "→ Service accounts → Generate new private key)."
        )

    from firebase_admin import auth

    try:
        decoded = auth.verify_id_token(id_token, check_revoked=False)
        email = (decoded.get("email") or "").strip()
        uid = decoded.get("uid") or ""
        if not uid or not email:
            return None
        return {"uid": uid, "email": email}
    except Exception:
        return None
