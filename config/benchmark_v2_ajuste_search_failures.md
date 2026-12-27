# Fallos de /search en ajuste: regla que rechaza al candidato correcto

- Fallos totales: 16 de 172 positivas
- Resumen: {"mínimo de 3 frames en cadena": 3, "confianza < 0.50": 3, "acuerdo pHash+BlockHash": 8, "otra: sin candidato correcto en /compare": 2}

| Categoría | Consulta | Frames consultados | Frames/pares del correcto | Regla | Detalle |
|---|---|---:|---|---|---|
| cutted | cutted__Gaming_1080P-0ef8__cut-medium-s11.233-e16.167 | 5 | 2/3 | mínimo de 3 frames en cadena | frames_con_match=2; pares=3; no se forma segmento temporal |
| cutted | cutted__Gaming_1080P-6530__cut-long-s7.867-e17.700 | 10 | — | confianza < 0.50 | segs=4; mejor=4 frames; alg=phash,blockhash; conf=0.4671; rel=partial |
| cutted | cutted__Sports_1080P-3a3b__cut-short-s6.833-e9.933 | 4 | — | acuerdo pHash+BlockHash | segs=7; mejor=4 frames; alg=blockhash; conf=0.8149; rel=contained |
| overlapped | overlapped__Gaming_1080P-0ef8__pair01-w2-s8.733-e15.733 | 7 | 4/10 | mínimo de 3 frames en cadena | frames_con_match=4; pares=10; no se forma segmento temporal |
| overlapped | overlapped__Sports_720P-17fb__pair44-w1-s7.833-e14.833 | 7 | — | acuerdo pHash+BlockHash | segs=3; mejor=4 frames; alg=blockhash; conf=0.5465; rel=partial |
| overlapped | overlapped__Sports_720P-17fb__pair44-w2-s11.333-e18.333 | 7 | 3/4 | mínimo de 3 frames en cadena | frames_con_match=3; pares=4; no se forma segmento temporal |
| singles | singles__Gaming_1080P-190d__resize_swap | 20 | — | acuerdo pHash+BlockHash | segs=35; mejor=6 frames; alg=phash; conf=0.4777; rel=partial; además conf<0.50 |
| transformed | transformed__Gaming_1080P-190d__rot90-360p-low | 20 | — | acuerdo pHash+BlockHash | segs=34; mejor=6 frames; alg=phash; conf=0.4777; rel=partial; además conf<0.50 |
| transformed | transformed__Gaming_1080P-223e__rot270-square-low | 19 | — | confianza < 0.50 | segs=14; mejor=5 frames; alg=phash,blockhash; conf=0.449; rel=partial |
| transformed | transformed__Gaming_1080P-277c__crop10-mirror-720p-low | 20 | — | acuerdo pHash+BlockHash | segs=22; mejor=9 frames; alg=blockhash; conf=0.5761; rel=partial |
| transformed | transformed__Gaming_720P-4cda__crop10-mirror-720p-low | 20 | — | acuerdo pHash+BlockHash | segs=26; mejor=14 frames; alg=blockhash; conf=0.7495; rel=partial |
| hard_mix | hard_mix__Gaming_1080P-190d__cut-s5.633-e9.767__rot270-square-low | 5 | — | acuerdo pHash+BlockHash | segs=7; mejor=3 frames; alg=phash; conf=0.5794; rel=contained |
| hard_mix | hard_mix__Gaming_1080P-2e97__cut-s12.200-e16.433__crop10-mirror-720p-low | 5 | — | acuerdo pHash+BlockHash | segs=2; mejor=4 frames; alg=blockhash; conf=0.7137; rel=contained |
| hard_mix | hard_mix__Gaming_1080P-6530__cut-s9.800-e13.600__rot180-stretch4x3-low | 4 | — | otra: sin candidato correcto en /compare | n_candidatos=0; top1=None |
| hard_mix | hard_mix__Gaming_720P-6625__cut-s7.067-e12.833__rot270-square-low | 6 | — | otra: sin candidato correcto en /compare | n_candidatos=8; top1=Gaming_720P-0fdb |
| composed | composed__c016__n3 | 15 | — | confianza < 0.50 | segs=2; mejor=5 frames; alg=phash,blockhash; conf=0.451; rel=partial |
