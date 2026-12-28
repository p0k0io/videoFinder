import base64
import hashlib

import pytest
from fastapi.testclient import TestClient

from app.api import search as search_api
from app.api import web as web_api
from app.core import config
from app.main import app
from app.services.catalog import CatalogStore


def _add_catalog_video(
    catalog: CatalogStore, isolated_storage, video_id: str, payload: bytes
) -> None:
    b64_dir = isolated_storage["videos"] / "base64"
    b64_dir.mkdir(parents=True, exist_ok=True)
    (b64_dir / f"{video_id}.b64").write_bytes(base64.b64encode(payload))
    catalog.add_video(
        {
            "original_filename": "original.mp4",
            "base64_path": f"data/videos/base64/{video_id}.b64",
            "file_size": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "container": "mov,mp4",
            "codec": "h264",
            "duration_seconds": 4.0,
            "width": 64,
            "height": 64,
            "original_fps": 10.0,
            "fps_mode": "CFR",
        },
        video_id=video_id,
    )


@pytest.fixture
def web_env(isolated_storage, monkeypatch):
    catalog = CatalogStore(
        isolated_storage["videos"] / "catalog.jsonl",
        isolated_storage["videos"] / "catalog.offsets.bin",
    )
    monkeypatch.setattr(web_api, "catalog_store", catalog)
    payload = bytes((index * 7 + 3) % 251 for index in range(10_000))
    _add_catalog_video(catalog, isolated_storage, "vid_000001", payload)
    return isolated_storage, catalog, payload


def test_root_and_static_assets():
    with TestClient(app) as client:
        root = client.get("/")
        css = client.get("/static/styles.css")
        js = client.get("/static/app.js")
    assert root.status_code == 200
    assert root.headers["content-type"].startswith("text/html")
    assert 'id="search-form"' in root.text
    assert 'id="result"' in root.text
    assert css.status_code == 200
    assert css.headers["content-type"].startswith("text/css")
    assert js.status_code == 200
    assert "javascript" in js.headers["content-type"]
    assert "/search" in js.text
    assert "/media/videos/" in js.text


def test_max_file_size_is_configurable_from_env(monkeypatch):
    monkeypatch.delenv("MAX_FILE_SIZE_BYTES", raising=False)
    assert config._read_max_file_size() == 512 * 1024 * 1024
    monkeypatch.setenv("MAX_FILE_SIZE_BYTES", "12345")
    assert config._read_max_file_size() == 12345


def test_web_config_exposes_upload_limit(monkeypatch):
    monkeypatch.setattr(config, "MAX_FILE_SIZE_BYTES", 123_456)
    with TestClient(app) as client:
        response = client.get("/web/config")
    assert response.status_code == 200
    assert response.json() == {"max_upload_bytes": 123_456}


def test_search_rejects_upload_over_size_limit(isolated_storage, monkeypatch):
    monkeypatch.setattr(config, "MAX_FILE_SIZE_BYTES", 8)
    catalog = CatalogStore(
        isolated_storage["videos"] / "catalog.jsonl",
        isolated_storage["videos"] / "catalog.offsets.bin",
    )
    monkeypatch.setattr(search_api, "catalog_store", catalog)
    with TestClient(app) as client:
        response = client.post(
            "/search",
            files={
                "file": (
                    "big.mp4",
                    b"0123456789",
                    "application/octet-stream",
                )
            },
        )
    assert response.status_code == 413
    assert "supera" in response.json()["detail"]
    assert list(isolated_storage["temporary"].glob("upload-*.part")) == []


def test_media_video_serves_original_bytes_by_video_id(web_env):
    _, _, payload = web_env
    with TestClient(app) as client:
        response = client.get("/media/videos/vid_000001")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("video/mp4")
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["content-length"] == str(len(payload))
    assert response.content == payload


@pytest.mark.parametrize(
    ("range_header", "expected_start", "expected_end"),
    [
        ("bytes=0-99", 0, 100),
        ("bytes=1-7", 1, 8),
        ("bytes=9990-9999", 9990, 10_000),
        ("bytes=5000-", 5000, 10_000),
        ("bytes=-25", 9975, 10_000),
    ],
)
def test_media_video_supports_byte_ranges(
    web_env, range_header, expected_start, expected_end
):
    _, _, payload = web_env
    with TestClient(app) as client:
        response = client.get(
            "/media/videos/vid_000001",
            headers={"Range": range_header},
        )
    assert response.status_code == 206
    assert (
        response.headers["content-range"]
        == f"bytes {expected_start}-{expected_end - 1}/{len(payload)}"
    )
    assert response.content == payload[expected_start:expected_end]


@pytest.mark.parametrize(
    "video_id",
    ["vid_999999", "bad", "vid_000001.b64", "..%2Fvid_000001"],
)
def test_media_video_rejects_unknown_or_invalid_video_id(web_env, video_id):
    with TestClient(app) as client:
        response = client.get(f"/media/videos/{video_id}")
    assert response.status_code == 404


@pytest.mark.parametrize(
    "range_header",
    ["bytes=10000-", "bytes=100-50", "bytes=abc", "items=0-10", "bytes=0-1,4-5"],
)
def test_media_video_rejects_unsatisfiable_range(web_env, range_header):
    with TestClient(app) as client:
        response = client.get(
            "/media/videos/vid_000001",
            headers={"Range": range_header},
        )
    assert response.status_code == 416
    assert response.headers["content-range"] == "bytes */10000"
