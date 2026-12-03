from django.db import models


class User(models.Model):
    name = models.CharField(max_length=255)
    email = models.EmailField(unique=True)
    password_hash = models.CharField(max_length=255)
    google_id = models.CharField(max_length=255, null=True, blank=True)
    role = models.CharField(max_length=50, default="USER")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def is_authenticated(self):
        return True

    @property
    def is_anonymous(self):
        return False

    class Meta:
        db_table = "users"


class Task(models.Model):
    title = models.CharField(max_length=255)
    description = models.TextField()
    instructions = models.TextField(null=True, blank=True)
    deadline = models.DateField()
    proof_requirement = models.CharField(max_length=255, null=True, blank=True)
    task_type = models.CharField(max_length=40, default="GENERAL")
    difficulty = models.CharField(max_length=80, null=True, blank=True)
    starter_code = models.TextField(null=True, blank=True)
    status = models.CharField(max_length=50, default="DRAFT")
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, db_column="created_by")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "tasks"


class Assignment(models.Model):
    task = models.ForeignKey(Task, on_delete=models.CASCADE)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    status = models.CharField(max_length=50, default="ASSIGNED_NOT_STARTED")
    proof_url = models.CharField(max_length=500, null=True, blank=True)
    is_active = models.BooleanField(default=True)
    assigned_at = models.DateTimeField(auto_now_add=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    removed_at = models.DateTimeField(null=True, blank=True)
    removed_reason = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "assignments"
        indexes = [models.Index(fields=["user", "task", "is_active"], name="asgn_usr_task_active_idx")]
        constraints = [
            models.UniqueConstraint(fields=["user", "task"], condition=models.Q(is_active=True), name="unique_active_user_task")
        ]


class TaskComment(models.Model):
    task = models.ForeignKey(Task, on_delete=models.CASCADE)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "task_comments"
        ordering = ["created_at"]


class Notification(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    task = models.ForeignKey(Task, null=True, blank=True, on_delete=models.CASCADE)
    type = models.CharField(max_length=50)
    title = models.CharField(max_length=180)
    message = models.TextField()
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "notifications"
        ordering = ["-created_at"]


class PasswordResetToken(models.Model):
    token = models.CharField(max_length=255, unique=True)
    email = models.EmailField()
    expires_at = models.DateTimeField()
    used = models.BooleanField(default=False)

    class Meta:
        db_table = "password_reset_tokens"


class CodingTestCase(models.Model):
    task = models.ForeignKey(Task, on_delete=models.CASCADE)
    input = models.TextField()
    expected_output = models.TextField()
    hidden = models.BooleanField(default=False)
    sort_order = models.IntegerField(default=0)

    class Meta:
        db_table = "coding_test_cases"
        ordering = ["sort_order", "id"]


class CodeSubmission(models.Model):
    task = models.ForeignKey(Task, on_delete=models.CASCADE)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    language = models.CharField(max_length=40)
    code = models.TextField()
    passed_tests = models.IntegerField(default=0)
    total_tests = models.IntegerField(default=0)
    score = models.FloatField(default=0)
    correctness_score = models.FloatField(default=0)
    efficiency_score = models.FloatField(default=0)
    quality_score = models.FloatField(default=0)
    time_complexity = models.CharField(max_length=80, blank=True)
    space_complexity = models.CharField(max_length=80, blank=True)
    feedback = models.TextField(blank=True)
    submitted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "code_submissions"
