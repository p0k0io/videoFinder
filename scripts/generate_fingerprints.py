import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.core import config  # noqa: E402
from app.services.errors import (  # noqa: E402
    FingerprintError,
    FingerprintsAlreadyExistError,
    IndexingError,
    InvalidFingerprintProfileError,
    PartitionStoreError,
)
from app.services.fingerprints import (  # noqa: E402
    blockhash_fingerprint_path,
    fingerprint_manifest_path,
    generate_fingerprints,
    phash_fingerprint_path,
)
from app.services.indexing import (  # noqa: E402
    update_indexes_after_append,
)
from app.services.partitions import get_partition_store  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Genera pHash y Blockhash desde los fotogramas de un vídeo."
    )
    parser.add_argument("video_id", help="Identificador del vídeo (carpeta de fotogramas)")
    parser.add_argument(
        "--profile",
        default=None,
        help=f"Perfil de huellas (por defecto {config.FINGERPRINT_PROFILE})",
    )
    args = parser.parse_args()

    try:
        samples = generate_fingerprints(args.video_id, args.profile)
        partition_store = get_partition_store()
        partition_info = partition_store.add_video(args.video_id, samples)
        update_indexes_after_append(
            partition_store, partition_info, samples
        )
    except (
        FingerprintsAlreadyExistError,
        FingerprintError,
        IndexingError,
        InvalidFingerprintProfileError,
        PartitionStoreError,
        ValueError,
    ) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(f"video_id: {args.video_id}")
    print(f"profile: {config.FINGERPRINT_PROFILE}")
    print(f"frames: {len(samples)}")
    print(f"phash: {phash_fingerprint_path(args.video_id)}")
    print(f"blockhash: {blockhash_fingerprint_path(args.video_id)}")
    print(f"manifest: {fingerprint_manifest_path(args.video_id)}")
    print(f"partition: {partition_info['partition_id']}")
    print(f"record_start: {partition_info['start_index']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
