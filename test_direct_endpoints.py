"""
Direct Function & Business Logic Test Suite.
Tests all endpoints, role security, database operations,
exam lifecycle, and automatic scoring directly without network overhead.
"""

import sys
import os
import unittest

backend_dir = os.path.join(os.path.dirname(__file__), "web", "backend")
sys.path.insert(0, backend_dir)

import database
import auth
import main

class TestDirectEndpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        database.init_db()
        conn = database.get_db()
        conn.execute("DELETE FROM student_answers")
        conn.execute("DELETE FROM proctoring_events")
        conn.execute("DELETE FROM exam_attempts")
        conn.commit()
        conn.close()

    def test_01_database_seeded(self):
        """Verify database initialized with Admin, Professor, Students, and Perio Course."""
        conn = database.get_db()
        c = conn.cursor()
        c.execute("SELECT COUNT(*) as count FROM users")
        user_count = c.fetchone()["count"]
        self.assertGreaterEqual(user_count, 4)

        c.execute("SELECT * FROM users WHERE role = 'PROFESSOR'")
        prof = c.fetchone()
        self.assertEqual(prof["national_id"], "1002003001")
        self.assertIn("پریودانتیکس", prof["department"])

        c.execute("SELECT COUNT(*) as count FROM questions")
        q_count = c.fetchone()["count"]
        self.assertGreaterEqual(q_count, 5)
        conn.close()

    def test_02_auth_login(self):
        """Test login for Professor, Student, and Admin."""
        # 1. Student
        res_student = main.login(main.LoginRequest(national_id="4011234567", password="student123"))
        self.assertIn("access_token", res_student)
        self.assertEqual(res_student["user"]["role"], "STUDENT")
        self.__class__.student_user = res_student["user"]

        # 2. Professor
        res_prof = main.login(main.LoginRequest(national_id="1002003001", password="perio123"))
        self.assertIn("access_token", res_prof)
        self.assertEqual(res_prof["user"]["role"], "PROFESSOR")
        self.__class__.prof_user = res_prof["user"]

        # 3. Admin
        res_admin = main.login(main.LoginRequest(national_id="0010020030", password="admin123"))
        self.assertIn("access_token", res_admin)
        self.assertEqual(res_admin["user"]["role"], "ADMIN")
        self.__class__.admin_user = res_admin["user"]

    def test_03_admin_stats_and_user_creation(self):
        """Test admin statistics and creating a new student."""
        stats = main.get_admin_stats(self.admin_user)
        self.assertGreaterEqual(stats["professors"], 1)
        self.assertGreaterEqual(stats["students"], 2)
        self.assertGreaterEqual(stats["exams"], 1)

        # Create new student with unique timestamp
        import time
        ts = str(int(time.time()))[-6:]
        new_res = main.create_user(main.UserCreateRequest(
            national_id=f"401{ts}",
            email=f"mina.{ts}@dental.ac.ir",
            password="testpass123",
            full_name="مینا داوودی (دانشجوی سال ۴)",
            role="STUDENT"
        ), self.admin_user)
        self.assertIn("id", new_res)

    def test_04_exam_details_answer_masking(self):
        """Verify student cannot read questions before starting and receives masked choices after starting."""
        from fastapi import HTTPException
        exams = main.list_exams(self.student_user)
        self.assertGreaterEqual(len(exams), 1)
        exam_id = exams[0]["id"]

        # Before starting attempt, student must be blocked from reading questions
        with self.assertRaises(HTTPException) as ctx:
            main.get_exam_details(exam_id, self.student_user)
        self.assertEqual(ctx.exception.status_code, 403)

        # Start attempt, then verify is_correct is stripped for student
        main.start_exam_attempt(exam_id, self.student_user)
        details_student = main.get_exam_details(exam_id, self.student_user)
        for q in details_student["questions"]:
            for choice in q["choices"]:
                self.assertNotIn("is_correct", choice)

        # As professor: is_correct must be visible
        details_prof = main.get_exam_details(exam_id, self.prof_user)
        for q in details_prof["questions"]:
            has_correct = any(choice.get("is_correct") == 1 for choice in q["choices"])
            self.assertTrue(has_correct)

    def test_05_student_attempt_lifecycle_and_grading(self):
        """Test student starting attempt, submitting answers, and auto-calculating grade."""
        exams = main.list_exams(self.student_user)
        exam_id = 1

        # Start Attempt
        start_res = main.start_exam_attempt(exam_id, self.student_user)
        self.assertIn("attempt_id", start_res)
        attempt_id = start_res["attempt_id"]

        # Log simulated violation event
        main.log_proctor_event(
            attempt_id=attempt_id,
            event_type="HEAD_TURN",
            severity="WARNING",
            duration_sec=2.2,
            user=self.student_user
        )

        # Fetch correct choices from DB
        conn = database.get_db()
        c = conn.cursor()
        c.execute("""
        SELECT q.id as qid, c.id as cid
        FROM questions q
        JOIN question_choices c ON q.id = c.question_id
        WHERE q.exam_id = ? AND c.is_correct = 1
        """, (exam_id,))
        correct_map = {row["qid"]: row["cid"] for row in c.fetchall()}
        conn.close()

        # Submit answers
        sub_req = main.ExamSubmissionRequest(
            attempt_id=attempt_id,
            answers=[
                main.StudentAnswerSubmission(question_id=qid, selected_choice_id=cid)
                for qid, cid in correct_map.items()
            ]
        )

        sub_res = main.submit_exam_attempt(sub_req, self.student_user)
        self.assertEqual(sub_res["score"], 20.0)
        self.assertTrue(sub_res["passed"])
        self.assertEqual(sub_res["risk_level"], "LOW")

        # Professor reviews attempt
        attempts = main.get_exam_attempts(exam_id, self.prof_user)
        self.assertGreaterEqual(len(attempts), 1)
        my_attempt = [a for a in attempts if a["id"] == attempt_id][0]
        self.assertEqual(my_attempt["final_score"], 20.0)
        self.assertEqual(len(my_attempt["events"]), 1)
        self.assertEqual(my_attempt["events"][0]["event_type"], "HEAD_TURN")

    def test_06_create_exam_with_custom_correct_choice_and_delete(self):
        """Test creating an exam where option 3 is correct, verifying it, and deleting it."""
        new_exam_payload = main.ExamCreateRequest(
            course_id=1,
            title="آزمون تستی گزینه‌های داینامیک",
            description="تست انتخاب گزینه ۳ به عنوان پاسخ صحیح",
            duration_minutes=15,
            pass_marks=5.0,
            proctoring_enabled=True,
            shuffle_questions=True,
            questions=[
                main.QuestionCreate(
                    question_text="کدام گزینه پاسخ صحیح است؟",
                    points=10.0,
                    image_url="/uploads/test.jpg",
                    choices=[
                        main.QuestionChoiceCreate(choice_text="گزینه نادرست ۱", is_correct=False),
                        main.QuestionChoiceCreate(choice_text="گزینه نادرست ۲", is_correct=False),
                        main.QuestionChoiceCreate(choice_text="گزینه صحیح ۳", is_correct=True),
                        main.QuestionChoiceCreate(choice_text="گزینه نادرست ۴", is_correct=False),
                    ]
                )
            ]
        )
        create_res = main.create_exam(new_exam_payload, self.prof_user)
        new_id = create_res["exam_id"]
        self.assertIsNotNone(new_id)

        # Verify correct choice is indeed index 2 (option 3)
        details = main.get_exam_details(new_id, self.prof_user)
        q = details["questions"][0]
        self.assertEqual(q["image_url"], "/uploads/test.jpg")
        correct_choices = [c for c in q["choices"] if c["is_correct"] == 1]
        self.assertEqual(len(correct_choices), 1)
        self.assertEqual(correct_choices[0]["choice_text"], "گزینه صحیح ۳")

        # Delete exam
        del_res = main.delete_exam(new_id, self.prof_user)
        self.assertIn("حذف", del_res["message"])

    def test_07_proctor_event_lifecycle_and_duration_patch(self):
        """Test logging a proctoring event on an IN_PROGRESS attempt and updating duration when episode finishes."""
        import time
        ts = str(int(time.time() * 1000))[-6:]
        main.create_user(main.UserCreateRequest(
            national_id=f"403{ts}",
            email=f"ev.{ts}@dental.ac.ir",
            password="pass123",
            full_name="دانشجوی تست ۷",
            role="STUDENT"
        ), self.admin_user)
        ev_student = main.login(main.LoginRequest(national_id=f"403{ts}", password="pass123"))["user"]
        attempt_id = main.start_exam_attempt(1, ev_student)["attempt_id"]

        log_res = main.log_proctor_event(
            attempt_id=attempt_id,
            event_type="HEAD_TURN",
            severity="WARNING",
            duration_sec=2.0,
            user=ev_student
        )
        self.assertEqual(log_res["status"], "ok")
        self.assertIn("event_id", log_res)
        event_id = log_res["event_id"]

        # Patch duration when incident ends
        patch_res = main.update_proctor_event_duration(
            event_id=event_id,
            req=main.EventUpdateDuration(duration_sec=14.5),
            user=ev_student
        )
        self.assertEqual(patch_res["duration_sec"], 14.5)

        # Verify DB updated
        conn = database.get_db()
        c = conn.cursor()
        c.execute("SELECT duration_sec FROM proctoring_events WHERE id = ?", (event_id,))
        row = c.fetchone()
        self.assertEqual(row["duration_sec"], 14.5)
        conn.close()

    def test_08_logic_and_security_fixes(self):
        """Verify duplicate-question grading guard, resume timer metadata, and RBAC ownership."""
        from fastapi import HTTPException

        # Create a second student and second professor for isolation tests
        import time
        ts = str(int(time.time() * 1000))[-6:]
        main.create_user(main.UserCreateRequest(
            national_id=f"402{ts}",
            email=f"stu2.{ts}@dental.ac.ir",
            password="pass123",
            full_name="دانشجوی تست ۲",
            role="STUDENT"
        ), self.admin_user)
        stu2 = main.login(main.LoginRequest(national_id=f"402{ts}", password="pass123"))["user"]

        main.create_user(main.UserCreateRequest(
            national_id=f"102{ts}",
            email=f"prof2.{ts}@dental.ac.ir",
            password="pass123",
            full_name="استاد تست ۲",
            role="PROFESSOR"
        ), self.admin_user)
        prof2 = main.login(main.LoginRequest(national_id=f"102{ts}", password="pass123"))["user"]

        # Start attempt for student 2 and verify resume metadata
        start1 = main.start_exam_attempt(1, stu2)
        attempt_id = start1["attempt_id"]
        self.assertEqual(start1["remaining_seconds"], 20 * 60)
        self.assertEqual(start1["violations_count"], 0)

        ev = main.log_proctor_event(
            attempt_id=attempt_id,
            event_type="TAB_SWITCH",
            severity="WARNING",
            duration_sec=3.5,
            user=stu2
        )
        # Student 1 cannot modify or log on Student 2's attempt
        with self.assertRaises(HTTPException) as ctx1:
            main.log_proctor_event(attempt_id=attempt_id, event_type="TAB_SWITCH", user=self.student_user)
        self.assertEqual(ctx1.exception.status_code, 403)

        with self.assertRaises(HTTPException) as ctx2:
            main.update_proctor_event_duration(ev["event_id"], main.EventUpdateDuration(duration_sec=0.0), user=self.student_user)
        self.assertEqual(ctx2.exception.status_code, 403)

        # Professor 2 cannot view attempts for Professor 1's exam
        with self.assertRaises(HTTPException) as ctx3:
            main.get_exam_attempts(1, prof2)
        self.assertEqual(ctx3.exception.status_code, 403)

        # Resume returns violations_count=1 and remaining_seconds <= 1200
        resumed = main.start_exam_attempt(1, stu2)
        self.assertEqual(resumed["attempt_id"], attempt_id)
        self.assertEqual(resumed["violations_count"], 1)
        self.assertLessEqual(resumed["remaining_seconds"], 20 * 60)

        # Duplicate question_id in answers must NOT inflate score
        conn = database.get_db()
        c = conn.cursor()
        c.execute("SELECT q.id as qid, c.id as cid FROM questions q JOIN question_choices c ON q.id = c.question_id WHERE q.exam_id = 1 AND c.is_correct = 1 LIMIT 1")
        pair = c.fetchone()
        conn.close()

        dup_answers = [main.StudentAnswerSubmission(question_id=pair["qid"], selected_choice_id=pair["cid"]) for _ in range(5)]
        sub_res = main.submit_exam_attempt(main.ExamSubmissionRequest(attempt_id=attempt_id, answers=dup_answers), stu2)
        self.assertEqual(sub_res["score"], 4.0)

    def test_09_n_concurrent_proctoring_and_db_persistence(self):
        """Verify N concurrent students are tracked in DB telemetry logs and returned with violators prioritized."""
        import time
        ts = str(int(time.time() * 1000))[-6:]
        students = []
        for idx in range(3):
            main.create_user(main.UserCreateRequest(
                national_id=f"409{idx}{ts}",
                email=f"n{idx}.{ts}@dental.ac.ir",
                password="pass123",
                full_name=f"دانشجوی همزمان {idx + 1}",
                role="STUDENT"
            ), self.admin_user)
            students.append(main.login(main.LoginRequest(national_id=f"409{idx}{ts}", password="pass123"))["user"])

        att_ids = [main.start_exam_attempt(1, s)["attempt_id"] for s in students]

        # Student 1 & 3 remain SAFE; Student 2 triggers a violation with telemetry metrics
        main.hub.persist_telemetry(att_ids[0], 1, students[0]["id"], {"status": "SAFE", "netYaw": 2, "netPitch": 1}, force_log=True)
        main.log_proctor_event(
            attempt_id=att_ids[1],
            event_type="HEAD_TURN",
            severity="WARNING",
            duration_sec=5.5,
            net_yaw=24.5,
            net_pitch=-3.0,
            gaze_delta=0.14,
            mouth_delta=0.01,
            description="انحراف سر نفر دوم",
            user=students[1]
        )
        main.hub.persist_telemetry(att_ids[2], 1, students[2]["id"], {"status": "SAFE", "netYaw": -1, "netPitch": 2}, force_log=True)

        sessions = main.get_live_proctor_sessions(exam_id=1, include_submitted=False, user=self.prof_user)
        in_prog_ids = [s["attempt_id"] for s in sessions]
        for aid in att_ids:
            self.assertIn(aid, in_prog_ids)

        # Violator (Student 2) must be ordered before SAFE students
        pos_stu2 = in_prog_ids.index(att_ids[1])
        pos_stu1 = in_prog_ids.index(att_ids[0])
        self.assertLess(pos_stu2, pos_stu1)
        self.assertEqual(sessions[pos_stu2]["last_proctor_status"], "VIOLATION")
        self.assertEqual(sessions[pos_stu2]["last_violation_type"], "HEAD_TURN")
        self.assertEqual(sessions[pos_stu2]["total_violations_count"], 1)

        # Verify full telemetry history & event stored in DB for Student 2
        history = main.get_attempt_telemetry_history(att_ids[1], limit=50, user=self.prof_user)
        self.assertGreaterEqual(len(history["telemetry_logs"]), 2)
        self.assertEqual(len(history["events"]), 1)
        self.assertEqual(history["events"][0]["net_yaw"], 24.5)
        self.assertEqual(history["events"][0]["description"], "انحراف سر نفر دوم")

    def test_10_security_hardening(self):
        """Verify PBKDF2 hashing & legacy upgrade, login rate limit, protected uploads, and duration tamper guard."""
        from fastapi import HTTPException
        import time

        # 1. Per-user salted PBKDF2 hashing
        h1 = database.hash_password("secret123")
        h2 = database.hash_password("secret123")
        self.assertTrue(h1.startswith("pbkdf2_sha256$"))
        self.assertNotEqual(h1, h2)
        self.assertEqual(database.verify_password("secret123", h1), (True, False))

        # 2. Legacy SHA-256 hash transparently upgrades to PBKDF2 on login
        ts = str(int(time.time() * 1000))[-6:]
        legacy_nid = f"408{ts}"
        legacy_hash = database._legacy_sha256_hash("oldpass123")
        conn = database.get_db()
        c = conn.cursor()
        c.execute(
            "INSERT INTO users (national_id, email, password_hash, full_name, role) VALUES (?, ?, ?, ?, 'STUDENT')",
            (legacy_nid, f"leg.{ts}@dental.ac.ir", legacy_hash, "کاربر قدیمی"),
        )
        conn.commit()
        conn.close()

        login_res = main.login(main.LoginRequest(national_id=legacy_nid, password="oldpass123"))
        self.assertIn("access_token", login_res)
        conn = database.get_db()
        upgraded_hash = conn.execute("SELECT password_hash FROM users WHERE national_id = ?", (legacy_nid,)).fetchone()["password_hash"]
        conn.close()
        self.assertTrue(upgraded_hash.startswith("pbkdf2_sha256$"))

        # 3. Login rate limiter blocks brute-force attempts
        limiter = main.LoginRateLimiter(window_sec=60, max_per_account=3, max_per_ip=10)
        for _ in range(3):
            limiter.check_allowed("10.0.0.5", "4011234567")
            limiter.record_failure("10.0.0.5", "4011234567")
        with self.assertRaises(HTTPException) as rate_ctx:
            limiter.check_allowed("10.0.0.5", "4011234567")
        self.assertEqual(rate_ctx.exception.status_code, 429)

        # 4. Protected /uploads/{filename} access control
        conn = database.get_db()
        att_id = conn.execute("SELECT id FROM exam_attempts WHERE exam_id = 1 ORDER BY id DESC LIMIT 1").fetchone()["id"]
        conn.close()
        snap_name = f"snap_att_{att_id}_sectest.jpg"
        snap_path = os.path.join(database.UPLOADS_DIR, snap_name)
        with open(snap_path, "wb") as f:
            f.write(b"fakejpg")

        try:
            with self.assertRaises(HTTPException) as unauth_ctx:
                main.get_protected_upload(snap_name, token=None)
            self.assertEqual(unauth_ctx.exception.status_code, 401)

            stu_tok = main.create_access_token({"user_id": self.student_user["id"], "role": "STUDENT"})
            with self.assertRaises(HTTPException) as stu_ctx:
                main.get_protected_upload(snap_name, token=stu_tok)
            self.assertEqual(stu_ctx.exception.status_code, 403)

            prof_tok = main.create_access_token({"user_id": self.prof_user["id"], "role": "PROFESSOR"})
            ok_resp = main.get_protected_upload(snap_name, token=prof_tok)
            self.assertEqual(os.path.realpath(ok_resp.path), os.path.realpath(snap_path))
        finally:
            if os.path.exists(snap_path):
                os.remove(snap_path)

        # 5. Student cannot shrink proctoring event duration to 0
        conn = database.get_db()
        ev_row = conn.execute("""
            SELECT e.id, e.duration_sec, a.student_id
            FROM proctoring_events e
            JOIN exam_attempts a ON e.attempt_id = a.id
            WHERE e.duration_sec > 2.0
            ORDER BY e.id DESC LIMIT 1
        """).fetchone()
        conn.close()
        if ev_row:
            patch_res = main.update_proctor_event_duration(
                ev_row["id"],
                main.EventUpdateDuration(duration_sec=0.0),
                user={"id": ev_row["student_id"], "role": "STUDENT"},
            )
            self.assertGreaterEqual(patch_res["duration_sec"], ev_row["duration_sec"])

    def test_11_portals_registration_and_profiles(self):
        """Verify separate portals, self-registration, professor approval, personal profiles, and courses."""
        from fastapi import HTTPException
        import time

        ts = str(int(time.time() * 1000))[-6:]
        stu_nid = f"501{ts}"
        stu_code = f"404{ts}"

        # 1. Student self-registration activates immediately
        reg_stu = main.register_user(main.RegisterRequest(
            full_name="زهرا موسوی",
            national_id=stu_nid,
            student_code=stu_code,
            email=f"zahra.{ts}@dental.ac.ir",
            phone_number="09121112233",
            department="بخش پریودانتیکس",
            academic_rank="سال پنجم",
            password="mypassword123",
            role="STUDENT",
        ))
        self.assertFalse(reg_stu["pending_approval"])
        self.assertIsNotNone(reg_stu["access_token"])
        self.assertEqual(reg_stu["user"]["student_code"], stu_code)

        # Login with personal student_code in STUDENT portal succeeds
        stu_login = main.login(main.LoginRequest(identifier=stu_code, password="mypassword123", portal="STUDENT"))
        self.assertEqual(stu_login["user"]["id"], reg_stu["user"]["id"])

        # Student cannot log into PROFESSOR or ADMIN portals
        with self.assertRaises(HTTPException) as wrong_portal:
            main.login(main.LoginRequest(identifier=stu_code, password="mypassword123", portal="PROFESSOR"))
        self.assertEqual(wrong_portal.exception.status_code, 403)

        # 2. Professor self-registration without invite code waits for Admin approval
        prof_nid = f"601{ts}"
        prof_code = f"PRF-{ts}"
        reg_prof = main.register_user(main.RegisterRequest(
            full_name="دکتر بهرام کریمی",
            national_id=prof_nid,
            employee_code=prof_code,
            email=f"dr.karimi.{ts}@dental.ac.ir",
            phone_number="09123334455",
            department="بخش پریودانتیکس",
            academic_rank="دانشیار",
            password="profpass123",
            role="PROFESSOR",
        ))
        self.assertTrue(reg_prof["pending_approval"])
        self.assertIsNone(reg_prof["access_token"])

        with self.assertRaises(HTTPException) as pending_ctx:
            main.login(main.LoginRequest(identifier=prof_code, password="profpass123", portal="PROFESSOR"))
        self.assertEqual(pending_ctx.exception.status_code, 403)

        # Admin approves professor -> professor can log into PROFESSOR portal with employee_code
        main.update_user_status(reg_prof["user"]["id"], main.UserStatusUpdateRequest(is_active=1), self.admin_user)
        prof_login = main.login(main.LoginRequest(identifier=prof_code, password="profpass123", portal="PROFESSOR"))
        self.assertEqual(prof_login["user"]["role"], "PROFESSOR")

        # Professor cannot log into STUDENT portal
        with self.assertRaises(HTTPException) as prof_wrong_portal:
            main.login(main.LoginRequest(identifier=prof_code, password="profpass123", portal="STUDENT"))
        self.assertEqual(prof_wrong_portal.exception.status_code, 403)

        # 3. Personal profile update + password change + course creation
        upd = main.update_my_profile(
            main.ProfileUpdateRequest(phone_number="09129998877", academic_rank="سال آخر"),
            stu_login["user"],
        )
        self.assertEqual(upd["user"]["phone_number"], "09129998877")

        main.change_my_password(
            main.ChangePasswordRequest(current_password="mypassword123", new_password="newpass456"),
            stu_login["user"],
        )
        new_login = main.login(main.LoginRequest(identifier=stu_code, password="newpass456", portal="STUDENT"))
        self.assertIn("access_token", new_login)

        course_res = main.create_course(
            main.CourseCreateRequest(title="جراحی پریو پیشرفته", code=f"PERIO-{ts}", department="بخش پریودانتیکس"),
            prof_login["user"],
        )
        self.assertIn("id", course_res)

        # 4. Student history & Admin exams listing & SPA portal file serving
        hist = main.get_student_exam_history(self.student_user)
        self.assertGreaterEqual(len(hist), 1)
        admin_exams = main.list_all_admin_exams(self.admin_user)
        self.assertGreaterEqual(len(admin_exams), 1)
        spa_resp = main.serve_portal_spa()
        self.assertTrue(os.path.isfile(spa_resp.path))

    def test_12_security_hardening_v2(self):
        """Verify magic-byte + 5MB upload validation, cookie-based WS auth, and no-localStorage token handling."""
        from fastapi import HTTPException
        from io import BytesIO
        from starlette.datastructures import UploadFile

        # 1. Spoofed non-image uploaded as .jpg must be rejected (400)
        fake_img = UploadFile(filename="evil.jpg", file=BytesIO(b"<script>alert(1)</script>"))
        with self.assertRaises(HTTPException) as bad_ctx:
            main.upload_question_image(file=fake_img, user=self.prof_user)
        self.assertEqual(bad_ctx.exception.status_code, 400)

        # 2. Oversized upload (> 5MB) must be rejected (413)
        oversized = UploadFile(filename="big.jpg", file=BytesIO(b"\xff\xd8\xff" + b"A" * (5 * 1024 * 1024 + 10)))
        with self.assertRaises(HTTPException) as big_ctx:
            main.upload_question_image(file=oversized, user=self.prof_user)
        self.assertEqual(big_ctx.exception.status_code, 413)

        # 3. Valid JPEG magic-byte upload succeeds and cleans up
        good_img = UploadFile(filename="clinic.jpg", file=BytesIO(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00"))
        up_res = main.upload_question_image(file=good_img, user=self.prof_user)
        self.assertTrue(up_res["image_url"].startswith("/uploads/q_") and up_res["image_url"].endswith(".jpg"))
        saved_file = os.path.join(database.UPLOADS_DIR, os.path.basename(up_res["image_url"]))
        if os.path.exists(saved_file):
            os.remove(saved_file)

        # 4. WebSocket cookie authentication works without URL query token
        prof_tok = main.create_access_token({"user_id": self.prof_user["id"], "role": "PROFESSOR"})
        class _DummyWS:
            def __init__(self, cookies):
                self.cookies = cookies
                self.headers = {}
                self.query_params = {}
        ws_user = main._authenticate_websocket_user(_DummyWS({"perio_token": prof_tok}))
        self.assertIsNotNone(ws_user)
        self.assertEqual(ws_user["id"], self.prof_user["id"])

        # 5. Frontend JS no longer reads/stores tokens in localStorage or WS ?token=
        frontend_dir = os.path.join(os.path.dirname(__file__), "web", "frontend", "js")
        for fname in ("app.js", "proctor-ai.js"):
            with open(os.path.join(frontend_dir, fname), "r", encoding="utf-8") as f:
                js_src = f.read()
            self.assertNotIn("localStorage.getItem(\"perio_token\")", js_src)
            self.assertNotIn("localStorage.setItem(\"perio_token\"", js_src)
            self.assertNotIn("?token=", js_src)


if __name__ == "__main__":
    unittest.main()
