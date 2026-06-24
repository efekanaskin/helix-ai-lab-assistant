# services/experiment_session.py
#
# In-memory experiment state for the active HELIX device session.
# One guided experiment at a time per backend process.

_session = None


def get_session():
    return _session


def clear_session():
    global _session
    _session = None


def set_session(session):
    global _session
    _session = session


def session_for_user(username):
    if not _session:
        return None
    if _session.get("user") != username:
        return None
    return _session
