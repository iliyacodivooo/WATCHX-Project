"""
Automated Verification Suite using pure in-memory ASGI dispatch.
Zero network sockets, zero external dependencies, 100% sandbox safe.
"""

import sys
import os
import unittest
import json
import asyncio
from urllib.parse import urlparse

# Add backend directory to sys.path
backend_dir = os.path.join(os.path.dirname(__file__), "web", "backend")
sys.path.insert(0, backend_dir)

from main import app
from database import init_db, get_db


class ASGIClient:
    """Lightweight in-memory ASGI test client."""
    def __init__(self, asgi_app):
        self.app = asgi_app

    def request(self, method: str, path: str, json_data=None, headers=None):
        return asyncio.run(self._async_request(method, path, json_data, headers))

    async def _async_request(self, method: str, path: str, json_data=None, headers=None):
        headers = headers or {}
        raw_headers = []
        for k, v in headers.items():
            raw_headers.append((k.lower().encode("latin-1"), v.encode("latin-1")))

        body_bytes = b""
        if json_data is not None:
            body_bytes = json.dumps(json_data).encode("utf-8")
            raw_headers.append((b"content-type", b"application/json"))
            raw_headers.append((b"content-length", str(len(body_bytes)).encode("latin-1")))

        parsed = urlparse(path)
        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.0"},
            "http_version": "1.1",
            "method": method.upper(),
            "scheme": "http",
            "path": parsed.path,
            "raw_path": parsed.path.encode("latin-1"),
            "query_string": parsed.query.encode("latin-1"),
            "headers": raw_headers,
            "client": ("127.0.0.1", 12345),
            "server": ("testserver", 80),
        }

        response_status = 200
        response_headers = []
        response_body = bytearray()

        async def receive():
            nonlocal body_bytes
            data = body_bytes
            body_bytes = b""
            return {"type": "http.request", "body": data, "more_body": False}

        async def send(message):
            nonlocal response_status, response_headers, response_body
            if message["type"] == "http.response.start":
                response_status = message["status"]
                response_headers = message.get("headers", [])
            elif message["type"] == "http.response.body":
                response_body.extend(message.get("body", b""))

        await self.app(scope, receive, send)

        text = response_body.decode("utf-8")
        try:
            data = json.loads(text)
        except Exception:
            data = text

        return response_status, data


client = ASGIClient(app)


class TestDentalProctorPlatform(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()

    def test_01_health_and_frontend_serving(self):
        """Verify static frontend index.html is served."""
        status, text = client.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("سامانه جامع آزمون‌های بالینی دندانپزشکی", text)
        self.assertIn("proctor-ai.js", text)

    def test_02_login_student(self):
        """Test student login."""
        status, data = client.request("POST", "/api/auth/login", {
            "national_id": "4011234567",
            "password": "student123"
        })
        self.assertEqual(status, 200)
        self.assertIn("access_token", data)
        self.assertEqual(data["user"]["role"], "STUDENT")
        self.__class__.student_token = data["access_token"]

    def test_03_login_professor(self):
        """Test professor login."""
        status, data = client.request("POST", "/api/auth/login", {
            "national_id": "1002003001",
            "password": "perio123"
        })
        self.assertEqual(status, 200)
        self.assertIn("access_token", data)
        self.assertEqual(data["user"]["role"], "PROFESSOR")
        self.__class__.prof_token = data["access_token"]

    def test_04_login_admin(self):
        """Test admin login and stats retrieval."""
        status, data = client.request("POST", "/api/auth/login", {
            "national_id": "0010020030",
            "password": "admin123"
        })
        self.assertEqual(status, 200)
        admin_token = data["access_token"]

        s_status, stats = client.request("GET", "/api/admin/stats", headers={"Authorization": f"Bearer {admin_token}"})
        self.assertEqual(s_status, 200)
        self.assertGreaterEqual(stats["professors"], 1)
        self.assertGreaterEqual(stats["students"], 2)
        self.assertGreaterEqual(stats["exams"], 1)

    def test_05_student_exam_flow_and_instant_grading(self):
        """Test student starting an exam attempt, submitting correct answers, and receiving instant score."""
        headers = {"Authorization": f"Bearer {self.student_token}"}

        # 1. Fetch available exams
        e_status, exams = client.request("GET", "/api/exams", headers=headers)
        self.assertEqual(e_status, 200)
        self.assertGreaterEqual(len(exams), 1)
        exam_id = exams[0]["id"]

        # 2. Start attempt BEFORE fetching questions
        st_status, start_data = client.request("POST", f"/api/exams/{exam_id}/start", headers=headers)
        self.assertEqual(st_status, 200)
        attempt_id = start_data["attempt_id"]

        # 3. Get exam questions (verify correct answers are stripped for student)
        q_status, exam_det = client.request("GET", f"/api/exams/{exam_id}", headers=headers)
        self.assertEqual(q_status, 200)
        self.assertEqual(len(exam_det["questions"]), 5)
        for q in exam_det["questions"]:
            for choice in q["choices"]:
                self.assertNotIn("is_correct", choice)

        # 4. Fetch actual answer keys from DB to simulate student answering correctly
        conn = get_db()
        c = conn.cursor()
        c.execute("""
        SELECT q.id as qid, c.id as cid
        FROM questions q
        JOIN question_choices c ON q.id = c.question_id
        WHERE q.exam_id = ? AND c.is_correct = 1
        """, (exam_id,))
        correct_map = {row["qid"]: row["cid"] for row in c.fetchall()}
        conn.close()

        answers_payload = [
            {"question_id": qid, "selected_choice_id": cid}
            for qid, cid in correct_map.items()
        ]

        # 5. Submit exam
        sub_status, sub_data = client.request("POST", "/api/exams/submit", {
            "attempt_id": attempt_id,
            "answers": answers_payload
        }, headers=headers)

        self.assertEqual(sub_status, 200)
        self.assertEqual(sub_data["score"], 20.0)
        self.assertTrue(sub_data["passed"])
        self.assertEqual(sub_data["risk_level"], "LOW")

    def test_06_professor_review_attempts(self):
        """Test professor inspecting student attempts and risk assessment."""
        headers = {"Authorization": f"Bearer {self.prof_token}"}
        _, exams = client.request("GET", "/api/exams", headers=headers)
        exam_id = exams[0]["id"]

        att_status, attempts = client.request("GET", f"/api/exams/{exam_id}/attempts", headers=headers)
        self.assertEqual(att_status, 200)
        self.assertGreaterEqual(len(attempts), 1)

        first_att = attempts[0]
        self.assertEqual(first_att["student_name"], "سارا راد (دانشجوی سال ۴)")
        self.assertEqual(first_att["final_score"], 20.0)


if __name__ == "__main__":
    unittest.main()
