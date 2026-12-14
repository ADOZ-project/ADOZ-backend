from sqlalchemy import delete
from sqlalchemy.orm import Session

from ..models import Comment, Notification, TaskReview


def delete_task_children(db: Session, task_ids: list[int]) -> None:
    """할 일을 지우기 전에, 그 할 일을 가리키는 코멘트·승인 기록·알림을 먼저 정리 (MySQL 외래키 오류 방지)"""
    if task_ids:
        db.execute(delete(Comment).where(Comment.task_id.in_(task_ids)))
        db.execute(delete(TaskReview).where(TaskReview.task_id.in_(task_ids)))
        db.execute(delete(Notification).where(Notification.task_id.in_(task_ids)))
