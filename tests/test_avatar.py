from sqlalchemy import create_engine, inspect, text

from app.migrate import ensure_columns
from app.database import Base
from tests.helpers import signup, team_of

KEYS = {"character", "character_face", "character_color", "display_name"}


def test_patch_me_avatar_fields(client):
    c = client
    h = signup(c, "국다인", "d@x.com")
    me = c.get("/me", headers=h).json()
    assert KEYS <= me.keys() and me["character_face"] is None and me["display_name"] is None

    r = c.patch("/me", json={"character": "o", "character_face": 3, "character_color": 2, "display_name": " 다인쓰 "},
                headers=h)
    assert r.status_code == 200
    assert {k: r.json()[k] for k in KEYS} == {"character": "o", "character_face": 3, "character_color": 2,
                                               "display_name": "다인쓰"}
    # 보낸 필드만 바뀜
    r = c.patch("/me", json={"character_color": 4}, headers=h).json()
    assert (r["character"], r["character_face"], r["character_color"], r["display_name"]) == ("o", 3, 4, "다인쓰")
    # 빈 문자열이면 이름 지움
    assert c.patch("/me", json={"display_name": ""}, headers=h).json()["display_name"] is None
    # 범위 밖·너무 긴 값은 422
    for bad in ({"character_face": 0}, {"character_face": 5}, {"character_color": 9}, {"display_name": "가" * 21},
                {"character": "x"}):
        assert c.patch("/me", json=bad, headers=h).status_code == 422, bad


def test_avatar_in_team_invite_preview_comments_search(client):
    c = client
    team, (a, b), ids = team_of(c, 2)
    c.patch("/me", json={"character": "z", "character_face": 1, "character_color": 4, "display_name": "하준"}, headers=b)
    want = {"character": "z", "character_face": 1, "character_color": 4, "display_name": "하준"}
    pick = lambda d: {k: d[k] for k in KEYS}

    members = c.get(f"/teams/{team['id']}", headers=a).json()["members"]
    assert pick(next(m for m in members if m["user_id"] == ids["박하준"])) == want
    preview = c.get(f"/invites/{team['invite_code']}").json()["members"]
    assert pick(next(m for m in preview if m["user_id"] == ids["박하준"])) == want
    c.post(f"/teams/{team['id']}/comments", json={"content": "좋아요"}, headers=b)
    assert pick(c.get(f"/teams/{team['id']}/comments", headers=a).json()[0]) == want
    found = c.get("/users/search", params={"q": "u1@x.com"}, headers=a).json()
    assert pick(found[0]) == want


def test_meeting_matches_display_name(client):
    c = client
    team, (a, b), ids = team_of(c, 2)
    c.patch("/me", json={"display_name": "하주니"}, headers=b)
    raw = "하주니: 발표 자료는 제가 만들게요\n국다인: 좋아요"
    m = c.post(f"/teams/{team['id']}/meetings", json={"raw_text": raw}, headers=a).json()
    assert any(t["assignee_id"] == ids["박하준"] for t in m["tasks"])
    share = c.post("/meetings/preview", json={"raw_text": raw, "team_id": team["id"]}, headers=a).json()["share"]
    assert {s["user_id"] for s in share} == {ids["박하준"], ids["국다인"]}


def test_old_db_gets_avatar_columns(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path}/old.db")
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, name VARCHAR(30), email VARCHAR(255), "
                          "password_hash VARCHAR(255))"))
    added = ensure_columns(eng, Base.metadata)
    assert {"users.character_face", "users.character_color", "users.display_name"} <= set(added)
    cols = {c["name"] for c in inspect(eng).get_columns("users")}
    assert {"character_face", "character_color", "display_name"} <= cols
