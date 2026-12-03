import json
import logging
import secrets
import smtplib
from datetime import datetime as datetime_class, timedelta, timezone as datetime_timezone
from urllib.parse import urlparse

import bcrypt
import jwt
from django.conf import settings
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import StreamingHttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import APIException, AuthenticationFailed, NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .models import Assignment, Notification, PasswordResetToken, Task, TaskComment, User
from .serializers import assignment_data, comment_data, notification_data, task_data, user_data

logger = logging.getLogger(__name__)


class ServiceUnavailable(APIException):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_detail = "A required backend service is not configured."
    default_code = "service_unavailable"


class Conflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The request conflicts with existing data."
    default_code = "conflict"


def _token(user):
    now = datetime_class.now(datetime_timezone.utc)
    return jwt.encode(
        {"sub": user.email, "iat": now, "exp": now + timedelta(seconds=settings.JWT_EXPIRATION_SECONDS)},
        settings.JWT_SECRET,
        algorithm="HS256",
    )


def _auth_data(user):
    return {"token": _token(user), "type": "Bearer", **{key: user_data(user)[key] for key in ("id", "name", "email", "role")}}


def _required(data, field, label=None):
    value = data.get(field)
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValidationError({field: f"{label or field} is required."})
    return value.strip() if isinstance(value, str) else value


def _admin(request):
    if request.user.role != "ADMIN":
        raise PermissionDenied("You do not have permission to perform this action.")


def _get_task(task_id):
    try:
        return Task.objects.select_related("created_by").get(pk=task_id)
    except Task.DoesNotExist as exc:
        raise NotFound(f"Task not found with id: {task_id}") from exc


def _get_assignment(assignment_id):
    try:
        return Assignment.objects.select_related("task", "task__created_by", "user").get(pk=assignment_id)
    except Assignment.DoesNotExist as exc:
        raise NotFound(f"Assignment not found with id: {assignment_id}") from exc


def _notify(user, kind, title, message, task=None):
    return Notification.objects.create(user=user, type=kind, title=title, message=message, task=task)


def _notify_users(users, kind, title, message, task=None):
    Notification.objects.bulk_create(
        [Notification(user=user, type=kind, title=title, message=message, task=task) for user in users]
    )


def _task_payload(data, task=None, creator=None):
    fields = ("title", "description", "instructions", "deadline", "proofRequirement", "taskType", "difficulty", "starterCode", "status")
    values = {}
    for field in fields:
        if field in data:
            values[field] = data[field]
    if task is None:
        values["title"] = _required(data, "title")
        values["description"] = _required(data, "description")
        values["deadline"] = _required(data, "deadline")
        values["created_by"] = creator
        values["status"] = str(values.get("status") or "DRAFT").upper()
    aliases = {
        "proofRequirement": "proof_requirement",
        "taskType": "task_type",
        "starterCode": "starter_code",
    }
    for key in ("title", "description"):
        if key in values and isinstance(values[key], str):
            values[key] = values[key].strip()
            if task is not None and not values[key]:
                values.pop(key)
    if "taskType" in values:
        values["taskType"] = str(values["taskType"] or "GENERAL").upper()
    if "status" in values:
        values["status"] = str(values["status"] or "DRAFT").upper()
        if values["status"] not in ("DRAFT", "PUBLISHED"):
            raise ValidationError({"status": "Invalid task status."})
    return {aliases.get(key, key[0].lower() + key[1:] if key in ("taskType", "starterCode") else key): value for key, value in values.items()}


def _assignment_list(queryset):
    return [assignment_data(row) for row in queryset]


@api_view(["POST"])
@permission_classes([AllowAny])
def auth_login(request):
    email = str(request.data.get("email", "")).strip().lower()
    password = request.data.get("password", "")
    user = User.objects.filter(email=email).first()
    try:
        valid = user is not None and bcrypt.checkpw(str(password).encode(), user.password_hash.encode())
    except (ValueError, TypeError):
        valid = False
    if not valid:
        raise AuthenticationFailed("Invalid email or password.")
    return Response(_auth_data(user))


@api_view(["POST"])
@permission_classes([AllowAny])
def auth_register(request):
    name = _required(request.data, "name")
    email = _required(request.data, "email").lower()
    password = _required(request.data, "password")
    if len(password) < 6:
        raise ValidationError({"password": "Password must be at least 6 characters long."})
    if User.objects.filter(email=email).exists():
        raise Conflict(f"Email is already registered: {email}")
    user = User.objects.create(
        name=name,
        email=email,
        password_hash=bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode(),
        role="USER",
    )
    return Response(_auth_data(user), status=status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes([AllowAny])
def auth_google(request):
    google_id = _required(request.data, "googleId")
    email = _required(request.data, "email").lower()
    name = _required(request.data, "name")
    user = User.objects.filter(google_id=google_id).first() or User.objects.filter(email=email).first()
    if user:
        if not user.google_id:
            user.google_id = google_id
            user.save(update_fields=["google_id", "updated_at"])
    else:
        user = User.objects.create(
            name=name,
            email=email,
            password_hash=bcrypt.hashpw(secrets.token_urlsafe(32).encode(), bcrypt.gensalt()).decode(),
            google_id=google_id,
            role="USER",
        )
    return Response(_auth_data(user))


@api_view(["GET"])
def auth_me(request):
    return Response(user_data(request.user))


@api_view(["POST"])
@permission_classes([AllowAny])
def forgot_password(request):
    email = _required(request.data, "email").lower()
    user = User.objects.filter(email=email).first()
    if not user:
        raise NotFound("No TaskFlow account was found with that email address.")
    token = secrets.token_urlsafe(32)
    PasswordResetToken.objects.filter(email=email).delete()
    PasswordResetToken.objects.create(token=token, email=email, expires_at=timezone.now() + timedelta(hours=1))
    link = f"{settings.FRONTEND_URL}/reset-password?token={token}"
    send_mail(
        "TaskFlow password reset",
        f"Hello {user.name}, reset your password using this link: {link}",
        settings.DEFAULT_FROM_EMAIL,
        [email],
        fail_silently=False,
    )
    return Response({"message": "Password reset email sent successfully.", "delivered": True})


@api_view(["POST"])
@permission_classes([AllowAny])
def reset_password(request):
    token = _required(request.data, "token")
    password = _required(request.data, "newPassword")
    if len(password) < 6:
        raise ValidationError({"newPassword": "New password must be at least 6 characters long."})
    reset = PasswordResetToken.objects.filter(token=token).first()
    if not reset or reset.used or reset.expires_at < timezone.now():
        raise ValidationError("Invalid or expired password reset link. Please request a new one.")
    user = User.objects.filter(email=reset.email).first()
    if not user:
        raise NotFound("User not found for this reset token.")
    user.password_hash = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
    user.save(update_fields=["password_hash", "updated_at"])
    reset.used = True
    reset.save(update_fields=["used"])
    return Response({"message": "Your password has been reset successfully. You can now sign in with your new password."})


@api_view(["GET", "PUT"])
def user_me(request):
    user = request.user
    if request.method == "GET":
        return Response(user_data(user))
    if "name" in request.data:
        user.name = _required(request.data, "name")
        user.save(update_fields=["name", "updated_at"])
    return Response(user_data(user))


@api_view(["GET"])
def user_by_id(request, user_id):
    _admin(request)
    user = User.objects.filter(pk=user_id).first()
    if not user:
        raise NotFound("User not found.")
    return Response(user_data(user))


@api_view(["GET"])
def user_list(request):
    _admin(request)
    return Response([user_data(user) for user in User.objects.order_by("id")])


@api_view(["GET", "POST"])
def tasks(request):
    if request.method == "GET":
        return Response([task_data(task) for task in Task.objects.filter(status="PUBLISHED").select_related("created_by").order_by("id")])
    _admin(request)
    with transaction.atomic():
        task = Task.objects.create(**_task_payload(request.data, creator=request.user))
        if task.status == "PUBLISHED":
            _notify_users(User.objects.filter(role="USER"), "TASK_PUBLISHED", "New task published", f'A new task “{task.title}” is now available.', task)
    return Response(task_data(task), status=status.HTTP_201_CREATED)


@api_view(["GET", "PUT", "DELETE", "PATCH"])
def task_detail(request, task_id):
    task = _get_task(task_id)
    if request.method == "GET":
        return Response(task_data(task))
    _admin(request)
    if request.method == "DELETE":
        task.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
    if request.method == "PATCH":
        was_published = task.status == "PUBLISHED"
        task.status = "PUBLISHED"
    else:
        was_published = task.status == "PUBLISHED"
        for field, attr in (
            ("title", "title"), ("description", "description"), ("instructions", "instructions"),
            ("deadline", "deadline"), ("proofRequirement", "proof_requirement"), ("taskType", "task_type"),
            ("difficulty", "difficulty"), ("starterCode", "starter_code"), ("status", "status"),
        ):
            if field in request.data and request.data[field] is not None:
                setattr(task, attr, request.data[field])
        task.status = str(task.status).upper()
        if task.status not in ("DRAFT", "PUBLISHED"):
            raise ValidationError({"status": "Invalid task status."})
    task.save()
    if task.status == "PUBLISHED":
        if not was_published:
            _notify_users(User.objects.filter(role="USER"), "TASK_PUBLISHED", "Task published", f"“{task.title}” is now available.", task)
        else:
            recipients = User.objects.filter(assignments__task=task, assignments__is_active=True).distinct()
            _notify_users(recipients, "TASK_UPDATED", "Task updated", f"“{task.title}” has been updated.", task)
    return Response(task_data(task))


@api_view(["GET", "POST"])
def admin_tasks(request):
    if request.method == "POST":
        _admin(request)
        with transaction.atomic():
            task = Task.objects.create(**_task_payload(request.data, creator=request.user))
            if task.status == "PUBLISHED":
                _notify_users(
                    User.objects.filter(role="USER"),
                    "TASK_PUBLISHED",
                    "New task published",
                    f'A new task “{task.title}” is now available.',
                    task,
                )
        return Response(task_data(task), status=status.HTTP_201_CREATED)
    _admin(request)
    return Response([task_data(task) for task in Task.objects.select_related("created_by").order_by("id")])


@api_view(["GET", "POST"])
def my_assignments(request):
    if request.method == "GET":
        queryset = Assignment.objects.filter(user=request.user, is_active=True).select_related("task", "task__created_by", "user")
        return Response(_assignment_list(queryset.order_by("-assigned_at")))
    task_id = request.query_params.get("taskId") or request.data.get("taskId")
    if not task_id:
        raise ValidationError("Task ID must be provided via query param taskId or in body")
    task = _get_task(task_id)
    if task.status != "PUBLISHED":
        raise ValidationError("Cannot assign a task that is not published.")
    try:
        row = Assignment.objects.create(task=task, user=request.user)
    except IntegrityError as exc:
        raise ValidationError("You already have an active assignment for this task.") from exc
    _notify(request.user, "ASSIGNMENT_CREATED", "Task assigned", f"You assigned yourself to “{task.title}”.", task)
    return Response(assignment_data(row), status=status.HTTP_201_CREATED)


@api_view(["GET"])
def my_all_assignments(request):
    queryset = Assignment.objects.filter(user=request.user).select_related("task", "task__created_by", "user")
    return Response(_assignment_list(queryset.order_by("-assigned_at")))


@api_view(["POST"])
def assign_task_path(request, task_id):
    if request.method != "POST":
        return Response(status=status.HTTP_405_METHOD_NOT_ALLOWED)
    task = _get_task(task_id)
    if task.status != "PUBLISHED":
        raise ValidationError("Cannot assign a task that is not published.")
    try:
        row = Assignment.objects.create(task=task, user=request.user)
    except IntegrityError as exc:
        raise ValidationError("You already have an active assignment for this task.") from exc
    _notify(request.user, "ASSIGNMENT_CREATED", "Task assigned", f"You assigned yourself to “{task.title}”.", task)
    return Response(assignment_data(row), status=status.HTTP_201_CREATED)


def _remove_assignment(row, reason=None, admin=False):
    if not row.is_active:
        raise ValidationError("This assignment is already inactive or removed.")
    row.is_active = False
    row.status = "REMOVED"
    row.removed_at = timezone.now()
    row.removed_reason = (reason or "").strip() or ("Removed by administrator" if admin else "Self-unassigned by user")
    row.save()
    title = "Assignment removed" if admin else "Task unassigned"
    message = f'Your assignment for “{row.task.title}” was removed by an administrator.' if admin else f'Your assignment for “{row.task.title}” was removed.'
    _notify(row.user, "ASSIGNMENT_REMOVED", title, message, row.task)
    return row


@api_view(["GET", "DELETE", "POST", "PATCH", "PUT"])
def assignment_detail(request, assignment_id=None):
    if assignment_id is None:
        assignment_id = request.data.get("id")
        if not assignment_id:
            raise ValidationError("Assignment ID is required in request body")
    row = _get_assignment(assignment_id)
    if request.method == "GET":
        if row.user_id != request.user.id and request.user.role != "ADMIN":
            raise PermissionDenied("You are not authorized to view this assignment.")
        return Response(assignment_data(row))
    if request.method in ("DELETE", "POST"):
        if row.user_id != request.user.id and request.user.role != "ADMIN":
            raise PermissionDenied("You can only unassign your own tasks.")
        return Response(assignment_data(_remove_assignment(row)))
    if row.user_id != request.user.id and request.user.role != "ADMIN":
        raise PermissionDenied("You can only update your own assignments.")
    if not row.is_active:
        raise ValidationError("Cannot update an inactive or removed assignment.")
    payload = request.data
    target = str(payload.get("status", "")).strip().upper()
    target = {"IN_PROGRESS": "STARTED_NOT_COMPLETED", "STARTED": "STARTED_NOT_COMPLETED", "ASSIGNED": "ASSIGNED_NOT_STARTED", "NOT_STARTED": "ASSIGNED_NOT_STARTED"}.get(target, target)
    if target not in ("ASSIGNED_NOT_STARTED", "STARTED_NOT_COMPLETED", "COMPLETED"):
        raise ValidationError("Invalid assignment status.")
    if target == "COMPLETED":
        proof = str(payload.get("proofUrl") or "").strip()
        if not proof or urlparse(proof).scheme not in ("http", "https") or not urlparse(proof).netloc:
            raise ValidationError("Proof URL must be a valid HTTP or HTTPS URL.")
        row.proof_url = proof
        row.submitted_at = timezone.now()
    elif "proofUrl" in payload:
        row.proof_url = str(payload["proofUrl"] or "").strip()
    old_status = row.status
    row.status = target
    row.save()
    if target == "COMPLETED" and old_status != "COMPLETED":
        _notify(row.user, "TASK_COMPLETED", "Task completed", f"You completed “{row.task.title}”.", row.task)
        _notify_users(User.objects.filter(role="ADMIN"), "TASK_COMPLETED", "Task completed", f"{row.user.name} completed “{row.task.title}”.", row.task)
    return Response(assignment_data(row))


@api_view(["DELETE"])
def unassign_by_task(request, task_id):
    row = Assignment.objects.filter(user=request.user, task_id=task_id, is_active=True).select_related("task", "task__created_by", "user").first()
    if not row:
        raise NotFound(f"No active assignment found for task id: {task_id}")
    return Response(assignment_data(_remove_assignment(row)))


@api_view(["GET"])
def assignment_proof(request, assignment_id):
    row = _get_assignment(assignment_id)
    if row.user_id != request.user.id and request.user.role != "ADMIN":
        raise PermissionDenied("You are not authorized to view this assignment.")
    return Response({"assignmentId": str(row.id), "proofUrl": row.proof_url or ""})


@api_view(["GET"])
def admin_dashboard(request):
    _admin(request)
    active = Assignment.objects.filter(is_active=True)
    recent = Assignment.objects.select_related("task", "task__created_by", "user").order_by("-assigned_at")[:10]
    return Response({
        "totalTasks": Task.objects.count(),
        "totalUsers": User.objects.count(),
        "totalAssignments": active.count(),
        "completedAssignments": active.filter(status="COMPLETED").count(),
        "inProgressAssignments": active.filter(status="STARTED_NOT_COMPLETED").count(),
        "notStartedAssignments": active.filter(status="ASSIGNED_NOT_STARTED").count(),
        "recentAssignments": _assignment_list(recent),
    })


@api_view(["GET"])
def admin_assignments(request):
    _admin(request)
    queryset = Assignment.objects.select_related("task", "task__created_by", "user")
    search = request.query_params.get("searchTerm", "").strip()
    status_filter = request.query_params.get("status", "").strip().upper()
    status_filter = {"IN_PROGRESS": "STARTED_NOT_COMPLETED", "STARTED": "STARTED_NOT_COMPLETED", "ASSIGNED": "ASSIGNED_NOT_STARTED", "NOT_STARTED": "ASSIGNED_NOT_STARTED"}.get(status_filter, status_filter)
    task_id = request.query_params.get("taskId")
    if search:
        queryset = queryset.filter(Q(user__name__icontains=search) | Q(user__email__icontains=search))
    if status_filter:
        queryset = queryset.filter(status=status_filter)
    if task_id:
        queryset = queryset.filter(task_id=task_id)
    return Response(_assignment_list(queryset.order_by("-assigned_at")))


@api_view(["GET"])
def admin_task_assignments(request, task_id):
    _admin(request)
    queryset = Assignment.objects.filter(task_id=task_id).select_related("task", "task__created_by", "user")
    return Response(_assignment_list(queryset.order_by("-assigned_at")))


@api_view(["GET"])
def admin_user_assignments(request, user_id):
    _admin(request)
    queryset = Assignment.objects.filter(user_id=user_id).select_related("task", "task__created_by", "user")
    return Response(_assignment_list(queryset.order_by("-assigned_at")))


@api_view(["DELETE", "POST"])
def admin_remove_assignment(request, assignment_id):
    _admin(request)
    row = _get_assignment(assignment_id)
    original_status = row.status
    updated = _remove_assignment(row, request.data.get("reason"), admin=True)
    if settings.EMAIL_HOST_USER and settings.EMAIL_HOST_PASSWORD:
        try:
            send_mail(
                f'TaskFlow assignment removed: {row.task.title}',
                (
                    f"Hello {row.user.name},\n\n"
                    f"Your assignment for “{row.task.title}” was removed by an administrator.\n"
                    f"Previous status: {original_status}\n"
                    f"Reason: {updated.removed_reason or 'No reason provided'}"
                ),
                settings.DEFAULT_FROM_EMAIL,
                [row.user.email],
                fail_silently=False,
            )
        except (OSError, smtplib.SMTPException):
            logger.exception("Assignment removal email failed for assignment %s", assignment_id)
    else:
        logger.warning("Assignment %s removed, but SMTP credentials are not configured", assignment_id)
    return Response(assignment_data(updated))


@api_view(["GET", "POST"])
def task_comments(request, task_id):
    task = _get_task(task_id)
    if request.method == "GET":
        rows = TaskComment.objects.filter(task=task).select_related("user").order_by("created_at")
        return Response([comment_data(row) for row in rows])
    message = _required(request.data, "message")
    row = TaskComment.objects.create(task=task, user=request.user, message=message)
    return Response(comment_data(row), status=status.HTTP_201_CREATED)


@api_view(["DELETE"])
def task_comment_detail(request, task_id, comment_id):
    comment = TaskComment.objects.filter(pk=comment_id, task_id=task_id).select_related("user").first()
    if not comment:
        raise NotFound("Comment not found.")
    if comment.user_id != request.user.id and request.user.role != "ADMIN":
        raise PermissionDenied("You can only delete your own comments.")
    comment.delete()
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["GET", "PATCH"])
def notifications(request, notification_id=None):
    if request.method == "GET":
        rows = Notification.objects.filter(user=request.user).select_related("task")[:50]
        return Response([notification_data(row) for row in rows])
    if notification_id is None:
        Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
        return Response(status=status.HTTP_204_NO_CONTENT)
    row = Notification.objects.filter(pk=notification_id).first()
    if not row:
        raise NotFound("Notification not found.")
    if row.user_id != request.user.id:
        raise PermissionDenied("You cannot update this notification.")
    row.is_read = True
    row.save(update_fields=["is_read"])
    return Response(notification_data(row))


@api_view(["GET"])
def notification_unread_count(request):
    return Response({"count": Notification.objects.filter(user=request.user, is_read=False).count()})


def notification_stream(request):
    last_id = Notification.objects.filter(user=request.user).order_by("-id").values_list("id", flat=True).first() or 0

    def events():
        nonlocal last_id
        yield "event: connected\ndata: ok\n\n"
        while True:
            rows = Notification.objects.filter(user_id=request.user.id, id__gt=last_id).order_by("id")[:100]
            for row in rows:
                last_id = row.id
                yield f"event: notification\ndata: {json.dumps(notification_data(row), default=str)}\n\n"
            yield ": keep-alive\n\n"
            import time
            time.sleep(15)

    response = StreamingHttpResponse(events(), content_type="text/event-stream")
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response


@api_view(["GET"])
def notification_stream_view(request):
    return notification_stream(request)


@api_view(["GET", "PUT"])
def coding_visible_tests(request, task_id):
    task = _get_task(task_id)
    if task.task_type != "CODING":
        raise ValidationError("This is not a coding task.")
    from .models import CodingTestCase
    if request.method == "PUT":
        _admin(request)
        if not isinstance(request.data, list):
            raise ValidationError("A list of test cases is required.")
        with transaction.atomic():
            CodingTestCase.objects.filter(task=task).delete()
            rows = []
            for index, item in enumerate(request.data):
                input_value = _required(item, "input")
                output_value = _required(item, "expectedOutput")
                rows.append(CodingTestCase(task=task, input=input_value, expected_output=output_value, hidden=bool(item.get("hidden")), sort_order=index))
            CodingTestCase.objects.bulk_create(rows)
        cases = CodingTestCase.objects.filter(task=task).order_by("sort_order", "id")
        return Response([{"id": row.id, "input": row.input, "expectedOutput": row.expected_output, "hidden": row.hidden} for row in cases])
    rows = CodingTestCase.objects.filter(task=task, hidden=False).order_by("sort_order", "id")
    return Response([{"id": row.id, "input": row.input, "expectedOutput": row.expected_output, "hidden": False} for row in rows])


@api_view(["PUT"])
def coding_save_tests(request, task_id):
    _admin(request)
    task = _get_task(task_id)
    if not isinstance(request.data, list):
        raise ValidationError("A list of test cases is required.")
    from .models import CodingTestCase
    with transaction.atomic():
        CodingTestCase.objects.filter(task=task).delete()
        rows = []
        for index, item in enumerate(request.data):
            input_value = _required(item, "input")
            output_value = _required(item, "expectedOutput")
            rows.append(CodingTestCase(task=task, input=input_value, expected_output=output_value, hidden=bool(item.get("hidden")), sort_order=index))
        CodingTestCase.objects.bulk_create(rows)
    rows = CodingTestCase.objects.filter(task=task).order_by("sort_order", "id")
    return Response([{"id": row.id, "input": row.input, "expectedOutput": row.expected_output, "hidden": row.hidden} for row in rows])


@api_view(["POST"])
def coding_not_configured(request, task_id=None):
    raise ServiceUnavailable("Code execution is not configured in the Django backend. Configure an isolated code-runner service before enabling run or submit.")


@api_view(["POST"])
def coding_generation_not_configured(request):
    raise ServiceUnavailable("AI coding-task generation is not configured in the Django backend.")


@api_view(["GET"])
def coding_submissions(request):
    from .models import CodeSubmission
    rows = CodeSubmission.objects.filter(user=request.user).select_related("task").order_by("-submitted_at")
    return Response([_submission_data(row) for row in rows])


@api_view(["POST"])
def coding_create_task(request):
    _admin(request)
    test_cases = request.data.get("testCases")
    if not isinstance(test_cases, list) or not test_cases:
        raise ValidationError("Add at least one test case before saving")
    for index, case in enumerate(test_cases, 1):
        input_value = _required(case, "input")
        expected = _required(case, "expectedOutput")
        combined = f"{input_value} {expected}".lower()
        if "edit_" in combined or "sample input" in combined or "sample output" in combined:
            raise ValidationError(f"Test case {index} still contains a placeholder.")
    payload = {
        "title": request.data.get("title"),
        "description": request.data.get("description"),
        "instructions": request.data.get("instructions"),
        "deadline": request.data.get("deadline"),
        "proofRequirement": "Code submission required",
        "taskType": "CODING",
        "difficulty": request.data.get("difficulty"),
        "starterCode": request.data.get("starterCode"),
        "status": request.data.get("status", "DRAFT"),
    }
    task = Task.objects.create(**_task_payload(payload, creator=request.user))
    from .models import CodingTestCase
    CodingTestCase.objects.bulk_create([
        CodingTestCase(task=task, input=case["input"], expected_output=case["expectedOutput"], hidden=bool(case.get("hidden")), sort_order=index)
        for index, case in enumerate(test_cases)
    ])
    return Response(task_data(task), status=status.HTTP_201_CREATED)


def _submission_data(row):
    return {
        "id": row.id, "taskId": row.task_id, "taskTitle": row.task.title, "userName": row.user.name,
        "language": row.language, "score": row.score, "correctnessScore": row.correctness_score,
        "efficiencyScore": row.efficiency_score, "qualityScore": row.quality_score,
        "passedTests": row.passed_tests, "totalTests": row.total_tests, "feedback": row.feedback,
        "timeComplexity": row.time_complexity, "spaceComplexity": row.space_complexity,
        "submittedAt": row.submitted_at,
    }


@api_view(["GET"])
@permission_classes([AllowAny])
def coding_leaderboard(request):
    from .models import CodeSubmission
    limit = min(50, max(1, int(request.query_params.get("limit", 20))))
    best_scores = {}
    for row in CodeSubmission.objects.select_related("user").order_by("-submitted_at"):
        user = best_scores.setdefault(row.user_id, {"userId": row.user_id, "userName": row.user.name, "tasks": {}})
        user["tasks"][row.task_id] = max(user["tasks"].get(row.task_id, 0), row.score)
    leaderboard = []
    for entry in best_scores.values():
        scores = list(entry.pop("tasks").values())
        total = round(sum(scores), 1)
        leaderboard.append({**entry, "totalScore": total, "solved": sum(score > 0 for score in scores), "averageScore": round(total / len(scores), 1) if scores else 0})
    leaderboard.sort(key=lambda item: item["totalScore"], reverse=True)
    for rank, entry in enumerate(leaderboard, 1):
        entry["rank"] = rank
    return Response(leaderboard[:limit])
