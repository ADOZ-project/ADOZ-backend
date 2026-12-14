import importlib


def _app(monkeypatch, origins):
    monkeypatch.setenv("CORS_ORIGINS", origins)
    import app.config, app.main
    importlib.reload(app.config); importlib.reload(app.main)
    from fastapi.testclient import TestClient
    return TestClient(app.main.app)


def _preflight(c, origin):
    return c.options("/health", headers={"Origin": origin, "Access-Control-Request-Method": "POST",
                                         "Access-Control-Request-Headers": "authorization,content-type"})


def test_cors_restricted(monkeypatch):
    c = _app(monkeypatch, "https://adoz-frontend-iota.vercel.app/, http://localhost:5500")
    ok = _preflight(c, "https://adoz-frontend-iota.vercel.app")
    assert ok.status_code == 200
    assert ok.headers["access-control-allow-origin"] == "https://adoz-frontend-iota.vercel.app"
    assert _preflight(c, "http://localhost:5500").status_code == 200
    assert "access-control-allow-origin" not in _preflight(c, "https://evil.example").headers


def test_cors_default_allows_all(monkeypatch):
    c = _app(monkeypatch, "")
    assert _preflight(c, "https://anything.example").headers["access-control-allow-origin"] == "*"
