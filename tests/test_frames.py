import struct
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import videos as videos_api
from app.core import config
from app.main import app
from app.services.catalog import CatalogStore
from app.services.errors import FramesAlreadyExistError, InvalidSamplingProfileError
from app.services.frames import (
    extract_frames,
    frames_directory,
    read_frames_manifest,
)


def _run_ffmpeg(*args: str) -> None:
    completed = subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


@pytest.fixture(scope="session")
def frame_media(tmp_path_factory):
    folder = tmp_path_factory.mktemp("frame_media")

    cfr = folder / "cfr.mp4"
    _run_ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "testsrc=size=64x64:rate=10:duration=3",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(cfr),
    )

    vfr = folder / "vfr.mp4"
    _run_ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "testsrc=size=64x64:rate=10:duration=2",
        "-f",
        "lavfi",
        "-i",
        "testsrc=size=64x64:rate=20:duration=2",
        "-filter_complex",
        "[0:v][1:v]concat=n=2:v=1:a=0[v]",
        "-map",
        "[v]",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-fps_mode",
        "vfr",
        str(vfr),
    )
    return {"cfr": cfr, "vfr": vfr}


@pytest.fixture
def temp_frames_dir(isolated_storage):
    return isolated_storage["temporary"]


@pytest.fixture
def isolated_catalog_env(isolated_storage, monkeypatch):
    from app.services.partitions import PartitionStore

    videos_dir = isolated_storage["videos"]
    store = CatalogStore(
        videos_dir / "catalog.jsonl",
        videos_dir / "catalog.offsets.bin",
    )
    partitions = PartitionStore()
    monkeypatch.setattr(videos_api, "catalog_store", store)
    monkeypatch.setattr(
        videos_api, "get_partition_store", lambda: partitions
    )
    return store


def test_extract_frames_cfr_standard_and_manifest(frame_media, temp_frames_dir):
    samples = extract_frames(frame_media["cfr"], "vid_test_cfr", "standard")

    assert len(samples) == 3
    assert [sample.frame_index for sample in samples] == [0, 1, 2]
    assert [sample.filename for sample in samples] == [
        "frame_000000.jpg",
        "frame_000001.jpg",
        "frame_000002.jpg",
    ]
    assert [sample.pts_seconds for sample in samples] == [0.0, 1.0, 2.0]
    for sample in samples:
        assert sample.path.is_file()
        assert sample.path.stat().st_size > 0

    manifest_path = frames_directory("vid_test_cfr") / "frames.bin"
    raw = manifest_path.read_bytes()
    magic, count = struct.unpack_from(">8sQ", raw, 0)
    assert magic == b"VFFRM001"
    assert count == 3
    assert len(raw) == 16 + count * 12

    persisted = read_frames_manifest("vid_test_cfr")
    assert persisted == samples


def test_profiles_frequency(frame_media, temp_frames_dir):
    low = extract_frames(frame_media["cfr"], "vid_low", "low")
    high = extract_frames(frame_media["cfr"], "vid_high", "high")
    dense = extract_frames(frame_media["cfr"], "vid_dense", "dense")
    default = extract_frames(frame_media["cfr"], "vid_default")

    assert [sample.pts_seconds for sample in low] == [0.0, 2.0]
    assert len(high) == 6
    assert len(dense) == 12
    assert [sample.pts_seconds for sample in default] == [0.0, 1.0, 2.0]
    assert len(dense) == len({sample.frame_index for sample in dense})
    assert all(
        dense[i].pts_seconds < dense[i + 1].pts_seconds
        for i in range(len(dense) - 1)
    )


def test_extract_frames_vfr_uses_real_pts(frame_media, temp_frames_dir):
    samples = extract_frames(frame_media["vfr"], "vid_vfr", "standard")
    assert len(samples) == 4
    assert [sample.pts_seconds for sample in samples] == [0.0, 1.0, 2.0, 3.0]


def test_arbitrary_video_id_and_existing_folder_error(frame_media, temp_frames_dir):
    samples = extract_frames(frame_media["cfr"], "mi-video_01", "low")
    assert len(samples) == 2
    target = frames_directory("mi-video_01")
    existing_file = target / "frame_000000.jpg"
    original_bytes = existing_file.read_bytes()

    with pytest.raises(FramesAlreadyExistError):
        extract_frames(frame_media["cfr"], "mi-video_01", "standard")

    assert existing_file.read_bytes() == original_bytes
    assert len(list(target.glob("frame_*.jpg"))) == 2


def test_invalid_video_id_rejected(frame_media, temp_frames_dir):
    with pytest.raises(ValueError):
        extract_frames(frame_media["cfr"], "../escape", "standard")


def test_invalid_profile_rejected(frame_media, temp_frames_dir):
    with pytest.raises(InvalidSamplingProfileError):
        extract_frames(frame_media["cfr"], "vid_bad_profile", "ultra")


def test_post_videos_extracts_frames_isolation(
    frame_media, isolated_catalog_env, temp_frames_dir, isolated_storage
):
    with TestClient(app) as client:
        response = client.post(
            "/videos",
            files={
                "file": (
                    "cfr.mp4",
                    frame_media["cfr"].read_bytes(),
                    "application/octet-stream",
                )
            },
        )
    assert response.status_code == 201
    payload = response.json()
    assert payload["video_id"] == "vid_000001"
    assert payload["fps_mode"] == "CFR"

    frames_root = temp_frames_dir / "frames" / "vid_000001"
    assert frames_root.is_dir()
    assert len(list(frames_root.glob("frame_*.jpg"))) == 6
    assert (frames_root / "frames.bin").is_file()
    samples = read_frames_manifest("vid_000001")
    assert [sample.pts_seconds for sample in samples] == [
        0.0,
        0.5,
        1.0,
        1.5,
        2.0,
        2.5,
    ]
    assert (isolated_storage["phash_partitions"] / "partition_000001.hashes").is_file()
    assert (
        isolated_storage["blockhash_partitions"] / "partition_000001.hashes"
    ).is_file()


def test_post_videos_collision_returns_409_without_touching(
    frame_media, isolated_catalog_env, temp_frames_dir
):
    # La colisión de frames ocurre antes de generar huellas o particiones.
    existing_dir = temp_frames_dir / "frames" / "vid_000001"
    existing_dir.mkdir(parents=True)
    marker = existing_dir / "marker.txt"
    marker.write_text("no tocar", encoding="utf-8")

    with TestClient(app) as client:
        response = client.post(
            "/videos",
            files={
                "file": (
                    "cfr.mp4",
                    frame_media["cfr"].read_bytes(),
                    "application/octet-stream",
                )
            },
        )

    assert response.status_code == 409
    assert marker.read_text(encoding="utf-8") == "no tocar"
    assert not list(existing_dir.glob("frame_*.jpg"))
    assert not (isolated_catalog_env.catalog_path).exists()


def test_post_videos_uses_profile_from_env(
    frame_media, isolated_catalog_env, temp_frames_dir, monkeypatch
):
    monkeypatch.setattr(config, "SAMPLING_INGEST_PROFILE", "low")
    with TestClient(app) as client:
        response = client.post(
            "/videos",
            files={
                "file": (
                    "cfr.mp4",
                    frame_media["cfr"].read_bytes(),
                    "application/octet-stream",
                )
            },
        )

    assert response.status_code == 201
    frames_root = temp_frames_dir / "frames" / "vid_000001"
    assert len(list(frames_root.glob("frame_*.jpg"))) == 2
    samples = read_frames_manifest("vid_000001")
    assert [sample.pts_seconds for sample in samples] == [0.0, 2.0]
