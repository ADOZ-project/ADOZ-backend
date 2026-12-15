from tests.helpers import signup, team_of


def test_memo_board(client):
    c = client
    team, (a, b, d), ids = team_of(c, 3, name="ADOZ")   # a=팀장
    tid = team["id"]
    r = c.post(f"/teams/{tid}/memos", json={"content": " 와이어프레임 링크 공유 ", "color": "yellow", "x": 120.5, "y": 40},
               headers=b)
    assert r.status_code == 201, r.text
    m = r.json()
    assert (m["content"], m["color"], m["x"], m["y"], m["created_by_name"]) == ("와이어프레임 링크 공유", "yellow", 120.5, 40, "박하준")
    assert m["created_at"].endswith("Z") and m["updated_at"].endswith("Z")
    m2 = c.post(f"/teams/{tid}/memos", json={"content": "회의 9시"}, headers=a).json()
    assert (m2["x"], m2["y"], m2["color"]) == (0, 0, None)

    # 팀원 모두가 같은 보드를 봄
    assert [x["id"] for x in c.get(f"/teams/{tid}/memos", headers=d).json()] == [m["id"], m2["id"]]

    # 위치는 누구나, 내용·색은 쓴 사람·팀장만
    moved = c.patch(f"/memos/{m['id']}", json={"x": 300, "y": -20}, headers=d).json()
    assert (moved["x"], moved["y"], moved["content"]) == (300, -20, "와이어프레임 링크 공유")
    assert c.patch(f"/memos/{m['id']}", json={"content": "바꿈"}, headers=d).status_code == 403
    assert c.patch(f"/memos/{m['id']}", json={"color": "pink"}, headers=d).status_code == 403
    assert c.patch(f"/memos/{m['id']}", json={"content": "링크 수정"}, headers=b).json()["content"] == "링크 수정"
    assert c.patch(f"/memos/{m['id']}", json={"color": "pink"}, headers=a).json()["color"] == "pink"
    for bad in ({"content": ""}, {"content": "  "}, {"content": "가" * 501}, {"x": 1e9}):
        assert c.patch(f"/memos/{m['id']}", json=bad, headers=b).status_code == 422, bad
    assert c.post(f"/teams/{tid}/memos", json={"content": "   "}, headers=b).status_code == 422

    # 검색
    found = c.get("/search", params={"q": "링크", "type": "memo"}, headers=d).json()["memos"]
    assert [x["id"] for x in found] == [m["id"]] and found[0]["team_name"] == "ADOZ"
    assert c.get("/search", params={"q": "링크"}, headers=d).json()["memos"][0]["id"] == m["id"]

    # 다른 팀 사람은 못 봄
    out = signup(c, "외부인", "out@x.com")
    assert c.get(f"/teams/{tid}/memos", headers=out).status_code == 403
    assert c.patch(f"/memos/{m['id']}", json={"x": 1}, headers=out).status_code == 403
    assert c.get("/search", params={"q": "링크", "type": "memo"}, headers=out).json()["memos"] == []

    # 삭제: 다른 팀원 403, 쓴 사람·팀장 OK
    assert c.delete(f"/memos/{m['id']}", headers=d).status_code == 403
    assert c.delete(f"/memos/{m['id']}", headers=b).status_code == 204
    assert c.delete(f"/memos/{m2['id']}", headers=a).status_code == 204
    assert c.delete(f"/memos/{m2['id']}", headers=a).status_code == 404
    # 팀 삭제 시 메모도 삭제
    c.post(f"/teams/{tid}/memos", json={"content": "남은 메모"}, headers=b)
    assert c.delete(f"/teams/{tid}", headers=a).status_code == 204
