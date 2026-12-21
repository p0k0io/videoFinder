import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.core import config  # noqa: E402
from app.services.errors import IndexingError, PartitionStoreError  # noqa: E402
from app.services.indexing import rebuild_indexes  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Reconstruye los índices FAISS desde las particiones."
    )
    parser.parse_args()
    try:
        manifest = rebuild_indexes()
    except (IndexingError, PartitionStoreError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(f"manifest: {config.INDEXES_DIR / config.INDEX_MANIFEST_FILENAME}")
    print(f"partitions_revision: {manifest['partitions_revision']}")
    print(f"index_type: {manifest['index_type']}")
    print(f"phash entries: {manifest['phash']['entries']}")
    print(f"blockhash entries: {manifest['blockhash']['entries']}")
    print(json.dumps(manifest, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
