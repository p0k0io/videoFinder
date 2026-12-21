from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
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


def ensure_directories() -> None:
    for directory in DATA_DIRS:
        directory.mkdir(parents=True, exist_ok=True)
