import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BASE_DIR / ".env")

DATA_DIR = BASE_DIR / "data"
VIDEOS_DIR = DATA_DIR / "videos"
FINGERPRINTS_DIR = DATA_DIR / "fingerprints"
INDEXES_DIR = DATA_DIR / "indexes"
MANIFESTS_DIR = DATA_DIR / "manifests"
PARTITIONS_DIR = DATA_DIR / "partitions"
JOBS_DIR = DATA_DIR / "jobs"
TEMPORARY_DIR = DATA_DIR / "temporary"
BACKUPS_DIR = DATA_DIR / "backups"

DATA_DIRS = (
    VIDEOS_DIR,
    FINGERPRINTS_DIR,
    INDEXES_DIR,
    MANIFESTS_DIR,
    PARTITIONS_DIR,
    JOBS_DIR,
    TEMPORARY_DIR,
    BACKUPS_DIR,
)


def _read_max_file_size() -> int:
    raw_value = os.getenv("MAX_FILE_SIZE_BYTES", "0").strip()
    try:
        value = int(raw_value)
    except ValueError:
        return 0
    return max(value, 0)


# Gestión de tamaño: 0 significa sin límite.
MAX_FILE_SIZE_BYTES = _read_max_file_size()
FFPROBE_BIN = os.getenv("FFPROBE_BIN", "ffprobe")
FFPROBE_TIMEOUT_SECONDS = 60

ALLOWED_FORMAT_TOKENS = frozenset({"mp4", "mov", "matroska", "webm", "avi"})
ALLOWED_CODECS = frozenset({"h264", "hevc", "vp8", "vp9", "av1", "mpeg4"})

CATALOG_VERSION = 1
CATALOG_FILENAME = "catalog.jsonl"
CATALOG_INDEX_FILENAME = "catalog.offsets.bin"


def ensure_directories() -> None:
    for directory in DATA_DIRS:
        directory.mkdir(parents=True, exist_ok=True)
