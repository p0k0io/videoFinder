import hashlib
import json
import struct
import subprocess

import cv2
import pytest
from PIL import Image, ImageDraw
from fastapi.testclient import TestClient

from app.api import videos as videos_api
from app.core import config
from app.main import app
from app.services.catalog import CatalogStore
from app.services.errors import (
    FingerprintsAlreadyExistError,
    InvalidFingerprintProfileError,
)
from app.services.fingerprints import (
    blockhash_fingerprint_path,
    _compute_phash,
    _compute_phash_orientations,
    _compute_blockhash,
    _compute_samples_from_frames,
    _crop_detected_bands,
    _derive_blockhash_orientations,
    fingerprint_manifest_path,
    generate_fingerprints,
    phash_fingerprint_path,
    read_fingerprints,
)
from app.services.frames import FrameSample, extract_frames, frames_directory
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
def fingerprint_video(tmp_path_factory):
    folder = tmp_path_factory.mktemp("fingerprint_media")
    video = folder / "sample.mp4"
    _run_ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "testsrc=size=64x64:rate=10:duration=3",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(video),
    )
    return video


@pytest.fixture
def isolated_dirs(isolated_storage):
    return isolated_storage


@pytest.fixture
def isolated_catalog(isolated_dirs, monkeypatch):
    store = CatalogStore(
        isolated_dirs["videos"] / "catalog.jsonl",
        isolated_dirs["videos"] / "catalog.offsets.bin",
    )
    partitions = PartitionStore()
    monkeypatch.setattr(videos_api, "catalog_store", store)
    monkeypatch.setattr(
        videos_api, "get_partition_store", lambda: partitions
    )
    return store


def test_generate_fingerprints_binary_and_manifest(fingerprint_video, isolated_dirs):
    frames = extract_frames(fingerprint_video, "vid_fp_test", "standard")
    samples = generate_fingerprints("vid_fp_test")

    assert len(samples) == len(frames) == 3
    assert [s.frame_index for s in samples] == [0, 1, 2]
    assert [s.pts_seconds for s in samples] == [0.0, 1.0, 2.0]
    for sample in samples:
        assert 0 <= sample.phash < 2**64
        assert len(sample.blockhash) == 32
        assert len(sample.phash_hex) == 16
        assert len(sample.blockhash_hex) == 64

    phash_file = phash_fingerprint_path("vid_fp_test")
    blockhash_file = blockhash_fingerprint_path("vid_fp_test")
    phash_raw = phash_file.read_bytes()
    blockhash_raw = blockhash_file.read_bytes()
    assert phash_raw[:8] == b"VFFILE01"
    assert blockhash_raw[:8] == b"VFFILE01"
    assert len(phash_raw) == 168 + 3 * 20
    assert len(blockhash_raw) == 168 + 3 * 44

    reloaded = read_fingerprints("vid_fp_test")
    assert reloaded == samples

    manifest_file = fingerprint_manifest_path("vid_fp_test")
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    assert manifest["video_id"] == "vid_fp_test"
    assert manifest["fingerprint_profile"] == config.FINGERPRINT_PROFILE
    assert manifest["fingerprint_schema_version"] == 1
    assert manifest["frame_count"] == 3
    assert (
        manifest["phash_path"]
        == "data/fingerprints/phash/vid_fp_test.bin"
    )
    assert (
        manifest["blockhash_path"]
        == "data/fingerprints/blockhash/vid_fp_test.bin"
    )
    assert manifest["phash_sha256"] == hashlib.sha256(phash_raw).hexdigest()
    assert manifest["blockhash_sha256"] == hashlib.sha256(
        blockhash_raw
    ).hexdigest()
    assert manifest["algorithms"]["phash"]["bits"] == 64
    assert manifest["algorithms"]["phash"]["hash_size"] == 8
    assert manifest["algorithms"]["phash"]["highfreq_factor"] == 4
    assert manifest["algorithms"]["blockhash"]["bits"] == 256
    assert manifest["algorithms"]["blockhash"]["mode"] == 0
    assert "BlockMeanHash" in manifest["algorithms"]["blockhash"]["name"]
    assert manifest["frames_manifest_sha256"] == hashlib.sha256(
        (frames_directory("vid_fp_test") / "frames.bin").read_bytes()
    ).hexdigest()


def test_fingerprint_header_matches_versions(fingerprint_video, isolated_dirs):
    extract_frames(fingerprint_video, "vid_header", "low")
    generate_fingerprints("vid_header")
    header_format = ">8sHHQ48s96sI"

    phash_header = struct.unpack(
        header_format, phash_fingerprint_path("vid_header").read_bytes()[:168]
    )
    blockhash_header = struct.unpack(
        header_format,
        blockhash_fingerprint_path("vid_header").read_bytes()[:168],
    )

    assert phash_header[0] == b"VFFILE01"
    assert phash_header[1] == 1
    assert phash_header[2] == 1
    assert phash_header[3] == 2
    assert (
        phash_header[4].rstrip(b"\0").decode("ascii")
        == config.FINGERPRINT_PROFILE
    )
    assert (
        phash_header[5].rstrip(b"\0").decode("ascii")
        == config.PHASH_VERSION
    )
    assert blockhash_header[2] == 2
    assert (
        blockhash_header[5].rstrip(b"\0").decode("ascii")
        == config.BLOCKHASH_VERSION
    )


def test_generate_fingerprints_refuses_existing(fingerprint_video, isolated_dirs):
    extract_frames(fingerprint_video, "vid_existing", "standard")
    generate_fingerprints("vid_existing")
    phash_before = phash_fingerprint_path("vid_existing").read_bytes()
    blockhash_before = blockhash_fingerprint_path("vid_existing").read_bytes()
    manifest_before = fingerprint_manifest_path("vid_existing").read_bytes()

    with pytest.raises(FingerprintsAlreadyExistError):
        generate_fingerprints("vid_existing")

    assert phash_fingerprint_path("vid_existing").read_bytes() == phash_before
    assert (
        blockhash_fingerprint_path("vid_existing").read_bytes()
        == blockhash_before
    )
    assert fingerprint_manifest_path("vid_existing").read_bytes() == manifest_before


def test_generate_fingerprints_invalid_profile(fingerprint_video, isolated_dirs):
    extract_frames(fingerprint_video, "vid_profile", "standard")
    with pytest.raises(InvalidFingerprintProfileError):
        generate_fingerprints("vid_profile", "otro_perfil")


def test_orientation_hashes_include_base_and_all_blockhash_layouts():
    image = Image.new("RGB", (64, 64), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((8, 7, 29, 54), fill=(20, 120, 210))
    draw.ellipse((35, 10, 57, 41), fill=(220, 30, 40))
    transformed_images = (
        image.transpose(Image.Transpose.ROTATE_90),
        image.transpose(Image.Transpose.FLIP_LEFT_RIGHT),
    )

    phash_orientations = _compute_phash_orientations(image)
    base_phash = _compute_phash(image)
    blockhash = bytes(range(32))
    blockhash_orientations = _derive_blockhash_orientations(blockhash)
    hasher = cv2.img_hash.BlockMeanHash_create(config.BLOCKHASH_MODE)
    actual_blockhash = _compute_blockhash(image, hasher)

    assert len(phash_orientations) == 8
    assert phash_orientations[0] == base_phash
    assert len(blockhash_orientations) == 8
    assert blockhash_orientations[0] == blockhash
    derived_blockhashes = _derive_blockhash_orientations(actual_blockhash)
    for transformed in transformed_images:
        transformed_phashes = _compute_phash_orientations(transformed)
        transformed_blockhash = _compute_blockhash(transformed, hasher)
        assert all(
            min((phash ^ candidate).bit_count()
                for candidate in transformed_phashes)
            <= 2
            for phash in phash_orientations
        )
        assert transformed_blockhash in derived_blockhashes


def test_detected_letterbox_bands_are_cropped_but_black_images_are_not():
    image = Image.new("RGB", (100, 100), "black")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 15, 99, 84), fill=(80, 130, 190))

    cropped = _crop_detected_bands(image)

    assert cropped.size == (100, 70)
    assert _crop_detected_bands(Image.new("RGB", (100, 100), "black")).size == (
        100,
        100,
    )


def test_low_variance_frames_are_skipped(tmp_path):
    frame_path = tmp_path / "blank.jpg"
    Image.new("RGB", (32, 32), "black").save(frame_path)
    frame = FrameSample(
        frame_index=0,
        filename=frame_path.name,
        pts_seconds=0.0,
        path=frame_path,
    )

    assert _compute_samples_from_frames([frame]) == []


def test_post_videos_generates_fingerprints(
    fingerprint_video, isolated_dirs, isolated_catalog
):
    with TestClient(app) as client:
        response = client.post(
            "/videos",
            files={
                "file": (
                    "sample.mp4",
                    fingerprint_video.read_bytes(),
                    "application/octet-stream",
                )
            },
        )
    assert response.status_code == 201
    payload = response.json()
    assert (
        payload["phash_path"]
        == "data/fingerprints/phash/vid_000001.bin"
    )
    assert (
        payload["blockhash_path"]
        == "data/fingerprints/blockhash/vid_000001.bin"
    )
    assert (
        payload["fingerprint_manifest_path"]
        == "data/manifests/vid_000001.json"
    )
    assert payload["fingerprint_profile"] == config.FINGERPRINT_PROFILE
    assert payload["fingerprint_partition_id"] == 1
    assert payload["fingerprint_record_start"] == 0

    phash_file = isolated_dirs["phash_fingerprints"] / "vid_000001.bin"
    blockhash_file = (
        isolated_dirs["blockhash_fingerprints"] / "vid_000001.bin"
    )
    manifest_file = isolated_dirs["manifests"] / "vid_000001.json"
    base64_file = isolated_dirs["videos"] / "base64" / "vid_000001.b64"
    assert phash_file.is_file()
    assert blockhash_file.is_file()
    assert manifest_file.is_file()
    assert base64_file.is_file()
    assert (
        isolated_dirs["phash_partitions"] / "partition_000001.hashes"
    ).is_file()
    assert (
        isolated_dirs["blockhash_partitions"] / "partition_000001.metadata"
    ).is_file()
    assert (isolated_dirs["indexes"] / "phash.index").is_file()
    assert (isolated_dirs["indexes"] / "blockhash.index").is_file()
    index_manifest = json.loads(
        (isolated_dirs["indexes"] / "index_manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert index_manifest["phash"]["entries"] == 6
    assert index_manifest["blockhash"]["entries"] == 6

    samples = read_fingerprints("vid_000001")
    assert len(samples) == 6
    assert [s.pts_seconds for s in samples] == [
        0.0,
        0.5,
        1.0,
        1.5,
        2.0,
        2.5,
    ]
