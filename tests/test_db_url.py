from app.config import Settings


def _url(v):
    return Settings(database_url=v).database_url


def test_cloud_mysql_url_is_normalized():
    # Railway 같은 곳이 주는 형태 그대로 붙여넣어도 PyMySQL + utf8mb4로 바뀜
    assert _url("mysql://root:pw@mysql.railway.internal:3306/railway") == \
        "mysql+pymysql://root:pw@mysql.railway.internal:3306/railway?charset=utf8mb4"
    # 이미 쓰던 형태는 그대로 (charset 중복 추가 없음)
    mine = "mysql+pymysql://adoz:pw@localhost:3306/adoz?charset=utf8mb4"
    assert _url(mine) == mine
    # 다른 옵션이 이미 있으면 &로 이어붙임
    assert _url("mysql://u:p@h:3306/d?ssl=true") == "mysql+pymysql://u:p@h:3306/d?ssl=true&charset=utf8mb4"
    # SQLite는 건드리지 않음
    assert _url("sqlite:///./adoz.db") == "sqlite:///./adoz.db"
