import io
import os

from app.config import settings
from tests.helpers import team_of

RAW = "국다인: 자료조사는 제가 금요일까지 할게요\n박하준: 저는 발표 자료 만들게요"


def test_delete_team_leader_only_and_cleans_everything(client):
    c = client
    team, (a, b), ids = team_of(c, 2, name="지울팀")
    tid = team["id"]
    m = c.post(f"/teams/{tid}/meetings", json={"raw_text": RAW}, headers=a).json()
    c.post(f"/meetings/{m['id']}/agree", headers=b)
    assert c.post(f"/meetings/{m['id']}/confirm", headers=a).status_code == 200
    task = c.get(f"/teams/{tid}/tasks", headers=a).json()[0]
    up = c.post(f"/tasks/{task['id']}/uploads", files={"file": ("a.txt", io.BytesIO("가나다".encode()))}, headers=a)
    assert up.status_code == 201
    c.post(f"/teams/{tid}/comments", json={"content": "좋아요", "task_id": task["id"]}, headers=b)
    c.patch(f"/tasks/{task['id']}", json={"status": "DONE"}, headers=a)
    c.get(f"/teams/{tid}/contributions", headers=a)
    files_before = os.listdir(os.path.join(settings.storage_dir, "uploads"))
    assert files_before

    # 팀원은 못 지움, 팀 아닌 사람도 못 지움
    assert c.delete(f"/teams/{tid}", headers=b).status_code == 403
    # 팀장은 지움
    assert c.delete(f"/teams/{tid}", headers=a).status_code == 204
    assert c.get(f"/teams/{tid}", headers=a).status_code == 403
    assert c.get("/teams", headers=a).json() == []
    assert c.get("/teams", headers=b).json() == []
    assert c.get(f"/tasks/{task['id']}", headers=a).status_code in (403, 404)
    # 업로드 파일도 사라짐
    assert len(os.listdir(os.path.join(settings.storage_dir, "uploads"))) == len(files_before) - 1
    # 남은 팀원에게 알림
    msgs = [n["message"] for n in c.get("/me/notifications", headers=b).json()]
    assert any("지울팀" in x and "삭제" in x for x in msgs)
    # 이미 지운 팀을 또 지우면 403(멤버 아님)
    assert c.delete(f"/teams/{tid}", headers=a).status_code == 403


def test_delete_team_does_not_touch_other_teams(client):
    c = client
    team1, (a, b), _ = team_of(c, 2, name="A팀")
    team2 = c.post("/teams", json={"name": "B팀"}, headers=a).json()
    c.post(f"/teams/{team2['id']}/meetings", json={"raw_text": "국다인: 내가 할게요"}, headers=a)
    assert c.delete(f"/teams/{team1['id']}", headers=a).status_code == 204
    assert [t["name"] for t in c.get("/teams", headers=a).json()] == ["B팀"]
    assert len(c.get(f"/teams/{team2['id']}/meetings", headers=a).json()) == 1
