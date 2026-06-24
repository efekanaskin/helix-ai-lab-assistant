import sqlite3
from datetime import datetime
from pathlib import Path

# =====================================================
# DATABASE FILE
# =====================================================

DB_FILE = Path(__file__).parent.parent / "helix.db"


def _get_connection():
    """
    Opens a connection to the SQLite database.
    Creates the logs table if it doesn't exist yet.
    """
    conn = sqlite3.connect(DB_FILE)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS logs (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            user      TEXT NOT NULL,
            data      TEXT NOT NULL
        )
    """)

    conn.commit()
    return conn


# =====================================================
# SAVE LOG
# =====================================================

def save_log(data, user="System"):
    """
    Saves a HELIX event into the SQLite database.
    """
    try:
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        conn = _get_connection()
        conn.execute(
            "INSERT INTO logs (timestamp, user, data) VALUES (?, ?, ?)",
            (timestamp, user, data)
        )
        conn.commit()
        conn.close()

        return f"Log saved - User: {user} | Data: {data}"

    except Exception as e:
        return f"Log Error: {str(e)}"


# =====================================================
# GET LOGS
# =====================================================

def get_all_logs():
    """
    Returns all logs from the database as a list of dicts.
    """
    try:
        conn = _get_connection()
        cursor = conn.execute(
            "SELECT id, timestamp, user, data FROM logs ORDER BY id DESC"
        )
        rows = cursor.fetchall()
        conn.close()

        return [
            {
                "id": row[0],
                "timestamp": row[1],
                "user": row[2],
                "data": row[3]
            }
            for row in rows
        ]

    except Exception as e:
        return []


def get_logs_by_user(username):
    """
    Returns all logs for a specific user.
    """
    try:
        conn = _get_connection()
        cursor = conn.execute(
            "SELECT id, timestamp, user, data FROM logs WHERE user = ? ORDER BY id DESC",
            (username,)
        )
        rows = cursor.fetchall()
        conn.close()

        return [
            {
                "id": row[0],
                "timestamp": row[1],
                "user": row[2],
                "data": row[3]
            }
            for row in rows
        ]

    except Exception as e:
        return []


def get_logs_by_type(keyword):
    """
    Returns all logs that contain a keyword.
    Example: get_logs_by_type('quiz') returns all quiz events.
    """
    try:
        conn = _get_connection()
        cursor = conn.execute(
            "SELECT id, timestamp, user, data FROM logs WHERE data LIKE ? ORDER BY id DESC",
            (f"%{keyword}%",)
        )
        rows = cursor.fetchall()
        conn.close()

        return [
            {
                "id": row[0],
                "timestamp": row[1],
                "user": row[2],
                "data": row[3]
            }
            for row in rows
        ]

    except Exception as e:
        return []
