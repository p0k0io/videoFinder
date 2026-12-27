import hashlib
import json
import os
import struct
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import cv2
import imagehash
import numpy as np
from PIL import Image

from app.core import config
from app.services.base64_store import relative_path_for_catalog
from app.services.errors import (
    FingerprintError,
    FingerprintsAlreadyExistError,
    InvalidFingerprintProfileError,
)
from app.services.frames import (
    frames_directory,
    read_frames_manifest,
    validate_video_id,
)

_FILE_MAGIC = b"VFFILE01"
_HASH_KIND_PHASH = 1
_HASH_KIND_BLOCKHASH = 2
_PROFILE_FIELD_SIZE = config.FINGERPRINT_PROFILE_FIELD_SIZE
_VERSION_FIELD_SIZE = config.FINGERPRINT_VERSION_FIELD_SIZE
_FILE_HEADER = struct.Struct(
    f">8sHHQ{_PROFILE_FIELD_SIZE}s{_VERSION_FIELD_SIZE}sI"
)
_PHASH_RECORD = struct.Struct(">IdQ")
_BLOCKHASH_RECORD = struct.Struct(">Id32s")
_BLOCKHASH_BYTES = config.BLOCKHASH_BITS // 8


@dataclass(frozen=True)
class FingerprintSample:
    frame_index: int
    pts_seconds: float
    phash: int
    blockhash: bytes
    orientation_hashes: tuple[tuple[int, bytes], ...] = ()

    @property
    def phash_hex(self) -> str:
        return f"{self.phash:016x}"

    @property
    def blockhash_hex(self) -> str:
        return self.blockhash.hex()


def phash_fingerprint_path(video_id: str) -> Path:
    validate_video_id(video_id)
    return config.PHASH_FINGERPRINTS_DIR / f"{video_id}.bin"


def blockhash_fingerprint_path(video_id: str) -> Path:
    validate_video_id(video_id)
    return config.BLOCKHASH_FINGERPRINTS_DIR / f"{video_id}.bin"


def fingerprint_manifest_path(video_id: str) -> Path:
    validate_video_id(video_id)
    return config.MANIFESTS_DIR / f"{video_id}.json"


def _pack_fixed(value: str, size: int, label: str) -> bytes:
    encoded = value.encode("ascii")
    if len(encoded) > size:
        raise FingerprintError(f"{label} demasiado largo para la cabecera")
    return encoded.ljust(size, b"\0")


def _unpack_fixed(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("ascii")


def _compute_phash(image: Image.Image) -> int:
    hash_obj = imagehash.phash(
        image,
        hash_size=config.PHASH_HASH_SIZE,
        highfreq_factor=config.PHASH_HIGHFREQ_FACTOR,
    )
    bits = hash_obj.hash.astype(np.uint8).flatten()
    packed = np.packbits(bits, bitorder="big").tobytes()
    if len(packed) != config.PHASH_BITS // 8:
        raise FingerprintError("pHash con longitud inesperada")
    return int.from_bytes(packed, "big")


def _compute_phash_orientations(image: Image.Image) -> tuple[int, ...]:
    thumbnail_size = config.PHASH_HASH_SIZE * config.PHASH_HIGHFREQ_FACTOR
    thumbnail = image.convert("L").resize(
        (thumbnail_size, thumbnail_size),
        imagehash.ANTIALIAS,
    )
    pixels = np.asarray(thumbnail, dtype=np.uint8)
    hashes: list[int] = []
    for mirrored in (False, True):
        base = np.fliplr(pixels) if mirrored else pixels
        for rotation in range(4):
            oriented = np.rot90(base, rotation)
            oriented_image = Image.fromarray(
                np.ascontiguousarray(oriented)
            )
            hashes.append(_compute_phash(oriented_image))
    return tuple(hashes)


def _compute_blockhash(image: Image.Image, hasher) -> bytes:
    rgb_array = np.asarray(image, dtype=np.uint8)
    bgr_array = cv2.cvtColor(rgb_array, cv2.COLOR_RGB2BGR)
    digest = hasher.compute(bgr_array)
    digest_bytes = bytes(digest.tobytes())
    if len(digest_bytes) != _BLOCKHASH_BYTES:
        raise FingerprintError("Blockhash con longitud inesperada")
    return digest_bytes


def _derive_blockhash_orientations(blockhash: bytes) -> tuple[bytes, ...]:
    if len(blockhash) != _BLOCKHASH_BYTES:
        raise FingerprintError("Blockhash con longitud inesperada")
    bits = np.unpackbits(
        np.frombuffer(blockhash, dtype=np.uint8), bitorder="little"
    ).reshape(16, 16)
    variants = []
    for mirrored in (bits, np.fliplr(bits)):
        for rotation in range(4):
            variants.append(
                np.packbits(
                    np.rot90(mirrored, rotation).reshape(-1),
                    bitorder="little",
                ).tobytes()
            )
    return tuple(variants)


def _edge_band_size(dark_edge: np.ndarray) -> int:
    count = 0
    for is_dark in dark_edge:
        if not is_dark:
            break
        count += 1
    minimum = max(2, int(round(len(dark_edge) * 0.03)))
    return count if count >= minimum else 0


def _crop_detected_bands(image: Image.Image) -> Image.Image:
    rgb = np.asarray(image.convert("RGB"), dtype=np.uint8)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    dark = gray <= 16
    dark_rows = np.mean(dark, axis=1) >= 0.98
    dark_columns = np.mean(dark, axis=0) >= 0.98

    top = _edge_band_size(dark_rows)
    bottom = _edge_band_size(dark_rows[::-1])
    left = _edge_band_size(dark_columns)
    right = _edge_band_size(dark_columns[::-1])

    height, width = gray.shape
    vertical_crop = top + bottom
    horizontal_crop = left + right
    if not (top and bottom and vertical_crop <= height * 0.45):
        top = bottom = 0
    if not (left and right and horizontal_crop <= width * 0.45):
        left = right = 0
    if not (top or bottom or left or right):
        return image
    return image.crop((left, top, width - right, height - bottom))


def _write_fingerprint_file(
    destination: Path,
    kind: int,
    samples: list[FingerprintSample],
    profile: str,
    algorithm_version: str,
) -> str:
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = destination.with_name(
        f".{destination.name}.{uuid.uuid4().hex}.tmp"
    )
    sha256 = hashlib.sha256()
    try:
        header = _FILE_HEADER.pack(
            _FILE_MAGIC,
            config.FINGERPRINT_SCHEMA_VERSION,
            kind,
            len(samples),
            _pack_fixed(profile, _PROFILE_FIELD_SIZE, "Perfil"),
            _pack_fixed(
                algorithm_version, _VERSION_FIELD_SIZE, "Versión algoritmo"
            ),
            0,
        )
        with open(tmp_path, "wb") as output_file:
            output_file.write(header)
            sha256.update(header)
            for sample in samples:
                if kind == _HASH_KIND_PHASH:
                    record = _PHASH_RECORD.pack(
                        sample.frame_index, sample.pts_seconds, sample.phash
                    )
                else:
                    record = _BLOCKHASH_RECORD.pack(
                        sample.frame_index,
                        sample.pts_seconds,
                        sample.blockhash,
                    )
                output_file.write(record)
                sha256.update(record)
            output_file.flush()
            os.fsync(output_file.fileno())
        os.replace(tmp_path, destination)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return sha256.hexdigest()


def _write_manifest(
    destination: Path,
    video_id: str,
    profile: str,
    samples: list[FingerprintSample],
    phash_sha256: str,
    blockhash_sha256: str,
    frames_manifest_sha256: str,
) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    manifest = {
        "video_id": video_id,
        "fingerprint_profile": profile,
        "fingerprint_schema_version": config.FINGERPRINT_SCHEMA_VERSION,
        "frame_count": len(samples),
        "phash_path": relative_path_for_catalog(
            phash_fingerprint_path(video_id)
        ),
        "phash_sha256": phash_sha256,
        "blockhash_path": relative_path_for_catalog(
            blockhash_fingerprint_path(video_id)
        ),
        "blockhash_sha256": blockhash_sha256,
        "frames_manifest_sha256": frames_manifest_sha256,
        "algorithms": {
            "phash": {
                "name": "imagehash.phash",
                "library": "imagehash",
                "library_version": config.PHASH_LIBRARY_VERSION,
                "version": config.PHASH_VERSION,
                "hash_size": config.PHASH_HASH_SIZE,
                "highfreq_factor": config.PHASH_HIGHFREQ_FACTOR,
                "bits": config.PHASH_BITS,
            },
            "blockhash": {
                "name": "cv2.img_hash.BlockMeanHash",
                "library": "opencv-contrib-python-headless",
                "library_version": config.BLOCKHASH_LIBRARY_VERSION,
                "runtime_version": cv2.__version__,
                "version": config.BLOCKHASH_VERSION,
                "mode": config.BLOCKHASH_MODE,
                "bits": config.BLOCKHASH_BITS,
            },
        },
        "created_at": now,
    }
    tmp_path = destination.with_name(
        f".{destination.name}.{uuid.uuid4().hex}.tmp"
    )
    try:
        with open(tmp_path, "w", encoding="utf-8") as output_file:
            json.dump(manifest, output_file, ensure_ascii=False, indent=2)
            output_file.write("\n")
            output_file.flush()
            os.fsync(output_file.fileno())
        os.replace(tmp_path, destination)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _compute_samples_from_frames(
    frame_samples: list[Any],
    *,
    include_orientations: bool = False,
) -> list[FingerprintSample]:
    if not frame_samples:
        raise FingerprintError("El manifiesto de fotogramas está vacío")
    hasher = cv2.img_hash.BlockMeanHash_create(config.BLOCKHASH_MODE)
    samples: list[FingerprintSample] = []
    for frame in frame_samples:
        if not frame.path.is_file():
            raise FingerprintError(f"Falta el fotograma {frame.filename}")
        try:
            with Image.open(frame.path) as image:
                rgb_image = image.convert("RGB")
                rgb_image = _crop_detected_bands(rgb_image)
                grayscale = np.asarray(rgb_image.convert("L"), dtype=np.uint8)
                if float(np.var(grayscale)) < config.FRAME_MIN_VARIANCE:
                    continue
                phash_value = _compute_phash(rgb_image)
                blockhash_value = _compute_blockhash(rgb_image, hasher)
                orientation_hashes: tuple[tuple[int, bytes], ...] = ()
                if include_orientations:
                    phash_orientations = _compute_phash_orientations(rgb_image)
                    if phash_orientations[0] != phash_value:
                        raise FingerprintError(
                            "pHash orientado no coincide con la huella base"
                        )
                    blockhash_orientations = _derive_blockhash_orientations(
                        blockhash_value
                    )
                    orientation_hashes = tuple(
                        zip(phash_orientations, blockhash_orientations)
                    )
        except FingerprintError:
            raise
        except Exception as exc:
            raise FingerprintError(
                f"No se pudo calcular la huella de {frame.filename}: {exc}"
            ) from exc
        samples.append(
            FingerprintSample(
                frame_index=frame.frame_index,
                pts_seconds=frame.pts_seconds,
                phash=phash_value,
                blockhash=blockhash_value,
                orientation_hashes=orientation_hashes,
            )
        )
    return samples


def compute_fingerprints_for_video(video_id: str) -> list[FingerprintSample]:
    """Calcula huellas en memoria desde los fotogramas, sin persistirlas."""
    validate_video_id(video_id)
    frames_manifest_file = (
        frames_directory(video_id) / config.FRAMES_MANIFEST_FILENAME
    )
    if not frames_manifest_file.is_file():
        raise FingerprintError(
            f"No existen fotogramas para el vídeo {video_id}"
        )
    try:
        frame_samples = read_frames_manifest(video_id)
    except Exception as exc:
        raise FingerprintError(
            f"No se pudo leer el manifiesto de fotogramas: {exc}"
        ) from exc
    samples = _compute_samples_from_frames(
        frame_samples, include_orientations=True
    )
    if not samples:
        raise FingerprintError(
            "No hay fotogramas con información suficiente para buscar"
        )
    return samples


def generate_fingerprints(
    video_id: str,
    profile: str | None = None,
) -> list[FingerprintSample]:
    """Calcula pHash y Blockhash por fotograma y persiste ambos por separado."""
    validate_video_id(video_id)
    selected_profile = (profile or config.FINGERPRINT_PROFILE).strip().lower()
    if selected_profile != config.FINGERPRINT_PROFILE:
        raise InvalidFingerprintProfileError(
            f"Perfil de huellas no soportado: {profile}"
        )

    phash_path = phash_fingerprint_path(video_id)
    blockhash_path = blockhash_fingerprint_path(video_id)
    manifest_path = fingerprint_manifest_path(video_id)
    if phash_path.exists() or blockhash_path.exists() or manifest_path.exists():
        raise FingerprintsAlreadyExistError(
            f"Ya existen huellas para el vídeo {video_id}"
        )

    frames_manifest_file = (
        frames_directory(video_id) / config.FRAMES_MANIFEST_FILENAME
    )
    if not frames_manifest_file.is_file():
        raise FingerprintError(
            f"No existen fotogramas para el vídeo {video_id}"
        )
    try:
        frames_manifest_bytes = frames_manifest_file.read_bytes()
        frame_samples = read_frames_manifest(video_id)
    except Exception as exc:
        raise FingerprintError(
            f"No se pudo leer el manifiesto de fotogramas: {exc}"
        ) from exc
    frames_manifest_sha256 = hashlib.sha256(frames_manifest_bytes).hexdigest()
    samples = _compute_samples_from_frames(frame_samples)
    if not samples:
        raise FingerprintError(
            "No hay fotogramas con información suficiente para indexar"
        )

    phash_sha256 = _write_fingerprint_file(
        phash_path,
        _HASH_KIND_PHASH,
        samples,
        selected_profile,
        config.PHASH_VERSION,
    )
    blockhash_sha256 = _write_fingerprint_file(
        blockhash_path,
        _HASH_KIND_BLOCKHASH,
        samples,
        selected_profile,
        config.BLOCKHASH_VERSION,
    )
    _write_manifest(
        manifest_path,
        video_id,
        selected_profile,
        samples,
        phash_sha256,
        blockhash_sha256,
        frames_manifest_sha256,
    )
    return samples


def _read_fingerprint_file(
    path: Path,
    expected_kind: int,
) -> list[tuple[int, float, int | bytes]]:
    if not path.is_file():
        raise FingerprintError(f"No existe el archivo de huellas: {path.name}")
    data = path.read_bytes()
    if len(data) < _FILE_HEADER.size:
        raise FingerprintError("Archivo de huellas inválido")
    (
        magic,
        schema_version,
        kind,
        frame_count,
        profile_raw,
        algorithm_version_raw,
        reserved,
    ) = _FILE_HEADER.unpack_from(data, 0)
    if magic != _FILE_MAGIC or reserved != 0:
        raise FingerprintError("Archivo de huellas inválido")
    if schema_version != config.FINGERPRINT_SCHEMA_VERSION:
        raise FingerprintError("Versión de esquema de huellas no soportada")
    if kind != expected_kind:
        raise FingerprintError("Tipo de huella inesperado")
    profile = _unpack_fixed(profile_raw)
    if profile != config.FINGERPRINT_PROFILE:
        raise FingerprintError(f"Perfil de huellas no soportado: {profile}")
    expected_version = (
        config.PHASH_VERSION
        if expected_kind == _HASH_KIND_PHASH
        else config.BLOCKHASH_VERSION
    )
    if _unpack_fixed(algorithm_version_raw) != expected_version:
        raise FingerprintError("Versión de algoritmo de huellas no soportada")

    record_struct = (
        _PHASH_RECORD
        if expected_kind == _HASH_KIND_PHASH
        else _BLOCKHASH_RECORD
    )
    expected_size = _FILE_HEADER.size + frame_count * record_struct.size
    if len(data) != expected_size:
        raise FingerprintError("Archivo de huellas inválido")

    records: list[tuple[int, float, int | bytes]] = []
    offset = _FILE_HEADER.size
    for _ in range(frame_count):
        frame_index, pts_seconds, hash_value = record_struct.unpack_from(
            data, offset
        )
        offset += record_struct.size
        records.append((frame_index, pts_seconds, hash_value))
    return records


def read_fingerprints(video_id: str) -> list[FingerprintSample]:
    """Lee y recombina los archivos por vídeo de pHash y Blockhash."""
    phash_records = _read_fingerprint_file(
        phash_fingerprint_path(video_id), _HASH_KIND_PHASH
    )
    blockhash_records = _read_fingerprint_file(
        blockhash_fingerprint_path(video_id), _HASH_KIND_BLOCKHASH
    )
    if len(phash_records) != len(blockhash_records):
        raise FingerprintError("Los archivos de huellas no tienen el mismo tamaño")
    samples: list[FingerprintSample] = []
    for phash_record, blockhash_record in zip(
        phash_records, blockhash_records
    ):
        if (
            phash_record[0] != blockhash_record[0]
            or phash_record[1] != blockhash_record[1]
        ):
            raise FingerprintError(
                "Los archivos de huellas no están alineados por fotograma"
            )
        samples.append(
            FingerprintSample(
                frame_index=phash_record[0],
                pts_seconds=phash_record[1],
                phash=int(phash_record[2]),
                blockhash=bytes(blockhash_record[2]),
            )
        )
    return samples
