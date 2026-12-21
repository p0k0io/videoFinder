import base64
import json
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import videos as videos_api
from app.core import config
from app.main import app
from app.services.catalog import CatalogStore


def _run_ffmpeg(*args: str) -> None:
    completed = subprocess.run(
        ["ffmpeg", "-y", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


@pytest.fixture(scope="session")
def media_files(tmp_path_factory):
    folder = tmp_path_factory.mktemp("media")

    valid = folder / "valid.mp4"
    _run_ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "testsrc=size=64x64:rate=10:duration=1",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(valid),
    )

    audio_only = folder / "audio.m4a"
    _run_ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=1",
        "-c:a",
        "aac",
        str(audio_only),
    )

    unsupported_format = folder / "sample.gif"
    _run_ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "testsrc=size=32x32:rate=5:duration=0.4",
        str(unsupported_format),
    )

    unsupported_codec = folder / "sample.avi"
    _run_ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "testsrc=size=64x64:rate=10:duration=1",
        "-c:v",
        "mpeg2video",
        str(unsupported_codec),
    )

    return {
        "valid": valid,
        "audio_only": audio_only,
        "unsupported_format": unsupported_format,
        "unsupported_codec": unsupported_codec,
    }


@pytest.fixture
def catalog_env(isolated_storage, monkeypatch):
    from app.services.partitions import PartitionStore

    videos_dir = isolated_storage["videos"]
    catalog_path = videos_dir / "catalog.jsonl"
    index_path = videos_dir / "catalog.offsets.bin"
    store = CatalogStore(catalog_path, index_path)
    partitions = PartitionStore()

    monkeypatch.setattr(videos_api, "catalog_store", store)
    monkeypatch.setattr(
        videos_api, "get_partition_store", lambda: partitions
    )
    return store, catalog_path, index_path


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


def _upload(client: TestClient, path: Path, external_id: str | None = None):
    data = {"external_id": external_id} if external_id is not None else {}
    return client.post(
        "/videos",
        files={"file": (path.name, path.read_bytes(), "application/octet-stream")},
        data=data,
    )


def test_create_video_success(client, catalog_env, media_files):
    store, catalog_path, index_path = catalog_env
    response = _upload(client, media_files["valid"], "ext-001")

    assert response.status_code == 201
    payload = response.json()
    assert payload["video_id"] == "vid_000001"
    assert payload["external_id"] == "ext-001"
    assert payload["original_filename"] == "valid.mp4"
    assert payload["file_path"] is None
    assert payload["base64_path"] == "data/videos/base64/vid_000001.b64"
    assert payload["phash_path"] == "data/fingerprints/phash/vid_000001.bin"
    assert (
        payload["blockhash_path"]
        == "data/fingerprints/blockhash/vid_000001.bin"
    )
    assert payload["fingerprint_manifest_path"] == "data/manifests/vid_000001.json"
    assert payload["fingerprint_profile"] == "phash64_blockhash256_v1"
    assert payload["fingerprint_partition_id"] == 1
    assert payload["fingerprint_record_start"] == 0
    assert "base64" not in payload
    assert payload["file_size"] > 0
    assert len(payload["sha256"]) == 64
    assert payload["codec"] == "h264"
    assert payload["width"] == 64
    assert payload["height"] == 64
    assert isinstance(payload["original_fps"], float)
    assert payload["fps_mode"] == "CFR"
    assert payload["status"] == "validated"
    assert payload["catalog_version"] == 1
    assert payload["created_at"]
    assert payload["updated_at"]

    base64_file = catalog_path.parent / "base64" / "vid_000001.b64"
    assert base64_file.is_file()
    encoded_text = base64_file.read_text(encoding="ascii")
    assert "\n" not in encoded_text
    assert base64.b64decode(encoded_text) == media_files["valid"].read_bytes()

    lines = catalog_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    stored_record = json.loads(lines[0])
    assert stored_record["video_id"] == "vid_000001"
    assert stored_record["base64_path"] == "data/videos/base64/vid_000001.b64"
    assert index_path.exists()

    reloaded = CatalogStore(catalog_path, index_path)
    found = reloaded.find_by_sha256(payload["sha256"])
    assert found is not None
    assert found["video_id"] == "vid_000001"
    assert reloaded.get_by_id("vid_000001")["sha256"] == payload["sha256"]


def test_index_is_rebuilt_when_missing(catalog_env, media_files):
    store, catalog_path, index_path = catalog_env
    store.add_video(
        {
            "external_id": None,
            "original_filename": "valid.mp4",
            "file_path": None,
            "file_size": 100,
            "sha256": "a" * 64,
            "container": "mov,mp4,m4a,3gp,3g2,mj2",
            "codec": "h264",
            "duration_seconds": 1.0,
            "width": 64,
            "height": 64,
            "original_fps": 10.0,
            "fps_mode": "CFR",
        }
    )
    assert index_path.exists()
    index_path.unlink()

    rebuilt = CatalogStore(catalog_path, index_path)
    assert index_path.exists()
    assert rebuilt.get_by_id("vid_000001")["sha256"] == "a" * 64


def test_duplicate_returns_409(client, catalog_env, media_files):
    _, catalog_path, _ = catalog_env
    first = _upload(client, media_files["valid"])
    assert first.status_code == 201

    second = _upload(client, media_files["valid"])
    assert second.status_code == 409
    detail = second.json()["detail"]
    assert detail["video_id"] == "vid_000001"
    assert detail["sha256"] == first.json()["sha256"]
    assert "ya existe" in detail["message"].lower()

    assert len(catalog_path.read_text(encoding="utf-8").strip().splitlines()) == 1
    base64_dir = catalog_path.parent / "base64"
    assert len(list(base64_dir.glob("*.b64"))) == 1


def test_empty_file_returns_400(client, catalog_env):
    response = client.post(
        "/videos",
        files={"file": ("empty.mp4", b"", "video/mp4")},
    )
    assert response.status_code == 400
    assert not list((catalog_env[1].parent / "base64").glob("*.b64"))


def test_invalid_file_returns_400(client, catalog_env):
    response = client.post(
        "/videos",
        files={"file": ("fake.mp4", b"esto no es un video", "video/mp4")},
    )
    assert response.status_code == 400


def test_audio_only_returns_400(client, catalog_env, media_files):
    response = _upload(client, media_files["audio_only"])
    assert response.status_code == 400


def test_unsupported_format_returns_415(client, catalog_env, media_files):
    response = _upload(client, media_files["unsupported_format"])
    assert response.status_code == 415


def test_unsupported_codec_returns_415(client, catalog_env, media_files):
    response = _upload(client, media_files["unsupported_codec"])
    assert response.status_code == 415


def test_size_limit_returns_413(client, catalog_env, media_files, monkeypatch):
    _, catalog_path, _ = catalog_env
    monkeypatch.setattr(config, "MAX_FILE_SIZE_BYTES", 10)
    response = _upload(client, media_files["valid"])
    assert response.status_code == 413
    assert not catalog_path.exists()
    assert not list((catalog_path.parent / "base64").glob("*.b64"))
