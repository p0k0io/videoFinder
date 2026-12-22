import argparse
import asyncio
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.api.compare import compare_video_path  # noqa: E402
from app.services.errors import (  # noqa: E402
    FingerprintError,
    FrameExtractionError,
    IndexingError,
    InvalidVideoError,
    PartitionStoreError,
    UnsupportedMediaError,
    VideoTooLargeError,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Compara un vídeo con la biblioteca indexada."
    )
    parser.add_argument("video", help="Ruta del vídeo a comparar")
    parser.add_argument("--k-phash", type=int, default=None)
    parser.add_argument("--k-blockhash", type=int, default=None)
    parser.add_argument("--max-distance-phash", type=int, default=None)
    parser.add_argument("--max-distance-blockhash", type=int, default=None)
    args = parser.parse_args()

    video_path = Path(args.video)
    if not video_path.is_file():
        print(f"Error: no existe el vídeo {video_path}", file=sys.stderr)
        return 1
    try:
        response = asyncio.run(
            compare_video_path(
                video_path,
                k_phash=args.k_phash,
                k_blockhash=args.k_blockhash,
                max_distance_phash=args.max_distance_phash,
                max_distance_blockhash=args.max_distance_blockhash,
            )
        )
    except (
        FingerprintError,
        FrameExtractionError,
        IndexingError,
        InvalidVideoError,
        PartitionStoreError,
        UnsupportedMediaError,
        VideoTooLargeError,
        ValueError,
    ) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(response.model_dump_json(indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
