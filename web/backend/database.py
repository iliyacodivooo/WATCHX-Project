"""
Database module for Dental Periodontics Exam & Proctoring System.
Supports PostgreSQL (Docker default) with optional SQLite fallback.
"""

import hashlib
import hmac
import os
import sqlite3

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:
    psycopg = None
    dict_row = None


def _load_dotenv():
    """Load key=value pairs from project .env without overriding existing process env vars."""
    env_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".env"))
    if not os.path.exists(env_path):
        return
    try:
        with open(env_path, "r", encoding="utf-8-sig") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                if key:
                    os.environ.setdefault(key, val)
    except OSError:
        pass


_load_dotenv()

DB_FILE = os.path.join(os.path.dirname(__file__), "perio_exam.db")
UPLOADS_DIR = os.path.join(os.path.dirname(__file__), "uploads")
os.makedirs(UPLOADS_DIR, exist_ok=True)

DEFAULT_PG_URL = "postgresql://perio_user:perio_pass_2026@127.0.0.1:5432/perio_exam"
DATABASE_URL = os.environ.get("DATABASE_URL", DEFAULT_PG_URL)
USE_SQLITE = os.environ.get("USE_SQLITE", "0") == "1" or DATABASE_URL.startswith("sqlite")
PBKDF2_ITERATIONS = 260_000

if psycopg is not None:
    IntegrityError = (sqlite3.IntegrityError, psycopg.IntegrityError)
else:
    IntegrityError = (sqlite3.IntegrityError,)


def _convert_qmarks_to_percent_s(sql: str) -> str:
    """Convert SQLite '?' parameter placeholders to PostgreSQL '%s' outside quoted strings."""
    out = []
    in_single = False
    i = 0
    length = len(sql)
    while i < length:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_single and i + 1 < length and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_single = not in_single
        elif ch == "?" and not in_single:
            out.append("%s")
        elif ch == "%" and not in_single:
            out.append("%%")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


class PostgresCursorWrapper:
    """Cursor wrapper providing SQLite-like '?' placeholders and lastrowid on PostgreSQL."""

    def __init__(self, cursor):
        self._cur = cursor
        self.lastrowid = None

    def execute(self, sql: str, params=()):
        pg_sql = _convert_qmarks_to_percent_s(sql)
        stripped = pg_sql.strip()
        upper = stripped.upper()
        needs_returning = upper.startswith("INSERT") and "RETURNING" not in upper

        if needs_returning:
            if stripped.endswith(";"):
                stripped = stripped[:-1]
            pg_sql = f"{stripped} RETURNING id"

        self._cur.execute(pg_sql, tuple(params) if params is not None else ())
        if needs_returning:
            row = self._cur.fetchone()
            self.lastrowid = row["id"] if row and "id" in row else None
        else:
            self.lastrowid = None
        return self

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    def close(self):
        self._cur.close()

    @property
    def rowcount(self):
        return self._cur.rowcount

    @property
    def description(self):
        return self._cur.description

    def __iter__(self):
        return iter(self._cur)


class PostgresConnectionWrapper:
    """Connection wrapper matching the sqlite3 connection interface used by the app."""

    def __init__(self, conn):
        self._conn = conn

    def cursor(self):
        return PostgresCursorWrapper(self._conn.cursor())

    def execute(self, sql: str, params=()):
        cur = self.cursor()
        cur.execute(sql, params)
        return cur

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


def is_postgres() -> bool:
    """Return True when the active backend is PostgreSQL."""
    return not USE_SQLITE


def get_db():
    """Get a database connection with dict-like row access and foreign keys enabled."""
    if USE_SQLITE:
        conn = sqlite3.connect(DB_FILE, check_same_thread=False, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        return conn

    if psycopg is None:
        raise RuntimeError("psycopg is not installed. Install with: pip install psycopg[binary]")

    pg_conn = psycopg.connect(DATABASE_URL, row_factory=dict_row)
    return PostgresConnectionWrapper(pg_conn)


def _legacy_sha256_hash(password: str) -> str:
    """Compute legacy fixed-salt SHA-256 hash for backwards-compatible verification."""
    salt = os.environ.get("PASSWORD_SALT", "dental_perio_salt_2026")
    return hashlib.sha256((password + salt).encode("utf-8")).hexdigest()


def hash_password(password: str) -> str:
    """Hash password using PBKDF2-HMAC-SHA256 with a unique random per-user salt."""
    salt = os.urandom(16)
    derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${derived.hex()}"


def verify_password(password: str, stored_hash: str) -> tuple:
    """Verify password against stored hash; returns (is_valid, needs_rehash)."""
    if not stored_hash:
        return False, False

    if stored_hash.startswith("pbkdf2_sha256$"):
        try:
            _, iter_str, salt_hex, expected_hex = stored_hash.split("$", 3)
            iterations = int(iter_str)
            salt = bytes.fromhex(salt_hex)
            expected = bytes.fromhex(expected_hex)
            actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
            is_valid = hmac.compare_digest(actual, expected)
            return is_valid, (is_valid and iterations < PBKDF2_ITERATIONS)
        except Exception:
            return False, False

    legacy_actual = _legacy_sha256_hash(password)
    is_valid = hmac.compare_digest(legacy_actual, stored_hash)
    return is_valid, is_valid


def _ensure_columns(cursor, table: str, columns: list):
    """Safely add new columns to existing tables across PostgreSQL and SQLite."""
    if is_postgres():
        for col_name, col_def in columns:
            cursor.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col_name} {col_def}")
    else:
        cursor.execute(f"PRAGMA table_info({table})")
        existing = {row[1] if not isinstance(row, dict) else row["name"] for row in cursor.fetchall()}
        for col_name, col_def in columns:
            if col_name not in existing:
                cursor.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")


def init_db(seed: bool = True):
    """Initialize database tables and optionally seed initial demo data."""
    conn = get_db()
    cursor = conn.cursor()

    pk = "SERIAL PRIMARY KEY" if is_postgres() else "INTEGER PRIMARY KEY AUTOINCREMENT"
    real_type = "DOUBLE PRECISION" if is_postgres() else "REAL"

    # 1. Users Table (Admin, Professor, Student)
    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS users (
        id {pk},
        national_id TEXT UNIQUE NOT NULL,
        student_code TEXT UNIQUE,
        employee_code TEXT UNIQUE,
        email TEXT UNIQUE NOT NULL,
        phone_number TEXT,
        password_hash TEXT NOT NULL,
        full_name TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('ADMIN', 'PROFESSOR', 'STUDENT')),
        department TEXT DEFAULT 'پریودانتیکس',
        academic_rank TEXT,
        is_active INTEGER NOT NULL DEFAULT 1,
        last_login_at TIMESTAMP,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)

    # 2. Courses Table
    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS courses (
        id {pk},
        title TEXT NOT NULL,
        code TEXT UNIQUE NOT NULL,
        department TEXT NOT NULL,
        professor_id INTEGER,
        FOREIGN KEY(professor_id) REFERENCES users(id) ON DELETE SET NULL
    )
    """)

    # 3. Exams Table
    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS exams (
        id {pk},
        course_id INTEGER NOT NULL,
        professor_id INTEGER NOT NULL,
        title TEXT NOT NULL,
        description TEXT,
        duration_minutes INTEGER NOT NULL DEFAULT 30,
        total_marks {real_type} NOT NULL DEFAULT 20.0,
        pass_marks {real_type} NOT NULL DEFAULT 10.0,
        proctoring_enabled INTEGER DEFAULT 1,
        shuffle_questions INTEGER DEFAULT 1,
        is_published INTEGER DEFAULT 1,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(course_id) REFERENCES courses(id) ON DELETE CASCADE,
        FOREIGN KEY(professor_id) REFERENCES users(id) ON DELETE CASCADE
    )
    """)

    # 4. Questions Table
    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS questions (
        id {pk},
        exam_id INTEGER NOT NULL,
        question_text TEXT NOT NULL,
        question_type TEXT NOT NULL DEFAULT 'MCQ' CHECK(question_type IN ('MCQ', 'DESCRIPTIVE')),
        image_url TEXT,
        points {real_type} NOT NULL DEFAULT 4.0,
        order_index INTEGER DEFAULT 0,
        FOREIGN KEY(exam_id) REFERENCES exams(id) ON DELETE CASCADE
    )
    """)

    # 5. Question Choices (for MCQ)
    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS question_choices (
        id {pk},
        question_id INTEGER NOT NULL,
        choice_text TEXT NOT NULL,
        is_correct INTEGER NOT NULL DEFAULT 0,
        order_index INTEGER DEFAULT 0,
        FOREIGN KEY(question_id) REFERENCES questions(id) ON DELETE CASCADE
    )
    """)

    # 6. Exam Attempts (Student test session)
    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS exam_attempts (
        id {pk},
        exam_id INTEGER NOT NULL,
        student_id INTEGER NOT NULL,
        started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        submitted_at TIMESTAMP,
        final_score {real_type} DEFAULT 0.0,
        status TEXT NOT NULL DEFAULT 'IN_PROGRESS' CHECK(status IN ('IN_PROGRESS', 'SUBMITTED', 'TERMINATED')),
        total_violations_count INTEGER DEFAULT 0,
        total_violation_time_sec {real_type} DEFAULT 0.0,
        cheating_risk_level TEXT DEFAULT 'LOW' CHECK(cheating_risk_level IN ('LOW', 'MEDIUM', 'HIGH')),
        client_ip TEXT,
        user_agent TEXT,
        last_proctor_status TEXT DEFAULT 'OFFLINE',
        last_violation_type TEXT,
        last_yaw {real_type} DEFAULT 0.0,
        last_pitch {real_type} DEFAULT 0.0,
        last_gaze_delta {real_type} DEFAULT 0.0,
        last_mouth_delta {real_type} DEFAULT 0.0,
        last_seen_at TIMESTAMP,
        FOREIGN KEY(exam_id) REFERENCES exams(id) ON DELETE CASCADE,
        FOREIGN KEY(student_id) REFERENCES users(id) ON DELETE CASCADE
    )
    """)

    # 7. Student Answers
    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS student_answers (
        id {pk},
        attempt_id INTEGER NOT NULL,
        question_id INTEGER NOT NULL,
        selected_choice_id INTEGER,
        descriptive_text TEXT,
        points_awarded {real_type} DEFAULT 0.0,
        FOREIGN KEY(attempt_id) REFERENCES exam_attempts(id) ON DELETE CASCADE,
        FOREIGN KEY(question_id) REFERENCES questions(id) ON DELETE CASCADE,
        FOREIGN KEY(selected_choice_id) REFERENCES question_choices(id) ON DELETE SET NULL
    )
    """)

    # 8. Proctoring Events
    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS proctoring_events (
        id {pk},
        attempt_id INTEGER NOT NULL,
        event_type TEXT NOT NULL, -- 'HEAD_TURN', 'PITCH_DOWN', 'MOUTH_OPEN', 'GAZE_OFF', 'TAB_SWITCH', 'FULLSCREEN_EXIT'
        severity TEXT DEFAULT 'WARNING',
        duration_sec {real_type} DEFAULT 0.0,
        snapshot_filename TEXT,
        net_yaw {real_type} DEFAULT 0.0,
        net_pitch {real_type} DEFAULT 0.0,
        gaze_delta {real_type} DEFAULT 0.0,
        mouth_delta {real_type} DEFAULT 0.0,
        description TEXT,
        timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(attempt_id) REFERENCES exam_attempts(id) ON DELETE CASCADE
    )
    """)

    # 9. Proctoring Telemetry Logs (Full time-series & state transitions for all N concurrent students)
    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS proctor_telemetry_logs (
        id {pk},
        attempt_id INTEGER NOT NULL,
        exam_id INTEGER NOT NULL,
        student_id INTEGER NOT NULL,
        status TEXT NOT NULL,
        violation_type TEXT,
        face_detected INTEGER DEFAULT 1,
        net_yaw {real_type} DEFAULT 0.0,
        net_pitch {real_type} DEFAULT 0.0,
        mouth_delta {real_type} DEFAULT 0.0,
        gaze_delta {real_type} DEFAULT 0.0,
        total_violations_count INTEGER DEFAULT 0,
        total_violation_time_sec {real_type} DEFAULT 0.0,
        client_ip TEXT,
        recorded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(attempt_id) REFERENCES exam_attempts(id) ON DELETE CASCADE,
        FOREIGN KEY(exam_id) REFERENCES exams(id) ON DELETE CASCADE,
        FOREIGN KEY(student_id) REFERENCES users(id) ON DELETE CASCADE
    )
    """)

    cursor.execute("CREATE INDEX IF NOT EXISTS idx_telemetry_attempt_time ON proctor_telemetry_logs(attempt_id, recorded_at)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_telemetry_exam_time ON proctor_telemetry_logs(exam_id, recorded_at)")

    _ensure_columns(cursor, "users", [
        ("student_code", "TEXT"),
        ("employee_code", "TEXT"),
        ("phone_number", "TEXT"),
        ("academic_rank", "TEXT"),
        ("is_active", "INTEGER NOT NULL DEFAULT 1"),
        ("last_login_at", "TIMESTAMP"),
    ])
    cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_student_code ON users(student_code)")
    cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_employee_code ON users(employee_code)")

    _ensure_columns(cursor, "exam_attempts", [
        ("client_ip", "TEXT"),
        ("user_agent", "TEXT"),
        ("last_proctor_status", "TEXT DEFAULT 'OFFLINE'"),
        ("last_violation_type", "TEXT"),
        ("last_yaw", f"{real_type} DEFAULT 0.0"),
        ("last_pitch", f"{real_type} DEFAULT 0.0"),
        ("last_gaze_delta", f"{real_type} DEFAULT 0.0"),
        ("last_mouth_delta", f"{real_type} DEFAULT 0.0"),
        ("last_seen_at", "TIMESTAMP"),
    ])

    _ensure_columns(cursor, "proctoring_events", [
        ("net_yaw", f"{real_type} DEFAULT 0.0"),
        ("net_pitch", f"{real_type} DEFAULT 0.0"),
        ("gaze_delta", f"{real_type} DEFAULT 0.0"),
        ("mouth_delta", f"{real_type} DEFAULT 0.0"),
        ("description", "TEXT"),
    ])

    conn.commit()

    # Seed Default Users if empty
    if seed:
        cursor.execute("SELECT COUNT(*) as count FROM users")
        if cursor.fetchone()["count"] == 0:
            seed_data(conn)

    conn.close()


def seed_data(conn):
    """Seed sample data for periodontics department."""
    cursor = conn.cursor()

    admin_pwd = os.environ.get("SEED_ADMIN_PASSWORD", "admin123")
    prof_pwd = os.environ.get("SEED_PROF_PASSWORD", "perio123")
    stu_pwd = os.environ.get("SEED_STUDENT_PASSWORD", "student123")

    # 1. Admin
    cursor.execute("""
    INSERT INTO users (national_id, employee_code, email, phone_number, password_hash, full_name, role, department, academic_rank, is_active)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
    """, ("0010020030", "ADM-1001", "admin@dental.ac.ir", "09120000001", hash_password(admin_pwd), "مهندس رضایی", "ADMIN", "فناوری اطلاعات دانشکده", "مدیر ارشد سامانه"))

    # 2. Periodontics Professor
    cursor.execute("""
    INSERT INTO users (national_id, employee_code, email, phone_number, password_hash, full_name, role, department, academic_rank, is_active)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
    """, ("1002003001", "PRF-1001", "dr.perio@dental.ac.ir", "09120000002", hash_password(prof_pwd), "دکتر علیرضا میرزایی", "PROFESSOR", "بخش پریودانتیکس", "استادیار بخش پریودانتیکس"))
    prof_id = cursor.lastrowid

    # 3. Students
    cursor.execute("""
    INSERT INTO users (national_id, student_code, email, phone_number, password_hash, full_name, role, department, academic_rank, is_active)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
    """, ("4011234567", "4011234567", "sara.rad@dental.ac.ir", "09120000003", hash_password(stu_pwd), "سارا راد", "STUDENT", "پریودانتیکس", "دکتری حرفه‌ای دندانپزشکی - سال ۴"))

    cursor.execute("""
    INSERT INTO users (national_id, student_code, email, phone_number, password_hash, full_name, role, department, academic_rank, is_active)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
    """, ("4019876543", "4019876543", "ali.kamali@dental.ac.ir", "09120000004", hash_password(stu_pwd), "علی کمالی", "STUDENT", "پریودانتیکس", "دکتری حرفه‌ای دندانپزشکی - سال ۴"))

    # 4. Course: Periodontics Theory 1
    cursor.execute("""
    INSERT INTO courses (title, code, department, professor_id)
    VALUES (?, ?, ?, ?)
    """, ("پریودانتیکس نظری ۱", "PERIO-401", "بخش پریودانتیکس", prof_id))
    course_id = cursor.lastrowid

    # 5. Exam: Periodontal Diseases & Clinical Indices
    cursor.execute("""
    INSERT INTO exams (course_id, professor_id, title, description, duration_minutes, total_marks, pass_marks, proctoring_enabled, shuffle_questions, is_published)
    VALUES (?, ?, ?, ?, ?, ?, ?, 1, 1, 1)
    """, (
        course_id,
        prof_id,
        "آزمون میان‌ترم پریودانتیکس نظری: شاخص‌ها و بیماری‌های پریودنتال",
        "آزمون شامل ۵ سوال تستی چهارگزینه‌ای تخصصی پریودانتیکس. نظارت هوشمند وب‌کم فعال است.",
        20,
        20.0,
        10.0
    ))
    exam_id = cursor.lastrowid

    # 6. Sample 5 Specialized Periodontics Questions with Choices
    questions = [
        {
            "text": "شاخص اصلی کلینیکی برای افتراق ژنژیویت از پریودنتیت کدام است؟",
            "points": 4.0,
            "choices": [
                ("خونریزی هنگام پروب کردن (BOP)", 0),
                ("از دست رفتن اتصال بالینی (Clinical Attachment Loss - CAL)", 1),
                ("حجم و ادم لثه بین دندانی", 0),
                ("وجود ترشح چرکی (Suppuration)", 0)
            ]
        },
        {
            "text": "کدام میکروارگانیسم مهم‌ترین پاتوژن پریودنتال در مجموعه قرمز (Red Complex) ساکرانسکی محسوب می‌شود؟",
            "points": 4.0,
            "choices": [
                ("پورفیروموناس ژنژیوالیس (Porphyromonas gingivalis)", 1),
                ("استرپتوکوکوس میوتیس (Streptococcus mutans)", 0),
                ("اکتینومایسس ویسکوزوس (Actinomyces viscosus)", 0),
                ("لاکتوباسیلوس اسیدوفیلوس (Lactobacillus acidophilus)", 0)
            ]
        },
        {
            "text": "در طبقه‌بندی سال ۲۰۱۸ (AAP/EFP)، تعیین مرحله (Stage) پریودنتیت بر اساس چه معیاری انجام می‌شود؟",
            "points": 4.0,
            "choices": [
                ("سرعت پیشرفت بیماری در طول زمان (Grade)", 0),
                ("شدت و وسعت تخریب بافتی و از دست رفتن استخوان آلوئول", 1),
                ("وضعیت کنترل قند خون و سیگار کشیدن بیمار", 0),
                ("فقط تعداد دندان‌های پوسیده بیمار", 0)
            ]
        },
        {
            "text": "زاویه ایده‌آل لبه برنده قلم کورت گریسی (Gracey Currette) نسبت به سطح ریشه دندان در حین اسکیلینگ چند درجه است؟",
            "points": 4.0,
            "choices": [
                ("بین ۴۵ تا ۹۰ درجه (ایده‌آل حدود ۷۰ درجه)", 1),
                ("دقیقاً ۰ درجه موازی با سطح ریشه", 0),
                ("۱۲۰ درجه برای دسترسی به پاکت‌های عمیق", 0),
                ("۱۵ تا ۲۰ درجه زاویه باز", 0)
            ]
        },
        {
            "text": "کدام یافته رادیوگرافی اولین نشانه درگیری و تخلف پریودنتال در استخوان آلوئول است؟",
            "points": 4.0,
            "choices": [
                ("مات شدن یا محو شدن لامینا دورا (Loss of Lamina Dura) در قله استخوان کرست", 1),
                ("تحلیل ریشه دندان‌های قدامی", 0),
                ("هایپرسمانتوز در ناحیه اپیکال", 0),
                ("انکیلوز مفصل پریودنتال", 0)
            ]
        }
    ]

    for idx, q in enumerate(questions):
        cursor.execute("""
        INSERT INTO questions (exam_id, question_text, question_type, points, order_index)
        VALUES (?, ?, 'MCQ', ?, ?)
        """, (exam_id, q["text"], q["points"], idx + 1))
        q_id = cursor.lastrowid

        for c_idx, (choice_text, is_correct) in enumerate(q["choices"]):
            cursor.execute("""
            INSERT INTO question_choices (question_id, choice_text, is_correct, order_index)
            VALUES (?, ?, ?, ?)
            """, (q_id, choice_text, is_correct, c_idx + 1))

    conn.commit()
