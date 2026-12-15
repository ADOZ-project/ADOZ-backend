from tests.helpers import team_of

KEYS = ("reject_reason", "rejected_by", "rejected_by_name", "rejected_at")


def _confirmed_task(c, tid, a, assignee_id):
    t = c.post(f"/teams/{tid}/tasks", json={"title": "자료조사", "assignee_id": assignee_id}, headers=a)
    assert t.status_code == 201, t.text
    return t.json()


def test_reject_reason_kept_until_resubmit(client):
    c = client
    team, (a, b), ids = team_of(c, 2)
    tid = team["id"]
    task = _confirmed_task(c, tid, a, ids["박하준"])
    assert all(task[k] is None for k in KEYS)

    # 담당자(박하준) 제출 → 국다인이 보완 요청
    assert c.patch(f"/tasks/{task['id']}", json={"status": "DONE"}, headers=b).json()["status"] == "REVIEW"
    r = c.post(f"/tasks/{task['id']}/reject", json={"reason": "  출처를 더 넣어주세요 "}, headers=a)
    assert r.status_code == 200
    t = r.json()
    assert t["status"] == "DOING"
    assert t["reject_reason"] == "출처를 더 넣어주세요"
    assert t["rejected_by"] == ids["국다인"] and t["rejected_by_name"] == "국다인"
    assert t["rejected_at"].endswith("Z")

    # 다른 조회에서도 보임
    assert c.get(f"/tasks/{task['id']}", headers=b).json()["reject_reason"] == "출처를 더 넣어주세요"
    mine = c.get("/me/tasks", headers=b).json()
    assert next(x for x in mine if x["id"] == task["id"])["rejected_by_name"] == "국다인"
    # 진행률만 바꾸는 건 유지
    assert c.patch(f"/tasks/{task['id']}", json={"progress": 50}, headers=b).json()["reject_reason"]

    # 다시 제출하면 지워짐
    t = c.patch(f"/tasks/{task['id']}", json={"status": "DONE"}, headers=b).json()
    assert t["status"] == "REVIEW" and all(t[k] is None for k in KEYS)


def test_reject_without_reason_and_approve_clears(client):
    c = client
    team, (a, b), ids = team_of(c, 2)
    task = _confirmed_task(c, team["id"], a, ids["박하준"])
    c.patch(f"/tasks/{task['id']}", json={"status": "DONE"}, headers=b)
    t = c.post(f"/tasks/{task['id']}/reject", headers=a).json()
    assert t["reject_reason"] is None and t["rejected_by"] == ids["국다인"] and t["rejected_at"]
    c.patch(f"/tasks/{task['id']}", json={"status": "DONE"}, headers=b)
    t = c.post(f"/tasks/{task['id']}/approve", headers=a).json()
    assert t["status"] == "DONE" and all(t[k] is None for k in KEYS)
