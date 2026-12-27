import hashlib
import json
import os
import struct
import threading
import uuid
from collections.abc import Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import faiss
import numpy as np
from filelock import FileLock

from app.core import config
from app.services.base64_store import relative_path_for_catalog
from app.services.errors import IndexingError
from app.services.partitions import (
    BLOCKHASH_ENTRY_SIZE,
    HASH_KIND_BLOCKHASH,
    HASH_KIND_PHASH,
    PHASH_ENTRY_SIZE,
    PartitionStore,
    _HASHES_HEADER as PARTITION_HASHES_HEADER,
    _HASHES_MAGIC as PARTITION_HASHES_MAGIC,
    _META_HEADER as PARTITION_META_HEADER,
    _META_MAGIC as PARTITION_META_MAGIC,
    _META_RECORD as PARTITION_META_RECORD,
    get_partition_store,
)

_INDEX_THREAD_LOCK = threading.RLock()

_KIND_SPECS = {
    HASH_KIND_PHASH: {
        "name": "phash",
        "bits": config.PHASH_BITS,
        "entry_size": PHASH_ENTRY_SIZE,
        "index_filename": config.PHASH_INDEX_FILENAME,
        "idmap_filename": config.PHASH_IDMAP_FILENAME,
    },
    HASH_KIND_BLOCKHASH: {
        "name": "blockhash",
        "bits": config.BLOCKHASH_BITS,
        "entry_size": BLOCKHASH_ENTRY_SIZE,
        "index_filename": config.BLOCKHASH_INDEX_FILENAME,
        "idmap_filename": config.BLOCKHASH_IDMAP_FILENAME,
    },
}
_PARTITION_METADATA_DTYPE = np.dtype(
    [
        ("hash_id", ">u8"),
        ("video_key", ">u8"),
        ("timestamp_us", ">u8"),
        ("frame_number", ">u8"),
        ("flags", ">u4"),
    ]
)


@dataclass(frozen=True)
class SearchHit:
    faiss_id: int
    distance: int
    hash_id: int
    video_id: str
    timestamp_us: int
    frame_number: int
    flags: int


@dataclass(frozen=True)
class _SearchSnapshot:
    storage_key: str
    signature: tuple[tuple[str, int | None, int | None, int | None], ...]
    indexes: dict[int, faiss.IndexBinary]
    idmaps: dict[int, bytes]
    partition_metadata: dict[int, np.ndarray]
    reverse_videos: dict[int, str]


_SEARCH_SNAPSHOT: _SearchSnapshot | None = None


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _resolve_path(stored_path: str | Path) -> Path:
    path = Path(stored_path)
    if path.is_absolute():
        return path
    return config.BASE_DIR / path


def _manifest_path() -> Path:
    return config.INDEXES_DIR / config.INDEX_MANIFEST_FILENAME


def _index_path(kind: int) -> Path:
    return config.INDEXES_DIR / _KIND_SPECS[kind]["index_filename"]


def _idmap_path(kind: int) -> Path:
    return config.INDEXES_DIR / _KIND_SPECS[kind]["idmap_filename"]


def _search_cache_paths() -> list[Path]:
    paths = [
        _manifest_path(),
        config.INDEXES_DIR / config.PARTITION_INDEX_FILENAME,
        config.INDEXES_DIR / config.VIDEOS_INDEX_FILENAME,
    ]
    for kind in (HASH_KIND_PHASH, HASH_KIND_BLOCKHASH):
        paths.extend((_index_path(kind), _idmap_path(kind)))
    return paths


def _search_cache_signature(
) -> tuple[tuple[str, int | None, int | None, int | None], ...]:
    signature = []
    for path in _search_cache_paths():
        try:
            stat = path.stat()
        except FileNotFoundError:
            signature.append((str(path), None, None, None))
        else:
            signature.append(
                (
                    str(path),
                    stat.st_size,
                    stat.st_mtime_ns,
                    stat.st_ctime_ns,
                )
            )
    return tuple(signature)


def _storage_key() -> str:
    return str(config.INDEXES_DIR.resolve())


def _normalize_kind(kind: int | str) -> int:
    if kind in (HASH_KIND_PHASH, "phash", "pHash"):
        return HASH_KIND_PHASH
    if kind in (HASH_KIND_BLOCKHASH, "blockhash", "Blockhash"):
        return HASH_KIND_BLOCKHASH
    raise IndexingError(f"Tipo de huella no válido: {kind}")


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with open(tmp_path, "wb") as output_file:
            output_file.write(data)
            output_file.flush()
            os.fsync(output_file.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _write_temp_file(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    with open(tmp_path, "wb") as output_file:
        output_file.write(data)
        output_file.flush()
        os.fsync(output_file.fileno())
    return tmp_path


def _json_bytes(payload: dict[str, Any]) -> bytes:
    return (
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")


@contextmanager
def _locked():
    config.INDEXES_DIR.mkdir(parents=True, exist_ok=True)
    lock = FileLock(
        str(config.INDEXES_DIR / config.INDEX_LOCK_FILENAME), timeout=120
    )
    with _INDEX_THREAD_LOCK:
        with lock:
            yield


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _serialize_faiss(index: faiss.IndexBinary) -> bytes:
    return faiss.serialize_index_binary(index).tobytes()


def _deserialize_faiss(data: bytes) -> faiss.IndexBinary:
    if not data:
        raise IndexingError("Índice FAISS vacío")
    array = np.frombuffer(data, dtype=np.uint8)
    try:
        index = faiss.deserialize_index_binary(np.ascontiguousarray(array))
    except Exception as exc:
        raise IndexingError(f"Índice FAISS inválido: {exc}") from exc
    return index


def _pack_hash_ids(hash_ids: list[int]) -> bytes:
    if not hash_ids:
        return b""
    return np.asarray(hash_ids, dtype=">u8").tobytes()


def _unpack_hash_id(idmap_bytes: bytes, faiss_id: int) -> int:
    offset = faiss_id * 8
    if offset < 0 or offset + 8 > len(idmap_bytes):
        raise IndexingError("faiss_id fuera del idmap")
    return int.from_bytes(idmap_bytes[offset : offset + 8], "big")


def _entry_valid(manifest: dict[str, Any], kind: int) -> bool:
    spec = _KIND_SPECS[kind]
    entry = manifest.get(spec["name"])
    if not isinstance(entry, dict):
        return False
    try:
        entries = int(entry["entries"])
        bits = int(entry["bits"])
        index_path = _resolve_path(entry["path"])
        idmap_path = _resolve_path(entry["idmap_path"])
        index_sha = entry["index_sha256"]
        idmap_sha = entry["idmap_sha256"]
    except (KeyError, TypeError, ValueError):
        return False
    if entries < 0 or bits != spec["bits"]:
        return False
    if not index_path.is_file() or not idmap_path.is_file():
        return False
    index_data = index_path.read_bytes()
    idmap_data = idmap_path.read_bytes()
    if _sha256_bytes(index_data) != index_sha:
        return False
    if _sha256_bytes(idmap_data) != idmap_sha:
        return False
    return len(idmap_data) == entries * 8


def _manifest_valid(manifest: dict[str, Any] | None, expected_revision: int | None) -> bool:
    if not isinstance(manifest, dict):
        return False
    if manifest.get("schema_version") != config.INDEX_SCHEMA_VERSION:
        return False
    if manifest.get("index_type") != config.INDEX_TYPE:
        return False
    if not isinstance(manifest.get("partitions_revision"), int):
        return False
    if (
        expected_revision is not None
        and manifest.get("partitions_revision") != expected_revision
    ):
        return False
    return all(
        _entry_valid(manifest, kind)
        for kind in (HASH_KIND_PHASH, HASH_KIND_BLOCKHASH)
    )


def _collect_partition_vectors_locked(
    partitions_manifest: dict[str, Any],
) -> dict[int, tuple[bytearray, list[int]]]:
    vectors: dict[int, bytearray] = {
        HASH_KIND_PHASH: bytearray(),
        HASH_KIND_BLOCKHASH: bytearray(),
    }
    hash_ids: dict[int, list[int]] = {
        HASH_KIND_PHASH: [],
        HASH_KIND_BLOCKHASH: [],
    }
    entries = sorted(
        partitions_manifest.get("partitions", []),
        key=lambda item: int(item["partition_id"]),
    )
    for entry in entries:
        partition_id = int(entry["partition_id"])
        record_count = int(entry["record_count"])
        for kind in (HASH_KIND_PHASH, HASH_KIND_BLOCKHASH):
            spec = _KIND_SPECS[kind]
            kind_info = entry[spec["name"]]
            hashes_path = _resolve_path(kind_info["hashes_path"])
            if not hashes_path.is_file():
                raise IndexingError(
                    f"No existe la partición {spec['name']} {hashes_path}"
                )
            data = hashes_path.read_bytes()
            if len(data) < PARTITION_HASHES_HEADER.size:
                raise IndexingError("Partición sin cabecera válida")
            (
                magic,
                schema_version,
                hash_kind,
                entry_size,
                reserved,
                stored_pid,
                stored_count,
                _profile,
            ) = PARTITION_HASHES_HEADER.unpack_from(data, 0)
            if (
                magic != PARTITION_HASHES_MAGIC
                or schema_version != config.PARTITION_SCHEMA_VERSION
                or hash_kind != kind
                or entry_size != spec["entry_size"]
                or reserved != 0
                or stored_pid != partition_id
                or stored_count != record_count
            ):
                raise IndexingError("Cabecera de partición inválida")
            body = data[PARTITION_HASHES_HEADER.size :]
            expected_size = record_count * spec["entry_size"]
            if len(body) != expected_size:
                raise IndexingError("Tamaño de partición inválido")
            vectors[kind].extend(body)
            base_hash_id = partition_id << 32
            hash_ids[kind].extend(
                base_hash_id | local_index
                for local_index in range(record_count)
            )
    return {
        kind: (vectors[kind], hash_ids[kind])
        for kind in (HASH_KIND_PHASH, HASH_KIND_BLOCKHASH)
    }


def _build_faiss_index(
    kind: int, vectors_bytes: bytes
) -> tuple[faiss.IndexBinary, int]:
    spec = _KIND_SPECS[kind]
    entry_size = spec["entry_size"]
    if len(vectors_bytes) % entry_size != 0:
        raise IndexingError("Bloque de vectores con longitud inválida")
    count = len(vectors_bytes) // entry_size
    index = faiss.IndexBinaryFlat(spec["bits"])
    if count > 0:
        vectors = np.frombuffer(vectors_bytes, dtype=np.uint8).reshape(
            count, entry_size
        )
        index.add(np.ascontiguousarray(vectors))
    if index.ntotal != count:
        raise IndexingError("FAISS no indexó todos los vectores")
    return index, count


def _publish_indexes_locked(
    built: dict[int, tuple[faiss.IndexBinary, int, bytes, bytes]],
    partitions_manifest: dict[str, Any],
) -> dict[str, Any]:
    global _SEARCH_SNAPSHOT
    temp_files: list[tuple[Path, Path]] = []
    manifest_entries: dict[str, Any] = {}
    try:
        for kind in (HASH_KIND_PHASH, HASH_KIND_BLOCKHASH):
            spec = _KIND_SPECS[kind]
            index, entries, index_bytes, idmap_bytes = built[kind]
            index_path = _index_path(kind)
            idmap_path = _idmap_path(kind)
            temp_files.append((_write_temp_file(index_path, index_bytes), index_path))
            temp_files.append((_write_temp_file(idmap_path, idmap_bytes), idmap_path))
            manifest_entries[spec["name"]] = {
                "path": relative_path_for_catalog(index_path),
                "idmap_path": relative_path_for_catalog(idmap_path),
                "bits": spec["bits"],
                "entries": entries,
                "index_sha256": _sha256_bytes(index_bytes),
                "idmap_sha256": _sha256_bytes(idmap_bytes),
            }

        for tmp_path, final_path in temp_files:
            os.replace(tmp_path, final_path)

        manifest = {
            "schema_version": config.INDEX_SCHEMA_VERSION,
            "index_type": config.INDEX_TYPE,
            "faiss_version": config.FAISS_LIBRARY_VERSION,
            "partitions_revision": int(partitions_manifest["revision"]),
            "updated_at": _utc_now(),
            **manifest_entries,
        }
        _atomic_write_bytes(_manifest_path(), _json_bytes(manifest))
        _SEARCH_SNAPSHOT = _SearchSnapshot(
            storage_key=_storage_key(),
            signature=_search_cache_signature(),
            indexes={kind: item[0] for kind, item in built.items()},
            idmaps={kind: item[3] for kind, item in built.items()},
            partition_metadata=_load_partition_metadata(partitions_manifest),
            reverse_videos=_reverse_video_map(),
        )
        return manifest
    finally:
        for tmp_path, _ in temp_files:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)


def _rebuild_indexes_locked(
    partitions_manifest: dict[str, Any],
) -> dict[str, Any]:
    collected = _collect_partition_vectors_locked(partitions_manifest)
    built: dict[int, tuple[faiss.IndexBinary, int, bytes, bytes]] = {}
    expected_entries: int | None = None
    for kind in (HASH_KIND_PHASH, HASH_KIND_BLOCKHASH):
        vectors_bytes, hash_ids = collected[kind]
        index, entries = _build_faiss_index(kind, bytes(vectors_bytes))
        if len(hash_ids) != entries:
            raise IndexingError("Número de hash_id no coincide con vectores")
        idmap_bytes = _pack_hash_ids(hash_ids)
        if len(idmap_bytes) != entries * 8:
            raise IndexingError("Idmap con longitud inválida")
        if expected_entries is None:
            expected_entries = entries
        elif expected_entries != entries:
            raise IndexingError("phash y blockhash tienen distinto número de entradas")
        built[kind] = (index, entries, _serialize_faiss(index), idmap_bytes)
    return _publish_indexes_locked(built, partitions_manifest)


def rebuild_indexes(
    partition_store: PartitionStore | None = None,
) -> dict[str, Any]:
    store = partition_store or get_partition_store()
    with _locked():
        partitions_manifest = store.recover()
        return _rebuild_indexes_locked(partitions_manifest)


def _vectors_for_samples(
    samples: list[Any],
) -> dict[int, bytes]:
    phash = bytearray()
    blockhash = bytearray()
    for sample in samples:
        phash.extend(struct.pack(">Q", int(sample.phash)))
        blockhash_value = bytes(sample.blockhash)
        if len(blockhash_value) != BLOCKHASH_ENTRY_SIZE:
            raise IndexingError("Blockhash con longitud inválida")
        blockhash.extend(blockhash_value)
    return {
        HASH_KIND_PHASH: bytes(phash),
        HASH_KIND_BLOCKHASH: bytes(blockhash),
    }


def update_indexes_after_append(
    partition_store: PartitionStore,
    partition_info: dict[str, Any],
    samples: list[Any],
) -> dict[str, Any]:
    """Append incremental de las nuevas huellas; si no es posible, reconstruye."""
    with _locked():
        partitions_manifest = partition_store.recover()
        current_revision = int(partitions_manifest["revision"])
        manifest = _read_json(_manifest_path())
        if not (
            _manifest_valid(manifest, current_revision - 1)
            and manifest is not None
        ):
            return _rebuild_indexes_locked(partitions_manifest)

        try:
            partition_id = int(partition_info["partition_id"])
            start_index = int(partition_info["start_index"])
            expected_count = int(partition_info["count"])
            if expected_count != len(samples):
                raise IndexingError("Muestras no coinciden con partición")
            base_hash_id = partition_id << 32
            new_ids = [
                base_hash_id | (start_index + index)
                for index in range(expected_count)
            ]
            new_vectors = _vectors_for_samples(samples)
            built: dict[int, tuple[faiss.IndexBinary, int, bytes, bytes]] = {}
            for kind in (HASH_KIND_PHASH, HASH_KIND_BLOCKHASH):
                spec = _KIND_SPECS[kind]
                entry = manifest[spec["name"]]
                old_entries = int(entry["entries"])
                old_index_bytes = _resolve_path(entry["path"]).read_bytes()
                old_idmap_bytes = _resolve_path(entry["idmap_path"]).read_bytes()
                if len(old_idmap_bytes) != old_entries * 8:
                    raise IndexingError("Idmap inconsistente")
                index = _deserialize_faiss(old_index_bytes)
                if index.ntotal != old_entries:
                    raise IndexingError("Índice inconsistente")
                vector_bytes = new_vectors[kind]
                if vector_bytes:
                    vectors = np.frombuffer(
                        vector_bytes, dtype=np.uint8
                    ).reshape(expected_count, spec["entry_size"])
                    index.add(np.ascontiguousarray(vectors))
                new_entries = old_entries + expected_count
                if index.ntotal != new_entries:
                    raise IndexingError("FAISS no añadió todos los vectores")
                new_idmap_bytes = old_idmap_bytes + _pack_hash_ids(new_ids)
                if len(new_idmap_bytes) != new_entries * 8:
                    raise IndexingError("Idmap inconsistente tras append")
                built[kind] = (
                    index,
                    new_entries,
                    _serialize_faiss(index),
                    new_idmap_bytes,
                )
            return _publish_indexes_locked(built, partitions_manifest)
        except IndexingError:
            return _rebuild_indexes_locked(partitions_manifest)


def _ensure_indexes_current_locked(
    partition_store: PartitionStore,
    partitions_manifest: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if partitions_manifest is None:
        partitions_manifest = partition_store.recover()
    current_revision = int(partitions_manifest["revision"])
    manifest = _read_json(_manifest_path())
    if _manifest_valid(manifest, current_revision) and manifest is not None:
        return manifest, partitions_manifest
    manifest = _rebuild_indexes_locked(partitions_manifest)
    return manifest, partitions_manifest


def _query_vector(kind: int, query_hash: int | bytes) -> np.ndarray:
    spec = _KIND_SPECS[kind]
    if kind == HASH_KIND_PHASH:
        if isinstance(query_hash, int):
            if query_hash < 0 or query_hash >= (1 << 64):
                raise IndexingError("pHash fuera de rango")
            data = struct.pack(">Q", query_hash)
        elif isinstance(query_hash, (bytes, bytearray)):
            data = bytes(query_hash)
        else:
            raise IndexingError("pHash debe ser int o bytes")
        if len(data) != 8:
            raise IndexingError("pHash debe tener 8 bytes")
    else:
        if not isinstance(query_hash, (bytes, bytearray)):
            raise IndexingError("Blockhash debe ser bytes")
        data = bytes(query_hash)
        if len(data) != 32:
            raise IndexingError("Blockhash debe tener 32 bytes")
    return np.frombuffer(data, dtype=np.uint8).reshape(1, spec["entry_size"]).copy()


def _load_partition_metadata(
    partitions_manifest: dict[str, Any],
) -> dict[int, np.ndarray]:
    metadata: dict[int, np.ndarray] = {}
    for entry in partitions_manifest.get("partitions", []):
        partition_id = int(entry["partition_id"])
        record_count = int(entry["record_count"])
        metadata_path = _resolve_path(
            entry["phash"]["metadata_path"]
        )
        if not metadata_path.is_file():
            raise IndexingError("Metadata de partición no encontrada")
        data = metadata_path.read_bytes()
        if len(data) < PARTITION_META_HEADER.size:
            raise IndexingError("Metadata de partición inválida")
        (
            magic,
            schema_version,
            hash_kind,
            record_size,
            reserved,
            stored_pid,
            stored_count,
        ) = PARTITION_META_HEADER.unpack_from(data, 0)
        if (
            magic != PARTITION_META_MAGIC
            or schema_version != config.PARTITION_SCHEMA_VERSION
            or hash_kind != HASH_KIND_PHASH
            or record_size != PARTITION_META_RECORD.size
            or record_size != _PARTITION_METADATA_DTYPE.itemsize
            or reserved != 0
            or stored_pid != partition_id
            or stored_count != record_count
            or len(data)
            != PARTITION_META_HEADER.size
            + record_count * PARTITION_META_RECORD.size
        ):
            raise IndexingError("Metadata de partición inválida")
        records = np.frombuffer(
            data,
            dtype=_PARTITION_METADATA_DTYPE,
            count=record_count,
            offset=PARTITION_META_HEADER.size,
        )
        expected_hash_ids = (
            (partition_id << 32) | np.arange(record_count, dtype=np.uint64)
        )
        if not np.array_equal(records["hash_id"], expected_hash_ids):
            raise IndexingError("hash_id no coincide con metadata")
        metadata[partition_id] = records
    return metadata


def _metadata_for_hash_id(
    snapshot: _SearchSnapshot,
    hash_id: int,
) -> tuple[int, int, int, int]:
    partition_id = hash_id >> 32
    local_index = hash_id & 0xFFFFFFFF
    records = snapshot.partition_metadata.get(partition_id)
    if records is None:
        raise IndexingError(f"No existe la partición {partition_id}")
    if local_index >= len(records):
        raise IndexingError("hash_id fuera de la partición")
    record = records[local_index]
    if int(record["hash_id"]) != hash_id:
        raise IndexingError("hash_id no coincide con metadata")
    return (
        int(record["video_key"]),
        int(record["timestamp_us"]),
        int(record["frame_number"]),
        int(record["flags"]),
    )


def _reverse_video_map() -> dict[int, str]:
    videos_index = _read_json(
        config.INDEXES_DIR / config.VIDEOS_INDEX_FILENAME
    )
    reverse: dict[int, str] = {}
    if not videos_index or not isinstance(videos_index.get("videos"), dict):
        return reverse
    for video_id, info in videos_index["videos"].items():
        if isinstance(info, dict) and "video_key" in info:
            try:
                reverse[int(info["video_key"])] = str(video_id)
            except (TypeError, ValueError):
                continue
    return reverse


def _search_snapshot_locked(
    partition_store: PartitionStore,
) -> _SearchSnapshot:
    global _SEARCH_SNAPSHOT
    storage_key = _storage_key()
    signature = _search_cache_signature()
    if (
        _SEARCH_SNAPSHOT is not None
        and _SEARCH_SNAPSHOT.storage_key == storage_key
        and _SEARCH_SNAPSHOT.signature == signature
    ):
        return _SEARCH_SNAPSHOT

    partitions_manifest = partition_store.recover()
    manifest, partitions_manifest = _ensure_indexes_current_locked(
        partition_store, partitions_manifest
    )
    indexes: dict[int, faiss.IndexBinary] = {}
    idmaps: dict[int, bytes] = {}
    for kind in (HASH_KIND_PHASH, HASH_KIND_BLOCKHASH):
        spec = _KIND_SPECS[kind]
        entry = manifest[spec["name"]]
        entries = int(entry["entries"])
        index = _deserialize_faiss(_resolve_path(entry["path"]).read_bytes())
        if index.ntotal != entries or index.d != spec["bits"]:
            raise IndexingError("Índice FAISS inconsistente")
        idmap_bytes = _resolve_path(entry["idmap_path"]).read_bytes()
        if len(idmap_bytes) != entries * 8:
            raise IndexingError("Idmap inconsistente")
        indexes[kind] = index
        idmaps[kind] = idmap_bytes

    _SEARCH_SNAPSHOT = _SearchSnapshot(
        storage_key=storage_key,
        signature=_search_cache_signature(),
        indexes=indexes,
        idmaps=idmaps,
        partition_metadata=_load_partition_metadata(partitions_manifest),
        reverse_videos=_reverse_video_map(),
    )
    return _SEARCH_SNAPSHOT


def search_similar(
    kind: int | str,
    query_hash: int | bytes,
    k: int = config.SEARCH_DEFAULT_K,
    max_distance: int | None = None,
    partition_store: PartitionStore | None = None,
) -> list[SearchHit]:
    return search_similar_many(
        kind,
        [query_hash],
        k=k,
        max_distance=max_distance,
        partition_store=partition_store,
    )[0]


def search_similar_many(
    kind: int | str,
    query_hashes: Sequence[int | bytes],
    k: int = config.SEARCH_DEFAULT_K,
    max_distance: int | None = None,
    partition_store: PartitionStore | None = None,
) -> list[list[SearchHit]]:
    normalized_kind = _normalize_kind(kind)
    if int(k) <= 0:
        raise IndexingError("k debe ser mayor que 0")
    if max_distance is not None and int(max_distance) < 0:
        raise IndexingError("max_distance debe ser >= 0")
    if not query_hashes:
        return []
    query_vectors = np.concatenate(
        [_query_vector(normalized_kind, query_hash) for query_hash in query_hashes],
        axis=0,
    )
    spec = _KIND_SPECS[normalized_kind]
    store = partition_store or get_partition_store()

    with _locked():
        snapshot = _search_snapshot_locked(store)
        index = snapshot.indexes[normalized_kind]
        idmap_bytes = snapshot.idmaps[normalized_kind]
        entries = index.ntotal
        if entries == 0:
            return [[] for _ in query_hashes]
        if index.ntotal != entries or index.d != spec["bits"]:
            raise IndexingError("Índice FAISS inconsistente")
        if len(idmap_bytes) != entries * 8:
            raise IndexingError("Idmap inconsistente")
        k_effective = min(int(k), entries)
        distances, ids = index.search(query_vectors, k_effective)
        results: list[list[SearchHit]] = []
        for row_ids, row_distances in zip(ids, distances):
            hits: list[SearchHit] = []
            for faiss_id_raw, distance_raw in zip(row_ids, row_distances):
                faiss_id = int(faiss_id_raw)
                if faiss_id < 0:
                    continue
                distance = int(distance_raw)
                if max_distance is not None and distance > int(max_distance):
                    continue
                hash_id = _unpack_hash_id(idmap_bytes, faiss_id)
                (
                    video_key,
                    timestamp_us,
                    frame_number,
                    flags,
                ) = _metadata_for_hash_id(snapshot, hash_id)
                video_id = snapshot.reverse_videos.get(video_key)
                if video_id is None:
                    if video_key < (1 << 63):
                        video_id = f"vid_{video_key:06d}"
                    else:
                        video_id = f"key_{video_key:016x}"
                hits.append(
                    SearchHit(
                        faiss_id=faiss_id,
                        distance=distance,
                        hash_id=hash_id,
                        video_id=video_id,
                        timestamp_us=timestamp_us,
                        frame_number=frame_number,
                        flags=flags,
                    )
                )
            results.append(hits)
        return results