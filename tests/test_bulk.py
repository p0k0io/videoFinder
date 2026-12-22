import io
import json
import subprocess
import zipfile

import pytest
from fastapi.testclient import TestClient

from app.api import videos as videos_api
from app.main import app
from app.services.catalog import CatalogStore
from app.services.partitions import PartitionStore


def _run_ffmpeg(*args: str) -> None:
    completed = subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


def _make_video(path, source: str) -> bytes:
    _run_ffmpeg(
        "-f",
        "lavfi",
        "-i",
        source,
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(path),
    )
    return path.read_bytes()


@pytest.fixture(scope="session")
def bulk_videos(tmp_path_factory):
    folder = tmp_path_factory.mktemp("bulk_media")
    first = _make_video(
        folder / "first.mp4",
        "testsrc=size=64x64:rate=10:duration=2",
    )
    second = _make_video(
        folder / "second.mp4",
        "testsrc2=size=80x64:rate=10:duration=2",
    )
    return first, second


@pytest.fixture
def bulk_env(isolated_storage, monkeypatch):
    catalog = CatalogStore(
        isolated_storage["videos"] / "catalog.jsonl",
        isolated_storage["videos"] / "catalog.offsets.bin",
    )
    partitions = PartitionStore()
    monkeypatch.setattr(videos_api, "catalog_store", catalog)
    monkeypatch.setattr(
        videos_api, "get_partition_store", lambda: partitions
    )
    return isolated_storage, catalog, partitions


def _zip_bytes(entries: list[tuple[str, bytes]]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries:
            archive.writestr(name, content)
    return buffer.getvalue()


def test_bulk_zip_processes_all_videos(bulk_env, bulk_videos):
    isolated_storage, catalog, _ = bulk_env
    first, second = bulk_videos
    payload = _zip_bytes(
        [
            ("folder/video1.mp4", first),
            ("folder/video2.mp4", second),
            ("notes.txt", b"esto no es un video"),
            ("__MACOSX/._video1.mp4", b"metadata"),
        ]
    )

    with TestClient(app) as client:
        response = client.post(
            "/videos/bulk",
            files={"file": ("batch.zip", payload, "application/zip")},
        )

    assert response.status_code == 200
    summary = response.json()
    assert summary["total_files"] == 4
    assert summary["processed"] == 2
    assert summary["duplicates"] == 0
    assert summary["errors"] == 1
    assert summary["skipped"] == 1

    results = {item["filename"]: item for item in summary["results"]}
    assert results["folder/video1.mp4"]["status"] == "processed"
    assert results["folder/video1.mp4"]["video_id"] == "vid_000001"
    assert results["folder/video2.mp4"]["status"] == "processed"
    assert results["folder/video2.mp4"]["video_id"] == "vid_000002"
    assert results["notes.txt"]["status"] == "error"
    assert results["__MACOSX/._video1.mp4"]["status"] == "skipped"

    catalog_lines = (
        (isolated_storage["videos"] / "catalog.jsonl")
        .read_text(encoding="utf-8")
        .strip()
        .splitlines()
    )
    assert len(catalog_lines) == 2
    assert [json.loads(line)["video_id"] for line in catalog_lines] == [
        "vid_000001",
        "vid_000002",
    ]
    for video_id in ("vid_000001", "vid_000002"):
        assert (
            isolated_storage["phash_fingerprints"] / f"{video_id}.bin"
        ).is_file()
        assert (
            isolated_storage["blockhash_fingerprints"] / f"{video_id}.bin"
        ).is_file()
        assert (
            isolated_storage["videos"] / "base64" / f"{video_id}.b64"
        ).is_file()
        assert (
            isolated_storage["temporary"] / "frames" / video_id
        ).is_dir()

    index_manifest = json.loads(
        (isolated_storage["indexes"] / "index_manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert index_manifest["phash"]["entries"] == 4
    assert index_manifest["blockhash"]["entries"] == 4
    assert not list(isolated_storage["temporary"].glob("bulk-*.zip"))


def test_bulk_zip_reports_duplicates_inside_zip(bulk_env, bulk_videos):
    _, catalog, _ = bulk_env
    first, _ = bulk_videos
    payload = _zip_bytes(
        [
            ("a.mp4", first),
            ("copy/b.mp4", first),
        ]
    )
    with TestClient(app) as client:
        response = client.post(
            "/videos/bulk",
            files={"file": ("dups.zip", payload, "application/zip")},
        )
    assert response.status_code == 200
    summary = response.json()
    assert summary["processed"] == 1
    assert summary["duplicates"] == 1
    assert summary["errors"] == 0
    duplicate = next(
        item for item in summary["results"] if item["status"] == "duplicate"
    )
    assert duplicate["existing_video_id"] == "vid_000001"
    lines = catalog.catalog_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1


def test_bulk_zip_rejects_invalid_zip(bulk_env):
    with TestClient(app) as client:
        response = client.post(
            "/videos/bulk",
            files={"file": ("bad.zip", b"no es un zip", "application/zip")},
        )
    assert response.status_code == 400


def test_bulk_zip_rejects_unsafe_paths(bulk_env, bulk_videos):
    isolated_storage, _, _ = bulk_env
    first, _ = bulk_videos
    payload = _zip_bytes([("../evil.mp4", first)])
    with TestClient(app) as client:
        response = client.post(
            "/videos/bulk",
            files={"file": ("unsafe.zip", payload, "application/zip")},
        )
    assert response.status_code == 200
    summary = response.json()
    assert summary["processed"] == 0
    assert summary["errors"] == 1
    assert "segura" in summary["results"][0]["detail"].lower()
    assert not (isolated_storage["temporary"].parent / "evil.mp4").exists()


def test_bulk_videos_alias(bulk_env, bulk_videos):
    _, catalog, _ = bulk_env
    first, _ = bulk_videos
    payload = _zip_bytes([("video.mp4", first)])
    with TestClient(app) as client:
        response = client.post(
            "/bulk-videos",
            files={"file": ("batch.zip", payload, "application/zip")},
        )
    assert response.status_code == 200
    assert response.json()["processed"] == 1
    assert catalog.catalog_path.is_file()
