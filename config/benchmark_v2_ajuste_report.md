# Benchmark heuristic_v2 - grupo `ajuste` - 1 pasada

- Generado: 2026-12-27T15:29:09+00:00
- Commit: `7a26f3c7b833aee7f75764afba8e7c4bef4fa143` (árbol sucio=True)
- Semilla del reparto: 20261227
- Originales del grupo: indexados=40, reservados=10
- Consultas ejecutadas: 186 (positivas=172, negativas/no indexadas=14)
- Top-1 y posición usan el orden devuelto por cada endpoint (top 10 guardado; la posición del correcto se calcula sobre la respuesta completa).

## Top-1 por categoría

| Categoría | N | compare Top-1 | search Top-1 |
|---|---:|---:|---:|
| composed | 2 | 2/2 (100.0 %) | 1/2 (50.0 %) |
| cutted | 40 | 40/40 (100.0 %) | 37/40 (92.5 %) |
| hard_mix | 18 | 16/18 (88.9 %) | 14/18 (77.8 %) |
| overlapped | 32 | 32/32 (100.0 %) | 29/32 (90.6 %) |
| singles | 40 | 40/40 (100.0 %) | 39/40 (97.5 %) |
| transformed | 40 | 40/40 (100.0 %) | 36/40 (90.0 %) |
| **Total positivo** | 172 | 170/172 (98.8 %) | 156/172 (90.7 %) |

## Posición del vídeo correcto en los fallos

- **compare**: 170/172 Top-1 (98.84 %), fallos=2
  - posición del correcto en fallos: rank_2=0, rank_3=0, rank_4_5=0, rank_6_10=0, rank_gt_10=0, absent=1, sin_resultado=1
- **search**: 156/172 Top-1 (90.70 %), fallos=16
  - posición del correcto en fallos: rank_2=0, rank_3=0, rank_4_5=0, rank_6_10=0, rank_gt_10=0, absent=0, sin_resultado=16

## Consultas de originales no indexados (negatives del grupo)

- compare: 10/14 consultas devolvieron algún candidato
  - negatives__q001-cut-s4.867-e8.767__rot90-360p-low -> Gaming_1080P-57ca (total_matches=1); negatives__q006-cut-s12.033-e18.833__rot90-mirror-480p-low -> Sports_1080P-1bf7 (total_matches=5); negatives__q010-cut-s0.100-e5.500__rot180-stretch4x3-low -> Gaming_1080P-2e97 (total_matches=3); negatives__q011-cut-s11.633-e15.900__crop10-mirror-720p-low -> Gaming_1080P-35fa (total_matches=2); negatives__q015-cut-s1.500-e7.100__rot270-square-low -> Sports_720P-2234 (total_matches=6); negatives__q016-cut-s7.933-e14.767__rot180-stretch4x3-low -> Sports_1080P-1ae3 (total_matches=3); negatives__q017-cut-s11.400-e19.333__crop10-mirror-720p-low -> Sports_720P-17fb (total_matches=7); negatives__q021-cut-s8.833-e12.867__rot270-square-low -> Gaming_1080P-57ca (total_matches=3); negatives__q026-cut-s4.167-e9.033__crop10-mirror-480p-low -> Gaming_720P-6625 (total_matches=4); negatives__q030-cut-s7.300-e15.067__rot90-mirror-480p-low -> Sports_720P-0b9e (total_matches=1)
- search: 0/14 consultas devolvieron alguna respuesta errónea

## Tiempos por fase (ms)

### /compare

| Fase | N | Mediana | p95 |
|---|---:|---:|---:|
| upload | 186 | 103.78 | 395.31 |
| ffprobe | 186 | 67.63 | 112.25 |
| ffmpeg | 186 | 417.85 | 1267.99 |
| fingerprints | 186 | 279.12 | 1167.74 |
| faiss | 186 | 8.86 | 18.02 |
| metadata | 186 | 0.42 | 0.62 |
| temporal | 186 | 2.18 | 9.48 |
| cliente (extremo a extremo) | 186 | 939.83 | 3036.78 |

### /search

| Fase | N | Mediana | p95 |
|---|---:|---:|---:|
| upload | 186 | 100.65 | 431.42 |
| ffprobe | 186 | 67.30 | 112.24 |
| ffmpeg | 186 | 417.18 | 1336.54 |
| fingerprints | 186 | 282.60 | 1158.43 |
| faiss | 186 | 9.07 | 19.54 |
| metadata | 186 | 1.05 | 1.45 |
| temporal | 186 | 2.23 | 8.86 |
| scoring | 186 | 0.64 | 1.98 |
| cliente (extremo a extremo) | 186 | 1081.94 | 3308.21 |

Notas: los tiempos de fase son los registrados por el servidor por petición; `scoring` solo aplica a /search y `upload` incluye recibir y hashear el archivo. p95 = percentil 95 lineal (numpy).
