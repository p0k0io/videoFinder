import hashlib
import json
import struct
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.core import config
from app.services.errors import (
    PartitionStoreError,
    VideoAlreadyPersistedError,
)
from app.services.fingerprints import FingerprintSample
from app.services.partitions import (
    BLOCKHASH_ENTRY_SIZE,
    HASH_KIND_BLOCKHASH,
    HASH_KIND_PHASH,
    META_FLAG_VALID,
    META_RECORD_SIZE,
    PHASH_ENTRY_SIZE,
    PartitionStore,
)


def _make_samples(count: int, phash_base: int = 0x0100000000000000):
    return [
        FingerprintSample(
            frame_index=i,
            pts_seconds=float(i) * 1.25,
            phash=phash_base + i,
            blockhash=bytes([(i + j) % 256 for j in range(32)]),
        )
        for i in range(count)
    ]


@pytest.fixture
def store(isolated_storage):
    return PartitionStore()


def test_partition_binary_format_and_manifests(isolated_storage, store):
    samples = [
        FingerprintSample(
            frame_index=0,
            pts_seconds=0.0,
            phash=0x0102030405060708,
            blockhash=bytes(range(32)),
        ),
        FingerprintSample(
            frame_index=1,
            pts_seconds=1.25,
            phash=0x1122334455667788,
            blockhash=bytes(reversed(range(32))),
        ),
        FingerprintSample(
            frame_index=2,
            pts_seconds=2.5,
            phash=0xDEADBEEFCAFEBABE,
            blockhash=b"\xaa" * 32,
        ),
    ]
    info = store.add_video("vid_000001", samples)
    assert info == {
        "partition_id": 1,
        "start_index": 0,
        "count": 3,
        "hash_id_start": 1 << 32,
    }

    phash_hashes_path = (
        isolated_storage["phash_partitions"] / "partition_000001.hashes"
    )
    phash_meta_path = (
        isolated_storage["phash_partitions"] / "partition_000001.metadata"
    )
    block_hashes_path = (
        isolated_storage["blockhash_partitions"] / "partition_000001.hashes"
    )
    block_meta_path = (
        isolated_storage["blockhash_partitions"] / "partition_000001.metadata"
    )
    for path in (
        phash_hashes_path,
        phash_meta_path,
        block_hashes_path,
        block_meta_path,
    ):
        assert path.is_file()

    phash_data = phash_hashes_path.read_bytes()
    header = struct.unpack_from(">8sHHHHQQ48s", phash_data, 0)
    assert header[0] == b"VFPART01"
    assert header[1] == config.PARTITION_SCHEMA_VERSION
    assert header[2] == HASH_KIND_PHASH
    assert header[3] == PHASH_ENTRY_SIZE
    assert header[4] == 0
    assert header[5] == 1
    assert header[6] == 3
    assert header[7].rstrip(b"\0").decode("ascii") == config.FINGERPRINT_PROFILE
    assert len(phash_data) == 80 + 3 * PHASH_ENTRY_SIZE
    assert list(struct.unpack_from(">3Q", phash_data, 80)) == [
        sample.phash for sample in samples
    ]

    meta_data = phash_meta_path.read_bytes()
    meta_header = struct.unpack_from(">8sHHHHQQ", meta_data, 0)
    assert meta_header == (
        b"VFMETA01",
        config.PARTITION_SCHEMA_VERSION,
        HASH_KIND_PHASH,
        META_RECORD_SIZE,
        0,
        1,
        3,
    )
    assert len(meta_data) == 32 + 3 * META_RECORD_SIZE
    expected_records = [
        ((1 << 32) | index, 1, int(round(s.pts_seconds * 1_000_000)), index, META_FLAG_VALID)
        for index, s in enumerate(samples)
    ]
    for index, expected in enumerate(expected_records):
        record = struct.unpack_from(
            ">QQQQI", meta_data, 32 + index * META_RECORD_SIZE
        )
        assert record == expected

    block_data = block_hashes_path.read_bytes()
    block_header = struct.unpack_from(">8sHHHHQQ48s", block_data, 0)
    assert block_header[0] == b"VFPART01"
    assert block_header[2] == HASH_KIND_BLOCKHASH
    assert block_header[3] == BLOCKHASH_ENTRY_SIZE
    assert block_header[5] == 1
    assert block_header[6] == 3
    assert len(block_data) == 80 + 3 * BLOCKHASH_ENTRY_SIZE
    expected_blockhash_data = b"".join(sample.blockhash for sample in samples)
    assert block_data[80:] == expected_blockhash_data

    block_meta_data = block_meta_path.read_bytes()
    block_meta_header = struct.unpack_from(">8sHHHHQQ", block_meta_data, 0)
    assert block_meta_header[2] == HASH_KIND_BLOCKHASH
    assert block_meta_header[4] == 0
    assert (
        block_meta_data[32:]
        == meta_data[32:]
    )

    manifest = json.loads(
        (isolated_storage["indexes"] / "partitions.json").read_text(
            encoding="utf-8"
        )
    )
    assert manifest["schema_version"] == 1
    assert manifest["active_partition_id"] == 1
    assert len(manifest["partitions"]) == 1
    entry = manifest["partitions"][0]
    assert entry["partition_id"] == 1
    assert entry["status"] == "open"
    assert entry["record_count"] == 3
    assert entry["fingerprint_profile"] == config.FINGERPRINT_PROFILE
    for kind_name, hashes_data, metadata_data, hashes_path in (
        (
            "phash",
            phash_data,
            meta_data,
            "data/partitions/phash/partition_000001.hashes",
        ),
        (
            "blockhash",
            block_data,
            block_meta_data,
            "data/partitions/blockhash/partition_000001.hashes",
        ),
    ):
        assert entry[kind_name]["hashes_path"] == hashes_path
        assert entry[kind_name]["hashes_sha256"] == hashlib.sha256(
            hashes_data
        ).hexdigest()
        assert entry[kind_name]["metadata_sha256"] == hashlib.sha256(
            metadata_data
        ).hexdigest()

    videos_index = json.loads(
        (isolated_storage["indexes"] / "videos.json").read_text(
            encoding="utf-8"
        )
    )
    assert videos_index["partitions_revision"] == manifest["revision"]
    video_entry = videos_index["videos"]["vid_000001"]
    assert video_entry["video_key"] == 1
    assert video_entry["phash"] == {
        "partition_id": 1,
        "start_index": 0,
        "count": 3,
    }
    assert video_entry["blockhash"] == {
        "partition_id": 1,
        "start_index": 0,
        "count": 3,
    }

    metadata = store.read_partition_metadata(
        HASH_KIND_PHASH, 1
    )
    assert [item["hash_id"] for item in metadata] == [
        (1 << 32) | index for index in range(3)
    ]
    assert [item["video_id"] for item in metadata] == [1, 1, 1]
    assert [item["timestamp_us"] for item in metadata] == [
        0,
        1_250_000,
        2_500_000,
    ]
    assert [item["frame_number"] for item in metadata] == [0, 1, 2]
    assert [item["flags"] for item in metadata] == [1, 1, 1]
    assert [item["hash"] for item in metadata] == [
        sample.phash for sample in samples
    ]

    block_metadata = store.read_partition_metadata(
        HASH_KIND_BLOCKHASH, 1
    )
    assert [item["hash"] for item in block_metadata] == [
        sample.blockhash for sample in samples
    ]

    for kind_dir, extension in (
        ("backups_partitions_phash", "hashes"),
        ("backups_partitions_phash", "metadata"),
        ("backups_partitions_blockhash", "hashes"),
        ("backups_partitions_blockhash", "metadata"),
    ):
        backup = (
            isolated_storage[kind_dir]
            / f"partition_000001.{extension}.bak"
        )
        assert backup.is_file()


def test_partition_rotation_and_sealing(isolated_storage, store, monkeypatch):
    monkeypatch.setattr(config, "PARTITION_MAX_RECORDS", 4)
    store.add_video("vid_000001", _make_samples(3))
    first_hashes = (
        isolated_storage["phash_partitions"] / "partition_000001.hashes"
    ).read_bytes()

    info2 = store.add_video(
        "vid_000002",
        _make_samples(3, phash_base=0x0200000000000000),
    )
    assert info2["partition_id"] == 2
    assert info2["start_index"] == 0
    assert (
        isolated_storage["phash_partitions"] / "partition_000001.hashes"
    ).read_bytes() == first_hashes

    manifest = json.loads(
        (isolated_storage["indexes"] / "partitions.json").read_text(
            encoding="utf-8"
        )
    )
    assert [entry["partition_id"] for entry in manifest["partitions"]] == [1, 2]
    assert [entry["status"] for entry in manifest["partitions"]] == [
        "sealed",
        "open",
    ]
    assert manifest["active_partition_id"] == 2
    assert manifest["partitions"][0]["sealed_at"] is not None

    metadata_p2 = store.read_partition_metadata(HASH_KIND_PHASH, 2)
    assert [item["hash_id"] for item in metadata_p2] == [
        (2 << 32) | index for index in range(3)
    ]
    assert [item["video_id"] for item in metadata_p2] == [2, 2, 2]

    info3 = store.add_video(
        "vid_000003",
        _make_samples(2, phash_base=0x0300000000000000),
    )
    assert info3["partition_id"] == 3
    manifest = json.loads(
        (isolated_storage["indexes"] / "partitions.json").read_text(
            encoding="utf-8"
        )
    )
    assert [entry["status"] for entry in manifest["partitions"]] == [
        "sealed",
        "sealed",
        "open",
    ]
    assert manifest["active_partition_id"] == 3


def test_duplicate_video_rejected_without_changes(isolated_storage, store):
    store.add_video("vid_000001", _make_samples(2))
    manifest_before = (
        isolated_storage["indexes"] / "partitions.json"
    ).read_bytes()
    with pytest.raises(VideoAlreadyPersistedError):
        store.add_video("vid_000001", _make_samples(2))
    assert (
        isolated_storage["indexes"] / "partitions.json"
    ).read_bytes() == manifest_before


def test_recovery_after_restart(isolated_storage, store):
    samples = _make_samples(3)
    store.add_video("vid_000001", samples)

    restarted = PartitionStore()
    metadata = restarted.read_partition_metadata(HASH_KIND_PHASH, 1)
    assert [item["hash"] for item in metadata] == [s.phash for s in samples]
    assert [item["timestamp_us"] for item in metadata] == [
        0,
        1_250_000,
        2_500_000,
    ]
    videos_index = json.loads(
        (isolated_storage["indexes"] / "videos.json").read_text(
            encoding="utf-8"
        )
    )
    assert "vid_000001" in videos_index["videos"]


def test_recovery_restores_corrupted_file_from_backup(isolated_storage, store):
    store.add_video("vid_000001", _make_samples(2))
    target = (
        isolated_storage["phash_partitions"] / "partition_000001.hashes"
    )
    original = target.read_bytes()
    target.write_bytes(b"corrupted")

    restarted = PartitionStore()
    assert target.read_bytes() == original
    metadata = restarted.read_partition_metadata(HASH_KIND_PHASH, 1)
    assert len(metadata) == 2


def test_recovery_uses_pending_backup(isolated_storage, store):
    store.add_video("vid_000001", _make_samples(2))
    target = (
        isolated_storage["phash_partitions"] / "partition_000001.metadata"
    )
    original = target.read_bytes()
    backup = (
        isolated_storage["backups_partitions_phash"]
        / "partition_000001.metadata.bak"
    )
    pending = backup.with_name("partition_000001.metadata.pending")
    pending.write_bytes(original)
    backup.unlink()
    target.write_bytes(b"partial-write")

    restarted = PartitionStore()
    assert target.read_bytes() == original
    metadata = restarted.read_partition_metadata(HASH_KIND_PHASH, 1)
    assert len(metadata) == 2


def test_recovery_rebuilds_indexes_from_partitions(isolated_storage, store):
    store.add_video("vid_000001", _make_samples(2))
    videos_index_path = isolated_storage["indexes"] / "videos.json"
    videos_index_path.unlink()

    restarted = PartitionStore()
    rebuilt_videos = json.loads(videos_index_path.read_text(encoding="utf-8"))
    assert "vid_000001" in rebuilt_videos["videos"]

    manifest_path = isolated_storage["indexes"] / "partitions.json"
    manifest_backup = (
        isolated_storage["backups_partitions_indexes"] / "partitions.json.bak"
    )
    manifest_path.unlink()
    manifest_backup.unlink()
    videos_index_path.unlink()

    recovered = PartitionStore()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert len(manifest["partitions"]) == 1
    assert manifest["partitions"][0]["record_count"] == 2
    assert manifest["partitions"][0]["status"] == "sealed"
    assert videos_index_path.is_file()
    assert len(recovered.read_partition_metadata(HASH_KIND_PHASH, 1)) == 2


def test_concurrent_writes_are_serialized(isolated_storage, store):
    def add(index: int):
        video_id = f"vid_{index:06d}"
        samples = _make_samples(2, phash_base=index << 40)
        return store.add_video(video_id, samples)

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(add, range(1, 5)))

    assert len(results) == 4
    manifest = json.loads(
        (isolated_storage["indexes"] / "partitions.json").read_text(
            encoding="utf-8"
        )
    )
    assert sum(entry["record_count"] for entry in manifest["partitions"]) == 8
    videos_index = json.loads(
        (isolated_storage["indexes"] / "videos.json").read_text(
            encoding="utf-8"
        )
    )
    assert sorted(videos_index["videos"]) == [
        f"vid_{index:06d}" for index in range(1, 5)
    ]
    partition_one = manifest["partitions"][0]["partition_id"]
    metadata = store.read_partition_metadata(HASH_KIND_PHASH, partition_one)
    assert len(metadata) == 8


def test_invalid_inputs(store):
    with pytest.raises(PartitionStoreError):
        store.add_video("vid_000001", [])
    bad_samples = _make_samples(1)
    bad_samples[0] = FingerprintSample(
        frame_index=0,
        pts_seconds=0.0,
        phash=0,
        blockhash=b"short",
    )
    with pytest.raises(PartitionStoreError):
        store.add_video("vid_000002", bad_samples)
