import subprocess

import pytest
from fastapi.testclient import TestClient

from app.api import compare as compare_api
from app.api import search as search_api
from app.api import videos as videos_api
from app.main import app
from app.models.search import SearchMatch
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
def search_media(tmp_path_factory):
    folder = tmp_path_factory.mktemp("search_media")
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
    query = folder / "query_metadata.mp4"
    _run_ffmpeg(
        "-i",
        str(library),
        "-c",
        "copy",
        "-metadata",
        "title=query-variant",
        str(query),
    )
    assert query.read_bytes() != library.read_bytes()
    return library, query


@pytest.fixture
def search_env(isolated_storage, monkeypatch):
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


def test_search_exact_duplicate_job_and_endpoints(search_env, search_media):
    isolated_storage, _, _ = search_env
    library, _ = search_media
    library_bytes = library.read_bytes()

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

        response = client.post(
            "/search",
            files={
                "file": (
                    "same.mp4",
                    library_bytes,
                    "application/octet-stream",
                )
            },
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "completed"
        assert payload["query_video_id"].startswith("query_")
        assert payload["job_id"].startswith("job_")
        assert payload["scoring_version"] == "heuristic_v2"
        assert len(payload["matches"]) == 1
        match = payload["matches"][0]
        assert match["video_id"] == video_id
        assert match["match_type"] == "exact_duplicate"
        assert match["confidence"] == 1.0
        assert match["similarity_percentage"] == 100.0
        assert match["query_interval"] == [0.0, 4.0]
        assert match["matched_interval"] == [0.0, 4.0]
        assert match["match_ratio"] == 1.0

        job_response = client.get(f"/jobs/{payload['job_id']}")
        assert job_response.status_code == 200
        job = job_response.json()
        assert job["status"] == "completed"
        assert job["type"] == "search"
        assert job["query_video_id"] == payload["query_video_id"]
        assert job["result"]["matches"][0]["match_type"] == "exact_duplicate"
        assert job["error"] is None

        video_response = client.get(f"/videos/{video_id}")
        assert video_response.status_code == 200
        assert video_response.json()["video_id"] == video_id
        assert (
            client.get("/videos/vid_999999").status_code == 404
        )
        assert client.get("/jobs/job_unknown").status_code == 404

        stats_response = client.get("/stats")
        assert stats_response.status_code == 200
        stats = stats_response.json()
        assert stats["videos_total"] == 1
        assert stats["phash_entries"] == 8
        assert stats["blockhash_entries"] == 8
        assert stats["partitions_total"] == 1
        assert stats["partitions_open"] == 1
        assert stats["partitions_sealed"] == 0
        assert stats["partition_records"] == 8
        assert stats["index_type"] == "IndexBinaryFlat"
        assert stats["index_partitions_revision"] is not None
        assert stats["jobs_total"] >= 1
        assert stats["scoring_version"] == "heuristic_v2"
        assert stats["storage_bytes"]["indexes"] > 0
        assert len(list(isolated_storage["jobs"].glob("job_*.json"))) == 1


def test_search_visual_duplicate_with_different_sha(search_env, search_media):
    isolated_storage, _, _ = search_env
    library, query = search_media

    with TestClient(app) as client:
        upload = client.post(
            "/videos",
            files={
                "file": (
                    "library.mp4",
                    library.read_bytes(),
                    "application/octet-stream",
                )
            },
        )
        assert upload.status_code == 201
        video_id = upload.json()["video_id"]

        response = client.post(
            "/search",
            files={
                "file": (
                    "query.mp4",
                    query.read_bytes(),
                    "application/octet-stream",
                )
            },
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["query_video_id"].startswith("query_")
    assert len(payload["matches"]) == 1
    match = payload["matches"][0]
    assert match["video_id"] == video_id
    assert match["match_type"] == "visual_duplicate"
    assert match["confidence"] >= 0.85
    assert match["matched_frames"] >= 3
    assert match["average_hamming_distance"] is not None
    assert match["coverage_new"] == 0.75
    assert match["query_interval"] == [0.0, 3.0]
    assert match["matched_interval"] == [0.0, 3.0]
    assert len(list(isolated_storage["temporary"].glob("query_*"))) == 0
    assert (
        len(
            list(
                (isolated_storage["temporary"] / "frames").glob("query_*")
            )
        )
        == 0
    )


def test_search_top_k_orders_by_similarity_percentage(
    search_env, search_media, monkeypatch
):
    _, query = search_media
    matches = [
        SearchMatch(
            video_id="vid_000003",
            match_type="partial_match",
            confidence=0.62,
            similarity_percentage=62.0,
            query_interval=[1.0, 4.0],
            matched_interval=[10.0, 13.0],
        ),
        SearchMatch(
            video_id="vid_000001",
            match_type="visual_duplicate",
            confidence=0.94,
            similarity_percentage=94.0,
            query_interval=[0.0, 4.0],
            matched_interval=[3.0, 7.0],
        ),
        SearchMatch(
            video_id="vid_000002",
            match_type="partial_match",
            confidence=0.78,
            similarity_percentage=78.0,
            query_interval=[0.5, 3.5],
            matched_interval=[20.0, 23.0],
        ),
    ]

    async def fake_run_search_path(*args, **kwargs):
        return matches

    monkeypatch.setattr(search_api, "run_search_path", fake_run_search_path)
    with TestClient(app) as client:
        default_response = client.post(
            "/search",
            files={"file": ("query.mp4", query.read_bytes(), "video/mp4")},
        )
        limited_response = client.post(
            "/search?top_k=2",
            files={"file": ("query.mp4", query.read_bytes(), "video/mp4")},
        )
        invalid_response = client.post(
            "/search?top_k=0",
            files={"file": ("query.mp4", query.read_bytes(), "video/mp4")},
        )

    assert default_response.status_code == 200
    default_matches = default_response.json()["matches"]
    assert [match["video_id"] for match in default_matches] == [
        "vid_000001",
        "vid_000002",
        "vid_000003",
    ]
    assert [match["similarity_percentage"] for match in default_matches] == [
        94.0,
        78.0,
        62.0,
    ]
    assert default_matches[0]["query_interval"] == [0.0, 4.0]
    assert default_matches[0]["matched_interval"] == [3.0, 7.0]
    assert limited_response.status_code == 200
    assert [
        match["video_id"] for match in limited_response.json()["matches"]
    ] == ["vid_000001", "vid_000002"]
    assert invalid_response.status_code == 422


def test_search_invalid_file_creates_failed_job(search_env):
    isolated_storage, _, _ = search_env
    with TestClient(app) as client:
        response = client.post(
            "/search",
            files={
                "file": (
                    "bad.mp4",
                    b"not a video",
                    "application/octet-stream",
                )
            },
        )
    assert response.status_code == 400
    jobs = list(isolated_storage["jobs"].glob("job_*.json"))
    assert len(jobs) == 1
    import json

    job = json.loads(jobs[0].read_text(encoding="utf-8"))
    assert job["status"] == "failed"
    assert job["error"]
