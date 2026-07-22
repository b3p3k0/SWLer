from fastapi.testclient import TestClient

from swler.config import Settings
from swler.main import create_app


def test_health_ok(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["version"]


def test_index_html(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "SWLer" in resp.text


def test_configured_app_name_reaches_metadata_and_html():
    app = create_app(Settings(app_name="Custom Rig"))
    assert app.title == "Custom Rig"

    client = TestClient(app)
    assert client.get("/openapi.json").json()["info"]["title"] == "Custom Rig"

    body = client.get("/").text
    assert "<title>Custom Rig</title>" in body
    assert "<h1>Custom Rig</h1>" in body
