"""R-93 单容器交付：FastAPI 托管前端构建产物（SPA fallback）。"""


def test_spa_serves_index_and_routes(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert '<div id="app">' in r.text
    # 客户端路由 fallback 到 index.html
    r2 = client.get("/admin/dashboard")
    assert r2.status_code == 200 and '<div id="app">' in r2.text
    r3 = client.get("/chat/ses_abc")
    assert r3.status_code == 200 and "text/html" in r3.headers["content-type"]


def test_spa_does_not_swallow_api(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["status"] in ("online", "degraded")
    r2 = client.get("/api/definitely-not-a-route")
    assert r2.status_code == 404
    r3 = client.get("/openapi.json")
    assert r3.status_code == 200 and "paths" in r3.json()
