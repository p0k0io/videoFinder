import io
import json
import subprocess
import tarfile
import zipfile
from pathlib import Path

import py7zr
import pytest
from fastapi.testclient import TestClient

from app.api import compare as compare_api
from app.api import search as search_api
from app.api import videos as videos_api
from app.main import app
from app.services.archives import extract_archive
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
    monkeypatch.setattr(compare_api, "get_partition_store", lambda: partitions)
    monkeypatch.setattr(search_api, "catalog_store", catalog)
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
    assert not list(isolated_storage["temporary"].glob("bulk-*"))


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


def _7z_bytes(tmp_path: Path, entries: list[tuple[str, bytes]]) -> bytes:
    folder = tmp_path / "seven_input"
    folder.mkdir(parents=True, exist_ok=True)
    source_files = []
    for index, (name, content) in enumerate(entries):
        path = folder / f"file_{index}.bin"
        path.write_bytes(content)
        source_files.append((path, name))
    archive_path = tmp_path / "batch.7z"
    with py7zr.SevenZipFile(archive_path, "w") as archive:
        for path, name in source_files:
            archive.write(path, name)
    return archive_path.read_bytes()


def _tar_gz_bytes(entries: list[tuple[str, bytes]]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, content in entries:
            info = tarfile.TarInfo(name=name)
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


def test_bulk_accepts_7z_and_targz(bulk_env, bulk_videos, tmp_path):
    _, catalog, _ = bulk_env
    first, second = bulk_videos
    seven_bytes = _7z_bytes(tmp_path, [("videos/first.mp4", first)])
    tar_bytes = _tar_gz_bytes([("videos/second.mp4", second)])

    with TestClient(app) as client:
        seven_response = client.post(
            "/videos/bulk",
            files={"file": ("batch.7z", seven_bytes, "application/x-7z-compressed")},
        )
        tar_response = client.post(
            "/videos/bulk",
            files={"file": ("batch.tar.gz", tar_bytes, "application/gzip")},
        )

    assert seven_response.status_code == 200
    assert seven_response.json()["processed"] == 1
    assert seven_response.json()["results"][0]["filename"] == "videos/first.mp4"
    assert tar_response.status_code == 200
    assert tar_response.json()["processed"] == 1
    assert len(catalog.catalog_path.read_text(encoding="utf-8").strip().splitlines()) == 2


def test_rar_extraction_and_bulk_endpoint(bulk_env, tmp_path):
    _, catalog, _ = bulk_env
    rar_path = Path(__file__).parent / "fixtures" / "sample.rar"
    rar_bytes = rar_path.read_bytes()

    extract_dir = tmp_path / "rar_extract"
    entries = extract_archive(rar_path, extract_dir)
    assert len(entries) == 1
    assert entries[0].status is None
    assert entries[0].path is not None
    assert entries[0].path.is_file()

    with TestClient(app) as client:
        response = client.post(
            "/videos/bulk",
            files={"file": ("sample.rar", rar_bytes, "application/vnd.rar")},
        )
    assert response.status_code == 200
    summary = response.json()
    assert summary["total_files"] == 1
    assert summary["processed"] == 0
    assert summary["errors"] == 1
    assert "FFprobe" in summary["results"][0]["detail"] or "Invalid" in summary["results"][0]["detail"]
    assert not catalog.catalog_path.exists()


@pytest.fixture(scope="session")
def scan_media(tmp_path_factory):
    folder = tmp_path_factory.mktemp("bulk_scan_media")
    library = folder / "library.mp4"
    _run_ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "testsrc=size=64x64:rate=10:duration=4",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(library),
    )
    variant = folder / "variant.mp4"
    _run_ffmpeg(
        "-i",
        str(library),
        "-c",
        "copy",
        "-metadata",
        "title=scan-variant",
        str(variant),
    )
    assert variant.read_bytes() != library.read_bytes()
    return library, variant


def test_bulk_scan_detects_matches_without_saving(bulk_env, scan_media):
    isolated_storage, catalog, _ = bulk_env
    library, variant = scan_media
    library_bytes = library.read_bytes()
    variant_bytes = variant.read_bytes()

    with TestClient(app) as client:
        upload = client.post(
            "/videos",
            files={
                "file": (
                    "library.mp4",
                    library_bytes,
                    "application/octet-stream",
                )
            },
        )
        assert upload.status_code == 201
        video_id = upload.json()["video_id"]

        catalog_before = catalog.catalog_path.read_bytes()
        partitions_before = (
            isolated_storage["indexes"] / "partitions.json"
        ).read_bytes()
        index_before = (
            isolated_storage["indexes"] / "index_manifest.json"
        ).read_bytes()
        fingerprint_files_before = sorted(
            path.name
            for path in isolated_storage["fingerprints"].rglob("*.bin")
        )
        base64_files_before = sorted(
            path.name
            for path in (isolated_storage["videos"] / "base64").glob("*.b64")
        )

        payload = _zip_bytes(
            [
                ("exact.mp4", library_bytes),
                ("variant.mp4", variant_bytes),
                ("notes.txt", b"no video"),
                ("__MACOSX/._ignore.mp4", b"meta"),
            ]
        )
        response = client.post(
            "/videos/bulk-scan",
            files={"file": ("scan.zip", payload, "application/zip")},
        )

    assert response.status_code == 200
    summary = response.json()
    assert summary["total_files"] == 4
    assert summary["scanned"] == 2
    assert summary["matched"] == 2
    assert summary["exact_duplicates"] == 1
    assert summary["errors"] == 1
    assert summary["skipped"] == 1

    results = {item["filename"]: item for item in summary["results"]}
    exact = results["exact.mp4"]
    assert exact["status"] == "scanned"
    assert exact["matches"][0]["video_id"] == video_id
    assert exact["matches"][0]["match_type"] == "exact_duplicate"
    assert exact["matches"][0]["confidence"] == 1.0

    visual = results["variant.mp4"]
    assert visual["status"] == "scanned"
    assert visual["matches"][0]["video_id"] == video_id
    assert visual["matches"][0]["match_type"] == "visual_duplicate"
    assert visual["matches"][0]["confidence"] >= 0.85
    assert visual["query_video_id"].startswith("query_")

    assert results["notes.txt"]["status"] == "error"
    assert results["__MACOSX/._ignore.mp4"]["status"] == "skipped"

    assert catalog.catalog_path.read_bytes() == catalog_before
    assert (
        isolated_storage["indexes"] / "partitions.json"
    ).read_bytes() == partitions_before
    assert (
        isolated_storage["indexes"] / "index_manifest.json"
    ).read_bytes() == index_before
    assert sorted(
        path.name for path in isolated_storage["fingerprints"].rglob("*.bin")
    ) == fingerprint_files_before
    assert sorted(
        path.name
        for path in (isolated_storage["videos"] / "base64").glob("*.b64")
    ) == base64_files_before
    assert not list(isolated_storage["temporary"].glob("bulk-*"))
    assert not list(
        (isolated_storage["temporary"] / "frames").glob("query_*")
    )
    assert not list(isolated_storage["jobs"].glob("job_*.json"))
