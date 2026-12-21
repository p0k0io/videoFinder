import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.errors import IndexingError, PartitionStoreError  # noqa: E402
from app.services.indexing import search_similar  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Busca hashes similares en los índices FAISS."
    )
    parser.add_argument("kind", choices=["phash", "blockhash"])
    parser.add_argument(
        "query",
        help="pHash en hexadecimal (16 chars) o Blockhash en hexadecimal (64 chars)",
    )
    parser.add_argument("-k", type=int, default=10)
    parser.add_argument("--max-distance", type=int, default=None)
    args = parser.parse_args()

    try:
        if args.kind == "phash":
            query: int | bytes = int(args.query, 16)
        else:
            query = bytes.fromhex(args.query)
        hits = search_similar(
            args.kind,
            query,
            k=args.k,
            max_distance=args.max_distance,
        )
    except (IndexingError, PartitionStoreError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps([asdict(hit) for hit in hits], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
