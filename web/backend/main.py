"""
Dental Periodontics Exam & AI Proctoring Web Server.
Built with FastAPI, WebSockets, and SQLite.
"""

from fastapi import FastAPI, Depends, HTTPException, WebSocket, WebSocketDisconnect, status, UploadFile, File, Form, Request, Response, Cookie, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any
import anyio
import os
import json
import base64
import time
import random
import re
import threading
import uuid
from collections import defaultdict
from datetime import datetime

from database import get_db, init_db, hash_password, verify_password, UPLOADS_DIR, IntegrityError, is_postgres
from auth import create_access_token, get_current_user, require_role, decode_token, get_user_by_token, fetch_user_profile_by_id, USER_PUBLIC_COLUMNS

app = FastAPI(title="Dental Periodontics Proctoring System", version="1.0.0")

# Restricted CORS origins configured via .env
_raw_origins = os.environ.get("ALLOWED_ORIGINS", "http://127.0.0.1:8000,http://localhost:8000")
ALLOWED_ORIGINS = [o.strip() for o in _raw_origins.split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.middleware("http")
async def security_and_cache_headers(request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' 'unsafe-eval' 'wasm-unsafe-eval' https://cdn.jsdelivr.net blob:; "
        "worker-src 'self' blob: https://cdn.jsdelivr.net; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com data:; "
        "img-src 'self' data: blob: https:; "
        "media-src 'self' blob:; "
        "connect-src 'self' ws: wss: https://cdn.jsdelivr.net data: blob:; "
        "object-src 'none'; "
        "base-uri 'self'; "
        "frame-ancestors 'none'"
    )
    path = request.url.path
    if path == "/" or path in ("/student", "/professor", "/admin") or path.endswith((".html", ".js", ".css")):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return response

# Initialize Database on startup
@app.on_event("startup")
def on_startup():
    init_db()


# ---------------------------------------------------------
# Proctoring DB Persistence Helpers & Live Hub
# ---------------------------------------------------------
def _compute_risk_level(v_count: int, v_time: float) -> str:
    if v_count >= 5 or v_time >= 15.0:
        return "HIGH"
    if v_count >= 2 or v_time >= 5.0:
        return "MEDIUM"
    return "LOW"


def _sync_attempt_violation_stats(conn, attempt_id: int) -> tuple:
    """Recalculate attempt violation totals and risk level from proctoring_events."""
    c = conn.cursor()
    c.execute(
        "SELECT COUNT(*) as cnt, COALESCE(SUM(duration_sec), 0) as total_dur FROM proctoring_events WHERE attempt_id = ?",
        (attempt_id,),
    )
    v_stat = c.fetchone()
    v_count = int(v_stat["cnt"] or 0)
    v_time = round(float(v_stat["total_dur"] or 0.0), 2)
    risk = _compute_risk_level(v_count, v_time)
    c.execute(
        """
        UPDATE exam_attempts
        SET total_violations_count = ?,
            total_violation_time_sec = ?,
            cheating_risk_level = ?
        WHERE id = ?
        """,
        (v_count, v_time, risk, attempt_id),
    )
    return v_count, v_time, risk


class ProctorHub:
    def __init__(self):
        # exam_id -> list of supervisor WebSockets
        self.professor_connections: Dict[int, List[WebSocket]] = {}
        # global supervisor connections: list of dicts {ws, role, user_id, owned_exam_ids}
        self.global_connections: List[dict] = []
        # attempt_id -> student WebSocket
        self.student_connections: Dict[int, WebSocket] = {}
        # attempt_id -> latest telemetry state
        self.live_telemetry: Dict[int, dict] = {}
        # DB write throttling caches per attempt_id
        self._last_state_write: Dict[int, tuple] = {}
        self._last_log_write: Dict[int, tuple] = {}

    async def connect_student(self, attempt_id: int, websocket: WebSocket):
        await websocket.accept()
        self.student_connections[attempt_id] = websocket

    def disconnect_student(self, attempt_id: int):
        self.student_connections.pop(attempt_id, None)
        self._last_state_write.pop(attempt_id, None)
        self._last_log_write.pop(attempt_id, None)

    async def connect_professor(self, exam_id: int, websocket: WebSocket):
        await websocket.accept()
        if exam_id not in self.professor_connections:
            self.professor_connections[exam_id] = []
        self.professor_connections[exam_id].append(websocket)
        # Send current cached state of all active students in this exam
        for tele in self.live_telemetry.values():
            if tele.get("exam_id") == exam_id:
                await websocket.send_json({"type": "STUDENT_TELEMETRY", "data": tele})

    def disconnect_professor(self, exam_id: int, websocket: WebSocket):
        if exam_id in self.professor_connections and websocket in self.professor_connections[exam_id]:
            self.professor_connections[exam_id].remove(websocket)

    async def connect_global_supervisor(self, websocket: WebSocket, role: str, user_id: int, owned_exam_ids: set):
        await websocket.accept()
        entry = {
            "ws": websocket,
            "role": role,
            "user_id": user_id,
            "owned_exam_ids": owned_exam_ids,
        }
        self.global_connections.append(entry)
        for tele in self.live_telemetry.values():
            if role == "ADMIN" or tele.get("exam_id") in owned_exam_ids:
                await websocket.send_json({"type": "STUDENT_TELEMETRY", "data": tele})
        return entry

    def disconnect_global_supervisor(self, entry: dict):
        if entry in self.global_connections:
            self.global_connections.remove(entry)

    def persist_telemetry(
        self,
        attempt_id: int,
        exam_id: int,
        student_id: int,
        data: dict,
        client_ip: Optional[str] = None,
        force_log: bool = False,
    ):
        """Persist live student status to exam_attempts and append time-series logs to proctor_telemetry_logs."""
        now_ts = time.time()
        status_val = str(data.get("status") or "SAFE")
        violation_type = data.get("violationType")
        face_detected = 1 if data.get("detected", True) else 0
        net_yaw = float(data.get("netYaw") or 0.0)
        net_pitch = float(data.get("netPitch") or 0.0)
        mouth_delta = float(data.get("mouthDelta") or 0.0)
        gaze_delta = float(data.get("gazeDelta") or 0.0)
        v_count = int(data.get("totalViolationsCount") or 0)
        v_time = float(data.get("totalViolationTimeSec") or 0.0)

        prev_state = self._last_state_write.get(attempt_id)
        should_update_attempt = (
            force_log
            or prev_state is None
            or prev_state[0] != (status_val, violation_type)
            or (now_ts - prev_state[1]) >= 2.0
        )

        prev_log = self._last_log_write.get(attempt_id)
        should_insert_log = (
            force_log
            or prev_log is None
            or prev_log[0] != (status_val, violation_type)
            or (now_ts - prev_log[1]) >= 5.0
        )

        if not should_update_attempt and not should_insert_log:
            return

        conn = get_db()
        try:
            c = conn.cursor()
            if should_update_attempt:
                c.execute(
                    """
                    UPDATE exam_attempts
                    SET last_proctor_status = ?,
                        last_violation_type = ?,
                        last_yaw = ?,
                        last_pitch = ?,
                        last_gaze_delta = ?,
                        last_mouth_delta = ?,
                        last_seen_at = CURRENT_TIMESTAMP,
                        client_ip = COALESCE(?, client_ip)
                    WHERE id = ?
                    """,
                    (status_val, violation_type, net_yaw, net_pitch, gaze_delta, mouth_delta, client_ip, attempt_id),
                )
                self._last_state_write[attempt_id] = ((status_val, violation_type), now_ts)

            if should_insert_log:
                c.execute(
                    """
                    INSERT INTO proctor_telemetry_logs (
                        attempt_id, exam_id, student_id, status, violation_type,
                        face_detected, net_yaw, net_pitch, mouth_delta, gaze_delta,
                        total_violations_count, total_violation_time_sec, client_ip
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        attempt_id, exam_id, student_id, status_val, violation_type,
                        face_detected, net_yaw, net_pitch, mouth_delta, gaze_delta,
                        v_count, v_time, client_ip,
                    ),
                )
                self._last_log_write[attempt_id] = ((status_val, violation_type), now_ts)

            conn.commit()
        finally:
            conn.close()

    async def _send_to_supervisors(self, exam_id: int, message: dict):
        if exam_id in self.professor_connections:
            closed = []
            for ws in self.professor_connections[exam_id]:
                try:
                    await ws.send_json(message)
                except Exception:
                    closed.append(ws)
            for ws in closed:
                self.disconnect_professor(exam_id, ws)

        closed_global = []
        for entry in self.global_connections:
            if entry["role"] == "ADMIN" or exam_id in entry["owned_exam_ids"]:
                try:
                    await entry["ws"].send_json(message)
                except Exception:
                    closed_global.append(entry)
        for entry in closed_global:
            self.disconnect_global_supervisor(entry)

    async def broadcast_student_telemetry(self, exam_id: int, telemetry_data: dict):
        att_id = telemetry_data.get("attempt_id")
        self.live_telemetry[att_id] = telemetry_data
        await self._send_to_supervisors(exam_id, {
            "type": "STUDENT_TELEMETRY",
            "data": telemetry_data,
        })

    async def broadcast_proctor_event(self, exam_id: int, event_data: dict):
        await self._send_to_supervisors(exam_id, {
            "type": "PROCTOR_EVENT",
            "data": event_data,
        })


hub = ProctorHub()


# ---------------------------------------------------------
# Request / Response Models
# ---------------------------------------------------------
class LoginRequest(BaseModel):
    national_id: Optional[str] = None
    identifier: Optional[str] = None
    password: str
    portal: Optional[str] = None  # 'STUDENT', 'PROFESSOR', 'ADMIN'


class RegisterRequest(BaseModel):
    full_name: str
    national_id: str
    email: str
    password: str
    role: str  # 'STUDENT' or 'PROFESSOR'
    student_code: Optional[str] = None
    employee_code: Optional[str] = None
    phone_number: Optional[str] = None
    department: Optional[str] = "پریودانتیکس"
    academic_rank: Optional[str] = None
    invite_code: Optional[str] = None


class ProfileUpdateRequest(BaseModel):
    full_name: Optional[str] = None
    email: Optional[str] = None
    phone_number: Optional[str] = None
    department: Optional[str] = None
    academic_rank: Optional[str] = None


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


class UserCreateRequest(BaseModel):
    national_id: str
    email: str
    password: str
    full_name: str
    role: str  # 'PROFESSOR' or 'STUDENT'
    department: Optional[str] = "پریودانتیکس"
    student_code: Optional[str] = None
    employee_code: Optional[str] = None
    phone_number: Optional[str] = None
    academic_rank: Optional[str] = None
    is_active: int = 1


class UserStatusUpdateRequest(BaseModel):
    is_active: int


class AdminResetPasswordRequest(BaseModel):
    new_password: str


class CourseCreateRequest(BaseModel):
    title: str
    code: str
    department: Optional[str] = "بخش پریودانتیکس"
    professor_id: Optional[int] = None

class QuestionChoiceCreate(BaseModel):
    choice_text: str
    is_correct: bool

class QuestionCreate(BaseModel):
    question_text: str
    question_type: str = "MCQ"
    points: float = 4.0
    image_url: Optional[str] = None
    choices: List[QuestionChoiceCreate]

class ExamCreateRequest(BaseModel):
    course_id: int
    title: str
    description: str
    duration_minutes: int = 30
    pass_marks: float = 10.0
    proctoring_enabled: bool = True
    shuffle_questions: bool = True
    questions: List[QuestionCreate]

class StudentAnswerSubmission(BaseModel):
    question_id: int
    selected_choice_id: Optional[int] = None
    descriptive_text: Optional[str] = None

class ExamSubmissionRequest(BaseModel):
    attempt_id: int
    answers: List[StudentAnswerSubmission]

class EventUpdateDuration(BaseModel):
    duration_sec: float


# ---------------------------------------------------------
# 1. Authentication Endpoints & Brute-Force Protection
# ---------------------------------------------------------
class LoginRateLimiter:
    """Sliding-window in-memory rate limiter for failed login attempts."""

    def __init__(self, window_sec: int = 300, max_per_account: int = 5, max_per_ip: int = 15):
        self.window_sec = window_sec
        self.max_per_account = max_per_account
        self.max_per_ip = max_per_ip
        self._account_failures: Dict[tuple, List[float]] = defaultdict(list)
        self._ip_failures: Dict[str, List[float]] = defaultdict(list)
        self._lock = threading.Lock()

    def _prune(self, timestamps: List[float], now: float) -> List[float]:
        cutoff = now - self.window_sec
        return [t for t in timestamps if t > cutoff]

    def check_allowed(self, client_ip: str, identifier: str):
        now = time.time()
        with self._lock:
            ip_list = self._prune(self._ip_failures[client_ip], now)
            self._ip_failures[client_ip] = ip_list
            acc_list = self._prune(self._account_failures[(client_ip, identifier)], now)
            self._account_failures[(client_ip, identifier)] = acc_list

            if len(ip_list) >= self.max_per_ip or len(acc_list) >= self.max_per_account:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="تعداد تلاش‌های ناموفق ورود بیش از حد مجاز است. لطفاً چند دقیقه دیگر مجدداً تلاش کنید.",
                )

    def record_failure(self, client_ip: str, identifier: str):
        now = time.time()
        with self._lock:
            self._ip_failures[client_ip].append(now)
            self._account_failures[(client_ip, identifier)].append(now)

    def clear_failures(self, client_ip: str, identifier: str):
        with self._lock:
            self._account_failures.pop((client_ip, identifier), None)


login_limiter = LoginRateLimiter()


PORTAL_ROLE_LABELS = {
    "STUDENT": "دانشجویان",
    "PROFESSOR": "اساتید و هیئت علمی",
    "ADMIN": "مدیریت سامانه",
}


def _issue_session_cookie(response: Optional[Response], request: Optional[Request], token: str):
    if response is None:
        return
    is_https = bool(
        request
        and (
            request.url.scheme == "https"
            or request.headers.get("x-forwarded-proto", "").lower() == "https"
        )
    )
    response.set_cookie(
        key="perio_token",
        value=token,
        path="/",
        httponly=True,
        samesite="lax",
        secure=is_https,
        max_age=24 * 3600,
    )


def _format_user_payload(row) -> dict:
    u = dict(row)
    return {
        "id": u["id"],
        "national_id": u["national_id"],
        "student_code": u.get("student_code"),
        "employee_code": u.get("employee_code"),
        "email": u["email"],
        "phone_number": u.get("phone_number"),
        "full_name": u["full_name"],
        "role": u["role"],
        "department": u.get("department"),
        "academic_rank": u.get("academic_rank"),
        "is_active": u.get("is_active", 1),
    }


@app.post("/api/auth/login")
def login(req: LoginRequest, request: Request = None, response: Response = None):
    identifier = (req.identifier or req.national_id or "").strip()
    if not identifier:
        raise HTTPException(status_code=400, detail="لطفاً کد ملی، شماره دانشجویی/استادی یا ایمیل خود را وارد کنید.")

    portal = req.portal.strip().upper() if req.portal else None
    if portal and portal not in PORTAL_ROLE_LABELS:
        raise HTTPException(status_code=400, detail="پرتال انتخاب‌شده معتبر نیست.")

    client_ip = request.client.host if request and request.client else None
    if client_ip:
        login_limiter.check_allowed(client_ip, identifier)

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
    SELECT id, national_id, student_code, employee_code, email, phone_number,
           password_hash, full_name, role, department, academic_rank, is_active
    FROM users
    WHERE national_id = ? OR LOWER(email) = LOWER(?) OR student_code = ? OR employee_code = ?
    LIMIT 1
    """, (identifier, identifier, identifier, identifier))
    user = cursor.fetchone()

    is_valid, needs_rehash = verify_password(req.password, user["password_hash"]) if user else (False, False)

    if not user or not is_valid:
        conn.close()
        if client_ip:
            login_limiter.record_failure(client_ip, identifier)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="شناسه کاربری یا رمز عبور اشتباه است."
        )

    if user["is_active"] == 0:
        conn.close()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="حساب کاربری شما غیرفعال یا در انتظار تأیید مدیر سامانه است."
        )

    if portal and user["role"] != portal:
        conn.close()
        expected_label = PORTAL_ROLE_LABELS.get(user["role"], user["role"])
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"این حساب کاربری متعلق به بخش «{expected_label}» است. لطفاً از پرتال {expected_label} وارد شوید."
        )

    if needs_rehash:
        cursor.execute("UPDATE users SET password_hash = ?, last_login_at = CURRENT_TIMESTAMP WHERE id = ?", (hash_password(req.password), user["id"]))
    else:
        cursor.execute("UPDATE users SET last_login_at = CURRENT_TIMESTAMP WHERE id = ?", (user["id"],))
    conn.commit()
    conn.close()

    if client_ip:
        login_limiter.clear_failures(client_ip, identifier)

    token = create_access_token({"user_id": user["id"], "role": user["role"]})
    _issue_session_cookie(response, request, token)

    return {
        "access_token": token,
        "user": _format_user_payload(user),
    }


@app.post("/api/auth/register")
def register_user(req: RegisterRequest, request: Request = None, response: Response = None):
    role = req.role.strip().upper()
    if role not in ("STUDENT", "PROFESSOR"):
        raise HTTPException(status_code=403, detail="ثبت‌نام عمومی فقط برای نقش دانشجو یا استاد مجاز است.")

    full_name = req.full_name.strip()
    national_id = req.national_id.strip()
    email = req.email.strip().lower()
    phone_number = (req.phone_number or "").strip() or None
    department = (req.department or "پریودانتیکس").strip()
    academic_rank = (req.academic_rank or "").strip() or None
    student_code = (req.student_code or "").strip() or None
    employee_code = (req.employee_code or "").strip() or None

    if len(full_name) < 3:
        raise HTTPException(status_code=400, detail="نام و نام خانوادگی معتبر وارد نمایید.")
    if not national_id.isdigit() or len(national_id) < 5:
        raise HTTPException(status_code=400, detail="کد ملی باید عددی و معتبر باشد.")
    if "@" not in email or "." not in email:
        raise HTTPException(status_code=400, detail="نشانی ایمیل معتبر نیست.")
    if len(req.password) < 6:
        raise HTTPException(status_code=400, detail="رمز عبور باید حداقل ۶ کاراکتر باشد.")

    is_active = 1
    if role == "STUDENT":
        if not student_code:
            raise HTTPException(status_code=400, detail="شماره دانشجویی برای ثبت‌نام دانشجو الزامی است.")
        employee_code = None
        if not academic_rank:
            academic_rank = "دانشجوی دندانپزشکی"
    else:
        if not employee_code:
            raise HTTPException(status_code=400, detail="کد استادی / پرسنلی برای ثبت‌نام استاد الزامی است.")
        student_code = None
        if not academic_rank:
            academic_rank = "عضو هیئت علمی"
        faculty_code = os.environ.get("FACULTY_INVITE_CODE", "").strip()
        if faculty_code and (req.invite_code or "").strip() == faculty_code:
            is_active = 1
        else:
            is_active = 0

    conn = get_db()
    c = conn.cursor()
    try:
        c.execute("""
        INSERT INTO users (
            national_id, student_code, employee_code, email, phone_number,
            password_hash, full_name, role, department, academic_rank, is_active
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            national_id, student_code, employee_code, email, phone_number,
            hash_password(req.password), full_name, role, department, academic_rank, is_active,
        ))
        conn.commit()
        new_id = c.lastrowid
        c.execute(f"SELECT {USER_PUBLIC_COLUMNS} FROM users WHERE id = ?", (new_id,))
        created_user = dict(c.fetchone())
    except IntegrityError:
        conn.close()
        raise HTTPException(
            status_code=400,
            detail="کد ملی، ایمیل یا شماره دانشجویی/استادی واردشده قبلاً در سامانه ثبت شده است."
        )
    conn.close()

    if is_active == 0:
        return {
            "access_token": None,
            "pending_approval": True,
            "user": _format_user_payload(created_user),
            "message": "ثبت‌نام استاد با موفقیت ثبت شد. حساب شما پس از تأیید مدیر سامانه فعال خواهد شد.",
        }

    token = create_access_token({"user_id": new_id, "role": role})
    _issue_session_cookie(response, request, token)
    return {
        "access_token": token,
        "pending_approval": False,
        "user": _format_user_payload(created_user),
        "message": "ثبت‌نام با موفقیت انجام شد و به پرتال خود هدایت می‌شوید.",
    }


@app.post("/api/auth/logout")
def logout_endpoint(response: Response):
    response.delete_cookie(key="perio_token", path="/", samesite="lax")
    return {"message": "خروج با موفقیت انجام شد."}


@app.get("/api/auth/me")
def get_me(user: dict = Depends(get_current_user)):
    return user


@app.get("/api/auth/profile")
def get_my_profile(user: dict = Depends(get_current_user)):
    return user


@app.patch("/api/auth/profile")
def update_my_profile(req: ProfileUpdateRequest, user: dict = Depends(get_current_user)):
    conn = get_db()
    c = conn.cursor()
    full_name = req.full_name.strip() if req.full_name and req.full_name.strip() else user["full_name"]
    email = req.email.strip().lower() if req.email and req.email.strip() else user["email"]
    phone_number = req.phone_number.strip() if req.phone_number is not None else user.get("phone_number")
    department = req.department.strip() if req.department and req.department.strip() else user.get("department")
    academic_rank = req.academic_rank.strip() if req.academic_rank is not None else user.get("academic_rank")

    if "@" not in email or "." not in email:
        conn.close()
        raise HTTPException(status_code=400, detail="نشانی ایمیل معتبر نیست.")

    try:
        c.execute("""
        UPDATE users
        SET full_name = ?, email = ?, phone_number = ?, department = ?, academic_rank = ?
        WHERE id = ?
        """, (full_name, email, phone_number, department, academic_rank, user["id"]))
        conn.commit()
    except IntegrityError:
        conn.close()
        raise HTTPException(status_code=400, detail="این ایمیل قبلاً توسط کاربر دیگری ثبت شده است.")
    conn.close()

    updated = fetch_user_profile_by_id(user["id"])
    return {"message": "اطلاعات پروفایل با موفقیت به‌روزرسانی شد.", "user": updated}


@app.post("/api/auth/change-password")
def change_my_password(req: ChangePasswordRequest, user: dict = Depends(get_current_user)):
    if len(req.new_password) < 6:
        raise HTTPException(status_code=400, detail="رمز عبور جدید باید حداقل ۶ کاراکتر باشد.")

    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT password_hash FROM users WHERE id = ?", (user["id"],))
    row = c.fetchone()
    is_valid, _ = verify_password(req.current_password, row["password_hash"]) if row else (False, False)
    if not is_valid:
        conn.close()
        raise HTTPException(status_code=400, detail="رمز عبور فعلی اشتباه است.")

    c.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(req.new_password), user["id"]))
    conn.commit()
    conn.close()
    return {"message": "رمز عبور شما با موفقیت تغییر یافت."}


# ---------------------------------------------------------
# 2. Admin Endpoints
# ---------------------------------------------------------
@app.get("/api/admin/stats")
def get_admin_stats(user: dict = Depends(require_role(["ADMIN"]))):
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT COUNT(*) as cnt FROM users WHERE role = 'PROFESSOR'")
    prof_count = c.fetchone()["cnt"]
    c.execute("SELECT COUNT(*) as cnt FROM users WHERE role = 'PROFESSOR' AND is_active = 0")
    pending_prof_count = c.fetchone()["cnt"]
    c.execute("SELECT COUNT(*) as cnt FROM users WHERE role = 'STUDENT'")
    student_count = c.fetchone()["cnt"]
    c.execute("SELECT COUNT(*) as cnt FROM courses")
    course_count = c.fetchone()["cnt"]
    c.execute("SELECT COUNT(*) as cnt FROM exams")
    exam_count = c.fetchone()["cnt"]
    c.execute("SELECT COUNT(*) as cnt FROM exam_attempts")
    attempt_count = c.fetchone()["cnt"]
    c.execute("SELECT COUNT(*) as cnt FROM proctoring_events")
    violation_count = c.fetchone()["cnt"]
    conn.close()

    return {
        "professors": prof_count,
        "pending_professors": pending_prof_count,
        "students": student_count,
        "courses": course_count,
        "exams": exam_count,
        "attempts": attempt_count,
        "violations": violation_count
    }


@app.get("/api/admin/users")
def list_users(role: Optional[str] = None, user: dict = Depends(require_role(["ADMIN"]))):
    conn = get_db()
    c = conn.cursor()
    if role:
        c.execute(f"SELECT {USER_PUBLIC_COLUMNS} FROM users WHERE role = ? ORDER BY is_active ASC, id DESC", (role,))
    else:
        c.execute(f"SELECT {USER_PUBLIC_COLUMNS} FROM users ORDER BY is_active ASC, id DESC")
    users = [dict(row) for row in c.fetchall()]
    conn.close()
    return users


@app.post("/api/admin/users")
def create_user(req: UserCreateRequest, user: dict = Depends(require_role(["ADMIN"]))):
    role = req.role.strip().upper()
    if role not in ("PROFESSOR", "STUDENT"):
        raise HTTPException(status_code=400, detail="نقش کاربر فقط می‌تواند PROFESSOR یا STUDENT باشد.")

    student_code = (req.student_code or "").strip() or (req.national_id.strip() if role == "STUDENT" else None)
    employee_code = (req.employee_code or "").strip() or (f"PRF-{req.national_id.strip()}" if role == "PROFESSOR" else None)
    phone_number = (req.phone_number or "").strip() or None
    academic_rank = (req.academic_rank or "").strip() or None

    conn = get_db()
    c = conn.cursor()
    try:
        c.execute("""
        INSERT INTO users (
            national_id, student_code, employee_code, email, phone_number,
            password_hash, full_name, role, department, academic_rank, is_active
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            req.national_id.strip(), student_code, employee_code, req.email.strip().lower(),
            phone_number, hash_password(req.password), req.full_name.strip(), role,
            req.department, academic_rank, 1 if req.is_active else 0,
        ))
        conn.commit()
        new_id = c.lastrowid
        conn.close()
        return {"id": new_id, "message": "کاربر با موفقیت ایجاد شد."}
    except IntegrityError:
        conn.close()
        raise HTTPException(status_code=400, detail="کد ملی، ایمیل یا شماره دانشجویی/استادی از قبل در سامانه ثبت شده است.")


@app.patch("/api/admin/users/{target_user_id}/status")
def update_user_status(target_user_id: int, req: UserStatusUpdateRequest, user: dict = Depends(require_role(["ADMIN"]))):
    if target_user_id == user["id"] and req.is_active == 0:
        raise HTTPException(status_code=400, detail="مدیر نمی‌تواند حساب کاربری خود را غیرفعال کند.")

    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT id FROM users WHERE id = ?", (target_user_id,))
    if not c.fetchone():
        conn.close()
        raise HTTPException(status_code=404, detail="کاربر یافت نشد.")

    new_status = 1 if req.is_active else 0
    c.execute("UPDATE users SET is_active = ? WHERE id = ?", (new_status, target_user_id))
    conn.commit()
    conn.close()
    return {"message": "حساب کاربری فعال و تأیید شد." if new_status == 1 else "حساب کاربری غیرفعال شد.", "is_active": new_status}


@app.post("/api/admin/users/{target_user_id}/reset-password")
def admin_reset_user_password(target_user_id: int, req: AdminResetPasswordRequest, user: dict = Depends(require_role(["ADMIN"]))):
    if len(req.new_password) < 6:
        raise HTTPException(status_code=400, detail="رمز عبور جدید باید حداقل ۶ کاراکتر باشد.")

    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT id FROM users WHERE id = ?", (target_user_id,))
    if not c.fetchone():
        conn.close()
        raise HTTPException(status_code=404, detail="کاربر یافت نشد.")

    c.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(req.new_password), target_user_id))
    conn.commit()
    conn.close()
    return {"message": "رمز عبور کاربر با موفقیت بازنشانی شد."}


@app.get("/api/admin/exams")
def list_all_admin_exams(user: dict = Depends(require_role(["ADMIN"]))):
    conn = get_db()
    c = conn.cursor()
    c.execute("""
    SELECT e.id, e.title, e.description, e.duration_minutes, e.total_marks, e.pass_marks,
           e.proctoring_enabled, e.is_published, e.created_at,
           c.title as course_title, c.code as course_code,
           u.full_name as professor_name, u.employee_code as professor_code,
           (SELECT COUNT(*) FROM questions WHERE exam_id = e.id) as questions_count,
           (SELECT COUNT(*) FROM exam_attempts WHERE exam_id = e.id) as attempts_count
    FROM exams e
    JOIN courses c ON e.course_id = c.id
    JOIN users u ON e.professor_id = u.id
    ORDER BY e.id DESC
    """)
    exams = [dict(r) for r in c.fetchall()]
    conn.close()
    return exams


# ---------------------------------------------------------
# 3. Exam & Course Management Endpoints (Professor & Student)
# ---------------------------------------------------------
@app.get("/api/student/history")
def get_student_exam_history(user: dict = Depends(require_role(["STUDENT"]))):
    conn = get_db()
    c = conn.cursor()
    c.execute("""
    SELECT a.id as attempt_id, a.exam_id, a.started_at, a.submitted_at, a.final_score,
           a.status, a.total_violations_count, a.total_violation_time_sec, a.cheating_risk_level,
           e.title as exam_title, e.total_marks, e.pass_marks, e.duration_minutes,
           c.title as course_title, u.full_name as professor_name
    FROM exam_attempts a
    JOIN exams e ON a.exam_id = e.id
    JOIN courses c ON e.course_id = c.id
    JOIN users u ON e.professor_id = u.id
    WHERE a.student_id = ?
    ORDER BY a.started_at DESC
    """, (user["id"],))
    rows = [dict(r) for r in c.fetchall()]
    for r in rows:
        r["passed"] = (r["status"] == "SUBMITTED") and ((r["final_score"] or 0.0) >= (r["pass_marks"] or 0.0))
    conn.close()
    return rows


@app.get("/api/exams")
def list_exams(user: dict = Depends(get_current_user)):
    conn = get_db()
    c = conn.cursor()

    if user["role"] == "PROFESSOR":
        c.execute("""
        SELECT e.*, c.title as course_title,
               (SELECT COUNT(*) FROM questions WHERE exam_id = e.id) as questions_count,
               (SELECT COUNT(*) FROM exam_attempts WHERE exam_id = e.id) as attempts_count
        FROM exams e
        JOIN courses c ON e.course_id = c.id
        WHERE e.professor_id = ?
        ORDER BY e.id DESC
        """, (user["id"],))
    else:
        # For students and admin: show published exams
        c.execute("""
        SELECT e.id, e.title, e.description, e.duration_minutes, e.total_marks, e.pass_marks,
               e.proctoring_enabled, c.title as course_title, u.full_name as professor_name,
               (SELECT COUNT(*) FROM questions WHERE exam_id = e.id) as questions_count,
               (SELECT id FROM exam_attempts WHERE exam_id = e.id AND student_id = ? AND status = 'SUBMITTED' LIMIT 1) as submitted_attempt_id,
               (SELECT final_score FROM exam_attempts WHERE exam_id = e.id AND student_id = ? AND status = 'SUBMITTED' LIMIT 1) as my_score
        FROM exams e
        JOIN courses c ON e.course_id = c.id
        JOIN users u ON e.professor_id = u.id
        WHERE e.is_published = 1
        ORDER BY e.id DESC
        """, (user["id"], user["id"]))

    exams = [dict(row) for row in c.fetchall()]
    conn.close()
    return exams


@app.get("/api/courses")
def list_courses(user: dict = Depends(get_current_user)):
    conn = get_db()
    c = conn.cursor()
    c.execute("""
    SELECT c.*, u.full_name as professor_name,
           (SELECT COUNT(*) FROM exams WHERE course_id = c.id) as exams_count
    FROM courses c
    LEFT JOIN users u ON c.professor_id = u.id
    ORDER BY CASE WHEN c.professor_id = ? THEN 0 ELSE 1 END, c.id ASC
    """, (user["id"],))
    courses = [dict(row) for row in c.fetchall()]
    conn.close()
    return courses


@app.post("/api/courses")
def create_course(req: CourseCreateRequest, user: dict = Depends(require_role(["PROFESSOR", "ADMIN"]))):
    title = req.title.strip()
    code = req.code.strip().upper()
    department = (req.department or user.get("department") or "بخش پریودانتیکس").strip()
    if len(title) < 2 or len(code) < 2:
        raise HTTPException(status_code=400, detail="عنوان و کد درس معتبر وارد کنید.")

    prof_id = req.professor_id if (user["role"] == "ADMIN" and req.professor_id) else user["id"]

    conn = get_db()
    c = conn.cursor()
    try:
        c.execute("""
        INSERT INTO courses (title, code, department, professor_id)
        VALUES (?, ?, ?, ?)
        """, (title, code, department, prof_id))
        conn.commit()
        course_id = c.lastrowid
    except IntegrityError:
        conn.close()
        raise HTTPException(status_code=400, detail="کد درس تکراری است؛ لطفاً کد دیگری انتخاب کنید.")
    conn.close()
    return {"id": course_id, "message": "درس جدید با موفقیت ثبت شد."}


@app.post("/api/exams")
def create_exam(req: ExamCreateRequest, user: dict = Depends(require_role(["PROFESSOR", "ADMIN"]))):
    conn = get_db()
    c = conn.cursor()

    total_marks = sum(q.points for q in req.questions) if req.questions else 20.0

    c.execute("""
    INSERT INTO exams (course_id, professor_id, title, description, duration_minutes, total_marks, pass_marks, proctoring_enabled, shuffle_questions)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        req.course_id,
        user["id"],
        req.title.strip(),
        req.description.strip(),
        req.duration_minutes,
        total_marks,
        req.pass_marks,
        1 if req.proctoring_enabled else 0,
        1 if req.shuffle_questions else 0
    ))
    exam_id = c.lastrowid

    for q_idx, q in enumerate(req.questions):
        c.execute("""
        INSERT INTO questions (exam_id, question_text, question_type, points, image_url, order_index)
        VALUES (?, ?, ?, ?, ?, ?)
        """, (exam_id, q.question_text.strip(), q.question_type, q.points, q.image_url, q_idx + 1))
        question_id = c.lastrowid

        for c_idx, choice in enumerate(q.choices):
            c.execute("""
            INSERT INTO question_choices (question_id, choice_text, is_correct, order_index)
            VALUES (?, ?, ?, ?)
            """, (question_id, choice.choice_text.strip(), 1 if choice.is_correct else 0, c_idx + 1))

    conn.commit()
    conn.close()
    return {"exam_id": exam_id, "message": "آزمون با موفقیت ساخته شد."}


@app.get("/api/exams/{exam_id}")
def get_exam_details(exam_id: int, user: dict = Depends(get_current_user)):
    conn = get_db()
    c = conn.cursor()

    c.execute("""
    SELECT e.*, c.title as course_title, u.full_name as professor_name
    FROM exams e
    JOIN courses c ON e.course_id = c.id
    JOIN users u ON e.professor_id = u.id
    WHERE e.id = ?
    """, (exam_id,))
    exam = c.fetchone()
    if not exam:
        conn.close()
        raise HTTPException(status_code=404, detail="آزمون یافت نشد.")

    exam_dict = dict(exam)
    if user["role"] == "STUDENT":
        if exam_dict.get("is_published") != 1:
            conn.close()
            raise HTTPException(status_code=404, detail="آزمون یافت نشد یا منتشر نشده است.")
        c.execute(
            "SELECT id FROM exam_attempts WHERE exam_id = ? AND student_id = ? AND status = 'IN_PROGRESS' LIMIT 1",
            (exam_id, user["id"]),
        )
        if not c.fetchone():
            conn.close()
            raise HTTPException(status_code=403, detail="برای دریافت سوالات ابتدا باید آزمون را شروع کنید.")

    # Fetch questions
    c.execute("SELECT * FROM questions WHERE exam_id = ? ORDER BY order_index ASC", (exam_id,))
    questions = [dict(q) for q in c.fetchall()]

    for q in questions:
        c.execute("SELECT id, choice_text, order_index, is_correct FROM question_choices WHERE question_id = ? ORDER BY order_index ASC", (q["id"],))
        choices = [dict(ch) for ch in c.fetchall()]
        # Hide answer keys from student
        if user["role"] == "STUDENT":
            for ch in choices:
                del ch["is_correct"]
            if exam_dict.get("shuffle_questions") == 1:
                random.shuffle(choices)
        q["choices"] = choices

    if user["role"] == "STUDENT" and exam_dict.get("shuffle_questions") == 1:
        random.shuffle(questions)

    exam_dict["questions"] = questions
    conn.close()
    return exam_dict


@app.delete("/api/exams/{exam_id}")
def delete_exam(exam_id: int, user: dict = Depends(require_role(["PROFESSOR", "ADMIN"]))):
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT * FROM exams WHERE id = ?", (exam_id,))
    exam = c.fetchone()
    if not exam:
        conn.close()
        raise HTTPException(status_code=404, detail="آزمون یافت نشد.")

    if user["role"] == "PROFESSOR" and exam["professor_id"] != user["id"]:
        conn.close()
        raise HTTPException(status_code=403, detail="شما مجاز به حذف این آزمون نیستید.")

    c.execute("DELETE FROM exams WHERE id = ?", (exam_id,))
    conn.commit()
    conn.close()
    return {"message": "آزمون با موفقیت حذف گردید."}


MAX_UPLOAD_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB


def _detect_image_extension(data: bytes, allow_gif: bool = True) -> Optional[str]:
    """Verify real image file signature (magic bytes) and return canonical extension."""
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if allow_gif and data.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    return None


def _read_and_validate_image(upload_file: UploadFile, max_bytes: int = MAX_UPLOAD_IMAGE_BYTES, allow_gif: bool = True) -> tuple:
    """Read uploaded image safely up to max_bytes and validate magic bytes."""
    data = upload_file.file.read(max_bytes + 1)
    if not data:
        raise HTTPException(status_code=400, detail="فایل تصویر خالی است.")
    if len(data) > max_bytes:
        raise HTTPException(status_code=413, detail="حجم تصویر نباید بیشتر از ۵ مگابایت باشد.")

    verified_ext = _detect_image_extension(data, allow_gif=allow_gif)
    if not verified_ext:
        raise HTTPException(status_code=400, detail="محتوای فایل تصویر معتبر نیست (تنها JPG، PNG یا WEBP مجاز است).")
    return data, verified_ext


@app.post("/api/upload-image")
def upload_question_image(file: UploadFile = File(...), user: dict = Depends(require_role(["PROFESSOR", "ADMIN"]))):
    raw_bytes, verified_ext = _read_and_validate_image(file, allow_gif=True)
    filename = f"q_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}{verified_ext}"
    filepath = os.path.join(UPLOADS_DIR, filename)
    with open(filepath, "wb") as f:
        f.write(raw_bytes)

    return {"image_url": f"/uploads/{filename}"}


# ---------------------------------------------------------
# 4. Exam Taking & Real-Time Proctoring Session
# ---------------------------------------------------------
@app.post("/api/exams/{exam_id}/start")
def start_exam_attempt(
    exam_id: int,
    user: dict = Depends(require_role(["STUDENT"])),
    request: Request = None
):
    conn = get_db()
    c = conn.cursor()

    client_ip = request.client.host if request and request.client else None
    user_agent = request.headers.get("user-agent") if request else None

    # Verify exam exists and is published
    c.execute("SELECT id, duration_minutes, is_published FROM exams WHERE id = ?", (exam_id,))
    exam = c.fetchone()
    if not exam or exam["is_published"] != 1:
        conn.close()
        raise HTTPException(status_code=404, detail="آزمون یافت نشد یا منتشر نشده است.")

    total_seconds = int(exam["duration_minutes"]) * 60

    # Check existing attempt
    elapsed_expr = (
        "EXTRACT(EPOCH FROM (LOCALTIMESTAMP - started_at))"
        if is_postgres()
        else "(julianday('now') - julianday(started_at)) * 86400.0"
    )
    c.execute(f"""
    SELECT id, status, started_at, COALESCE({elapsed_expr}, 0) as elapsed_sec
    FROM exam_attempts
    WHERE exam_id = ? AND student_id = ?
    ORDER BY id DESC
    LIMIT 1
    """, (exam_id, user["id"]))
    existing = c.fetchone()

    if existing and existing["status"] == "SUBMITTED":
        conn.close()
        raise HTTPException(status_code=400, detail="شما قبلاً در این آزمون شرکت کرده و پاسخنامه را ارسال نموده‌اید.")

    if existing and existing["status"] == "TERMINATED":
        conn.close()
        raise HTTPException(status_code=403, detail="این آزمون به دلیل تخلف یا خاتمه مهلت بسته شده است.")

    if existing and existing["status"] == "IN_PROGRESS":
        elapsed_sec = max(0, int(existing["elapsed_sec"] or 0))
        remaining_seconds = max(0, total_seconds - elapsed_sec)
        c.execute(
            "SELECT COUNT(*) as cnt, COALESCE(SUM(duration_sec), 0) as total_dur FROM proctoring_events WHERE attempt_id = ?",
            (existing["id"],)
        )
        v_stat = c.fetchone()
        c.execute(
            """
            UPDATE exam_attempts
            SET client_ip = COALESCE(?, client_ip),
                user_agent = COALESCE(?, user_agent),
                last_seen_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (client_ip, user_agent, existing["id"]),
        )
        conn.commit()
        conn.close()
        return {
            "attempt_id": existing["id"],
            "message": "ادامه آزمون جاری",
            "remaining_seconds": remaining_seconds,
            "violations_count": int(v_stat["cnt"] or 0),
            "violation_time_sec": round(float(v_stat["total_dur"] or 0.0), 1),
        }

    c.execute("""
    INSERT INTO exam_attempts (exam_id, student_id, started_at, status, client_ip, user_agent, last_proctor_status, last_seen_at)
    VALUES (?, ?, CURRENT_TIMESTAMP, 'IN_PROGRESS', ?, ?, 'SAFE', CURRENT_TIMESTAMP)
    """, (exam_id, user["id"], client_ip, user_agent))
    attempt_id = c.lastrowid
    c.execute("""
    INSERT INTO proctor_telemetry_logs (attempt_id, exam_id, student_id, status, face_detected, client_ip)
    VALUES (?, ?, ?, 'CONNECTED', 1, ?)
    """, (attempt_id, exam_id, user["id"], client_ip))
    conn.commit()
    conn.close()

    return {
        "attempt_id": attempt_id,
        "message": "آزمون شروع شد.",
        "remaining_seconds": total_seconds,
        "violations_count": 0,
        "violation_time_sec": 0.0,
    }


@app.post("/api/exams/submit")
def submit_exam_attempt(sub: ExamSubmissionRequest, user: dict = Depends(require_role(["STUDENT"]))):
    conn = get_db()
    c = conn.cursor()

    elapsed_expr = (
        "EXTRACT(EPOCH FROM (LOCALTIMESTAMP - started_at))"
        if is_postgres()
        else "(julianday('now') - julianday(started_at)) * 86400.0"
    )
    c.execute(f"""
    SELECT a.*, e.total_marks, e.pass_marks, e.duration_minutes,
           COALESCE({elapsed_expr}, 0) as elapsed_sec
    FROM exam_attempts a
    JOIN exams e ON a.exam_id = e.id
    WHERE a.id = ? AND a.student_id = ?
    """, (sub.attempt_id, user["id"]))
    attempt = c.fetchone()

    if not attempt:
        conn.close()
        raise HTTPException(status_code=404, detail="آزمون یافت نشد.")

    if attempt["status"] == "TERMINATED":
        conn.close()
        raise HTTPException(status_code=403, detail="این جلسه آزمون بسته شده است.")

    if attempt["status"] == "SUBMITTED":
        conn.close()
        return {"message": "آزمون از قبل ثبت شده است.", "score": attempt["final_score"]}

    # Enforce exam time limit server-side (allow 90s buffer for network/auto-submit latency)
    max_allowed_sec = int(attempt["duration_minutes"]) * 60 + 90
    elapsed_sec = max(0.0, float(attempt["elapsed_sec"] or 0.0))
    is_expired = elapsed_sec > max_allowed_sec

    # Auto-grade multiple choice questions with strict ownership & deduplication
    c.execute("DELETE FROM student_answers WHERE attempt_id = ?", (sub.attempt_id,))
    total_score = 0.0
    seen_question_ids = set()

    if not is_expired:
        for ans in sub.answers:
            if ans.question_id in seen_question_ids:
                continue

            # Verify question belongs to this attempt's exam
            c.execute("SELECT points FROM questions WHERE id = ? AND exam_id = ?", (ans.question_id, attempt["exam_id"]))
            q_row = c.fetchone()
            if not q_row:
                continue

            seen_question_ids.add(ans.question_id)
            points = q_row["points"]

            is_correct = 0
            valid_choice_id = None
            if ans.selected_choice_id:
                c.execute("SELECT is_correct FROM question_choices WHERE id = ? AND question_id = ?", (ans.selected_choice_id, ans.question_id))
                ch_row = c.fetchone()
                if ch_row:
                    valid_choice_id = ans.selected_choice_id
                    if ch_row["is_correct"] == 1:
                        is_correct = 1
                        total_score += points

            c.execute("""
            INSERT INTO student_answers (attempt_id, question_id, selected_choice_id, descriptive_text, points_awarded)
            VALUES (?, ?, ?, ?, ?)
            """, (sub.attempt_id, ans.question_id, valid_choice_id, ans.descriptive_text, points if is_correct else 0.0))

    # Evaluate cheating risk level based on recorded events
    v_count, v_time, risk = _sync_attempt_violation_stats(conn, sub.attempt_id)

    c.execute("""
    UPDATE exam_attempts
    SET status = 'SUBMITTED',
        submitted_at = CURRENT_TIMESTAMP,
        final_score = ?,
        last_proctor_status = 'SUBMITTED',
        last_seen_at = CURRENT_TIMESTAMP
    WHERE id = ?
    """, (round(total_score, 2), sub.attempt_id))

    c.execute("""
    INSERT INTO proctor_telemetry_logs (
        attempt_id, exam_id, student_id, status,
        total_violations_count, total_violation_time_sec
    )
    VALUES (?, ?, ?, 'SUBMITTED', ?, ?)
    """, (sub.attempt_id, attempt["exam_id"], user["id"], v_count, v_time))

    conn.commit()
    conn.close()

    try:
        anyio.from_thread.run(
            hub.broadcast_student_telemetry,
            attempt["exam_id"],
            {
                "attempt_id": sub.attempt_id,
                "exam_id": attempt["exam_id"],
                "student_id": user["id"],
                "student_name": user["full_name"],
                "student_code": user["national_id"],
                "status": "SUBMITTED",
                "totalViolationsCount": v_count,
                "totalViolationTimeSec": round(v_time),
                "timestamp": datetime.now().strftime("%H:%M:%S"),
            },
        )
    except Exception:
        pass

    return {
        "message": "مهلت آزمون به پایان رسیده بود؛ پاسخ‌های خارج از مهلت ثبت نشدند." if is_expired else "آزمون با موفقیت ثبت شد.",
        "score": round(total_score, 2),
        "total_marks": attempt["total_marks"],
        "passed": total_score >= attempt["pass_marks"],
        "risk_level": risk
    }


# ---------------------------------------------------------
# 5. Live Proctor Wall & Results (Professor Panel)
# ---------------------------------------------------------
@app.get("/api/exams/{exam_id}/attempts")
def get_exam_attempts(exam_id: int, user: dict = Depends(require_role(["PROFESSOR", "ADMIN"]))):
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT id, professor_id FROM exams WHERE id = ?", (exam_id,))
    exam = c.fetchone()
    if not exam:
        conn.close()
        raise HTTPException(status_code=404, detail="آزمون یافت نشد.")
    if user["role"] == "PROFESSOR" and exam["professor_id"] != user["id"]:
        conn.close()
        raise HTTPException(status_code=403, detail="شما مجاز به مشاهده نتایج این آزمون نیستید.")

    c.execute("""
    SELECT a.*, u.full_name as student_name, u.national_id as student_code, u.email as student_email
    FROM exam_attempts a
    JOIN users u ON a.student_id = u.id
    WHERE a.exam_id = ?
    ORDER BY a.started_at DESC
    """, (exam_id,))
    attempts = [dict(row) for row in c.fetchall()]

    for att in attempts:
        c.execute("""
        SELECT * FROM proctoring_events
        WHERE attempt_id = ?
        ORDER BY timestamp DESC
        """, (att["id"],))
        att["events"] = [dict(ev) for ev in c.fetchall()]

    conn.close()
    return attempts


@app.get("/api/proctor/live-sessions")
def get_live_proctor_sessions(
    exam_id: Optional[int] = None,
    include_submitted: bool = True,
    user: dict = Depends(require_role(["PROFESSOR", "ADMIN"]))
):
    conn = get_db()
    c = conn.cursor()

    where_clauses = []
    params = []
    if exam_id is not None:
        where_clauses.append("a.exam_id = ?")
        params.append(exam_id)
    if user["role"] == "PROFESSOR":
        where_clauses.append("e.professor_id = ?")
        params.append(user["id"])
    if not include_submitted:
        where_clauses.append("a.status = 'IN_PROGRESS'")

    where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""

    c.execute(f"""
    SELECT a.id as attempt_id, a.exam_id, e.title as exam_title,
           a.student_id, u.full_name as student_name, u.national_id as student_code,
           a.status as attempt_status, a.started_at, a.submitted_at, a.final_score,
           a.total_violations_count, a.total_violation_time_sec, a.cheating_risk_level,
           a.client_ip, a.last_proctor_status, a.last_violation_type,
           a.last_yaw, a.last_pitch, a.last_gaze_delta, a.last_mouth_delta, a.last_seen_at
    FROM exam_attempts a
    JOIN exams e ON a.exam_id = e.id
    JOIN users u ON a.student_id = u.id
    {where_sql}
    ORDER BY
      CASE WHEN a.status = 'IN_PROGRESS' THEN 0 ELSE 1 END,
      CASE WHEN a.last_proctor_status = 'VIOLATION' THEN 0
           WHEN a.last_proctor_status = 'WARNING' THEN 1
           WHEN a.last_proctor_status = 'SAFE' THEN 2
           ELSE 3 END,
      a.last_seen_at DESC,
      a.started_at DESC
    """, tuple(params))
    sessions = [dict(row) for row in c.fetchall()]

    for s in sessions:
        c.execute("""
        SELECT id, event_type, severity, duration_sec, snapshot_filename, net_yaw, net_pitch, gaze_delta, mouth_delta, description, timestamp
        FROM proctoring_events
        WHERE attempt_id = ?
        ORDER BY id DESC
        LIMIT 10
        """, (s["attempt_id"],))
        s["recent_events"] = [dict(ev) for ev in c.fetchall()]

    conn.close()
    return sessions


@app.get("/api/proctor/attempts/{attempt_id}/telemetry")
def get_attempt_telemetry_history(attempt_id: int, limit: int = 100, user: dict = Depends(require_role(["PROFESSOR", "ADMIN"]))):
    conn = get_db()
    c = conn.cursor()
    c.execute("""
    SELECT a.*, e.title as exam_title, e.professor_id, u.full_name as student_name, u.national_id as student_code
    FROM exam_attempts a
    JOIN exams e ON a.exam_id = e.id
    JOIN users u ON a.student_id = u.id
    WHERE a.id = ?
    """, (attempt_id,))
    att = c.fetchone()
    if not att:
        conn.close()
        raise HTTPException(status_code=404, detail="جلسه آزمون یافت نشد.")
    if user["role"] == "PROFESSOR" and att["professor_id"] != user["id"]:
        conn.close()
        raise HTTPException(status_code=403, detail="شما مجاز به مشاهده اطلاعات این جلسه نیستید.")

    safe_limit = max(1, min(int(limit), 500))
    c.execute(f"""
    SELECT * FROM proctor_telemetry_logs
    WHERE attempt_id = ?
    ORDER BY id DESC
    LIMIT {safe_limit}
    """, (attempt_id,))
    logs = [dict(r) for r in c.fetchall()]

    c.execute("""
    SELECT * FROM proctoring_events
    WHERE attempt_id = ?
    ORDER BY id DESC
    """, (attempt_id,))
    events = [dict(r) for r in c.fetchall()]

    conn.close()
    return {
        "attempt": dict(att),
        "telemetry_logs": logs,
        "events": events,
    }


def _form_float(val, default: float = 0.0) -> float:
    return float(val) if isinstance(val, (int, float, str)) else default


def _form_str(val) -> Optional[str]:
    return val if isinstance(val, str) else None


@app.post("/api/proctor/event")
def log_proctor_event(
    attempt_id: int = Form(...),
    event_type: str = Form(...),
    severity: str = Form("WARNING"),
    duration_sec: float = Form(0.0),
    net_yaw: float = Form(0.0),
    net_pitch: float = Form(0.0),
    gaze_delta: float = Form(0.0),
    mouth_delta: float = Form(0.0),
    description: Optional[str] = Form(None),
    snapshot: Optional[UploadFile] = File(None),
    user: dict = Depends(require_role(["STUDENT"]))
):
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT id, exam_id, student_id, status FROM exam_attempts WHERE id = ?", (attempt_id,))
    attempt = c.fetchone()
    if not attempt:
        conn.close()
        raise HTTPException(status_code=404, detail="جلسه آزمون یافت نشد.")
    if attempt["student_id"] != user["id"]:
        conn.close()
        raise HTTPException(status_code=403, detail="شما مجاز به ثبت رویداد برای این جلسه نیستید.")
    if attempt["status"] != "IN_PROGRESS":
        conn.close()
        raise HTTPException(status_code=400, detail="جلسه آزمون در حال اجرا نیست.")

    snapshot_filename = None
    if snapshot is not None and hasattr(snapshot, "file") and snapshot.filename:
        snap_bytes, snap_ext = _read_and_validate_image(snapshot, allow_gif=False)
        filename = f"snap_att_{attempt_id}_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}{snap_ext}"
        save_path = os.path.join(UPLOADS_DIR, filename)
        with open(save_path, "wb") as f:
            f.write(snap_bytes)
        snapshot_filename = filename

    safe_duration = max(0.0, round(_form_float(duration_sec, 0.0), 2))
    safe_yaw = round(_form_float(net_yaw, 0.0), 2)
    safe_pitch = round(_form_float(net_pitch, 0.0), 2)
    safe_gaze = round(_form_float(gaze_delta, 0.0), 3)
    safe_mouth = round(_form_float(mouth_delta, 0.0), 3)
    safe_desc = _form_str(description)

    c.execute("""
    INSERT INTO proctoring_events (
        attempt_id, event_type, severity, duration_sec, snapshot_filename,
        net_yaw, net_pitch, gaze_delta, mouth_delta, description
    )
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        attempt_id, event_type, severity, safe_duration, snapshot_filename,
        safe_yaw, safe_pitch, safe_gaze, safe_mouth, safe_desc
    ))
    event_id = c.lastrowid

    v_count, v_time, risk = _sync_attempt_violation_stats(conn, attempt_id)
    c.execute("""
    UPDATE exam_attempts
    SET last_proctor_status = 'VIOLATION',
        last_violation_type = ?,
        last_yaw = ?,
        last_pitch = ?,
        last_gaze_delta = ?,
        last_mouth_delta = ?,
        last_seen_at = CURRENT_TIMESTAMP
    WHERE id = ?
    """, (event_type, safe_yaw, safe_pitch, safe_gaze, safe_mouth, attempt_id))

    c.execute("""
    INSERT INTO proctor_telemetry_logs (
        attempt_id, exam_id, student_id, status, violation_type,
        net_yaw, net_pitch, mouth_delta, gaze_delta,
        total_violations_count, total_violation_time_sec
    )
    VALUES (?, ?, ?, 'VIOLATION', ?, ?, ?, ?, ?, ?, ?)
    """, (
        attempt_id, attempt["exam_id"], user["id"], event_type,
        safe_yaw, safe_pitch, safe_mouth, safe_gaze,
        v_count, v_time
    ))

    conn.commit()
    conn.close()

    try:
        anyio.from_thread.run(
            hub.broadcast_proctor_event,
            attempt["exam_id"],
            {
                "event_id": event_id,
                "attempt_id": attempt_id,
                "exam_id": attempt["exam_id"],
                "student_id": user["id"],
                "student_name": user["full_name"],
                "student_code": user["national_id"],
                "event_type": event_type,
                "severity": severity,
                "duration_sec": safe_duration,
                "snapshot_filename": snapshot_filename,
                "totalViolationsCount": v_count,
                "totalViolationTimeSec": round(v_time, 1),
                "risk_level": risk,
                "timestamp": datetime.now().strftime("%H:%M:%S"),
            },
        )
    except Exception:
        pass

    return {
        "status": "ok",
        "event_id": event_id,
        "snapshot": snapshot_filename,
        "total_violations_count": v_count,
        "risk_level": risk,
    }


@app.patch("/api/proctor/event/{event_id}")
def update_proctor_event_duration(
    event_id: int,
    req: EventUpdateDuration,
    user: dict = Depends(require_role(["STUDENT"]))
):
    conn = get_db()
    c = conn.cursor()
    elapsed_expr = (
        "EXTRACT(EPOCH FROM (LOCALTIMESTAMP - e.timestamp))"
        if is_postgres()
        else "(julianday('now') - julianday(e.timestamp)) * 86400.0"
    )
    c.execute(f"""
    SELECT e.id, e.attempt_id, e.duration_sec, COALESCE({elapsed_expr}, 0) as server_elapsed,
           a.student_id, a.status
    FROM proctoring_events e
    JOIN exam_attempts a ON e.attempt_id = a.id
    WHERE e.id = ?
    """, (event_id,))
    row = c.fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="رویداد تخلف یافت نشد.")
    if row["student_id"] != user["id"]:
        conn.close()
        raise HTTPException(status_code=403, detail="شما مجاز به ویرایش این رویداد نیستید.")

    # Enforce monotonic duration (cannot shrink) and cap to server-observed elapsed window
    current_duration = float(row["duration_sec"] or 0.0)
    server_max = max(current_duration, float(row["server_elapsed"] or 0.0) + 30.0)
    requested = max(current_duration, round(float(req.duration_sec), 2))
    safe_duration = round(min(requested, server_max), 2)

    c.execute("UPDATE proctoring_events SET duration_sec = ? WHERE id = ?", (safe_duration, event_id))
    _sync_attempt_violation_stats(conn, row["attempt_id"])
    conn.commit()
    conn.close()
    return {"status": "ok", "event_id": event_id, "duration_sec": safe_duration}


# ---------------------------------------------------------
# 6. WebSockets: Student Telemetry & Professor Live Wall
# ---------------------------------------------------------
def _authenticate_websocket_user(websocket: WebSocket) -> Optional[dict]:
    """Authenticate WebSocket using HttpOnly cookie (preferred), Bearer header, or optional token param."""
    raw_token = websocket.cookies.get("perio_token")
    if not raw_token:
        auth_header = websocket.headers.get("authorization")
        if auth_header and auth_header.startswith("Bearer "):
            raw_token = auth_header.split(" ", 1)[1].strip()
    if not raw_token:
        raw_token = websocket.query_params.get("token")
    return get_user_by_token(raw_token)


@app.websocket("/ws/proctor/{attempt_id}")
async def ws_student_proctor(websocket: WebSocket, attempt_id: int):
    ws_user = _authenticate_websocket_user(websocket)
    if not ws_user or ws_user.get("role") != "STUDENT":
        await websocket.close(code=1008)
        return

    conn = get_db()
    c = conn.cursor()
    c.execute("""
    SELECT a.exam_id, a.student_id, e.title as exam_title, u.full_name, u.national_id
    FROM exam_attempts a
    JOIN exams e ON a.exam_id = e.id
    JOIN users u ON a.student_id = u.id
    WHERE a.id = ?
    """, (attempt_id,))
    row = c.fetchone()
    conn.close()

    if not row or row["student_id"] != ws_user.get("id"):
        await websocket.close(code=1008)
        return

    await hub.connect_student(attempt_id, websocket)

    exam_id = row["exam_id"]
    exam_title = row["exam_title"]
    student_id = row["student_id"]
    student_name = row["full_name"]
    student_code = row["national_id"]
    client_ip = websocket.client.host if websocket.client else None

    hub.persist_telemetry(
        attempt_id, exam_id, student_id,
        {"status": "SAFE", "detected": True},
        client_ip=client_ip, force_log=True,
    )

    try:
        while True:
            data = await websocket.receive_json()
            # Enrich telemetry data
            data["attempt_id"] = attempt_id
            data["exam_id"] = exam_id
            data["exam_title"] = exam_title
            data["student_id"] = student_id
            data["student_name"] = student_name
            data["student_code"] = student_code
            data["client_ip"] = client_ip
            data["timestamp"] = datetime.now().strftime("%H:%M:%S")

            # Persist state & periodic/transition telemetry log to DB
            hub.persist_telemetry(attempt_id, exam_id, student_id, data, client_ip=client_ip)

            # Broadcast to live wall of supervisor(s)
            await hub.broadcast_student_telemetry(exam_id, data)
    except WebSocketDisconnect:
        hub.persist_telemetry(
            attempt_id, exam_id, student_id,
            {"status": "DISCONNECTED", "detected": False},
            client_ip=client_ip, force_log=True,
        )
        hub.disconnect_student(attempt_id)
        # Notify professor/admin of disconnect
        await hub.broadcast_student_telemetry(exam_id, {
            "attempt_id": attempt_id,
            "exam_id": exam_id,
            "exam_title": exam_title,
            "student_id": student_id,
            "student_name": student_name,
            "student_code": student_code,
            "status": "DISCONNECTED",
            "timestamp": datetime.now().strftime("%H:%M:%S")
        })


@app.websocket("/ws/live-wall/all")
async def ws_all_live_wall(websocket: WebSocket):
    ws_user = _authenticate_websocket_user(websocket)
    if not ws_user or ws_user.get("role") not in ("PROFESSOR", "ADMIN"):
        await websocket.close(code=1008)
        return

    role = ws_user.get("role")
    user_id = ws_user.get("id")
    owned_exam_ids = set()
    if role == "PROFESSOR":
        conn = get_db()
        c = conn.cursor()
        c.execute("SELECT id FROM exams WHERE professor_id = ?", (user_id,))
        owned_exam_ids = {r["id"] for r in c.fetchall()}
        conn.close()

    entry = await hub.connect_global_supervisor(websocket, role, user_id, owned_exam_ids)
    try:
        while True:
            _ = await websocket.receive_text()
    except WebSocketDisconnect:
        hub.disconnect_global_supervisor(entry)


@app.websocket("/ws/live-wall/{exam_id}")
async def ws_professor_live_wall(websocket: WebSocket, exam_id: int):
    ws_user = _authenticate_websocket_user(websocket)
    if not ws_user or ws_user.get("role") not in ("PROFESSOR", "ADMIN"):
        await websocket.close(code=1008)
        return

    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT id, professor_id FROM exams WHERE id = ?", (exam_id,))
    exam = c.fetchone()
    conn.close()

    if not exam or (ws_user.get("role") == "PROFESSOR" and exam["professor_id"] != ws_user.get("id")):
        await websocket.close(code=1008)
        return

    await hub.connect_professor(exam_id, websocket)
    try:
        while True:
            # Keep connection alive
            _ = await websocket.receive_text()
    except WebSocketDisconnect:
        hub.disconnect_professor(exam_id, websocket)


# ---------------------------------------------------------
# 7. Static Files & Frontend Serving
# ---------------------------------------------------------
BEEP_FILE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "beep.mp3"))

@app.get("/api/health")
def health_check():
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("SELECT 1 as ok")
        c.fetchone()
    finally:
        conn.close()
    return {"status": "ok"}


@app.get("/beep.mp3")
def get_beep_sound():
    if not os.path.exists(BEEP_FILE):
        raise HTTPException(status_code=404, detail="فایل صوتی یافت نشد.")
    return FileResponse(BEEP_FILE, media_type="audio/mpeg")

@app.get("/uploads/{filename}")
def get_protected_upload(
    filename: str,
    token: Optional[str] = None,
    request: Request = None,
):
    auth_header = request.headers.get("authorization") if request else None
    cookie_token = request.cookies.get("perio_token") if request else None
    raw_token = None
    if auth_header and auth_header.startswith("Bearer "):
        raw_token = auth_header.split(" ", 1)[1].strip()
    elif isinstance(token, str) and token.strip():
        raw_token = token.strip()
    elif isinstance(cookie_token, str) and cookie_token.strip():
        raw_token = cookie_token.strip()

    user = get_user_by_token(raw_token)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="برای مشاهده این فایل باید وارد سامانه شوید.")

    safe_name = os.path.basename(filename)
    if safe_name != filename or ".." in filename:
        raise HTTPException(status_code=400, detail="نام فایل نامعتبر است.")

    real_uploads = os.path.realpath(UPLOADS_DIR)
    target_path = os.path.realpath(os.path.join(UPLOADS_DIR, safe_name))
    if not target_path.startswith(real_uploads + os.sep) or not os.path.isfile(target_path):
        raise HTTPException(status_code=404, detail="فایل یافت نشد.")

    # Forensic snapshots (snap_att_<attempt_id>_...) are strictly restricted to ADMIN or owning PROFESSOR
    snap_match = re.match(r"^snap_att_(\d+)_", safe_name)
    if snap_match:
        if user["role"] == "STUDENT":
            raise HTTPException(status_code=403, detail="دسترسی به تصاویر مستندات تخلف برای دانشجو مجاز نیست.")
        if user["role"] == "PROFESSOR":
            att_id = int(snap_match.group(1))
            conn = get_db()
            c = conn.cursor()
            c.execute(
                "SELECT e.professor_id FROM exam_attempts a JOIN exams e ON a.exam_id = e.id WHERE a.id = ?",
                (att_id,),
            )
            owner_row = c.fetchone()
            conn.close()
            if not owner_row or owner_row["professor_id"] != user["id"]:
                raise HTTPException(status_code=403, detail="شما مجاز به مشاهده تصویر این جلسه نیستید.")

    return FileResponse(target_path)


FRONTEND_DIR = os.path.join(os.path.dirname(__file__), "..", "frontend")


@app.get("/student")
@app.get("/professor")
@app.get("/admin")
def serve_portal_spa():
    return FileResponse(
        os.path.join(FRONTEND_DIR, "index.html"),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )


app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
