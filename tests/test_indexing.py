import hashlib
import json
import struct

import faiss
import pytest

from app.core import config
from app.services.errors import IndexingError
from app.services.fingerprints import FingerprintSample
from app.services.indexing import (
    HASH_KIND_BLOCKHASH,
    HASH_KIND_PHASH,
    rebuild_indexes,
    search_similar,
    search_similar_many,
    update_indexes_after_append,
)
from app.services.partitions import PartitionStore


def _samples(
    phashes: list[int],
    blockhashes: list[bytes],
    pts: list[float] | None = None,
) -> list[FingerprintSample]:
    if pts is None:
        pts = [float(i) for i in range(len(phashes))]
    return [
        FingerprintSample(
            frame_index=index,
            pts_seconds=pts[index],
            phash=phashes[index],
            blockhash=blockhashes[index],
        )
        for index in range(len(phashes))
    ]


@pytest.fixture
def store(isolated_storage):
    return PartitionStore()


def test_rebuild_indexes_and_search(isolated_storage, store):
    samples1 = _samples(
        [0x0000000000000000, 0x0F0F0F0F0F0F0F0F],
        [bytes(32), bytes([1]) * 32],
        [0.0, 1.0],
    )
    samples2 = _samples(
        [0xFFFF0000FFFF0000],
        [bytes([0xFF]) * 32],
        [0.5],
    )
    store.add_video("vid_000001", samples1)
    store.add_video("vid_000002", samples2)

    manifest = rebuild_indexes(store)
    assert manifest["schema_version"] == config.INDEX_SCHEMA_VERSION
    assert manifest["index_type"] == "IndexBinaryFlat"
    assert manifest["faiss_version"] == config.FAISS_LIBRARY_VERSION
    assert manifest["partitions_revision"] == store.recover()["revision"]
    assert manifest["phash"]["bits"] == 64
    assert manifest["phash"]["entries"] == 3
    assert manifest["blockhash"]["bits"] == 256
    assert manifest["blockhash"]["entries"] == 3

    phash_index = isolated_storage["indexes"] / "phash.index"
    blockhash_index = isolated_storage["indexes"] / "blockhash.index"
    phash_idmap = isolated_storage["indexes"] / "phash.idmap.bin"
    blockhash_idmap = isolated_storage["indexes"] / "blockhash.idmap.bin"
    for path in (
        phash_index,
        blockhash_index,
        phash_idmap,
        blockhash_idmap,
        isolated_storage["indexes"] / "index_manifest.json",
    ):
        assert path.is_file()

    assert manifest["phash"]["index_sha256"] == hashlib.sha256(
        phash_index.read_bytes()
    ).hexdigest()
    assert manifest["blockhash"]["index_sha256"] == hashlib.sha256(
        blockhash_index.read_bytes()
    ).hexdigest()
    expected_ids = [1 << 32, (1 << 32) | 1, (1 << 32) | 2]
    assert [
        int.from_bytes(phash_idmap.read_bytes()[i : i + 8], "big")
        for i in range(0, len(phash_idmap.read_bytes()), 8)
    ] == expected_ids
    assert [
        int.from_bytes(blockhash_idmap.read_bytes()[i : i + 8], "big")
        for i in range(0, len(blockhash_idmap.read_bytes()), 8)
    ] == expected_ids
    loaded = faiss.read_index_binary(str(phash_index))
    assert loaded.ntotal == 3
    assert loaded.d == 64

    hits = search_similar(HASH_KIND_PHASH, 0xFFFF0000FFFF0000, partition_store=store)
    assert len(hits) == 3
    top = hits[0]
    assert top.faiss_id == 2
    assert top.distance == 0
    assert top.hash_id == (1 << 32) | 2
    assert top.video_id == "vid_000002"
    assert top.timestamp_us == 500_000
    assert top.frame_number == 0
    assert top.flags == 1

    query = 0x0000000000000007
    hits = search_similar("phash", query, k=1, partition_store=store)
    assert len(hits) == 1
    assert hits[0].hash_id == 1 << 32
    assert hits[0].distance == 3
    assert hits[0].video_id == "vid_000001"
    assert hits[0].timestamp_us == 0

    assert (
        search_similar(
            "phash", query, max_distance=2, partition_store=store
        )
        == []
    )
    filtered = search_similar(
        "phash", query, max_distance=3, partition_store=store
    )
    assert len(filtered) >= 1
    assert filtered[0].distance == 3

    block_query = bytes([1]) * 31 + bytes([3])
    block_hits = search_similar(
        "blockhash", block_query, k=1, partition_store=store
    )
    assert block_hits[0].hash_id == (1 << 32) | 1
    assert block_hits[0].distance == 1
    assert block_hits[0].video_id == "vid_000001"
    assert block_hits[0].timestamp_us == 1_000_000


def test_search_reuses_loaded_indexes_without_recovery(
    isolated_storage, store, monkeypatch
):
    samples = _samples([0x1234], [bytes([0x12]) * 32])
    store.add_video("vid_000001", samples)

    recover_calls = 0
    original_recover = store.recover

    def count_recover_calls():
        nonlocal recover_calls
        recover_calls += 1
        return original_recover()

    monkeypatch.setattr(store, "recover", count_recover_calls)
    rebuild_indexes(store)

    for _ in range(2):
        hits = search_similar(
            "phash", 0x1234, partition_store=store
        )
        assert hits[0].video_id == "vid_000001"

    assert recover_calls == 1


def test_search_many_matches_individual_search_results(isolated_storage, store):
    samples = _samples(
        [0x1234, 0x4321],
        [bytes([0x12]) * 32, bytes([0x21]) * 32],
    )
    store.add_video("vid_000001", samples)

    queries = [0x1234, 0x1235, 0x4321]
    batch_results = search_similar_many(
        "phash", queries, k=2, partition_store=store
    )
    individual_results = [
        search_similar("phash", query, k=2, partition_store=store)
        for query in queries
    ]

    assert batch_results == individual_results


def test_search_rebuilds_missing_and_stale_indexes(isolated_storage, store):
    samples1 = _samples([0x1111111111111111], [bytes([0x10]) * 32], [0.0])
    store.add_video("vid_000001", samples1)

    hits = search_similar(
        "phash", 0x1111111111111111, partition_store=store
    )
    assert hits[0].video_id == "vid_000001"
    assert hits[0].distance == 0
    assert (isolated_storage["indexes"] / "phash.index").is_file()

    (isolated_storage["indexes"] / "phash.index").unlink()
    hits = search_similar(
        "phash", 0x1111111111111111, partition_store=store
    )
    assert hits[0].distance == 0
    assert (isolated_storage["indexes"] / "phash.index").is_file()

    samples2 = _samples([0x2222222222222222], [bytes([0x20]) * 32], [0.0])
    store.add_video("vid_000002", samples2)
    manifest_before = json.loads(
        (isolated_storage["indexes"] / "index_manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert manifest_before["partitions_revision"] != store.recover()["revision"]

    hits = search_similar(
        "phash", 0x2222222222222222, partition_store=store
    )
    assert hits[0].video_id == "vid_000002"
    assert hits[0].distance == 0
    manifest_after = json.loads(
        (isolated_storage["indexes"] / "index_manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert manifest_after["partitions_revision"] == store.recover()["revision"]
    assert manifest_after["phash"]["entries"] == 2


def test_update_indexes_after_append_incremental_and_fallback(
    isolated_storage, store
):
    samples1 = _samples(
        [0x1, 0x2], [bytes([1]) * 32, bytes([2]) * 32], [0.0, 1.0]
    )
    store.add_video("vid_000001", samples1)
    rebuild_indexes(store)

    samples2 = _samples([0x3, 0x4], [bytes([3]) * 32, bytes([4]) * 32], [0.0, 2.5])
    info2 = store.add_video("vid_000002", samples2)
    manifest = update_indexes_after_append(store, info2, samples2)
    assert manifest["phash"]["entries"] == 4
    assert manifest["blockhash"]["entries"] == 4
    assert manifest["partitions_revision"] == store.recover()["revision"]
    hits = search_similar("phash", 0x4, max_distance=0, partition_store=store)
    assert hits[0].video_id == "vid_000002"
    assert hits[0].timestamp_us == 2_500_000

    samples3 = _samples([0x5], [bytes([5]) * 32], [0.0])
    info3 = store.add_video("vid_000003", samples3)
    (isolated_storage["indexes"] / "index_manifest.json").unlink()
    manifest = update_indexes_after_append(store, info3, samples3)
    assert manifest["phash"]["entries"] == 5
    hits = search_similar("blockhash", bytes([5]) * 32, k=1, partition_store=store)
    assert hits[0].video_id == "vid_000003"
    assert hits[0].distance == 0


def test_search_empty_indexes(isolated_storage, store):
    hits = search_similar(
        "phash", 0, partition_store=store
    )
    assert hits == []
    assert (isolated_storage["indexes"] / "phash.index").is_file()
    assert (isolated_storage["indexes"] / "blockhash.index").is_file()
    manifest = json.loads(
        (isolated_storage["indexes"] / "index_manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert manifest["phash"]["entries"] == 0
    assert manifest["blockhash"]["entries"] == 0


def test_invalid_search_inputs(isolated_storage, store):
    rebuild_indexes(store)
    with pytest.raises(IndexingError):
        search_similar("otro", 0, partition_store=store)
    with pytest.raises(IndexingError):
        search_similar("phash", b"123", partition_store=store)
    with pytest.raises(IndexingError):
        search_similar("blockhash", 0, partition_store=store)
    with pytest.raises(IndexingError):
        search_similar("phash", 0, k=0, partition_store=store)
    with pytest.raises(IndexingError):
        search_similar("phash", 0, max_distance=-1, partition_store=store)
