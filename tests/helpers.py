"""새 기능 테스트 공용 도우미"""


def signup(c, name, email, pw="password123"):
    assert c.post("/auth/register", json={"name": name, "email": email, "password": pw}).status_code == 201
    tok = c.post("/auth/login", json={"email": email, "password": pw}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def team_of(c, n=2, name="팀"):
    """팀장 + (n-1)명의 팀원이 있는 팀. (team, [headers...], {이름: user_id})"""
    names = ["국다인", "박하준", "최서연", "이민재", "정재희", "맹제우", "한지우", "오유나", "강하늘"]
    hs = [signup(c, names[i], f"u{i}@x.com") for i in range(n)]
    team = c.post("/teams", json={"name": name}, headers=hs[0]).json()
    for h in hs[1:]:
        assert c.post("/teams/join", json={"invite_code": team["invite_code"]}, headers=h).status_code == 200
    members = c.get(f"/teams/{team['id']}", headers=hs[0]).json()["members"]
    return team, hs, {m["name"]: m["user_id"] for m in members}
