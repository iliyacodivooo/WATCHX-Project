"""
Migrate existing SQLite data (perio_exam.db) into the Docker PostgreSQL database.
Creates tables if missing, copies all rows preserving IDs, and resets SERIAL sequences.
"""

import os
import sqlite3
from database import DB_FILE, get_db, init_db, is_postgres

TABLES_IN_ORDER = [
    ("users", ["id", "national_id", "email", "password_hash", "full_name", "role", "department", "created_at"]),
    ("courses", ["id", "title", "code", "department", "professor_id"]),
    ("exams", ["id", "course_id", "professor_id", "title", "description", "duration_minutes", "total_marks", "pass_marks", "proctoring_enabled", "shuffle_questions", "is_published", "created_at"]),
    ("questions", ["id", "exam_id", "question_text", "question_type", "image_url", "points", "order_index"]),
    ("question_choices", ["id", "question_id", "choice_text", "is_correct", "order_index"]),
    ("exam_attempts", ["id", "exam_id", "student_id", "started_at", "submitted_at", "final_score", "status", "total_violations_count", "total_violation_time_sec", "cheating_risk_level"]),
    ("student_answers", ["id", "attempt_id", "question_id", "selected_choice_id", "descriptive_text", "points_awarded"]),
    ("proctoring_events", ["id", "attempt_id", "event_type", "severity", "duration_sec", "snapshot_filename", "timestamp"]),
]


def migrate():
    if not is_postgres():
        raise RuntimeError("Active backend is not PostgreSQL. Ensure USE_SQLITE is not 1.")

    has_sqlite = os.path.exists(DB_FILE)
    init_db(seed=not has_sqlite)

    if not has_sqlite:
        print("No perio_exam.db found; PostgreSQL schema created and seeded with defaults.")
        return

    sq_conn = sqlite3.connect(DB_FILE)
    sq_conn.row_factory = sqlite3.Row
    pg_conn = get_db()
    pg_cur = pg_conn.cursor()

    try:
        for table, cols in TABLES_IN_ORDER:
            col_list = ", ".join(cols)
            placeholders = ", ".join(["?"] * len(cols))
            rows = sq_conn.execute(f"SELECT {col_list} FROM {table} ORDER BY id ASC").fetchall()

            inserted = 0
            for row in rows:
                values = tuple(row[c] for c in cols)
                pg_cur.execute(
                    f"INSERT INTO {table} ({col_list}) VALUES ({placeholders}) ON CONFLICT (id) DO NOTHING RETURNING id",
                    values,
                )
                if pg_cur.fetchone():
                    inserted += 1

            pg_cur.execute(
                f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), COALESCE((SELECT MAX(id) FROM {table}), 1), (SELECT COUNT(*) > 0 FROM {table}))"
            )
            print(f"Table {table}: source={len(rows)}, inserted={inserted}")

        pg_conn.commit()
        print("Migration from SQLite to Docker PostgreSQL completed successfully.")
    finally:
        sq_conn.close()
        pg_conn.close()


if __name__ == "__main__":
    migrate()
