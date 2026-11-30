"""Read-only endpoints answer junk input with a 4xx, never a 5xx."""
import pytest

from reno import db, storage_admin
from starlette.testclient import TestClient

LONG = "装修" * 500
CASES = [
    ("/api/search", {"q": ""}), ("/api/search", {"q": "   "}), ("/api/search", {"q": "%%"}),
    ("/api/search", {"q": "'"}), ("/api/search", {"q": '"'}), ("/api/search", {"q": "\\"}),
    ("/api/search", {"q": "一" * 500}), ("/api/search", {"q": LONG}),
    ("/api/search", {"q": "瓷砖", "page": "0"}), ("/api/search", {"q": "瓷砖", "page": "-1"}),
    ("/api/search", {"q": "瓷砖", "page": "1000000000"}), ("/api/search", {"q": "瓷砖", "page_size": "0"}),
    ("/api/search", {"q": "瓷砖", "page_size": "1000"}), ("/api/search", {"q": "瓷砖", "page_size": "abc"}),
    ("/api/search", {"q": "瓷砖", "category": "不存在的分类"}),
    ("/api/search", {"q": "瓷砖", "space": "'"}),
    ("/api/search", {"q": "瓷砖", "source_type": "nope"}),
    ("/api/search", {"q": "%00"}), ("/api/search", {"q": "\x00"}),
    ("/api/atom/../../etc/passwd", None), ("/api/atom/..%2F..%2Fetc%2Fpasswd", None),
    ("/api/report/../../etc/passwd", None), ("/api/report/..%2F..%2Fetc%2Fpasswd", None),
    ("/api/reports", None), ("/api/facets", None), ("/api/health", None),
]


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from reno import config
    root = tmp_path / "lib"
    db.initialize(root / "data" / "reno.db")
    storage_admin.initialize(storage_admin.profile(
        database=root / "data" / "reno.db", media=root / "media",
        reports=root / "generated", checkpoints=root / "sync-checkpoints"))
    monkeypatch.setattr(config, "DATA", root / "data")
    monkeypatch.setattr(config, "MEDIA", root / "media")
    from app.main import create_app
    with TestClient(create_app()) as value:
        yield value


@pytest.mark.parametrize(("path", "params"), CASES)
def test_read_endpoint_never_answers_5xx(client, path, params):
    response = client.get(path, params=params)
    assert response.status_code < 500, (path, params, response.status_code, response.text[:200])
