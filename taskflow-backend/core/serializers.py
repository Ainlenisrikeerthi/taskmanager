from .models import Assignment, Notification, Task, TaskComment, User


def user_data(user):
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "role": user.role,
        "createdAt": user.created_at,
    }


def task_data(task):
    return {
        "id": task.id,
        "title": task.title,
        "description": task.description,
        "instructions": task.instructions,
        "deadline": task.deadline,
        "proofRequirement": task.proof_requirement,
        "status": task.status,
        "taskType": task.task_type or "GENERAL",
        "difficulty": task.difficulty,
        "starterCode": task.starter_code,
        "createdById": task.created_by_id,
        "createdByName": task.created_by.name if task.created_by_id else None,
        "assignedCount": Assignment.objects.filter(task_id=task.id, is_active=True).count(),
        "completedCount": Assignment.objects.filter(task_id=task.id, status="COMPLETED", is_active=True).count(),
        "createdAt": task.created_at,
        "updatedAt": task.updated_at,
    }


def assignment_data(assignment):
    return {
        "id": assignment.id,
        "taskId": assignment.task_id,
        "task": task_data(assignment.task),
        "userId": assignment.user_id,
        "user": user_data(assignment.user),
        "status": assignment.status,
        "proofUrl": assignment.proof_url,
        "isActive": assignment.is_active,
        "assignedAt": assignment.assigned_at,
        "submittedAt": assignment.submitted_at,
        "removedAt": assignment.removed_at,
        "removedReason": assignment.removed_reason,
    }


def notification_data(notification):
    return {
        "id": notification.id,
        "type": notification.type,
        "title": notification.title,
        "message": notification.message,
        "isRead": notification.is_read,
        "createdAt": notification.created_at,
        "taskId": notification.task_id,
    }


def comment_data(comment):
    return {
        "id": comment.id,
        "taskId": comment.task_id,
        "userId": comment.user_id,
        "userName": comment.user.name,
        "userRole": comment.user.role,
        "message": comment.message,
        "createdAt": comment.created_at,
        "updatedAt": comment.updated_at,
    }
