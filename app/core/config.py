import os
from importlib.metadata import PackageNotFoundError, version as package_version
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BASE_DIR / ".env")

DATA_DIR = Path(
    os.getenv("VIDEOFINDER_DATA_DIR") or (BASE_DIR / "data")
).expanduser()
VIDEOS_DIR = DATA_DIR / "videos"
FINGERPRINTS_DIR = DATA_DIR / "fingerprints"
PHASH_FINGERPRINTS_DIR = FINGERPRINTS_DIR / "phash"
BLOCKHASH_FINGERPRINTS_DIR = FINGERPRINTS_DIR / "blockhash"
INDEXES_DIR = DATA_DIR / "indexes"
MANIFESTS_DIR = DATA_DIR / "manifests"
PARTITIONS_DIR = DATA_DIR / "partitions"
PHASH_PARTITIONS_DIR = PARTITIONS_DIR / "phash"
BLOCKHASH_PARTITIONS_DIR = PARTITIONS_DIR / "blockhash"
JOBS_DIR = DATA_DIR / "jobs"
TEMPORARY_DIR = DATA_DIR / "temporary"
BACKUPS_DIR = DATA_DIR / "backups"
BACKUPS_PARTITIONS_DIR = BACKUPS_DIR / "partitions"
BACKUPS_PARTITIONS_PHASH_DIR = BACKUPS_PARTITIONS_DIR / "phash"
BACKUPS_PARTITIONS_BLOCKHASH_DIR = BACKUPS_PARTITIONS_DIR / "blockhash"
BACKUPS_PARTITIONS_INDEXES_DIR = BACKUPS_PARTITIONS_DIR / "indexes"

def data_dirs() -> tuple[Path, ...]:
    return (
        VIDEOS_DIR,
        FINGERPRINTS_DIR,
        PHASH_FINGERPRINTS_DIR,
        BLOCKHASH_FINGERPRINTS_DIR,
        INDEXES_DIR,
        MANIFESTS_DIR,
        PARTITIONS_DIR,
        PHASH_PARTITIONS_DIR,
        BLOCKHASH_PARTITIONS_DIR,
        JOBS_DIR,
        TEMPORARY_DIR,
        BACKUPS_DIR,
        BACKUPS_PARTITIONS_DIR,
        BACKUPS_PARTITIONS_PHASH_DIR,
        BACKUPS_PARTITIONS_BLOCKHASH_DIR,
        BACKUPS_PARTITIONS_INDEXES_DIR,
    )


DATA_DIRS = data_dirs()


DEFAULT_MAX_FILE_SIZE_BYTES = 512 * 1024 * 1024


def _read_max_file_size() -> int:
    raw_value = os.getenv(
        "MAX_FILE_SIZE_BYTES", str(DEFAULT_MAX_FILE_SIZE_BYTES)
    ).strip()
    try:
        value = int(raw_value)
    except ValueError:
        return 0
    return max(value, 0)


# Gestión de tamaño: 0 significa sin límite.
MAX_FILE_SIZE_BYTES = _read_max_file_size()
FFPROBE_BIN = os.getenv("FFPROBE_BIN", "ffprobe")
FFMPEG_BIN = os.getenv("FFMPEG_BIN", "ffmpeg")
FFPROBE_TIMEOUT_SECONDS = 60
FFMPEG_TIMEOUT_SECONDS = 300


def _read_positive_int(name: str, default: int) -> int:
    raw_value = os.getenv(name, str(default)).strip()
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise ValueError(f"{name} debe ser un entero positivo") from exc
    if value <= 0:
        raise ValueError(f"{name} debe ser un entero positivo")
    return value


def _read_nonnegative_int(name: str, default: int) -> int:
    raw_value = os.getenv(name, str(default)).strip()
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise ValueError(f"{name} debe ser un entero >= 0") from exc
    if value < 0:
        raise ValueError(f"{name} debe ser un entero >= 0")
    return value


def _read_optional_nonnegative_int(
    name: str, default: int | None = None
) -> int | None:
    raw_value = os.getenv(name)
    if raw_value is None or not raw_value.strip():
        return default
    raw_value = raw_value.strip()
    if raw_value.lower() in {"none", "null"}:
        return None
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise ValueError(f"{name} debe ser un entero >= 0 o vacío") from exc
    if value < 0:
        raise ValueError(f"{name} debe ser un entero >= 0 o vacío")
    return value


def _read_nonnegative_float(name: str, default: float) -> float:
    raw_value = os.getenv(name, str(default)).strip()
    try:
        value = float(raw_value)
    except ValueError as exc:
        raise ValueError(f"{name} debe ser un número >= 0") from exc
    if value < 0:
        raise ValueError(f"{name} debe ser un número >= 0")
    return value


def _read_bool(name: str, default: bool) -> bool:
    raw_value = os.getenv(name, str(default)).strip().lower()
    if raw_value in {"1", "true", "yes", "on"}:
        return True
    if raw_value in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} debe ser booleano (true/false)")


def _read_positive_float(name: str, default: float) -> float:
    raw_value = os.getenv(name, str(default)).strip()
    try:
        value = float(raw_value)
    except ValueError as exc:
        raise ValueError(f"{name} debe ser un número positivo") from exc
    if value <= 0:
        raise ValueError(f"{name} debe ser un número positivo")
    return value


SAMPLING_PROFILES = {
    "low": _read_positive_float("SAMPLING_LOW_HZ", 0.5),
    "standard": _read_positive_float("SAMPLING_STANDARD_HZ", 1.0),
    "high": _read_positive_float("SAMPLING_HIGH_HZ", 2.0),
    "dense": _read_positive_float("SAMPLING_DENSE_HZ", 4.0),
}
SAMPLING_DEFAULT_PROFILE = os.getenv(
    "SAMPLING_DEFAULT_PROFILE", "standard"
).strip().lower()
if SAMPLING_DEFAULT_PROFILE not in SAMPLING_PROFILES:
    raise ValueError(
        "SAMPLING_DEFAULT_PROFILE debe ser low, standard, high o dense"
    )
SAMPLING_INGEST_PROFILE = os.getenv(
    "SAMPLING_INGEST_PROFILE", "high"
).strip().lower()
if SAMPLING_INGEST_PROFILE not in SAMPLING_PROFILES:
    raise ValueError(
        "SAMPLING_INGEST_PROFILE debe ser low, standard, high o dense"
    )
FRAME_MIN_VARIANCE = _read_nonnegative_float("FRAME_MIN_VARIANCE", 16.0)

ALLOWED_FORMAT_TOKENS = frozenset({"mp4", "mov", "matroska", "webm", "avi"})
ALLOWED_CODECS = frozenset({"h264", "hevc", "vp8", "vp9", "av1", "mpeg4"})

CATALOG_VERSION = 1
CATALOG_FILENAME = "catalog.jsonl"
CATALOG_INDEX_FILENAME = "catalog.offsets.bin"
FRAMES_DIRNAME = "frames"
FRAMES_MANIFEST_FILENAME = "frames.bin"


def _package_version(distribution: str, fallback: str) -> str:
    try:
        return package_version(distribution)
    except PackageNotFoundError:
        return fallback


PHASH_HASH_SIZE = 8
PHASH_HIGHFREQ_FACTOR = 4
PHASH_BITS = 64
PHASH_LIBRARY_VERSION = _package_version("imagehash", "5.0.3")
PHASH_VERSION = (
    f"imagehash=={PHASH_LIBRARY_VERSION};"
    f"hash_size={PHASH_HASH_SIZE};"
    f"highfreq_factor={PHASH_HIGHFREQ_FACTOR}"
)
BLOCKHASH_MODE = 0
BLOCKHASH_BITS = 256
BLOCKHASH_LIBRARY_VERSION = _package_version(
    "opencv-contrib-python-headless", "5.1.0.95"
)
BLOCKHASH_VERSION = (
    f"opencv-contrib-python-headless=={BLOCKHASH_LIBRARY_VERSION};"
    f"BlockMeanHash;mode={BLOCKHASH_MODE}"
)

FINGERPRINT_SCHEMA_VERSION = 1
FINGERPRINT_PROFILE = "phash64_blockhash256_v1"
FINGERPRINT_PROFILE_FIELD_SIZE = 48
FINGERPRINT_VERSION_FIELD_SIZE = 96

PARTITION_SCHEMA_VERSION = 1
PARTITION_MAX_RECORDS = _read_positive_int("PARTITION_MAX_RECORDS", 10000)
PARTITION_INDEX_FILENAME = "partitions.json"
VIDEOS_INDEX_FILENAME = "videos.json"
PARTITION_LOCK_FILENAME = ".partitions.lock"

INDEX_SCHEMA_VERSION = 1
INDEX_TYPE = "IndexBinaryFlat"
FAISS_LIBRARY_VERSION = _package_version("faiss-cpu", "1.16.1")
INDEX_MANIFEST_FILENAME = "index_manifest.json"
PHASH_INDEX_FILENAME = "phash.index"
BLOCKHASH_INDEX_FILENAME = "blockhash.index"
PHASH_IDMAP_FILENAME = "phash.idmap.bin"
BLOCKHASH_IDMAP_FILENAME = "blockhash.idmap.bin"
INDEX_LOCK_FILENAME = ".indexes.lock"
SEARCH_DEFAULT_K = 10

CANDIDATE_K_PHASH = _read_positive_int("CANDIDATE_K_PHASH", 10)
CANDIDATE_K_BLOCKHASH = _read_positive_int("CANDIDATE_K_BLOCKHASH", 10)
CANDIDATE_MAX_DISTANCE_PHASH = _read_optional_nonnegative_int(
    "CANDIDATE_MAX_DISTANCE_PHASH", 10
)
CANDIDATE_MAX_DISTANCE_BLOCKHASH = _read_optional_nonnegative_int(
    "CANDIDATE_MAX_DISTANCE_BLOCKHASH", 50
)
CANDIDATE_MIN_MATCHES = _read_positive_int("CANDIDATE_MIN_MATCHES", 1)

TEMPORAL_DELTA_TOLERANCE_US = _read_positive_int(
    "TEMPORAL_DELTA_TOLERANCE_US", 500_000
)
TEMPORAL_MAX_GAP_US = _read_positive_int("TEMPORAL_MAX_GAP_US", 2_000_000)
TEMPORAL_MIN_MATCHES = _read_positive_int("TEMPORAL_MIN_MATCHES", 3)
TEMPORAL_FULL_COVERAGE_MARGIN_US = _read_nonnegative_int(
    "TEMPORAL_FULL_COVERAGE_MARGIN_US", 1_500_000
)
TEMPORAL_MAX_EVIDENCE_PER_QUERY_FRAME = _read_positive_int(
    "TEMPORAL_MAX_EVIDENCE_PER_QUERY_FRAME", 10
)

SCORE_VERSION = "heuristic_v2"
SCORE_WEIGHT_COVERAGE_NEW = _read_nonnegative_float(
    "SCORE_WEIGHT_COVERAGE_NEW", 0.35
)
SCORE_WEIGHT_COVERAGE_CANDIDATE = _read_nonnegative_float(
    "SCORE_WEIGHT_COVERAGE_CANDIDATE", 0.20
)
SCORE_WEIGHT_CONTINUITY = _read_nonnegative_float(
    "SCORE_WEIGHT_CONTINUITY", 0.20
)
SCORE_WEIGHT_MATCH_RATIO = _read_nonnegative_float(
    "SCORE_WEIGHT_MATCH_RATIO", 0.15
)
SCORE_WEIGHT_DISTANCE_QUALITY = _read_nonnegative_float(
    "SCORE_WEIGHT_DISTANCE_QUALITY", 0.10
)
SCORE_CONFIDENCE_PARTIAL_MIN = _read_nonnegative_float(
    "SCORE_CONFIDENCE_PARTIAL_MIN", 0.40
)
SCORE_CONFIDENCE_VISUAL_DUPLICATE_MIN = _read_nonnegative_float(
    "SCORE_CONFIDENCE_VISUAL_DUPLICATE_MIN", 0.85
)
SCORE_INCLUDE_PROBABLE = _read_bool("SCORE_INCLUDE_PROBABLE", False)
SCORE_EXCLUDE_NO_MATCH = _read_bool("SCORE_EXCLUDE_NO_MATCH", True)

JOBS_LOCK_FILENAME = ".jobs.lock"


def ensure_directories() -> None:
    for directory in data_dirs():
        directory.mkdir(parents=True, exist_ok=True)
