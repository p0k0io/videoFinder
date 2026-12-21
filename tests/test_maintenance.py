import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.api import maintenance as maintenance_api
from app.main import app
from app.services.catalog import CatalogStore


def _touch(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"data")


def test_clear_all_removes_data_and_preserves_structure(
    isolated_storage, monkeypatch
):
    catalog = CatalogStore(
        isolated_storage["videos"] / "catalog.jsonl",
        isolated_storage["videos"] / "catalog.offsets.bin",
    )
    catalog.add_video(
        {
            "external_id": None,
            "original_filename": "sample.mp4",
            "file_path": None,
            "base64_path": "data/videos/base64/vid_000001.b64",
            "file_size": 4,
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
    monkeypatch.setattr(maintenance_api, "catalog_store", catalog)

    files_to_create = [
        isolated_storage["phash_fingerprints"] / "vid_000001.bin",
        isolated_storage["blockhash_fingerprints"] / "vid_000001.bin",
        isolated_storage["partitions"] / "phash" / "partition_000001.hashes",
        isolated_storage["partitions"] / "phash" / "partition_000001.metadata",
        isolated_storage["manifests"] / "vid_000001.json",
        isolated_storage["indexes"] / "partitions.json",
        isolated_storage["indexes"] / "videos.json",
        isolated_storage["temporary"] / "upload.tmp",
        isolated_storage["temporary"] / "frames" / "vid_000001" / "frame_000000.jpg",
        isolated_storage["videos"] / "base64" / "vid_000001.b64",
        isolated_storage["backups_partitions_phash"] / "partition_000001.hashes.bak",
        isolated_storage["backups"] / "recibidos" / "legacy.mp4",
    ]
    for path in files_to_create:
        _touch(path)
    gitkeep = isolated_storage["phash_fingerprints"] / ".gitkeep"
    gitkeep.write_bytes(b"")
    assert catalog.catalog_path.is_file()

    with TestClient(app) as client:
        response = client.delete("/clear-all")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "cleared"
    assert payload["deleted_files"] >= len(files_to_create)
    assert payload["deleted_directories"] >= 1

    for path in files_to_create:
        assert not path.exists()
    assert gitkeep.is_file()
    assert not catalog.catalog_path.exists()
    assert not catalog.index_path.exists()
    assert catalog.find_by_sha256("a" * 64) is None
    assert catalog.reserve_video_id() == "vid_000001"
    assert (isolated_storage["temporary"] / "frames").exists() is False
    assert (isolated_storage["videos"] / "base64").exists() is False
    for key in (
        "videos",
        "phash_fingerprints",
        "blockhash_fingerprints",
        "manifests",
        "phash_partitions",
        "blockhash_partitions",
        "indexes",
        "temporary",
        "backups_partitions_phash",
        "backups_partitions_blockhash",
        "backups_partitions_indexes",
    ):
        assert isolated_storage[key].is_dir()


def test_clear_all_is_idempotent(isolated_storage, monkeypatch):
    catalog = CatalogStore(
        isolated_storage["videos"] / "catalog.jsonl",
        isolated_storage["videos"] / "catalog.offsets.bin",
    )
    monkeypatch.setattr(maintenance_api, "catalog_store", catalog)
    with TestClient(app) as client:
        first = client.post("/clear-all")
        second = client.delete("/clear-all")
    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["deleted_files"] == 0
