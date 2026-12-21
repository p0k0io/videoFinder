import hashlib
import json
import os
import re
import struct
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from filelock import FileLock

from app.core import config
from app.services.base64_store import relative_path_for_catalog
from app.services.errors import (
    PartitionStoreError,
    VideoAlreadyPersistedError,
)
from app.services.frames import validate_video_id

HASH_KIND_PHASH = 1
HASH_KIND_BLOCKHASH = 2
PHASH_ENTRY_SIZE = 8
BLOCKHASH_ENTRY_SIZE = 32
META_RECORD_SIZE = 36
META_FLAG_VALID = 0x00000001

_HASHES_MAGIC = b"VFPART01"
_META_MAGIC = b"VFMETA01"
_HASHES_HEADER = struct.Struct(">8sHHHHQQ48s")
_META_HEADER = struct.Struct(">8sHHHHQQ")
_META_RECORD = struct.Struct(">QQQQI")
_PHASH_VALUE = struct.Struct(">Q")

_KIND_INFO = {
    HASH_KIND_PHASH: ("phash", PHASH_ENTRY_SIZE),
    HASH_KIND_BLOCKHASH: ("blockhash", BLOCKHASH_ENTRY_SIZE),
}
_VIDEO_ID_PATTERN = re.compile(r"^vid_(\d+)$")


def video_key_for_id(video_id: str) -> int:
    validate_video_id(video_id)
    match = _VIDEO_ID_PATTERN.match(video_id)
    if match:
        return int(match.group(1))
    digest = hashlib.sha256(video_id.encode("utf-8")).digest()
    return (1 << 63) | (int.from_bytes(digest[:8], "big") & ((1 << 63) - 1))


def _fallback_video_id_for_key(video_key: int) -> str:
    if video_key < (1 << 63):
        return f"vid_{video_key:06d}"
    return f"key_{video_key:016x}"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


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


def _json_bytes(payload: dict[str, Any]) -> bytes:
    return (
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")


def _profile_bytes(profile: str) -> bytes:
    encoded = profile.encode("ascii")
    if len(encoded) > 48:
        raise PartitionStoreError("Perfil demasiado largo para cabecera")
    return encoded.ljust(48, b"\0")


def _unpack_profile(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("ascii")


class PartitionStore:
    """Almacén en particiones binarias con manifiestos, backups y recuperación."""

    def __init__(self):
        self.indexes_dir = config.INDEXES_DIR
        self.manifest_path = self.indexes_dir / config.PARTITION_INDEX_FILENAME
        self.videos_index_path = self.indexes_dir / config.VIDEOS_INDEX_FILENAME
        self.partition_dirs = {
            HASH_KIND_PHASH: config.PHASH_PARTITIONS_DIR,
            HASH_KIND_BLOCKHASH: config.BLOCKHASH_PARTITIONS_DIR,
        }
        self.backup_dirs = {
            HASH_KIND_PHASH: config.BACKUPS_PARTITIONS_PHASH_DIR,
            HASH_KIND_BLOCKHASH: config.BACKUPS_PARTITIONS_BLOCKHASH_DIR,
        }
        self.backup_indexes_dir = config.BACKUPS_PARTITIONS_INDEXES_DIR
        self._thread_lock = threading.RLock()
        self._ensure_dirs()
        self._file_lock = FileLock(
            str(self.indexes_dir / config.PARTITION_LOCK_FILENAME),
            timeout=120,
        )
        with self._locked():
            self._recover_locked()

    def _ensure_dirs(self) -> None:
        for directory in (
            self.indexes_dir,
            *self.partition_dirs.values(),
            *self.backup_dirs.values(),
            self.backup_indexes_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def _locked(self):
        self._ensure_dirs()
        with self._thread_lock:
            with self._file_lock:
                yield

    def _resolve_path(self, stored_path: str | Path) -> Path:
        path = Path(stored_path)
        if path.is_absolute():
            return path
        return config.BASE_DIR / path

    def _partition_base(self, partition_id: int) -> str:
        return f"partition_{partition_id:06d}"

    def _partition_file_paths(
        self, partition_id: int, kind: int
    ) -> tuple[Path, Path]:
        base = self._partition_base(partition_id)
        directory = self.partition_dirs[kind]
        return directory / f"{base}.hashes", directory / f"{base}.metadata"

    def _backup_path(
        self, partition_id: int, kind: int, extension: str, pending: bool = False
    ) -> Path:
        base = self._partition_base(partition_id)
        suffix = f"{base}.{extension}.pending" if pending else f"{base}.{extension}.bak"
        return self.backup_dirs[kind] / suffix

    def _backup_index_path(self, filename: str, pending: bool = False) -> Path:
        suffix = f"{filename}.pending" if pending else f"{filename}.bak"
        return self.backup_indexes_dir / suffix

    def _cleanup_temp_files_locked(self) -> None:
        directories = [
            self.indexes_dir,
            *self.partition_dirs.values(),
            *self.backup_dirs.values(),
            self.backup_indexes_dir,
        ]
        for directory in directories:
            if not directory.is_dir():
                continue
            for pattern in (".*.tmp", "*.tmp"):
                for path in directory.glob(pattern):
                    if path.is_file():
                        path.unlink(missing_ok=True)

    def _build_hashes_file_bytes(
        self,
        kind: int,
        partition_id: int,
        profile: str,
        old_body: bytes,
        new_records: bytes,
        new_count: int,
    ) -> bytes:
        _, entry_size = _KIND_INFO[kind]
        header = _HASHES_HEADER.pack(
            _HASHES_MAGIC,
            config.PARTITION_SCHEMA_VERSION,
            kind,
            entry_size,
            0,
            partition_id,
            new_count,
            _profile_bytes(profile),
        )
        return header + old_body + new_records

    def _build_metadata_file_bytes(
        self,
        kind: int,
        partition_id: int,
        old_body: bytes,
        new_records: bytes,
        new_count: int,
    ) -> bytes:
        header = _META_HEADER.pack(
            _META_MAGIC,
            config.PARTITION_SCHEMA_VERSION,
            kind,
            META_RECORD_SIZE,
            0,
            partition_id,
            new_count,
        )
        return header + old_body + new_records

    def _validate_hashes_bytes(
        self,
        data: bytes,
        kind: int,
        partition_id: int,
        expected_count: int,
    ) -> bool:
        _, entry_size = _KIND_INFO[kind]
        if len(data) < _HASHES_HEADER.size:
            return False
        (
            magic,
            schema_version,
            hash_kind,
            stored_entry_size,
            reserved,
            stored_partition_id,
            record_count,
            profile_raw,
        ) = _HASHES_HEADER.unpack_from(data, 0)
        if (
            magic != _HASHES_MAGIC
            or schema_version != config.PARTITION_SCHEMA_VERSION
            or hash_kind != kind
            or stored_entry_size != entry_size
            or reserved != 0
            or stored_partition_id != partition_id
            or record_count != expected_count
            or not _unpack_profile(profile_raw)
        ):
            return False
        return len(data) == _HASHES_HEADER.size + expected_count * entry_size

    def _validate_metadata_bytes(
        self,
        data: bytes,
        kind: int,
        partition_id: int,
        expected_count: int,
    ) -> bool:
        if len(data) < _META_HEADER.size:
            return False
        (
            magic,
            schema_version,
            hash_kind,
            record_size,
            reserved,
            stored_partition_id,
            record_count,
        ) = _META_HEADER.unpack_from(data, 0)
        if (
            magic != _META_MAGIC
            or schema_version != config.PARTITION_SCHEMA_VERSION
            or hash_kind != kind
            or record_size != META_RECORD_SIZE
            or reserved != 0
            or stored_partition_id != partition_id
            or record_count != expected_count
        ):
            return False
        return len(data) == _META_HEADER.size + expected_count * META_RECORD_SIZE

    def _partition_entry_valid(self, entry: dict[str, Any]) -> bool:
        try:
            partition_id = int(entry["partition_id"])
            record_count = int(entry["record_count"])
        except (KeyError, TypeError, ValueError):
            return False
        for kind in (HASH_KIND_PHASH, HASH_KIND_BLOCKHASH):
            kind_name, _ = _KIND_INFO[kind]
            info = entry.get(kind_name)
            if not isinstance(info, dict):
                return False
            try:
                hashes_path = self._resolve_path(info["hashes_path"])
                metadata_path = self._resolve_path(info["metadata_path"])
                hashes_sha = info["hashes_sha256"]
                metadata_sha = info["metadata_sha256"]
            except (KeyError, TypeError):
                return False
            if not hashes_path.is_file() or not metadata_path.is_file():
                return False
            hashes_data = hashes_path.read_bytes()
            metadata_data = metadata_path.read_bytes()
            if _sha256_bytes(hashes_data) != hashes_sha:
                return False
            if _sha256_bytes(metadata_data) != metadata_sha:
                return False
            if not self._validate_hashes_bytes(
                hashes_data, kind, partition_id, record_count
            ):
                return False
            if not self._validate_metadata_bytes(
                metadata_data, kind, partition_id, record_count
            ):
                return False
        return True

    def _load_existing_partition_bodies(
        self, entry: dict[str, Any]
    ) -> dict[int, tuple[bytes, bytes]]:
        partition_id = int(entry["partition_id"])
        record_count = int(entry["record_count"])
        result: dict[int, tuple[bytes, bytes]] = {}
        for kind in (HASH_KIND_PHASH, HASH_KIND_BLOCKHASH):
            kind_name, entry_size = _KIND_INFO[kind]
            info = entry[kind_name]
            hashes_data = self._resolve_path(info["hashes_path"]).read_bytes()
            metadata_data = self._resolve_path(info["metadata_path"]).read_bytes()
            if not self._validate_hashes_bytes(
                hashes_data, kind, partition_id, record_count
            ):
                raise PartitionStoreError("Partición inválida al leer hashes")
            if not self._validate_metadata_bytes(
                metadata_data, kind, partition_id, record_count
            ):
                raise PartitionStoreError("Partición inválida al leer metadata")
            expected_hashes_body = record_count * entry_size
            expected_metadata_body = record_count * META_RECORD_SIZE
            hashes_body = hashes_data[_HASHES_HEADER.size :]
            metadata_body = metadata_data[_META_HEADER.size :]
            if (
                len(hashes_body) != expected_hashes_body
                or len(metadata_body) != expected_metadata_body
            ):
                raise PartitionStoreError("Partición corrupta")
            result[kind] = (hashes_body, metadata_body)
        return result

    def _refresh_backup_if_needed(
        self, source: Path, backup: Path, expected_sha256: str
    ) -> None:
        if backup.is_file() and _sha256_bytes(backup.read_bytes()) == expected_sha256:
            return
        _atomic_write_bytes(backup, source.read_bytes())

    def _restore_file_from_backups(
        self,
        partition_id: int,
        kind: int,
        extension: str,
        target: Path,
        expected_sha256: str,
    ) -> None:
        if target.is_file() and _sha256_bytes(target.read_bytes()) == expected_sha256:
            return
        for candidate in (
            self._backup_path(partition_id, kind, extension, pending=True),
            self._backup_path(partition_id, kind, extension, pending=False),
        ):
            if not candidate.is_file():
                continue
            data = candidate.read_bytes()
            if _sha256_bytes(data) == expected_sha256:
                _atomic_write_bytes(target, data)
                return
        raise PartitionStoreError(
            f"No se pudo recuperar partition_{partition_id:06d}.{extension}"
        )

    def _restore_entry_locked(self, entry: dict[str, Any]) -> None:
        partition_id = int(entry["partition_id"])
        for kind in (HASH_KIND_PHASH, HASH_KIND_BLOCKHASH):
            kind_name, _ = _KIND_INFO[kind]
            info = entry[kind_name]
            hashes_path = self._resolve_path(info["hashes_path"])
            metadata_path = self._resolve_path(info["metadata_path"])
            self._restore_file_from_backups(
                partition_id,
                kind,
                "hashes",
                hashes_path,
                info["hashes_sha256"],
            )
            self._restore_file_from_backups(
                partition_id,
                kind,
                "metadata",
                metadata_path,
                info["metadata_sha256"],
            )
        if not self._partition_entry_valid(entry):
            raise PartitionStoreError(
                f"La partición {partition_id} no es válida tras recuperar backups"
            )
        self._refresh_entry_backups_locked(entry)

    def _refresh_entry_backups_locked(self, entry: dict[str, Any]) -> None:
        partition_id = int(entry["partition_id"])
        for kind in (HASH_KIND_PHASH, HASH_KIND_BLOCKHASH):
            kind_name, _ = _KIND_INFO[kind]
            info = entry[kind_name]
            self._refresh_backup_if_needed(
                self._resolve_path(info["hashes_path"]),
                self._backup_path(partition_id, kind, "hashes"),
                info["hashes_sha256"],
            )
            self._refresh_backup_if_needed(
                self._resolve_path(info["metadata_path"]),
                self._backup_path(partition_id, kind, "metadata"),
                info["metadata_sha256"],
            )
            for extension in ("hashes", "metadata"):
                pending = self._backup_path(
                    partition_id, kind, extension, pending=True
                )
                pending.unlink(missing_ok=True)

    def _read_json_file(self, path: Path) -> dict[str, Any] | None:
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) else None

    def _manifest_structurally_valid(self, manifest: dict[str, Any] | None) -> bool:
        if not isinstance(manifest, dict):
            return False
        if manifest.get("schema_version") != config.PARTITION_SCHEMA_VERSION:
            return False
        if not isinstance(manifest.get("revision"), int):
            return False
        partitions = manifest.get("partitions")
        if not isinstance(partitions, list):
            return False
        seen_ids: set[int] = set()
        for entry in partitions:
            if not isinstance(entry, dict):
                return False
            try:
                pid = int(entry["partition_id"])
                count = int(entry["record_count"])
            except (KeyError, TypeError, ValueError):
                return False
            if pid <= 0 or pid in seen_ids or count < 0:
                return False
            if entry.get("status") not in {"open", "sealed"}:
                return False
            seen_ids.add(pid)
        return True

    def _rebuild_manifest_from_files_locked(self) -> dict[str, Any]:
        discovered: dict[int, dict[int, tuple[Path, Path]]] = {}
        for kind in (HASH_KIND_PHASH, HASH_KIND_BLOCKHASH):
            directory = self.partition_dirs[kind]
            hashes_matches = sorted(directory.glob("partition_*.hashes"))
            for hashes_path in hashes_matches:
                name = hashes_path.name
                if not name.startswith("partition_"):
                    continue
                try:
                    pid = int(name[len("partition_") : -len(".hashes")])
                except ValueError:
                    continue
                metadata_path = hashes_path.with_suffix(".metadata")
                if metadata_path.is_file():
                    discovered.setdefault(pid, {})[kind] = (
                        hashes_path,
                        metadata_path,
                    )

        now = _utc_now()
        entries: list[dict[str, Any]] = []
        for pid in sorted(discovered):
            kinds = discovered[pid]
            if HASH_KIND_PHASH not in kinds or HASH_KIND_BLOCKHASH not in kinds:
                continue
            counted: dict[int, tuple[int, bytes, bytes, Path, Path]] = {}
            for kind in (HASH_KIND_PHASH, HASH_KIND_BLOCKHASH):
                hashes_path, metadata_path = kinds[kind]
                hashes_data = hashes_path.read_bytes()
                metadata_data = metadata_path.read_bytes()
                if len(hashes_data) < _HASHES_HEADER.size:
                    raise PartitionStoreError("Partición sin cabecera válida")
                (
                    magic,
                    schema_version,
                    hash_kind,
                    entry_size,
                    reserved,
                    stored_pid,
                    record_count,
                    profile_raw,
                ) = _HASHES_HEADER.unpack_from(hashes_data, 0)
                _, expected_entry_size = _KIND_INFO[kind]
                if (
                    magic != _HASHES_MAGIC
                    or schema_version != config.PARTITION_SCHEMA_VERSION
                    or hash_kind != kind
                    or reserved != 0
                    or stored_pid != pid
                    or entry_size != expected_entry_size
                ):
                    raise PartitionStoreError(
                        f"Particiones corruptas en partition_{pid:06d}"
                    )
                if not self._validate_hashes_bytes(
                    hashes_data, kind, pid, record_count
                ) or not self._validate_metadata_bytes(
                    metadata_data, kind, pid, record_count
                ):
                    raise PartitionStoreError(
                        f"Particiones corruptas en partition_{pid:06d}"
                    )
                counted[kind] = (
                    record_count,
                    hashes_data,
                    metadata_data,
                    hashes_path,
                    metadata_path,
                )
            phash_count = counted[HASH_KIND_PHASH][0]
            blockhash_count = counted[HASH_KIND_BLOCKHASH][0]
            if phash_count != blockhash_count:
                raise PartitionStoreError(
                    "phash y blockhash tienen distinto número de registros"
                )
            profile = _unpack_profile(
                _HASHES_HEADER.unpack_from(
                    counted[HASH_KIND_PHASH][1], 0
                )[7]
            )
            entry: dict[str, Any] = {
                "partition_id": pid,
                "status": "sealed",
                "record_count": phash_count,
                "fingerprint_profile": profile,
                "created_at": now,
                "updated_at": now,
                "sealed_at": now,
            }
            for kind in (HASH_KIND_PHASH, HASH_KIND_BLOCKHASH):
                kind_name, _ = _KIND_INFO[kind]
                _, hashes_data, metadata_data, hashes_path, metadata_path = (
                    counted[kind]
                )
                entry[kind_name] = {
                    "hashes_path": relative_path_for_catalog(hashes_path),
                    "metadata_path": relative_path_for_catalog(metadata_path),
                    "hashes_sha256": _sha256_bytes(hashes_data),
                    "metadata_sha256": _sha256_bytes(metadata_data),
                }
            entries.append(entry)

        return {
            "schema_version": config.PARTITION_SCHEMA_VERSION,
            "revision": 1,
            "updated_at": now,
            "active_partition_id": None,
            "partitions": entries,
        }

    def _write_manifest_locked(self, manifest: dict[str, Any]) -> None:
        data = _json_bytes(manifest)
        _atomic_write_bytes(self.manifest_path, data)
        _atomic_write_bytes(
            self._backup_index_path(config.PARTITION_INDEX_FILENAME), data
        )

    def _read_catalog_video_mapping(self) -> dict[int, str]:
        reverse: dict[int, str] = {}
        catalog_path = config.VIDEOS_DIR / config.CATALOG_FILENAME
        if not catalog_path.is_file():
            return reverse
        try:
            lines = catalog_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return reverse
        for line in lines:
            if not line.strip():
                continue
            try:
                record = json.loads(line)
                video_id = record["video_id"]
                reverse[video_key_for_id(video_id)] = video_id
            except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                continue
        return reverse

    def _read_metadata_records(
        self, entry: dict[str, Any], kind: int
    ) -> list[tuple[int, int, int, int, int]]:
        kind_name, _ = _KIND_INFO[kind]
        path = self._resolve_path(entry[kind_name]["metadata_path"])
        data = path.read_bytes()
        count = int(entry["record_count"])
        if not self._validate_metadata_bytes(
            data, kind, int(entry["partition_id"]), count
        ):
            raise PartitionStoreError("Metadata de partición inválida")
        records: list[tuple[int, int, int, int, int]] = []
        offset = _META_HEADER.size
        for _ in range(count):
            records.append(_META_RECORD.unpack_from(data, offset))
            offset += _META_RECORD.size
        return records

    def _rebuild_videos_index_locked(
        self, manifest: dict[str, Any]
    ) -> dict[str, Any]:
        reverse_map = self._read_catalog_video_mapping()
        videos: dict[str, Any] = {}
        entries = sorted(
            manifest.get("partitions", []),
            key=lambda item: int(item["partition_id"]),
        )
        for entry in entries:
            partition_id = int(entry["partition_id"])
            profile = entry.get(
                "fingerprint_profile", config.FINGERPRINT_PROFILE
            )
            for kind in (HASH_KIND_PHASH, HASH_KIND_BLOCKHASH):
                kind_name, _ = _KIND_INFO[kind]
                records = self._read_metadata_records(entry, kind)
                start = 0
                while start < len(records):
                    video_key = records[start][1]
                    end = start + 1
                    while end < len(records) and records[end][1] == video_key:
                        end += 1
                    video_id = reverse_map.get(
                        video_key, _fallback_video_id_for_key(video_key)
                    )
                    video_info = videos.setdefault(
                        video_id,
                        {
                            "video_key": video_key,
                            "fingerprint_profile": profile,
                            "phash": None,
                            "blockhash": None,
                        },
                    )
                    video_info[kind_name] = {
                        "partition_id": partition_id,
                        "start_index": start,
                        "count": end - start,
                    }
                    start = end
        return {
            "schema_version": config.PARTITION_SCHEMA_VERSION,
            "partitions_revision": manifest["revision"],
            "updated_at": _utc_now(),
            "videos": videos,
        }

    def _videos_index_valid(
        self, payload: dict[str, Any] | None, expected_revision: int
    ) -> bool:
        if not isinstance(payload, dict):
            return False
        if payload.get("schema_version") != config.PARTITION_SCHEMA_VERSION:
            return False
        if payload.get("partitions_revision") != expected_revision:
            return False
        return isinstance(payload.get("videos"), dict)

    def _write_videos_index_locked(self, payload: dict[str, Any]) -> None:
        data = _json_bytes(payload)
        _atomic_write_bytes(self.videos_index_path, data)
        _atomic_write_bytes(
            self._backup_index_path(config.VIDEOS_INDEX_FILENAME), data
        )

    def _recover_locked(self) -> dict[str, Any]:
        self._ensure_dirs()
        self._cleanup_temp_files_locked()

        manifest = self._read_json_file(self.manifest_path)
        if not self._manifest_structurally_valid(manifest):
            backup_manifest = self._read_json_file(
                self._backup_index_path(config.PARTITION_INDEX_FILENAME)
            )
            if self._manifest_structurally_valid(backup_manifest):
                manifest = backup_manifest
            else:
                manifest = self._rebuild_manifest_from_files_locked()
            _atomic_write_bytes(self.manifest_path, _json_bytes(manifest))
        assert manifest is not None

        for entry in manifest["partitions"]:
            if self._partition_entry_valid(entry):
                self._refresh_entry_backups_locked(entry)
            else:
                self._restore_entry_locked(entry)

        manifest_data = _json_bytes(manifest)
        _atomic_write_bytes(self.manifest_path, manifest_data)
        _atomic_write_bytes(
            self._backup_index_path(config.PARTITION_INDEX_FILENAME),
            manifest_data,
        )

        revision = int(manifest["revision"])
        videos_index = self._read_json_file(self.videos_index_path)
        if not self._videos_index_valid(videos_index, revision):
            backup_videos = self._read_json_file(
                self._backup_index_path(config.VIDEOS_INDEX_FILENAME)
            )
            if self._videos_index_valid(backup_videos, revision):
                videos_index = backup_videos
                _atomic_write_bytes(
                    self.videos_index_path, _json_bytes(videos_index)
                )
            else:
                videos_index = self._rebuild_videos_index_locked(manifest)
                self._write_videos_index_locked(videos_index)
        else:
            assert videos_index is not None
            backup_videos = self._read_json_file(
                self._backup_index_path(config.VIDEOS_INDEX_FILENAME)
            )
            if not self._videos_index_valid(backup_videos, revision):
                _atomic_write_bytes(
                    self._backup_index_path(config.VIDEOS_INDEX_FILENAME),
                    _json_bytes(videos_index),
                )
        return manifest

    def recover(self) -> dict[str, Any]:
        with self._locked():
            return self._recover_locked()

    def add_video(
        self,
        video_id: str,
        samples: list[Any],
        profile: str | None = None,
    ) -> dict[str, Any]:
        validate_video_id(video_id)
        if not samples:
            raise PartitionStoreError("No hay huellas para persistir")
        selected_profile = (profile or config.FINGERPRINT_PROFILE).strip().lower()
        if selected_profile != config.FINGERPRINT_PROFILE:
            raise PartitionStoreError(
                f"Perfil de huellas no soportado: {profile}"
            )
        video_key = video_key_for_id(video_id)
        max_records = int(config.PARTITION_MAX_RECORDS)

        with self._locked():
            manifest = self._recover_locked()
            videos_index = self._read_json_file(self.videos_index_path)
            if not self._videos_index_valid(
                videos_index, int(manifest["revision"])
            ):
                raise PartitionStoreError("Índice de vídeos inválido")
            assert videos_index is not None
            if (
                video_id in videos_index["videos"]
                or video_key in {
                    item.get("video_key")
                    for item in videos_index["videos"].values()
                }
            ):
                raise VideoAlreadyPersistedError(
                    f"El vídeo {video_id} ya está persistido en particiones"
                )

            entries: list[dict[str, Any]] = manifest["partitions"]
            open_entries = [
                entry for entry in entries if entry["status"] == "open"
            ]
            active = (
                max(open_entries, key=lambda item: int(item["partition_id"]))
                if open_entries
                else None
            )
            now = _utc_now()
            if (
                active is not None
                and int(active["record_count"]) + len(samples) > max_records
                and int(active["record_count"]) > 0
            ):
                active["status"] = "sealed"
                active["sealed_at"] = now
                active["updated_at"] = now
                active = None

            new_partition = False
            if active is None:
                partition_id = (
                    max((int(item["partition_id"]) for item in entries), default=0)
                    + 1
                )
                active = {
                    "partition_id": partition_id,
                    "status": "open",
                    "record_count": 0,
                    "fingerprint_profile": selected_profile,
                    "created_at": now,
                    "updated_at": now,
                    "sealed_at": None,
                    "phash": {},
                    "blockhash": {},
                }
                entries.append(active)
                new_partition = True
            else:
                partition_id = int(active["partition_id"])

            old_count = int(active["record_count"])
            if new_partition:
                existing_bodies: dict[int, tuple[bytes, bytes]] = {}
            else:
                try:
                    existing_bodies = self._load_existing_partition_bodies(
                        active
                    )
                except PartitionStoreError:
                    manifest = self._recover_locked()
                    active = next(
                        entry
                        for entry in manifest["partitions"]
                        if int(entry["partition_id"]) == partition_id
                    )
                    old_count = int(active["record_count"])
                    existing_bodies = self._load_existing_partition_bodies(
                        active
                    )

            new_phash_bytes = bytearray()
            new_blockhash_bytes = bytearray()
            new_metadata_bytes = bytearray()
            base_hash_id = partition_id << 32
            for index, sample in enumerate(samples):
                local_index = old_count + index
                if local_index >= (1 << 32):
                    raise PartitionStoreError(
                        "Demasiados registros en una partición"
                    )
                hash_id = base_hash_id | local_index
                timestamp_us = int(round(float(sample.pts_seconds) * 1_000_000))
                if timestamp_us < 0 or timestamp_us >= (1 << 64):
                    raise PartitionStoreError("Timestamp fuera de rango")
                frame_number = int(sample.frame_index)
                if frame_number < 0 or frame_number >= (1 << 64):
                    raise PartitionStoreError("frame_number fuera de rango")
                if int(sample.phash) < 0 or int(sample.phash) >= (1 << 64):
                    raise PartitionStoreError("pHash fuera de rango")
                blockhash_value = bytes(sample.blockhash)
                if len(blockhash_value) != BLOCKHASH_ENTRY_SIZE:
                    raise PartitionStoreError("Blockhash con longitud inválida")
                new_phash_bytes.extend(_PHASH_VALUE.pack(int(sample.phash)))
                new_blockhash_bytes.extend(blockhash_value)
                new_metadata_bytes.extend(
                    _META_RECORD.pack(
                        hash_id,
                        video_key,
                        timestamp_us,
                        frame_number,
                        META_FLAG_VALID,
                    )
                )

            new_count = old_count + len(samples)
            final_bytes: dict[int, tuple[bytes, bytes]] = {}
            for kind in (HASH_KIND_PHASH, HASH_KIND_BLOCKHASH):
                old_hashes_body = (
                    existing_bodies[kind][0] if kind in existing_bodies else b""
                )
                old_metadata_body = (
                    existing_bodies[kind][1] if kind in existing_bodies else b""
                )
                new_hashes_records = (
                    bytes(new_phash_bytes)
                    if kind == HASH_KIND_PHASH
                    else bytes(new_blockhash_bytes)
                )
                hashes_bytes = self._build_hashes_file_bytes(
                    kind,
                    partition_id,
                    selected_profile,
                    old_hashes_body,
                    new_hashes_records,
                    new_count,
                )
                metadata_bytes = self._build_metadata_file_bytes(
                    kind,
                    partition_id,
                    old_metadata_body,
                    bytes(new_metadata_bytes),
                    new_count,
                )
                final_bytes[kind] = (hashes_bytes, metadata_bytes)

            temp_files: list[tuple[int, str, Path, Path]] = []
            try:
                for kind in (HASH_KIND_PHASH, HASH_KIND_BLOCKHASH):
                    hashes_path, metadata_path = self._partition_file_paths(
                        partition_id, kind
                    )
                    for extension, target, content in (
                        ("hashes", hashes_path, final_bytes[kind][0]),
                        ("metadata", metadata_path, final_bytes[kind][1]),
                    ):
                        target.parent.mkdir(parents=True, exist_ok=True)
                        tmp_path = target.with_name(
                            f".{target.name}.{uuid.uuid4().hex}.tmp"
                        )
                        with open(tmp_path, "wb") as output_file:
                            output_file.write(content)
                            output_file.flush()
                            os.fsync(output_file.fileno())
                        temp_files.append((kind, extension, tmp_path, target))

                if not new_partition:
                    for kind in (HASH_KIND_PHASH, HASH_KIND_BLOCKHASH):
                        hashes_path, metadata_path = self._partition_file_paths(
                            partition_id, kind
                        )
                        _atomic_write_bytes(
                            self._backup_path(
                                partition_id, kind, "hashes", pending=True
                            ),
                            hashes_path.read_bytes(),
                        )
                        _atomic_write_bytes(
                            self._backup_path(
                                partition_id, kind, "metadata", pending=True
                            ),
                            metadata_path.read_bytes(),
                        )

                for _, _, tmp_path, target in temp_files:
                    os.replace(tmp_path, target)

                entry_info: dict[str, Any] = {}
                for kind in (HASH_KIND_PHASH, HASH_KIND_BLOCKHASH):
                    kind_name, _ = _KIND_INFO[kind]
                    hashes_path, metadata_path = self._partition_file_paths(
                        partition_id, kind
                    )
                    entry_info[kind_name] = {
                        "hashes_path": relative_path_for_catalog(hashes_path),
                        "metadata_path": relative_path_for_catalog(metadata_path),
                        "hashes_sha256": _sha256_bytes(final_bytes[kind][0]),
                        "metadata_sha256": _sha256_bytes(final_bytes[kind][1]),
                    }
                active.update(entry_info)
                active["record_count"] = new_count
                active["fingerprint_profile"] = selected_profile
                active["updated_at"] = now
                if new_count >= max_records:
                    active["status"] = "sealed"
                    active["sealed_at"] = now
                    manifest["active_partition_id"] = None
                else:
                    active["status"] = "open"
                    active["sealed_at"] = None
                    manifest["active_partition_id"] = partition_id
                manifest["revision"] = int(manifest["revision"]) + 1
                manifest["updated_at"] = now
                self._write_manifest_locked(manifest)

                videos_index["partitions_revision"] = manifest["revision"]
                videos_index["updated_at"] = now
                videos_index["videos"][video_id] = {
                    "video_key": video_key,
                    "fingerprint_profile": selected_profile,
                    "phash": {
                        "partition_id": partition_id,
                        "start_index": old_count,
                        "count": len(samples),
                    },
                    "blockhash": {
                        "partition_id": partition_id,
                        "start_index": old_count,
                        "count": len(samples),
                    },
                }
                self._write_videos_index_locked(videos_index)

                self._refresh_entry_backups_locked(active)
            finally:
                for _, _, tmp_path, _ in temp_files:
                    if tmp_path.exists():
                        tmp_path.unlink(missing_ok=True)

            return {
                "partition_id": partition_id,
                "start_index": old_count,
                "count": len(samples),
                "hash_id_start": base_hash_id | old_count,
            }

    def read_partition_metadata(
        self, kind: int, partition_id: int
    ) -> list[dict[str, Any]]:
        with self._locked():
            manifest = self._recover_locked()
            entries = {
                int(entry["partition_id"]): entry
                for entry in manifest["partitions"]
            }
            if partition_id not in entries:
                raise PartitionStoreError(
                    f"No existe la partición {partition_id}"
                )
            kind_name, _ = _KIND_INFO[kind]
            entry = entries[partition_id]
            records = self._read_metadata_records(entry, kind)
            hashes_path = self._resolve_path(entry[kind_name]["hashes_path"])
            hashes_data = hashes_path.read_bytes()
            offset = _HASHES_HEADER.size
            entry_size = _KIND_INFO[kind][1]
            result: list[dict[str, Any]] = []
            for (
                hash_id,
                video_key,
                timestamp_us,
                frame_number,
                flags,
            ) in records:
                raw_hash = hashes_data[offset : offset + entry_size]
                offset += entry_size
                if kind == HASH_KIND_PHASH:
                    hash_value: int | bytes = _PHASH_VALUE.unpack(raw_hash)[0]
                else:
                    hash_value = raw_hash
                result.append(
                    {
                        "hash_id": hash_id,
                        "video_id": video_key,
                        "timestamp_us": timestamp_us,
                        "frame_number": frame_number,
                        "flags": flags,
                        "hash": hash_value,
                    }
                )
            return result

    def rebuild_indexes(self) -> dict[str, Any]:
        with self._locked():
            manifest = self._recover_locked()
            videos_index = self._rebuild_videos_index_locked(manifest)
            self._write_videos_index_locked(videos_index)
            return videos_index


_partition_store: PartitionStore | None = None


def get_partition_store() -> PartitionStore:
    global _partition_store
    if _partition_store is None:
        _partition_store = PartitionStore()
    return _partition_store


def reset_partition_store() -> None:
    global _partition_store
    _partition_store = None
