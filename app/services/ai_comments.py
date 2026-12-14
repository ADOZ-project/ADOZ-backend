"""팀원별 AI 평가 코멘트 (캐시)

기여도 수치가 그대로면 이전에 만든 코멘트를 다시 쓰고, 수치가 바뀐 뒤 처음 요청할 때만 새로 만든다.
(AI 호출은 느리고 비용이 들므로 /contributions를 열 때마다 호출하지 않기 위함)
"""
import hashlib
import json

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import AiComment
from . import ai


def fingerprint(scores) -> str:
    facts = [(s.user_id, s.name, round(s.total, 1), round(s.speech_share, 3), round(s.task_share, 3),
              round(s.upload_share, 3), None if s.on_time_rate is None else round(s.on_time_rate, 2),
              s.tasks_done, s.tasks_assigned) for s in sorted(scores, key=lambda x: x.user_id)]
    return hashlib.sha256(json.dumps(facts, ensure_ascii=False).encode()).hexdigest()


def comments_for(db: Session, team_id: int, team_name: str, scores: list) -> dict[int, str]:
    """user_id -> 코멘트"""
    if not scores:
        return {}
    fp = fingerprint(scores)
    rows = {r.user_id: r for r in db.scalars(select(AiComment).where(AiComment.team_id == team_id))}
    if all(s.user_id in rows and rows[s.user_id].fingerprint == fp for s in scores):
        return {s.user_id: rows[s.user_id].comment for s in scores}

    comments = ai.generate_comments(team_name, scores)
    for s in scores:
        text = comments.get(s.user_id, "")[:600]
        if s.user_id in rows:
            rows[s.user_id].fingerprint, rows[s.user_id].comment = fp, text
        else:
            db.add(AiComment(team_id=team_id, user_id=s.user_id, fingerprint=fp, comment=text))
    try:
        db.commit()
    except IntegrityError:  # 동시에 요청한 다른 요청이 먼저 저장함 → 결과만 돌려주면 됨
        db.rollback()
    return comments
