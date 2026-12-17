import os
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path


FREE_DAILY_LIMIT = 7
REVIEW_INTERVALS = (3, 7, 30)


def data_directory():
    if os.name == "nt":
        root = os.environ.get("APPDATA")
        base = Path(root) if root else Path.home() / "AppData" / "Roaming"
    elif sys_platform_is_macos():
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    directory = base / "AkilliHataDefteri"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def sys_platform_is_macos():
    import sys

    return sys.platform == "darwin"


class Database:
    def __init__(self, path=None):
        self.path = str(path or data_directory() / "mistakes.sqlite3")
        self.initialize()

    def connect(self):
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def initialize(self):
        with self.connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS questions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    question_text TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    solution TEXT NOT NULL,
                    practice_question TEXT NOT NULL,
                    practice_answer TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    grade TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    next_review_at TEXT NOT NULL,
                    review_stage INTEGER NOT NULL DEFAULT 0,
                    last_review_correct INTEGER
                );
                CREATE TABLE IF NOT EXISTS daily_usage (
                    usage_date TEXT PRIMARY KEY,
                    count INTEGER NOT NULL DEFAULT 0
                );
                """
            )

    def add_question(self, result, question_text, subject, grade):
        now = datetime.now()
        due = now + timedelta(days=REVIEW_INTERVALS[0])
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO questions (
                    question_text, topic, summary, solution, practice_question,
                    practice_answer, subject, grade, created_at, next_review_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    question_text,
                    result["topic"],
                    result["summary"],
                    result["solution"],
                    result["practice_question"],
                    result["practice_answer"],
                    subject,
                    grade,
                    now.isoformat(timespec="seconds"),
                    due.isoformat(timespec="seconds"),
                ),
            )
            return cursor.lastrowid

    def list_questions(self):
        with self.connect() as connection:
            return connection.execute(
                "SELECT * FROM questions ORDER BY created_at DESC"
            ).fetchall()

    def due_questions(self):
        with self.connect() as connection:
            return connection.execute(
                "SELECT * FROM questions WHERE next_review_at <= ? "
                "ORDER BY next_review_at ASC",
                (datetime.now().isoformat(timespec="seconds"),),
            ).fetchall()

    def record_review(self, question_id, correct):
        with self.connect() as connection:
            row = connection.execute(
                "SELECT review_stage FROM questions WHERE id = ?", (question_id,)
            ).fetchone()
            if row is None:
                raise ValueError("Tekrar kaydı bulunamadı.")
            stage = min(row["review_stage"] + 1, len(REVIEW_INTERVALS) - 1)
            if not correct:
                stage = 0
            due = datetime.now() + timedelta(days=REVIEW_INTERVALS[stage])
            connection.execute(
                "UPDATE questions SET review_stage = ?, last_review_correct = ?, "
                "next_review_at = ? WHERE id = ?",
                (stage, int(correct), due.isoformat(timespec="seconds"), question_id),
            )

    def daily_count(self, on_date=None):
        key = (on_date or date.today()).isoformat()
        with self.connect() as connection:
            row = connection.execute(
                "SELECT count FROM daily_usage WHERE usage_date = ?", (key,)
            ).fetchone()
            return row["count"] if row else 0

    def record_analysis(self, on_date=None):
        key = (on_date or date.today()).isoformat()
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO daily_usage (usage_date, count) VALUES (?, 1) "
                "ON CONFLICT(usage_date) DO UPDATE SET count = count + 1",
                (key,),
            )
