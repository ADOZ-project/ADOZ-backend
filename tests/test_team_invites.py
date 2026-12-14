from datetime import date, timedelta

from sqlalchemy import select

from app.database import SessionLocal
from app.models import Team
from app.timeutil import utcnow
from tests.helpers import signup, team_of


def _set_team(team_id, **kw):
    with SessionLocal() as db:
        t = db.get(Team, team_id)
        for k, v in kw.items():
            setattr(t, k, v)
        db.commit()


def test_team_fields_and_member_profile(client):
    c = client
    a = signup(c, "국다인", "a@x.com")
    team = c.post("/teams", json={"name": "소프트웨어 챌린지", "subject": "소프트웨어 (디자인 3조)"}, headers=a).json()
    assert team["subject"] == "소프트웨어 (디자인 3조)" and team["max_members"] == 8
    assert team["created_at"].endswith("Z") and team["invite_expires_at"].endswith("Z")
    exp = utcnow() + timedelta(days=7)
    assert abs(__import__("datetime").datetime.fromisoformat(team["invite_expires_at"].replace("Z", "+00:00")) - exp).total_seconds() < 60

    assert c.patch(f"/teams/{team['id']}", json={"subject": "자료구조"}, headers=a).json()["subject"] == "자료구조"
    assert c.patch(f"/teams/{team['id']}", json={"subject": ""}, headers=a).json()["subject"] is None

    # 역할 설명(position) / 캐릭터
    uid = team["members"][0]["user_id"]
    r = c.patch(f"/teams/{team['id']}/members/{uid}", json={"position": "UI/UX 설계"}, headers=a)
    assert r.status_code == 200 and r.json()["position"] == "UI/UX 설계"
    c.patch("/me", json={"character": "a"}, headers=a)
    m = c.get(f"/teams/{team['id']}", headers=a).json()["members"][0]
    assert m["position"] == "UI/UX 설계" and m["character"] == "a"


def test_member_position_permissions(client):
    team, (a, b, z), ids = team_of(client, 3)
    tid = team["id"]
    assert client.patch(f"/teams/{tid}/members/{ids['박하준']}", json={"position": "개발"}, headers=b).status_code == 200  # 본인
    assert client.patch(f"/teams/{tid}/members/{ids['박하준']}", json={"position": "x"}, headers=a).status_code == 200  # 팀장
    assert client.patch(f"/teams/{tid}/members/{ids['박하준']}", json={"position": "x"}, headers=z).status_code == 403  # 다른 팀원
    outsider = signup(client, "외부", "o@x.com")
    assert client.patch(f"/teams/{tid}/members/{ids['박하준']}", json={"position": "x"}, headers=outsider).status_code == 403


def test_invite_preview_public(client):
    c = client
    team, (a, b), ids = team_of(c, 2, name="소프트웨어 챌린지")
    tid = team["id"]
    # 다음 마감: 가장 가까운 미래 마감 (초안·완료·지난 마감 제외)
    soon, later, past = date.today() + timedelta(days=1), date.today() + timedelta(days=5), date.today() - timedelta(days=2)
    for title, due in (("나중", later), ("곧", soon), ("지난", past)):
        c.post(f"/teams/{tid}/tasks", json={"title": title, "assignee_id": ids["박하준"], "due_date": due.isoformat()}, headers=a)

    r = c.get(f"/invites/{team['invite_code']}")  # 토큰 없이
    assert r.status_code == 200
    p = r.json()
    assert p["team_name"] == "소프트웨어 챌린지" and p["inviter_name"] == "국다인"
    assert p["member_count"] == 2 and p["max_members"] == 8 and p["is_full"] is False
    assert {m["name"] for m in p["members"]} == {"국다인", "박하준"}
    assert p["next_due"] == {"title": "곧", "due_date": soon.isoformat()}
    assert p["expires_at"].endswith("Z")
    assert "invite_code" not in p
    assert c.get(f"/invites/{team['invite_code'].lower()}").status_code == 200  # 소문자도 허용

    assert c.get("/invites/ZZZZZZ").status_code == 404
    _set_team(tid, invite_expires_at=utcnow() - timedelta(minutes=1))
    assert c.get(f"/invites/{team['invite_code']}").status_code == 410


def test_join_limits(client):
    c = client
    team, hs, _ = team_of(c, 8)  # 정원 8명 가득
    tid, code = team["id"], team["invite_code"]
    p = c.get(f"/invites/{code}").json()
    assert p["member_count"] == 8 and p["is_full"] is True

    ninth = signup(c, "아홉째", "n9@x.com")
    r = c.post("/teams/join", json={"invite_code": code}, headers=ninth)
    assert r.status_code == 403 and r.json()["detail"] == "팀이 꽉 찼어요"
    # 이미 참여한 사람은 (정원이 차 있어도) 409로 구분
    assert c.post("/teams/join", json={"invite_code": code}, headers=hs[1]).status_code == 409

    # 만료된 코드 → 410
    _set_team(tid, invite_expires_at=utcnow() - timedelta(minutes=1))
    assert c.post("/teams/join", json={"invite_code": code}, headers=ninth).status_code == 410
    assert c.post("/teams/join", json={"invite_code": "ZZZZZZ"}, headers=ninth).status_code == 404


def test_renew_invite_code(client):
    c = client
    team, (a, b), _ = team_of(c, 2)
    tid, old = team["id"], team["invite_code"]
    _set_team(tid, invite_expires_at=utcnow() - timedelta(days=1))
    assert c.post(f"/teams/{tid}/invite-code/renew", headers=b).status_code == 403  # 팀장만
    new = c.post(f"/teams/{tid}/invite-code/renew", headers=a).json()
    assert new["invite_code"] != old
    assert c.get(f"/invites/{old}").status_code == 404
    assert c.get(f"/invites/{new['invite_code']}").status_code == 200
    late = signup(c, "늦둥이", "late@x.com")
    assert c.post("/teams/join", json={"invite_code": new["invite_code"]}, headers=late).status_code == 200


def test_user_search(client):
    c = client
    team, (a, b), ids = team_of(c, 2)
    signup(c, "정재희", "jaehee.jung@e-mirim.hs.kr")
    signup(c, "정재우", "jw@x.com")
    r = c.get("/users/search", params={"q": "정재"}, headers=a).json()
    assert [u["name"] for u in r] == ["정재우", "정재희"]
    masked = {u["name"]: u["email"] for u in r}
    assert masked["정재희"] == "ja***@e-mirim.hs.kr" and masked["정재우"] == "j***@x.com"  # 일부만 보임 (아이디가 짧으면 더 적게)
    assert all("id" in u and "character" in u for u in r)
    # 이메일을 정확히 입력하면 그대로 보임 (부분 이메일로는 못 찾음)
    r = c.get("/users/search", params={"q": "Jaehee.Jung@e-mirim.hs.kr"}, headers=a).json()
    assert len(r) == 1 and r[0]["email"] == "jaehee.jung@e-mirim.hs.kr"
    assert c.get("/users/search", params={"q": "jaehee"}, headers=a).json() == []
    # 본인 제외, 2글자 미만 거절, 로그인 필요, % 같은 와일드카드는 글자 그대로 취급
    assert c.get("/users/search", params={"q": "국다"}, headers=a).json() == []
    assert c.get("/users/search", params={"q": "정"}, headers=a).status_code == 422
    assert c.get("/users/search", params={"q": "%%"}, headers=a).json() == []
    assert c.get("/users/search", params={"q": "정재"}).status_code == 401
    # team_id를 주면 이미 팀원인 사람은 제외 (그 팀 팀원만 가능)
    assert c.get("/users/search", params={"q": "박하", "team_id": team["id"]}, headers=a).json() == []
    assert len(c.get("/users/search", params={"q": "박하"}, headers=a).json()) == 1
    outsider = signup(c, "외부", "out@x.com")
    assert c.get("/users/search", params={"q": "박하", "team_id": team["id"]}, headers=outsider).status_code == 403


def test_direct_invite_flow(client):
    c = client
    team, (a, b), ids = team_of(c, 2)
    tid = team["id"]
    z = signup(c, "정재희", "z@x.com")
    zid = c.get("/me", headers=z).json()["id"]

    # 팀원 누구나 초대 가능 → 팀 정보에 pending으로 표시, 상대에게 알림
    r = c.post(f"/teams/{tid}/invites", json={"user_id": zid}, headers=b)
    assert r.status_code == 201 and r.json()["status"] == "pending" and r.json()["name"] == "정재희"
    pend = c.get(f"/teams/{tid}", headers=a).json()["pending_invites"]
    assert [(p["user_id"], p["status"]) for p in pend] == [(zid, "pending")]
    notes = c.get("/me/notifications", headers=z).json()
    assert any(n["kind"] == "invited" and "박하준" in n["message"] for n in notes)

    # 중복 초대 / 이미 팀원 / 본인 / 없는 사용자
    assert c.post(f"/teams/{tid}/invites", json={"user_id": zid}, headers=a).status_code == 409
    assert c.post(f"/teams/{tid}/invites", json={"user_id": ids["박하준"]}, headers=a).status_code == 409
    assert c.post(f"/teams/{tid}/invites", json={"user_id": ids["국다인"]}, headers=a).status_code == 422
    assert c.post(f"/teams/{tid}/invites", json={"user_id": 9999}, headers=a).status_code == 422
    assert c.post(f"/teams/{tid}/invites", json={"user_id": zid}, headers=z).status_code == 403  # 팀원이 아님

    # 받은 초대 목록 → 수락
    mine = c.get("/me/invites", headers=z).json()
    assert len(mine) == 1 and mine[0]["team_name"] == "팀" and mine[0]["inviter_name"] == "박하준"
    assert c.post(f"/me/invites/{mine[0]['id']}/accept", headers=a).status_code == 404  # 남의 초대
    r = c.post(f"/me/invites/{mine[0]['id']}/accept", headers=z)
    assert r.status_code == 200 and {m["name"] for m in r.json()["members"]} == {"국다인", "박하준", "정재희"}
    assert r.json()["pending_invites"] == []
    assert c.get("/me/invites", headers=z).json() == []
    assert c.post(f"/me/invites/{mine[0]['id']}/accept", headers=z).status_code == 404  # 다시 수락 불가
    assert any(n["kind"] == "invite_accepted" for n in c.get("/me/notifications", headers=b).json())  # 초대한 사람에게 알림


def test_direct_invite_decline_and_reinvite(client):
    c = client
    team, (a,), _ = team_of(c, 1)
    tid = team["id"]
    z = signup(c, "정재희", "z@x.com")
    zid = c.get("/me", headers=z).json()["id"]
    inv = c.post(f"/teams/{tid}/invites", json={"user_id": zid}, headers=a).json()
    assert c.post(f"/me/invites/{inv['id']}/decline", headers=z).status_code == 204
    assert c.get(f"/teams/{tid}", headers=a).json()["pending_invites"] == []
    assert c.get("/me/invites", headers=z).json() == []
    again = c.post(f"/teams/{tid}/invites", json={"user_id": zid}, headers=a)  # 거절 후 다시 초대 가능
    assert again.status_code == 201
    assert len(c.get("/me/invites", headers=z).json()) == 1


def test_direct_invite_respects_capacity(client):
    c = client
    team, hs, _ = team_of(c, 8)
    z = signup(c, "아홉째", "n9@x.com")
    zid = c.get("/me", headers=z).json()["id"]
    assert c.post(f"/teams/{team['id']}/invites", json={"user_id": zid}, headers=hs[0]).status_code == 403  # 정원 초과

    # 초대를 받은 뒤 그 사이에 정원이 차면 수락할 때 403
    team2, hs2, _ = team_of_named(c, 7)
    inv = c.post(f"/teams/{team2['id']}/invites", json={"user_id": zid}, headers=hs2[0]).json()
    late = signup(c, "끼어든사람", "late@x.com")
    assert c.post("/teams/join", json={"invite_code": team2["invite_code"]}, headers=late).status_code == 200
    r = c.post(f"/me/invites/{inv['id']}/accept", headers=z)
    assert r.status_code == 403 and r.json()["detail"] == "팀이 꽉 찼어요"


def team_of_named(c, n):
    """team_of와 같지만 이메일이 겹치지 않게 (같은 테스트에서 팀을 두 번 만들 때)"""
    hs = [signup(c, f"팀B{i}", f"b{i}@x.com") for i in range(n)]
    team = c.post("/teams", json={"name": "B팀"}, headers=hs[0]).json()
    for h in hs[1:]:
        c.post("/teams/join", json={"invite_code": team["invite_code"]}, headers=h)
    return team, hs, {}
