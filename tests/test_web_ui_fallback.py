"""The classic Jinja pages stay usable as the documented rollback UI."""
import pytest
from starlette.testclient import TestClient

from reno import config, db, storage_admin

CLASSIC_ROUTES = ["/", "/search", "/collect", "/conflicts", "/reports"]


def make_library(tmp_path, monkeypatch, *, web_ui):
    root = tmp_path / "lib"
    db.initialize(root / "data" / "reno.db")
    storage_admin.initialize(storage_admin.profile(
        database=root / "data" / "reno.db", media=root / "media",
        reports=root / "generated", checkpoints=root / "sync-checkpoints"))
    monkeypatch.setattr(config, "DATA", root / "data")
    monkeypatch.setattr(config, "MEDIA", root / "media")
    monkeypatch.setattr(config, "_cache", {**config.DEFAULTS, "auth_token": "", "web_ui": web_ui})
    con = db.connect()
    con.execute("INSERT INTO video_asset(video_id,title,author,content_sha256,source_url,files_json) "
                "VALUES('BVclassic','经典界面样本','作者甲','classic-sha',"
                "'https://www.bilibili.com/video/BVclassic','{}')")
    con.execute("INSERT INTO knowledge_atom(id,video_id,claim,conditions_json,parameters_json,"
                "evidence_nature,exceptions) VALUES('classic-atom','BVclassic','闭水试验要满 24 小时',"
                "'{}','[]','author_opinion','[]')")
    con.execute("INSERT INTO evidence_ref(atom_id,video_id,modality,start_ms,end_ms,evidence_text) "
                "VALUES('classic-atom','BVclassic','asr',1000,3000,'闭水试验要满 24 小时')")
    con.commit()
    # atom_fts has no triggers: the product's write path fills it explicitly.
    db.fts_reseed(con)
    con.close()
    return root


@pytest.fixture()
def classic_client(tmp_path, monkeypatch):
    make_library(tmp_path, monkeypatch, web_ui="classic")
    from app.main import create_app
    with TestClient(create_app()) as client:
        yield client


@pytest.mark.parametrize("route", CLASSIC_ROUTES + ["/videos/BVclassic"])
def test_classic_pages_render_without_the_spa(classic_client, route):
    response = classic_client.get(route)
    assert response.status_code == 200, response.text
    assert "text/html" in response.headers["content-type"]
    assert "htmx.org" in response.text, "classic shell must be the Jinja page"
    assert "/assets/index-" not in response.text, "classic mode must not serve the SPA bundle"


def test_classic_search_renders_results(classic_client):
    response = classic_client.get("/search", params={"q": "闭水"})
    assert response.status_code == 200
    # The query is echoed in the input box, so assert on the atom itself.
    assert "闭水试验要满 24 小时" in response.text


def test_classic_video_page_shows_the_atom(classic_client):
    response = classic_client.get("/videos/BVclassic")
    assert response.status_code == 200
    assert "经典界面样本" in response.text
    # The classic page fills atoms client-side from /api/video/{id}/events.
    assert 'id="atoms"' in response.text
    events = classic_client.get("/api/video/BVclassic/events")
    assert events.status_code == 200
    assert "闭水试验要满 24 小时" in events.text


def test_react_mode_serves_the_spa_instead(tmp_path, monkeypatch):
    make_library(tmp_path, monkeypatch, web_ui="react")
    from app.main import create_app, DIST
    if not (DIST / "index.html").is_file():
        pytest.skip("SPA build not present")
    with TestClient(create_app()) as client:
        for route in ("/", "/search", "/collect"):
            response = client.get(route)
            assert response.status_code == 200
            assert "/assets/index-" in response.text
            assert "htmx.org" not in response.text



