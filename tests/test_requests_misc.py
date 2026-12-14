from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine, select, text

from app.database import Base, SessionLocal
from app.migrate import ensure_columns
from app.models import AiComment, Comment, Notification, Team
from app.services import ai
from tests.helpers import signup, team_of

MEETING = """국다인: 자료조사는 내가 금요일까지 할게요.
박하준: 발표 자료는 제가 만들게요.
"""


def _meeting(c, tid, h, raw=MEETING):
    return c.post(f"/teams/{tid}/meetings", json={"raw_text": raw}, headers=h).json()


# ------------------------------------------------------------------ 동의 / 확정 시각
def test_agree_and_confirmed_at(client):
    c = client
    team, (a, b, z), ids = team_of(c, 3)
    tid = team["id"]
    m = _meeting(c, tid, a)
    mid = m["id"]
    assert m["confirmed_at"] is None and m["agreed_user_ids"] == []

    r = c.post(f"/meetings/{mid}/agree", headers=b)
    assert r.status_code == 200 and r.json() == {"agreed_user_ids": [ids["박하준"]], "member_count": 3}
    assert c.post(f"/meetings/{mid}/agree", headers=b).json()["agreed_user_ids"] == [ids["박하준"]]  # 중복 호출 OK
    assert c.get(f"/meetings/{mid}", headers=a).json()["agreed_user_ids"] == [ids["박하준"]]
    assert c.post(f"/meetings/{mid}/agree", headers=signup(c, "외부", "o@x.com")).status_code == 403
    assert c.post("/meetings/9999/agree", headers=a).status_code == 404

    # 배분이 바뀌면 동의가 초기화됨
    task = m["tasks"][0]
    assert c.patch(f"/tasks/{task['id']}", json={"assignee_id": ids["최서연"]}, headers=a).status_code == 200
    assert c.get(f"/meetings/{mid}", headers=a).json()["agreed_user_ids"] == []

    for h in (a, b, z):
        r = c.post(f"/meetings/{mid}/agree", headers=h)
    assert sorted(r.json()["agreed_user_ids"]) == sorted(ids.values())

    # 확정 → confirmed_at(UTC, Z). 이후 동의는 409
    r = c.post(f"/meetings/{mid}/confirm", headers=a)
    assert r.status_code == 200 and r.json()["confirmed_at"].endswith("Z")
    first = r.json()["confirmed_at"]
    assert c.post(f"/meetings/{mid}/confirm", headers=a).json()["confirmed_at"] == first  # 다시 눌러도 시각 유지
    assert c.post(f"/meetings/{mid}/agree", headers=a).status_code == 409
    assert c.get(f"/meetings/{mid}", headers=b).json()["confirmed_at"] == first
    assert c.get(f"/teams/{tid}/meetings", headers=b).json()[0]["confirmed_at"] == first

    # 팀을 나간 사람의 동의는 목록에서 빠짐
    assert c.delete(f"/teams/{tid}/members/{ids['최서연']}", headers=z).status_code == 204
    assert ids["최서연"] not in c.get(f"/meetings/{mid}", headers=a).json()["agreed_user_ids"]


def test_confirm_does_not_require_agreement(client):
    """동의 단계를 건너뛰고 바로 확정하는 기존 흐름도 그대로 동작"""
    team, (a, b), _ = team_of(client, 2)
    m = _meeting(client, team["id"], a)
    assert client.post(f"/meetings/{m['id']}/confirm", headers=a).status_code == 200


def test_agreements_reset_on_draft_add_and_delete(client):
    c = client
    team, (a, b), ids = team_of(c, 2)
    tid = team["id"]
    m = _meeting(c, tid, a)
    c.post(f"/meetings/{m['id']}/agree", headers=b)
    r = c.post(f"/teams/{tid}/tasks", json={"title": "추가", "meeting_id": m["id"]}, headers=a)
    assert r.status_code == 201
    assert c.get(f"/meetings/{m['id']}", headers=a).json()["agreed_user_ids"] == []
    c.post(f"/meetings/{m['id']}/agree", headers=b)
    assert c.delete(f"/tasks/{r.json()['id']}", headers=a).status_code == 204
    assert c.get(f"/meetings/{m['id']}", headers=a).json()["agreed_user_ids"] == []
    # 동의가 남은 회의록도 삭제 가능
    c.post(f"/meetings/{m['id']}/agree", headers=b)
    assert c.delete(f"/meetings/{m['id']}", headers=a).status_code == 204


# ------------------------------------------------------------------ 룰렛 다시 돌리기
def test_reroll_once_per_task(client):
    c = client
    team, (a, b, z), ids = team_of(c, 3)
    m = _meeting(c, team["id"], a)
    t1, t2 = m["tasks"][0], m["tasks"][1]
    assert t1["reroll_used"] is False

    r = c.patch(f"/tasks/{t1['id']}", json={"reroll": True, "assignee_id": ids["최서연"]}, headers=b)
    assert r.status_code == 200 and r.json()["reroll_used"] is True and r.json()["assignee_id"] == ids["최서연"]
    r = c.patch(f"/tasks/{t1['id']}", json={"reroll": True, "assignee_id": ids["박하준"]}, headers=a)
    assert r.status_code == 409 and "한 번만" in r.json()["detail"]
    # 거절된 요청은 배정도 바꾸지 않음
    assert c.get(f"/tasks/{t1['id']}", headers=a).json()["assignee_id"] == ids["최서연"]
    # 다른 할 일은 별개로 1번씩
    assert c.patch(f"/tasks/{t2['id']}", json={"reroll": True}, headers=a).status_code == 200
    assert c.patch(f"/tasks/{t2['id']}", json={"reroll": False, "title": "수정"}, headers=a).status_code == 200  # false는 무시

    # 확정된 할 일은 다시 돌릴 수 없음
    c.post(f"/meetings/{m['id']}/confirm", headers=a)
    assert c.patch(f"/tasks/{t1['id']}", json={"reroll": True}, headers=a).status_code == 409


# ------------------------------------------------------------------ 할 일 카테고리·설명·진행률
def test_task_category_description_progress(client):
    c = client
    team, (a, b, z), ids = team_of(c, 3)
    tid = team["id"]
    body = {"title": "사용자 인터뷰 질문지 작성", "assignee_id": ids["박하준"], "category": "기획",
            "description": "실제 대학생들의 협업 경험을 알아봐요."}
    t = c.post(f"/teams/{tid}/tasks", json=body, headers=a).json()
    assert (t["category"], t["description"], t["progress"], t["comment_count"]) == ("기획", body["description"], 0, 0)
    assert c.post(f"/teams/{tid}/tasks", json={**body, "category": "가" * 21}, headers=a).status_code == 422
    assert c.post(f"/teams/{tid}/tasks", json={**body, "description": "가" * 201}, headers=a).status_code == 422
    plain = c.post(f"/teams/{tid}/tasks", json={"title": "x", "assignee_id": ids["박하준"]}, headers=a).json()
    assert plain["category"] is None and plain["description"] is None

    # 진행률: 담당자·팀장만, 0~100
    assert c.patch(f"/tasks/{t['id']}", json={"progress": 75}, headers=b).json()["progress"] == 75
    assert c.patch(f"/tasks/{t['id']}", json={"progress": 80}, headers=a).json()["progress"] == 80
    assert c.patch(f"/tasks/{t['id']}", json={"progress": 10}, headers=z).status_code == 403
    assert c.patch(f"/tasks/{t['id']}", json={"progress": 101}, headers=b).status_code == 422
    assert c.patch(f"/tasks/{t['id']}", json={"progress": -1}, headers=b).status_code == 422
    assert c.patch(f"/tasks/{t['id']}", json={"progress": 0}, headers=b).json()["progress"] == 0

    # 카테고리·설명 수정은 확정된 할 일에서는 팀장만, ""이면 지움
    assert c.patch(f"/tasks/{t['id']}", json={"category": "개발"}, headers=b).status_code == 403
    r = c.patch(f"/tasks/{t['id']}", json={"category": "개발", "description": ""}, headers=a).json()
    assert r["category"] == "개발" and r["description"] is None
    assert c.patch(f"/tasks/{t['id']}", json={"category": ""}, headers=a).json()["category"] is None

    # 확정 전 초안에는 진행률 불가
    m = _meeting(c, tid, a)
    assert c.patch(f"/tasks/{m['tasks'][0]['id']}", json={"progress": 10}, headers=a).status_code == 409


# ------------------------------------------------------------------ 코멘트
def test_comments(client):
    c = client
    team, (a, b), ids = team_of(c, 2)
    tid = team["id"]
    task = c.post(f"/teams/{tid}/tasks", json={"title": "작업", "assignee_id": ids["박하준"]}, headers=a).json()
    c.patch("/me", json={"character": "o"}, headers=b)

    r = c.post(f"/teams/{tid}/comments", json={"content": "기여도 로직 API 연동 완료했어요.", "task_id": task["id"]}, headers=b)
    assert r.status_code == 201
    j = r.json()
    assert (j["name"], j["task_id"], j["user_id"], j["character"]) == ("박하준", task["id"], ids["박하준"], "o")
    assert j["created_at"].endswith("Z")
    c.post(f"/teams/{tid}/comments", json={"content": "팀 공지"}, headers=a)  # task_id 없음 = 팀 공용

    allc = c.get(f"/teams/{tid}/comments", headers=a).json()
    assert [x["content"] for x in allc] == ["팀 공지", "기여도 로직 API 연동 완료했어요."]  # 최신순
    only = c.get(f"/teams/{tid}/comments", params={"task_id": task["id"]}, headers=a).json()
    assert [x["id"] for x in only] == [j["id"]]
    assert c.get(f"/tasks/{task['id']}", headers=a).json()["comment_count"] == 1
    assert c.get(f"/me/tasks", headers=b).json()[0]["comment_count"] == 1

    assert c.post(f"/teams/{tid}/comments", json={"content": "x" * 201}, headers=a).status_code == 422
    assert c.post(f"/teams/{tid}/comments", json={"content": "   "}, headers=a).status_code == 422
    assert c.post(f"/teams/{tid}/comments", json={"content": "안녕", "task_id": 9999}, headers=a).status_code == 404
    other, (oa,), _ = team_of_other(c)
    assert c.post(f"/teams/{tid}/comments", json={"content": "남의 팀", "task_id": task["id"]}, headers=oa).status_code == 403
    other_task = c.post(f"/teams/{other['id']}/tasks", json={"title": "t", "assignee_id": other["members"][0]["user_id"]},
                        headers=oa).json()
    assert c.post(f"/teams/{tid}/comments", json={"content": "다른 팀 할 일", "task_id": other_task["id"]},
                  headers=a).status_code == 404
    assert c.get(f"/teams/{tid}/comments", headers=oa).status_code == 403

    # 코멘트·알림이 딸린 할 일도 삭제 가능 (MySQL은 외래키 때문에 먼저 정리해야 함)
    assert any(n["task_id"] == task["id"] for n in c.get("/me/notifications", headers=b).json())  # 배정 알림
    assert c.delete(f"/tasks/{task['id']}", headers=a).status_code == 204
    with SessionLocal() as db:
        assert db.scalars(select(Comment).where(Comment.task_id == task["id"])).all() == []
        assert db.scalars(select(Notification).where(Notification.task_id == task["id"])).all() == []


def team_of_other(c):
    h = signup(c, "다른팀장", "other@x.com")
    team = c.post("/teams", json={"name": "다른팀"}, headers=h).json()
    return team, (h,), {}


# ------------------------------------------------------------------ 미리보기
def test_meeting_preview(client):
    c = client
    team, (a, b), ids = team_of(c, 2)
    raw = """국다인: 자료조사는 내가 금요일까지 할게요. 그리고 일정도 정리할게요.
박하준: 발표 자료는 제가 만들게요.
국다인: 좋아요 그럼 다음 주에 봐요
"""
    # 팀 없이도 동작 (user_id는 null)
    r = c.post("/meetings/preview", json={"raw_text": raw}, headers=a)
    assert r.status_code == 200
    j = r.json()
    assert {t["assignee_name"] for t in j["tasks"]} == {"국다인", "박하준"} and all(t["title"] for t in j["tasks"])
    assert [s["name"] for s in j["share"]] == ["국다인", "박하준"] and all(s["user_id"] is None for s in j["share"])
    assert abs(sum(s["ratio"] for s in j["share"]) - 1) < 0.01 and j["share"][0]["ratio"] > j["share"][1]["ratio"]
    # 팀을 주면 user_id가 채워짐 (별칭 '다인'도 같은 사람)
    j = c.post("/meetings/preview", json={"raw_text": raw.replace("박하준:", "하준:"), "team_id": team["id"]}, headers=a).json()
    assert {(s["name"], s["user_id"]) for s in j["share"]} == {("국다인", ids["국다인"]), ("박하준", ids["박하준"])}
    # 아무것도 저장하지 않음
    assert c.get(f"/teams/{team['id']}/meetings", headers=a).json() == []
    assert c.get(f"/teams/{team['id']}/tasks", params={"include_draft": True}, headers=a).json() == []
    # 입력 검증·권한
    assert c.post("/meetings/preview", json={"raw_text": raw, "team_id": team["id"]}, headers=signup(c, "외부", "o@x.com")).status_code == 403
    assert c.post("/meetings/preview", json={"raw_text": ""}, headers=a).status_code == 422
    assert c.post("/meetings/preview", json={"raw_text": raw}).status_code == 401
    # 발언이 없는 텍스트
    assert c.post("/meetings/preview", json={"raw_text": "그냥 메모"}, headers=a).json() == {"tasks": [], "share": []}


# ------------------------------------------------------------------ 피드백 지표 · AI 코멘트 · 시각 형식
def test_feedback_metrics_and_ai_comment_cache(client, monkeypatch):
    c = client
    team, (a, b), ids = team_of(c, 2)
    tid = team["id"]
    calls = []
    real = ai.generate_comments
    monkeypatch.setattr(ai, "generate_comments", lambda name, scores: calls.append(1) or real(name, scores))

    t = c.post(f"/teams/{tid}/tasks", json={"title": "보고서", "assignee_id": ids["박하준"], "difficulty": 3}, headers=a).json()
    base = c.get(f"/teams/{tid}/contributions", headers=a).json()
    assert all(s["feedback_count"] == 0 and s["feedback_share"] == 0 and s["ai_comment"] for s in base)
    assert len(calls) == 1
    c.get(f"/teams/{tid}/contributions", headers=b)
    assert len(calls) == 1  # 수치가 그대로면 캐시된 코멘트 사용

    # b가 완료 제출 → a가 보완 요청 후 승인, 코멘트 1개 → a의 피드백 3회
    c.patch(f"/tasks/{t['id']}", json={"status": "REVIEW"}, headers=b)
    c.post(f"/tasks/{t['id']}/reject", json={"reason": "표 추가"}, headers=a)
    c.patch(f"/tasks/{t['id']}", json={"status": "REVIEW"}, headers=b)
    c.post(f"/tasks/{t['id']}/approve", headers=a)
    c.post(f"/teams/{tid}/comments", json={"content": "수고했어요", "task_id": t["id"]}, headers=a)
    s = {x["name"]: x for x in c.get(f"/teams/{tid}/contributions", headers=a).json()}
    assert (s["국다인"]["feedback_count"], s["국다인"]["feedback_share"]) == (3, 1.0)
    assert (s["박하준"]["feedback_count"], s["박하준"]["feedback_share"]) == (0, 0.0)
    assert len(calls) == 2  # 수치가 바뀌어서 다시 생성
    assert "종합 기여도 100.0%" in s["박하준"]["ai_comment"]  # 새 수치로 다시 만든 코멘트
    with SessionLocal() as db:
        assert len(db.scalars(select(AiComment).where(AiComment.team_id == tid)).all()) == 2  # 팀원당 1행만 유지
    # 종합 기여도 점수에는 피드백이 섞이지 않음: 점수 항목은 그대로 (회의·할 일·업로드 기반)
    assert round(s["박하준"]["total"], 1) == 100.0


def test_times_are_utc_with_z(client):
    c = client
    team, (a, b), ids = team_of(c, 2)
    t = c.post(f"/teams/{team['id']}/tasks", json={"title": "작업", "assignee_id": ids["박하준"]}, headers=a).json()
    c.patch(f"/tasks/{t['id']}", json={"status": "REVIEW"}, headers=b)
    assert c.get(f"/tasks/{t['id']}", headers=a).json()["completed_at"].endswith("Z")  # 이후 GET에서도 Z
    assert c.get("/me/tasks", headers=b).json()[0]["completed_at"].endswith("Z")
    assert all(n["created_at"].endswith("Z") for n in c.get("/me/notifications", headers=a).json())
    c.post(f"/tasks/{t['id']}/approve", headers=a)
    hist = c.get(f"/teams/{team['id']}/contributions/history", headers=a).json()
    assert hist and all(h["at"].endswith("Z") for h in hist)


# ------------------------------------------------------------------ 기존 DB 보강(마이그레이션)
def test_ensure_columns_upgrades_old_schema(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with eng.begin() as conn:  # 옛 버전 users 테이블 + 기존 가입자
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, name VARCHAR(30) NOT NULL, email VARCHAR(255) NOT NULL,"
                          " password_hash VARCHAR(255) NOT NULL, fcm_token VARCHAR(512), created_at DATETIME NOT NULL)"))
        conn.execute(text("INSERT INTO users (id, name, email, password_hash, created_at) VALUES (1,'옛유저','old@x.com','h','2026-01-01')"))
        conn.execute(text("CREATE TABLE tasks (id INTEGER PRIMARY KEY, team_id INTEGER NOT NULL, title VARCHAR(300) NOT NULL,"
                          " difficulty INTEGER NOT NULL, status VARCHAR(10) NOT NULL, created_at DATETIME NOT NULL)"))
        conn.execute(text("INSERT INTO tasks (id, team_id, title, difficulty, status, created_at) VALUES (1,1,'옛 할 일',2,'TODO','2026-01-01')"))
    added = ensure_columns(eng, Base.metadata)
    assert {"users.character", "users.email_verified", "users.google_sub", "tasks.progress", "tasks.reroll_used",
            "tasks.category", "tasks.description"} <= set(added)
    with eng.connect() as conn:
        assert conn.execute(text("SELECT email_verified, character FROM users")).one() == (1, None)  # 기존 가입자는 인증된 상태
        assert conn.execute(text("SELECT progress, reroll_used, category FROM tasks")).one() == (0, 0, None)
    assert ensure_columns(eng, Base.metadata) == []  # 두 번째 실행은 아무것도 하지 않음


def test_backfill_invite_expiry(client):
    from app.main import _backfill_invite_expiry

    with SessionLocal() as db:
        db.add(Team(name="옛팀", invite_code="OLDOLD", invite_expires_at=None))
        db.commit()
        _backfill_invite_expiry(db)
        t = db.scalar(select(Team).where(Team.invite_code == "OLDOLD"))
        assert t.invite_expires_at is not None
