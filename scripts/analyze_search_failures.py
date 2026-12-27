"""Clasifica los fallos de /search del grupo ajuste por regla de scoring."""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.core import config  # noqa: E402
from app.models.compare import CompareResponse  # noqa: E402
from app.services.scoring import score_segment_metrics  # noqa: E402


def main() -> int:
    raw_path = PROJECT_ROOT / "config" / "benchmark_v2_ajuste_raw.jsonl"
    cache_path = Path(
        r"D:\proyectos\videoFinder_eval\compare_cache_ajuste.jsonl"
    )
    video_map_path = Path(r"D:\proyectos\videoFinder_eval\video_map.json")
    output_path = (
        PROJECT_ROOT / "config" / "benchmark_v2_ajuste_search_failures.md"
    )
    vmap = json.loads(video_map_path.read_text(encoding="utf-8"))
    raw = [
        json.loads(line)
        for line in raw_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    cache = {}
    for line in cache_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            record = json.loads(line)
            cache[record["query_id"]] = record

    for row in raw:
        record = cache.get(row["query_id"])
        if not record or not record.get("response"):
            continue
        by_video = {
            candidate["candidate_video_id"]: candidate
            for candidate in record["response"].get("candidates") or []
        }
        for candidate in row["compare"]["top10"]:
            source = by_video.get(candidate.get("video_id"))
            if source is not None:
                candidate["evidence_pairs"] = source.get("evidence_pairs")
        for match in row["search"]["top10"]:
            source = by_video.get(match.get("video_id"))
            if source is not None:
                match["evidence_pairs"] = source.get("evidence_pairs")
    raw_path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in raw) + "\n",
        encoding="utf-8",
    )

    fail_ids = [
        row["query_id"]
        for row in raw
        if not row["negative"] and not row["search"]["hit"]
    ]
    rows = []
    summary: dict[str, int] = {}
    for query_id in fail_ids:
        row = next(row for row in raw if row["query_id"] == query_id)
        record = cache[query_id]
        response = CompareResponse.model_validate(record["response"])
        expected = set(row["expected_sources"])
        correct = next(
            (
                candidate
                for candidate in response.candidates
                if vmap.get(candidate.candidate_video_id) in expected
            ),
            None,
        )
        query_frames = response.query.frame_count
        if correct is None:
            rule = "otra: sin candidato correcto en /compare"
            top1 = (
                vmap.get(response.candidates[0].candidate_video_id)
                if response.candidates
                else None
            )
            detail = (
                f"n_candidatos={len(response.candidates)}; top1={top1}"
            )
            summary[rule] = summary.get(rule, 0) + 1
            rows.append(
                (row["benchmark"], query_id, query_frames, "—", rule, detail)
            )
            continue
        if not correct.segments:
            rule = "mínimo de 3 frames en cadena"
            frames = len({m.query_frame_index for m in correct.matches})
            detail = (
                f"frames_con_match={frames}; pares={correct.evidence_pairs}; "
                "no se forma segmento temporal"
            )
            summary[rule] = summary.get(rule, 0) + 1
            rows.append(
                (
                    row["benchmark"],
                    query_id,
                    query_frames,
                    f"{frames}/{correct.evidence_pairs}",
                    rule,
                    detail,
                )
            )
            continue
        scored = [
            (segment, score_segment_metrics(segment, query_frames))
            for segment in correct.segments
        ]
        best_segment, best = max(
            scored,
            key=lambda item: (
                item[1]["matched_frames"],
                item[1]["confidence"],
                item[1]["coverage_new"],
                item[1]["coverage_candidate"],
            ),
        )
        has_agreement = {"phash", "blockhash"}.issubset(
            best_segment.algorithms
        )
        info = (
            f"segs={len(correct.segments)}; "
            f"mejor={best['matched_frames']} frames; "
            f"alg={','.join(best_segment.algorithms)}; "
            f"conf={best['confidence']}; rel={best_segment.relation}"
        )
        if not has_agreement:
            rule = "acuerdo pHash+BlockHash"
            extra = (
                "; además conf<0.50"
                if best["confidence"] < config.SCORE_CONFIDENCE_PARTIAL_MIN
                else ""
            )
            detail = info + extra
        elif best["confidence"] < config.SCORE_CONFIDENCE_PARTIAL_MIN:
            rule = "confianza < 0.50"
            detail = info
        else:
            rule = "otra"
            detail = info
        summary[rule] = summary.get(rule, 0) + 1
        rows.append(
            (row["benchmark"], query_id, query_frames, "—", rule, detail)
        )

    lines = [
        "# Fallos de /search en ajuste: regla que rechaza al candidato correcto",
        "",
        f"- Fallos totales: {len(rows)} de 172 positivas",
        f"- Resumen: {json.dumps(summary, ensure_ascii=False)}",
        "",
        "| Categoría | Consulta | Frames consultados | Frames/pares del correcto | Regla | Detalle |",
        "|---|---|---:|---|---|---|",
    ]
    for category, query_id, frames, pair_info, rule, detail in rows:
        lines.append(
            f"| {category} | {query_id} | {frames} | {pair_info} | "
            f"{rule} | {detail} |"
        )
    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {output_path}")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(
        "raw evidence_pairs sample:",
        raw[0]["compare"]["top10"][0].get("evidence_pairs"),
        raw[0]["search"]["top10"][0].get("evidence_pairs"),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
