import json
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import compare as compare_api
from app.api import videos as videos_api
from app.core import config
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


@pytest.fixture(scope="session")
def compare_video_fixture(tmp_path_factory):
    folder = tmp_path_factory.mktemp("compare_media")
    video = folder / "library.mp4"
    _run_ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "testsrc=size=64x64:rate=10:duration=4",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(video),
    )
    return video


@pytest.fixture
def compare_env(isolated_storage, monkeypatch):
    catalog = CatalogStore(
        isolated_storage["videos"] / "catalog.jsonl",
        isolated_storage["videos"] / "catalog.offsets.bin",
    )
    partitions = PartitionStore()
    monkeypatch.setattr(videos_api, "catalog_store", catalog)
    monkeypatch.setattr(
        videos_api, "get_partition_store", lambda: partitions
    )
    monkeypatch.setattr(
        compare_api, "get_partition_store", lambda: partitions
    )
    return isolated_storage, catalog, partitions


def test_compare_endpoint_with_real_video(compare_env, compare_video_fixture):
    isolated_storage, _, _ = compare_env
    video_bytes = compare_video_fixture.read_bytes()

    with TestClient(app) as client:
        upload = client.post(
            "/videos",
            files={
                "file": (
                    "library.mp4",
                    video_bytes,
                    "application/octet-stream",
                )
            },
        )
        assert upload.status_code == 201
        uploaded = upload.json()

        catalog_before = (
            isolated_storage["videos"] / "catalog.jsonl"
        ).read_bytes()
        partitions_before = (
            isolated_storage["indexes"] / "partitions.json"
        ).read_bytes()
        index_manifest_before = (
            isolated_storage["indexes"] / "index_manifest.json"
        ).read_bytes()

        response = client.post(
            "/compare",
            files={
                "file": (
                    "query.mp4",
                    video_bytes,
                    "application/octet-stream",
                )
            },
        )

    assert response.status_code == 200
    payload = response.json()
    assert len(payload["query"]["sha256"]) == 64
    assert payload["query"]["duration_us"] > 0
    assert payload["query"]["frame_count"] == 4
    assert len(payload["candidates"]) >= 1

    candidate = next(
        item
        for item in payload["candidates"]
        if item["candidate_video_id"] == uploaded["video_id"]
    )
    assert candidate["phash_matches"] >= 4
    assert candidate["blockhash_matches"] >= 4
    assert candidate["total_matches"] >= 4
    assert candidate["total_matches"] <= payload["query"]["frame_count"]
    assert candidate["evidence_pairs"] == len(candidate["matches"])
    assert (
        len({match["query_frame_index"] for match in candidate["matches"]})
        == candidate["total_matches"]
    )
    first_match = candidate["matches"][0]
    assert "query_frame_index" in first_match
    assert "candidate_hash_id" in first_match
    assert "algorithms" in first_match
    assert len(candidate["segments"]) >= 1
    segment = candidate["segments"][0]
    assert segment["candidate_video_id"] == uploaded["video_id"]
    assert segment["matched_pairs"] >= 3
    assert segment["algorithms"]
    assert segment["relation"] == "full"
    assert segment["new_duration_us"] == payload["query"]["duration_us"]
    assert segment["candidate_duration_us"] == payload["query"]["duration_us"]

    assert (
        isolated_storage["videos"] / "catalog.jsonl"
    ).read_bytes() == catalog_before
    assert (
        isolated_storage["indexes"] / "partitions.json"
    ).read_bytes() == partitions_before
    assert (
        isolated_storage["indexes"] / "index_manifest.json"
    ).read_bytes() == index_manifest_before
    assert len(
        list((isolated_storage["temporary"] / "frames").glob("query_*"))
    ) == 0


def test_compare_invalid_file_returns_400(compare_env):
    with TestClient(app) as client:
        response = client.post(
            "/compare",
            files={
                "file": (
                    "bad.mp4",
                    b"not a video",
                    "application/octet-stream",
                )
            },
        )
    assert response.status_code == 400
