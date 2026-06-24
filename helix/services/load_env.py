# Loads .env into process environment (before AI calls).
# Searches: helix/.env, project root .env (parent folder), then cwd.

from pathlib import Path

_ENV_LOADED = False


def _env_candidates():
    helix_dir = Path(__file__).resolve().parent.parent
    root_dir = helix_dir.parent
    cwd = Path.cwd()

    seen = set()
    for path in (
        helix_dir / ".env",
        root_dir / ".env",
        cwd / ".env",
        cwd / "helix" / ".env",
    ):
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            yield resolved


def _load_file_manual(env_file):
    import os

    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


def load_helix_env():
    global _ENV_LOADED
    if _ENV_LOADED:
        return

    env_file = None
    for candidate in _env_candidates():
        if candidate.is_file():
            env_file = candidate
            break

    if env_file is None:
        _ENV_LOADED = True
        return

    try:
        from dotenv import load_dotenv

        load_dotenv(env_file, override=False)
    except ImportError:
        _load_file_manual(env_file)

    _ENV_LOADED = True


def env_file_used():
    """Path to .env that was found, or None (for diagnostics)."""
    for candidate in _env_candidates():
        if candidate.is_file():
            return str(candidate)
    return None
