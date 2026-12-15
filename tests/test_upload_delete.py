import io
import os

from tests.helpers import team_of



def _upload(c, task_id, h, name="a.txt", body="가나다라마바사"):
    r = c.post(f"/tasks/{task_id}/uploads", files={"file": (name, io.BytesIO(body.encode()))}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def test_delete_upload_permissions_and_cleanup(client):
    c = client
    team, (a, b, d), ids = team_of(c, 3)   # a=팀장(국다인), b, d=팀원
    tid = team["id"]
    task = c.post(f"/teams/{tid}/tasks", json={"title": "자료조사", "assignee_id": ids["박하준"]}, headers=a).json()

    up_b = _upload(c, task["id"], b)
    up_b2 = _upload(c, task["id"], b, "b.txt")
    from app.database import SessionLocal
    from app.models import Upload
    with SessionLocal() as s:
        path = s.get(Upload, up_b["id"]).path
    assert os.path.exists(path)
    share_before = next(x for x in c.get(f"/teams/{tid}/contributions", headers=a).json()
                        if x["user_id"] == ids["박하준"])["upload_chars"]

    # 다른 팀원은 못 지움
    assert c.delete(f"/uploads/{up_b['id']}", headers=d).status_code == 403
    # 본인은 지움 → 파일도 사라지고 목록에서 빠짐, 기여도 반영
    assert c.delete(f"/uploads/{up_b['id']}", headers=b).status_code == 204
    assert not os.path.exists(path)
    assert [u["id"] for u in c.get(f"/tasks/{task['id']}/uploads", headers=a).json()] == [up_b2["id"]]
    assert c.get(f"/uploads/{up_b['id']}/file", headers=a).status_code == 404
    share_after = next(x for x in c.get(f"/teams/{tid}/contributions", headers=a).json()
                       if x["user_id"] == ids["박하준"])["upload_chars"]
    assert share_after < share_before
    # 이미 지운 것 → 404
    assert c.delete(f"/uploads/{up_b['id']}", headers=b).status_code == 404
    # 팀장은 남의 것도 지움
    assert c.delete(f"/uploads/{up_b2['id']}", headers=a).status_code == 204
    # 자료가 없어졌으니 확정된 할 일도 팀장이 삭제 가능
    assert c.delete(f"/tasks/{task['id']}", headers=a).status_code == 204


def test_delete_upload_other_team_forbidden(client):
    c = client
    team, (a, b), ids = team_of(c, 2)
    task = c.post(f"/teams/{team['id']}/tasks", json={"title": "자료 정리", "assignee_id": ids["국다인"]}, headers=a).json()
    up = _upload(c, task["id"], a)
    from tests.helpers import signup
    x = signup(c, "외부인", "outsider@x.com")
    assert c.delete(f"/uploads/{up['id']}", headers=x).status_code == 403
