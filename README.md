# videoFinder

API FastAPI para buscar videos completos y fragmentos visualmente similares.

## Búsqueda

- La ingesta indexa a 2 fps (`SAMPLING_INGEST_PROFILE=high`); las consultas siguen a 1 fps (`SAMPLING_DEFAULT_PROFILE=standard`).
- Antes de calcular las huellas se recortan bandas negras sólidas y se omiten frames con varianza de luminancia menor que `FRAME_MIN_VARIANCE`.
- El índice guarda pHash de 64 bits y BlockMeanHash de 256 bits. Para cada frame consultado se derivan las ocho orientaciones y se buscan en lote; por video candidato se conserva la orientación con más soporte.
- La búsqueda cuenta como máximo un voto por frame y video, aplica por defecto distancias máximas de 10 (pHash) y 50 (BlockHash), y ordena por cadena temporal más larga y menor distancia normalizada.
- Un resultado segmentado requiere evidencia de ambos hashes. `SCORE_INCLUDE_PROBABLE=true` permite exponer evidencia más débil como `probable_match`; por defecto, los candidatos que no superan los filtros no se devuelven.

## Ejecución local

Se necesita FFmpeg y FFprobe disponibles en `PATH`.

```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
.\venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

También se puede ejecutar con Docker:

```powershell
docker compose up --build
```

La configuración está en `.env.example`. Para que los videos ya indexados se beneficien del muestreo a 2 fps y del recorte de bandas, hay que regenerar sus huellas y particiones; no se reindexan automáticamente. El benchmark de abajo construyó índices temporales nuevos y no modificó `data/`.

## Benchmark de búsqueda

Evaluación de `/search` sobre el corpus local: 100 originales y 470 consultas positivas. Top-1 es correcto cuando el primer video devuelto pertenece al conjunto `expected_matches`. La prueba negativa usa 30 consultas y un índice de 80 originales, excluyendo la unión de las 20 fuentes reservadas.

| Ejecución | Respuestas válidas | Top-1 | Sin resultado | Mediana | p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Base: servicio activo, índice 1 fps, `heuristic_v1` | 467/470 | 53,53 % | No medido | 1.203,7 ms | 3.581,2 ms |
| Actual: índice nuevo a 2 fps, `heuristic_v2` | 470/470 | 88,72 % | 53/470 | 998,4 ms | 3.023,9 ms |

| Categoría positiva | Top-1 | Sin resultado |
| --- | ---: | ---: |
| `cutted` | 92,0 % | 8/100 |
| `overlapped` | 88,0 % | 12/100 |
| `singles` | 97,0 % | 3/100 |
| `transformed` | 94,0 % | 6/100 |
| `hard_mix` | 77,5 % | 9/40 |
| `composed` | 50,0 % | 15/30 |

Negativos: **0/30 falsos positivos** (30/30 sin resultado).

La latencia actual se midió con `TestClient` en proceso; la línea base se midió contra el servicio HTTP activo, así que la comparación de latencia es orientativa. La línea base es `/search`; no se compara aquí el benchmark histórico de `/compare`.