import base64
import time

import bcrypt
import jwt
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from .models import Assignment, Task, User


class TaskFlowApiTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create(
            name="Admin",
            email="admin@example.com",
            password_hash=bcrypt.hashpw(b"password123", bcrypt.gensalt()).decode(),
            role="ADMIN",
        )
        self.user = User.objects.create(
            name="User",
            email="user@example.com",
            password_hash=bcrypt.hashpw(b"password123", bcrypt.gensalt()).decode(),
            role="USER",
        )
        self.client = APIClient()

    def authenticate(self, email):
        response = self.client.post(
            "/api/auth/login",
            {"email": email, "password": "password123"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.data['token']}")

    def create_published_task(self):
        self.authenticate(self.admin.email)
        response = self.client.post(
            "/api/admin/tasks",
            {
                "title": "Test task",
                "description": "Complete the task",
                "deadline": "2027-01-01",
                "status": "PUBLISHED",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        return response.data

    def test_auth_returns_compatible_bearer_response(self):
        self.authenticate(self.user.email)
        response = self.client.get("/api/auth/me")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["email"], self.user.email)

    @override_settings(JWT_SECRET=base64.b64encode(b"legacy-signing-secret-that-is-long-enough").decode())
    def test_accepts_base64_decoded_java_jwt_signing_key(self):
        secret = base64.b64decode("bGVnYWN5LXNpZ25pbmctc2VjcmV0LXRoYXQtaXMtbG9uZy1l"
                                  "bm91Z2g=")
        token = jwt.encode(
            {"sub": self.user.email, "exp": int(time.time()) + 600},
            secret,
            algorithm="HS256",
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        response = self.client.get("/api/auth/me")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["id"], self.user.id)

    def test_admin_can_publish_task_and_user_can_assign_once(self):
        task = self.create_published_task()
        self.authenticate(self.user.email)
        available = self.client.get("/api/tasks")
        self.assertEqual(available.status_code, 200)
        self.assertEqual(available.data[0]["taskType"], "GENERAL")

        assigned = self.client.post(f"/api/assignments/assign?taskId={task['id']}", {}, format="json")
        self.assertEqual(assigned.status_code, 201)
        self.assertEqual(assigned.data["status"], "ASSIGNED_NOT_STARTED")
        self.assertEqual(Assignment.objects.filter(user=self.user, task_id=task["id"], is_active=True).count(), 1)

        duplicate = self.client.post(f"/api/assignments/assign?taskId={task['id']}", {}, format="json")
        self.assertEqual(duplicate.status_code, 400)

    def test_non_admin_cannot_create_task(self):
        self.authenticate(self.user.email)
        response = self.client.post(
            "/api/admin/tasks",
            {"title": "Unauthorized", "description": "No", "deadline": "2027-01-01"},
            format="json",
        )
        self.assertEqual(response.status_code, 403)

    def test_completion_requires_http_proof_url(self):
        task = self.create_published_task()
        self.authenticate(self.user.email)
        assignment = self.client.post(f"/api/assignments/assign?taskId={task['id']}", {}, format="json")
        invalid = self.client.patch(
            f"/api/assignments/{assignment.data['id']}/status",
            {"status": "COMPLETED", "proofUrl": "javascript:alert(1)"},
            format="json",
        )
        self.assertEqual(invalid.status_code, 400)
