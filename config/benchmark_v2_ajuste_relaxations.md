# Simulación de relajaciones de scoring - grupo ajuste

- Generado: 2026-12-27T15:48:51+00:00
- Positivas: 172; no indexadas: 60 (14 de categoría negatives + 46 de aparte con todos los originales reservados de ajuste)
- Cada fila aplica una sola variante; el resto de reglas queda como en baseline.
- Simulación offline sobre respuestas /compare cacheadas; no se modificó la configuración del servidor.
- Validación baseline contra JSONL de /search: mismatches=0

| Variante | Relajación | Aciertos Top-1 positivos | Recuperados | Perdidos | Videos equivocados (Top-1 erróneo pos.) | Sin resultado pos. | Respuestas en no indexados | negatives | aparte reservado |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| baseline | doble hash, confianza >= 0.50 | 156/172 (90.7 %) | 0 | 0 | 0 | 16 | 0/60 | 0/14 | 0/46 |
| confianza_0.40 | doble hash, confianza >= 0.40 | 159/172 (92.4 %) | 3 | 0 | 0 | 13 | 0/60 | 0/14 | 0/46 |
| un_solo_hash | aceptar un solo hash con confianza >= 0.50 (doble hash >= 0.50) | 162/172 (94.2 %) | 6 | 0 | 1 | 9 | 2/60 | 0/14 | 2/46 |
| ambas_juntas | un solo hash o doble hash con confianza >= 0.40 | 167/172 (97.1 %) | 11 | 0 | 1 | 4 | 9/60 | 2/14 | 7/46 |
| solo_hash_0.60 | un solo hash exige confianza >= 0.60; doble hash >= 0.40 | 162/172 (94.2 %) | 6 | 0 | 0 | 10 | 1/60 | 0/14 | 1/46 |
| solo_hash_0.70 | un solo hash exige confianza >= 0.70; doble hash >= 0.40 | 162/172 (94.2 %) | 6 | 0 | 0 | 10 | 1/60 | 0/14 | 1/46 |

## Detalle de recuperados y respuestas erróneas

### baseline

- Recuperados (0): ninguno
- Videos equivocados / Top-1 erróneos en positivos (0): ninguno
- Sin resultado en positivos (16): cutted__Gaming_1080P-0ef8__cut-medium-s11.233-e16.167, cutted__Gaming_1080P-6530__cut-long-s7.867-e17.700, cutted__Sports_1080P-3a3b__cut-short-s6.833-e9.933, overlapped__Gaming_1080P-0ef8__pair01-w2-s8.733-e15.733, overlapped__Sports_720P-17fb__pair44-w1-s7.833-e14.833, overlapped__Sports_720P-17fb__pair44-w2-s11.333-e18.333, singles__Gaming_1080P-190d__resize_swap, transformed__Gaming_1080P-190d__rot90-360p-low, transformed__Gaming_1080P-223e__rot270-square-low, transformed__Gaming_1080P-277c__crop10-mirror-720p-low, transformed__Gaming_720P-4cda__crop10-mirror-720p-low, hard_mix__Gaming_1080P-190d__cut-s5.633-e9.767__rot270-square-low, hard_mix__Gaming_1080P-2e97__cut-s12.200-e16.433__crop10-mirror-720p-low, hard_mix__Gaming_1080P-6530__cut-s9.800-e13.600__rot180-stretch4x3-low, hard_mix__Gaming_720P-6625__cut-s7.067-e12.833__rot270-square-low, composed__c016__n3
- Respuestas en originales no indexados: ninguna

### confianza_0.40

- Recuperados (3): composed__c016__n3, cutted__Gaming_1080P-6530__cut-long-s7.867-e17.700, transformed__Gaming_1080P-223e__rot270-square-low
- Videos equivocados / Top-1 erróneos en positivos (0): ninguno
- Sin resultado en positivos (13): cutted__Gaming_1080P-0ef8__cut-medium-s11.233-e16.167, cutted__Sports_1080P-3a3b__cut-short-s6.833-e9.933, overlapped__Gaming_1080P-0ef8__pair01-w2-s8.733-e15.733, overlapped__Sports_720P-17fb__pair44-w1-s7.833-e14.833, overlapped__Sports_720P-17fb__pair44-w2-s11.333-e18.333, singles__Gaming_1080P-190d__resize_swap, transformed__Gaming_1080P-190d__rot90-360p-low, transformed__Gaming_1080P-277c__crop10-mirror-720p-low, transformed__Gaming_720P-4cda__crop10-mirror-720p-low, hard_mix__Gaming_1080P-190d__cut-s5.633-e9.767__rot270-square-low, hard_mix__Gaming_1080P-2e97__cut-s12.200-e16.433__crop10-mirror-720p-low, hard_mix__Gaming_1080P-6530__cut-s9.800-e13.600__rot180-stretch4x3-low, hard_mix__Gaming_720P-6625__cut-s7.067-e12.833__rot270-square-low
- Respuestas en originales no indexados: ninguna

### un_solo_hash

- Recuperados (6): cutted__Sports_1080P-3a3b__cut-short-s6.833-e9.933, hard_mix__Gaming_1080P-190d__cut-s5.633-e9.767__rot270-square-low, hard_mix__Gaming_1080P-2e97__cut-s12.200-e16.433__crop10-mirror-720p-low, overlapped__Sports_720P-17fb__pair44-w1-s7.833-e14.833, transformed__Gaming_1080P-277c__crop10-mirror-720p-low, transformed__Gaming_720P-4cda__crop10-mirror-720p-low
- Videos equivocados / Top-1 erróneos en positivos (1): hard_mix__Gaming_720P-6625__cut-s7.067-e12.833__rot270-square-low
- Sin resultado en positivos (9): cutted__Gaming_1080P-0ef8__cut-medium-s11.233-e16.167, cutted__Gaming_1080P-6530__cut-long-s7.867-e17.700, overlapped__Gaming_1080P-0ef8__pair01-w2-s8.733-e15.733, overlapped__Sports_720P-17fb__pair44-w2-s11.333-e18.333, singles__Gaming_1080P-190d__resize_swap, transformed__Gaming_1080P-190d__rot90-360p-low, transformed__Gaming_1080P-223e__rot270-square-low, hard_mix__Gaming_1080P-6530__cut-s9.800-e13.600__rot180-stretch4x3-low, composed__c016__n3
- Respuestas en originales no indexados: [aparte_reservado_ajuste] cutted__Sports_720P-2c06__cut-medium-s10.733-e15.833 -> Sports_720P-2234 (partial_match, conf=0.5277); [aparte_reservado_ajuste] hard_mix__Gaming_720P-103a__cut-s9.467-e13.400__rot270-square-low -> Sports_1080P-19d8 (partial_match, conf=0.7349)

### ambas_juntas

- Recuperados (11): composed__c016__n3, cutted__Gaming_1080P-6530__cut-long-s7.867-e17.700, cutted__Sports_1080P-3a3b__cut-short-s6.833-e9.933, hard_mix__Gaming_1080P-190d__cut-s5.633-e9.767__rot270-square-low, hard_mix__Gaming_1080P-2e97__cut-s12.200-e16.433__crop10-mirror-720p-low, overlapped__Sports_720P-17fb__pair44-w1-s7.833-e14.833, singles__Gaming_1080P-190d__resize_swap, transformed__Gaming_1080P-190d__rot90-360p-low, transformed__Gaming_1080P-223e__rot270-square-low, transformed__Gaming_1080P-277c__crop10-mirror-720p-low, transformed__Gaming_720P-4cda__crop10-mirror-720p-low
- Videos equivocados / Top-1 erróneos en positivos (1): hard_mix__Gaming_720P-6625__cut-s7.067-e12.833__rot270-square-low
- Sin resultado en positivos (4): cutted__Gaming_1080P-0ef8__cut-medium-s11.233-e16.167, overlapped__Gaming_1080P-0ef8__pair01-w2-s8.733-e15.733, overlapped__Sports_720P-17fb__pair44-w2-s11.333-e18.333, hard_mix__Gaming_1080P-6530__cut-s9.800-e13.600__rot180-stretch4x3-low
- Respuestas en originales no indexados: [negatives] negatives__q006-cut-s12.033-e18.833__rot90-mirror-480p-low -> Sports_1080P-4e05 (partial_match, conf=0.4728); [negatives] negatives__q017-cut-s11.400-e19.333__crop10-mirror-720p-low -> Sports_1080P-2a21 (partial_match, conf=0.4578); [aparte_reservado_ajuste] cutted__Sports_720P-2c06__cut-medium-s10.733-e15.833 -> Sports_720P-2234 (partial_match, conf=0.5277); [aparte_reservado_ajuste] overlapped__Sports_1080P-7dba__pair41-w1-s8.333-e15.333 -> Sports_720P-2234 (partial_match, conf=0.4609); [aparte_reservado_ajuste] overlapped__Sports_1080P-7dba__pair41-w2-s11.833-e18.833 -> Sports_720P-2234 (partial_match, conf=0.4655); [aparte_reservado_ajuste] singles__Gaming_720P-103a__resize_swap -> Gaming_1080P-71a5 (partial_match, conf=0.417); [aparte_reservado_ajuste] transformed__Gaming_720P-103a__rot90-360p-low -> Sports_1080P-4e05 (partial_match, conf=0.4025); [aparte_reservado_ajuste] hard_mix__Gaming_720P-103a__cut-s9.467-e13.400__rot270-square-low -> Sports_1080P-19d8 (partial_match, conf=0.7349); [aparte_reservado_ajuste] hard_mix__Sports_1080P-7dba__cut-s8.800-e16.567__rot270-square-low -> Sports_720P-2234 (partial_match, conf=0.4479)

### solo_hash_0.60

- Recuperados (6): composed__c016__n3, cutted__Gaming_1080P-6530__cut-long-s7.867-e17.700, cutted__Sports_1080P-3a3b__cut-short-s6.833-e9.933, hard_mix__Gaming_1080P-2e97__cut-s12.200-e16.433__crop10-mirror-720p-low, transformed__Gaming_1080P-223e__rot270-square-low, transformed__Gaming_720P-4cda__crop10-mirror-720p-low
- Videos equivocados / Top-1 erróneos en positivos (0): ninguno
- Sin resultado en positivos (10): cutted__Gaming_1080P-0ef8__cut-medium-s11.233-e16.167, overlapped__Gaming_1080P-0ef8__pair01-w2-s8.733-e15.733, overlapped__Sports_720P-17fb__pair44-w1-s7.833-e14.833, overlapped__Sports_720P-17fb__pair44-w2-s11.333-e18.333, singles__Gaming_1080P-190d__resize_swap, transformed__Gaming_1080P-190d__rot90-360p-low, transformed__Gaming_1080P-277c__crop10-mirror-720p-low, hard_mix__Gaming_1080P-190d__cut-s5.633-e9.767__rot270-square-low, hard_mix__Gaming_1080P-6530__cut-s9.800-e13.600__rot180-stretch4x3-low, hard_mix__Gaming_720P-6625__cut-s7.067-e12.833__rot270-square-low
- Respuestas en originales no indexados: [aparte_reservado_ajuste] hard_mix__Gaming_720P-103a__cut-s9.467-e13.400__rot270-square-low -> Sports_1080P-19d8 (partial_match, conf=0.7349)

### solo_hash_0.70

- Recuperados (6): composed__c016__n3, cutted__Gaming_1080P-6530__cut-long-s7.867-e17.700, cutted__Sports_1080P-3a3b__cut-short-s6.833-e9.933, hard_mix__Gaming_1080P-2e97__cut-s12.200-e16.433__crop10-mirror-720p-low, transformed__Gaming_1080P-223e__rot270-square-low, transformed__Gaming_720P-4cda__crop10-mirror-720p-low
- Videos equivocados / Top-1 erróneos en positivos (0): ninguno
- Sin resultado en positivos (10): cutted__Gaming_1080P-0ef8__cut-medium-s11.233-e16.167, overlapped__Gaming_1080P-0ef8__pair01-w2-s8.733-e15.733, overlapped__Sports_720P-17fb__pair44-w1-s7.833-e14.833, overlapped__Sports_720P-17fb__pair44-w2-s11.333-e18.333, singles__Gaming_1080P-190d__resize_swap, transformed__Gaming_1080P-190d__rot90-360p-low, transformed__Gaming_1080P-277c__crop10-mirror-720p-low, hard_mix__Gaming_1080P-190d__cut-s5.633-e9.767__rot270-square-low, hard_mix__Gaming_1080P-6530__cut-s9.800-e13.600__rot180-stretch4x3-low, hard_mix__Gaming_720P-6625__cut-s7.067-e12.833__rot270-square-low
- Respuestas en originales no indexados: [aparte_reservado_ajuste] hard_mix__Gaming_720P-103a__cut-s9.467-e13.400__rot270-square-low -> Sports_1080P-19d8 (partial_match, conf=0.7349)
