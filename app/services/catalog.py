import json
import os
import re
import struct
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core import config
from app.services.errors import DuplicateVideoError

MAGIC = b"VFIDX001"
VIDEO_ID_KEY_SIZE = 24

_HEADER = struct.Struct(">8sQQ")
_ID_ENTRY = struct.Struct(f">{VIDEO_ID_KEY_SIZE}sQ")
_SHA_ENTRY = struct.Struct(">32sQ")

_VIDEO_ID_PATTERN = re.compile(r"^vid_(\d+)$")


def _encode_video_id(video_id: str) -> bytes:
    encoded = video_id.encode("ascii")
    if len(encoded) > VIDEO_ID_KEY_SIZE:
        raise ValueError("video_id demasiado largo para el índice binario")
    return encoded.ljust(VIDEO_ID_KEY_SIZE, b"\0")


def _decode_video_id(raw: bytes) -> str:
    return raw.rstrip(b"\0").decode("ascii")


class CatalogStore:
    """Catálogo JSONL con índice binario de offsets por video_id y sha256."""

    def __init__(self, catalog_path: Path, index_path: Path):
        self.catalog_path = catalog_path
        self.index_path = index_path
        self._lock = threading.RLock()
        self._by_id: dict[str, int] = {}
        self._by_sha: dict[bytes, int] = {}
        self._reserved_numbers: set[int] = set()
        if self.catalog_path.exists():
            self._load_or_rebuild_index()
        else:
            self._by_id.clear()
            self._by_sha.clear()

    def _load_or_rebuild_index(self) -> None:
        if self.index_path.exists() and self._load_index():
            return
        self._rebuild_index()

    def _load_index(self) -> bool:
        try:
            data = self.index_path.read_bytes()
        except OSError:
            return False

        if len(data) < _HEADER.size:
            return False

        magic, id_count, sha_count = _HEADER.unpack_from(data, 0)
        if magic != MAGIC:
            return False

        expected_size = (
            _HEADER.size
            + id_count * _ID_ENTRY.size
            + sha_count * _SHA_ENTRY.size
        )
        if len(data) != expected_size:
            return False

        by_id: dict[str, int] = {}
        by_sha: dict[bytes, int] = {}
        offset = _HEADER.size

        for _ in range(id_count):
            raw_id, record_offset = _ID_ENTRY.unpack_from(data, offset)
            offset += _ID_ENTRY.size
            by_id[_decode_video_id(raw_id)] = record_offset

        for _ in range(sha_count):
            digest, record_offset = _SHA_ENTRY.unpack_from(data, offset)
            offset += _SHA_ENTRY.size
            by_sha[digest] = record_offset

        self._by_id = by_id
        self._by_sha = by_sha
        return True

    def _rebuild_index(self) -> None:
        by_id: dict[str, int] = {}
        by_sha: dict[bytes, int] = {}

        if self.catalog_path.exists():
            with open(self.catalog_path, "rb") as catalog_file:
                while True:
                    record_offset = catalog_file.tell()
                    line = catalog_file.readline()
                    if not line:
                        break
                    if not line.strip():
                        continue
                    record = json.loads(line.decode("utf-8"))
                    video_id = record.get("video_id")
                    sha256 = record.get("sha256")
                    if video_id:
                        by_id[str(video_id)] = record_offset
                    if sha256:
                        by_sha[bytes.fromhex(sha256)] = record_offset

        self._by_id = by_id
        self._by_sha = by_sha
        if self.catalog_path.exists():
            self._write_index_locked()

    def _write_index_locked(self) -> None:
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.index_path.with_name(
            f".{self.index_path.name}.{uuid.uuid4().hex}.tmp"
        )
        try:
            with open(tmp_path, "wb") as index_file:
                index_file.write(
                    _HEADER.pack(MAGIC, len(self._by_id), len(self._by_sha))
                )
                for video_id in sorted(self._by_id):
                    index_file.write(
                        _ID_ENTRY.pack(
                            _encode_video_id(video_id), self._by_id[video_id]
                        )
                    )
                for digest in sorted(self._by_sha):
                    index_file.write(
                        _SHA_ENTRY.pack(digest, self._by_sha[digest])
                    )
                index_file.flush()
                os.fsync(index_file.fileno())
            os.replace(tmp_path, self.index_path)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise

    def _read_record_at(self, offset: int) -> dict[str, Any] | None:
        try:
            with open(self.catalog_path, "rb") as catalog_file:
                catalog_file.seek(offset)
                line = catalog_file.readline()
        except OSError:
            return None
        if not line:
            return None
        try:
            return json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None

    def reset(self) -> None:
        """Vacía el catálogo y su índice, tanto en disco como en memoria."""
        with self._lock:
            self._by_id.clear()
            self._by_sha.clear()
            self._reserved_numbers.clear()
            self.catalog_path.unlink(missing_ok=True)
            self.index_path.unlink(missing_ok=True)

    def find_by_sha256(self, sha256: str) -> dict[str, Any] | None:
        with self._lock:
            try:
                digest = bytes.fromhex(sha256)
            except ValueError:
                return None
            offset = self._by_sha.get(digest)
            if offset is None:
                return None
            return self._read_record_at(offset)

    def get_by_id(self, video_id: str) -> dict[str, Any] | None:
        with self._lock:
            offset = self._by_id.get(video_id)
            if offset is None:
                return None
            return self._read_record_at(offset)

    def _next_number_locked(self) -> int:
        highest = max(self._reserved_numbers, default=0)
        for video_id in self._by_id:
            match = _VIDEO_ID_PATTERN.match(video_id)
            if match:
                highest = max(highest, int(match.group(1)))
        return highest + 1

    def reserve_video_id(self) -> str:
        with self._lock:
            number = self._next_number_locked()
            self._reserved_numbers.add(number)
            return f"vid_{number:06d}"

    def release_video_id(self, video_id: str) -> None:
        with self._lock:
            match = _VIDEO_ID_PATTERN.match(video_id)
            if match:
                self._reserved_numbers.discard(int(match.group(1)))

    def add_video(
        self,
        data: dict[str, Any],
        video_id: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            digest = bytes.fromhex(data["sha256"])
            existing_offset = self._by_sha.get(digest)
            if existing_offset is not None:
                existing = self._read_record_at(existing_offset)
                existing_id = existing["video_id"] if existing else "desconocido"
                raise DuplicateVideoError(existing_id, data["sha256"])

            if video_id is None:
                video_id = f"vid_{self._next_number_locked():06d}"
            else:
                match = _VIDEO_ID_PATTERN.match(video_id)
                if not match:
                    raise ValueError("video_id no válido para el catálogo")
                self._reserved_numbers.discard(int(match.group(1)))
                if video_id in self._by_id:
                    raise ValueError("video_id ya existe en el catálogo")
            now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            record: dict[str, Any] = {
                "video_id": video_id,
                "external_id": data.get("external_id"),
                "original_filename": data.get("original_filename"),
                "file_path": data.get("file_path"),
                "base64_path": data.get("base64_path"),
                "phash_path": data.get("phash_path"),
                "blockhash_path": data.get("blockhash_path"),
                "fingerprint_manifest_path": data.get(
                    "fingerprint_manifest_path"
                ),
                "fingerprint_profile": data.get("fingerprint_profile"),
                "fingerprint_partition_id": data.get(
                    "fingerprint_partition_id"
                ),
                "fingerprint_record_start": data.get(
                    "fingerprint_record_start"
                ),
                "file_size": data["file_size"],
                "sha256": data["sha256"],
                "container": data["container"],
                "codec": data["codec"],
                "duration_seconds": data["duration_seconds"],
                "width": data["width"],
                "height": data["height"],
                "original_fps": data["original_fps"],
                "fps_mode": data["fps_mode"],
                "status": "validated",
                "catalog_version": config.CATALOG_VERSION,
                "created_at": now,
                "updated_at": now,
            }

            self.catalog_path.parent.mkdir(parents=True, exist_ok=True)
            line = (
                json.dumps(record, ensure_ascii=False, separators=(",", ":"))
                + "\n"
            ).encode("utf-8")
            with open(self.catalog_path, "ab") as catalog_file:
                record_offset = catalog_file.tell()
                catalog_file.write(line)
                catalog_file.flush()
                os.fsync(catalog_file.fileno())

            self._by_id[video_id] = record_offset
            self._by_sha[digest] = record_offset
            self._write_index_locked()
            return record


catalog_store = CatalogStore(
    config.VIDEOS_DIR / config.CATALOG_FILENAME,
    config.VIDEOS_DIR / config.CATALOG_INDEX_FILENAME,
)
