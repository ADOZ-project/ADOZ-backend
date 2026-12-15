import io

from tests.helpers import signup, team_of

RAW = ("국다인: 와이어프레임은 제가 금요일까지 만들게요\n"
       "박하준: 저는 자료조사 할게요\n"
       "국다인: 그럼 발표는 다음 주에 정해요\n"
       "김외부: 참고 링크 공유드려요")


def test_meeting_list_and_detail_fields(client):
    c = client
    team, (a, b), ids = team_of(c, 2)
    tid = team["id"]
    m = c.post(f"/teams/{tid}/meetings", json={"raw_text": RAW, "title": "1차 회의"}, headers=b).json()
    assert m["raw_text"] == RAW
    assert m["created_by"] == ids["박하준"] and m["created_by_name"] == "박하준"
    assert m["utterance_count"] == 4 and m["task_count"] == len(m["tasks"]) >= 1
    sp = m["speakers"]
    assert sp[0] == {"user_id": ids["국다인"], "name": "국다인", "count": 2, "chars": sp[0]["chars"]}
    assert {(s["user_id"], s["name"], s["count"]) for s in sp[1:]} == {(ids["박하준"], "박하준", 1), (None, "김외부", 1)}
    assert sum(s["count"] for s in sp) == m["utterance_count"]
    # 상세도 같은 값
    d = c.get(f"/meetings/{m['id']}", headers=a).json()
    assert d["speakers"] == sp and d["raw_text"] == RAW

    c.post(f"/teams/{tid}/meetings", json={"raw_text": "국다인: 짧은 회의"}, headers=a)
    lst = c.get(f"/teams/{tid}/meetings", headers=a).json()
    assert [x["utterance_count"] for x in lst] == [1, 4]
    first = lst[1]
    assert first["created_by"] == ids["박하준"] and first["created_by_name"] == "박하준"
    assert first["task_count"] == m["task_count"] and first["created_at"].endswith("Z")
    assert "raw_text" not in first and "speakers" not in first


def test_events_crud_and_range(client):
    c = client
    team, (a, b, d), ids = team_of(c, 3, name="ADOZ")
    tid = team["id"]
    r = c.post(f"/teams/{tid}/events", json={"title": " 중간 발표 ", "date": "2026-12-18", "start_time": "14:00",
                                             "end_time": "15:30", "memo": "강당"}, headers=b)
    assert r.status_code == 201, r.text
    e = r.json()
    assert (e["title"], e["start_time"], e["end_time"], e["team_name"], e["created_by_name"]) == \
        ("중간 발표", "14:00", "15:30", "ADOZ", "박하준")
    allday = c.post(f"/teams/{tid}/events", json={"title": "제출 마감", "date": "2026-12-18"}, headers=a).json()
    c.post(f"/teams/{tid}/events", json={"title": "1월 회의", "date": "2027-01-05"}, headers=a)

    # 다른 팀 일정은 안 보임
    other = signup(c, "외부인", "out@x.com")
    t2 = c.post("/teams", json={"name": "다른팀"}, headers=other).json()
    c.post(f"/teams/{t2['id']}/events", json={"title": "비밀", "date": "2026-12-18"}, headers=other)

    lst = c.get("/me/events", params={"from": "2026-12-01", "to": "2026-12-31"}, headers=d).json()
    assert [x["title"] for x in lst] == ["제출 마감", "중간 발표"]  # 같은 날: 종일 일정 먼저
    assert c.get("/me/events", params={"from": "2026-12-18"}, headers=d).json()[0]["id"] == allday["id"]
    assert len(c.get("/me/events", params={"from": "2026-12-01", "to": "2027-01-31", "team_id": tid},
                     headers=a).json()) == 3
    assert c.get("/me/events", params={"team_id": t2["id"]}, headers=a).status_code == 403
    assert c.get("/me/events", params={"from": "2026-12-31", "to": "2026-12-01"}, headers=a).status_code == 422
    assert c.get("/me/events", params={"from": "2026-01-01", "to": "2027-06-01"}, headers=a).status_code == 422
    assert c.get("/me/events", headers=a).status_code == 200  # 기본: 이번 달

    bad = [{"title": "", "date": "2026-12-01"}, {"title": "x", "date": "2026-12-01", "end_time": "10:00"},
           {"title": "x", "date": "2026-12-01", "start_time": "11:00", "end_time": "10:00"},
           {"title": "x", "date": "2026-13-01"}]
    for body in bad:
        assert c.post(f"/teams/{tid}/events", json=body, headers=a).status_code == 422, body
    assert c.post(f"/teams/{t2['id']}/events", json={"title": "x", "date": "2026-12-01"}, headers=a).status_code == 403

    # 삭제: 다른 팀원 403, 만든 사람·팀장 OK
    assert c.delete(f"/events/{e['id']}", headers=d).status_code == 403
    assert c.delete(f"/events/{e['id']}", headers=b).status_code == 204
    assert c.delete(f"/events/{allday['id']}", headers=a).status_code == 204
    assert c.delete(f"/events/{allday['id']}", headers=a).status_code == 404
    # 팀 삭제 시 일정도 같이 삭제
    assert c.delete(f"/teams/{tid}", headers=a).status_code == 204
    assert c.get("/me/events", params={"from": "2027-01-01", "to": "2027-01-31"}, headers=a).json() == []


def test_search(client):
    c = client
    team, (a, b), ids = team_of(c, 2, name="ADOZ")
    tid = team["id"]
    m = c.post(f"/teams/{tid}/meetings", json={"raw_text": RAW, "title": "기획 회의"}, headers=a).json()
    c.post(f"/meetings/{m['id']}/agree", headers=b)
    c.post(f"/meetings/{m['id']}/confirm", headers=a)
    task = c.post(f"/teams/{tid}/tasks", json={"title": "와이어 수정 100%_완료", "assignee_id": ids["박하준"]},
                  headers=a).json()
    c.post(f"/tasks/{task['id']}/uploads", files={"file": ("와이어프레임_v2.txt", io.BytesIO("내용".encode()))}, headers=b)
    other = signup(c, "외부인", "out@x.com")
    t2 = c.post("/teams", json={"name": "다른팀"}, headers=other).json()
    c.post(f"/teams/{t2['id']}/meetings", json={"raw_text": "외부인: 와이어 비밀"}, headers=other)

    r = c.get("/search", params={"q": "와이어"}, headers=a).json()
    assert r["q"] == "와이어"
    assert task["id"] in [t["id"] for t in r["tasks"]]
    assert [x["id"] for x in r["meetings"]] == [m["id"]]          # 다른 팀 회의록은 안 나옴
    assert "와이어" in r["meetings"][0]["snippet"]
    assert r["uploads"][0]["filename"] == "와이어프레임_v2.txt" and r["uploads"][0]["task_title"] == task["title"]
    assert r["uploads"][0]["uploader_name"] == "박하준" and r["tasks"][0]["team_name"] == "ADOZ"

    only = c.get("/search", params={"q": "와이어", "type": "upload"}, headers=a).json()
    assert only["tasks"] == [] and only["meetings"] == [] and len(only["uploads"]) == 1
    # %, _ 는 글자 그대로 검색
    assert [t["id"] for t in c.get("/search", params={"q": "100%_", "type": "task"}, headers=a).json()["tasks"]] \
        == [task["id"]]
    assert c.get("/search", params={"q": "%", "type": "meeting"}, headers=a).json()["meetings"] == []
    assert c.get("/search", params={"q": "와이어", "team_id": t2["id"]}, headers=a).status_code == 403
    assert c.get("/search", params={"q": "  "}, headers=a).status_code == 422
    assert c.get("/search", params={"q": "와이어", "type": "note"}, headers=a).status_code == 422
