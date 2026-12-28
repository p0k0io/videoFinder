# videoFinder

Búsqueda de videos por similitud visual. Dado un clip (recortado, reescalado, girado o en espejo), encuentra de qué video indexado procede y en qué tramo. No usa un modelo entrenado: combina huellas perceptuales, alineación temporal y una puntuación heurística.

## Cómo funciona

1. **Muestreo:** FFmpeg extrae frames (2 fps al indexar, 1 fps al consultar).
2. **Preprocesado:** recorta bandas negras sólidas y descarta frames casi uniformes.
3. **Huellas:** pHash (64 bits) y BlockMeanHash (256 bits).
4. **Orientación:** la consulta se prueba en 8 variantes (4 giros, con y sin espejo).
5. **Búsqueda:** índices binarios FAISS con distancia de Hamming (máximo 10 en pHash y 50 en BlockHash).
6. **Verificación temporal:** exige cadenas de coincidencias coherentes en el tiempo.
7. **Decisión:** `/search` requiere acuerdo de ambos hashes y confianza mínima de 0,40. Si no, no devuelve resultado.

## API de búsqueda

`POST /search` recibe un vídeo en el campo multipart `file` y devuelve los
resultados ordenados por `similarity_percentage` descendente, con los rangos
de tiempo del clip consultado y del vídeo de la biblioteca. Por defecto
devuelve hasta 5 resultados. Cambia `top_k` para limitar la cantidad (de 1 a
100):

```bash
curl -X POST "http://localhost:8000/search?top_k=10" \
  -F "file=@clip.mp4"
```

`similarity_percentage` es la puntuación heurística de similitud expresada
como porcentaje, no una probabilidad estadística.

## Ejecución

Requiere Python 3.11, FFmpeg y ffprobe.

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload
python -m pytest -q
```

También incluye un `Dockerfile`.

## Evaluación

Medido en el commit `37b1e5f`, con 80 videos indexados. Los originales se repartieron con semilla fija en un grupo de ajuste y otro de prueba. La configuración se fijó con el primero y el segundo se ejecutó una sola vez.

| Categoría | Qué prueba | Aciertos Top-1 |
|---|---|---|
| cutted | Un recorte | 37/40 |
| overlapped | Ventanas solapadas | 46/48 |
| singles | Una transformación | 39/40 |
| transformed | Transformaciones combinadas | 39/40 |
| hard_mix | Recorte y transformaciones | 11/13 |
| composed | Varios originales | 1/1 |
| **Total** | | **173/182 (95,1 %)** |

- Videos equivocados en primera posición: 0.
- Consultas sin resultado: 9.
- Respuestas para videos no indexados: 0 de 59.

### Latencia

Consultas secuenciales: mediana de 1,15 s y p95 de 3,09 s. La mayor parte se va en FFmpeg (mediana 438 ms) y en el cálculo de huellas (278 ms). FAISS tarda 9 ms.

## Qué se aprendió

- Derivar giros y espejos solo en la consulta mejoró mucho la búsqueda de videos transformados.
- Leer y validar los índices en cada búsqueda era un cuello de botella; una caché en memoria redujo la media de 3,3 s a 1,2 s (benchmark anterior, con los mismos aciertos).
- `total_matches` contaba pares de evidencias en lugar de frames distintos. Se corrigió y se añadió un test.

## Limitaciones

- El benchmark es sintético y pequeño. `composed` tiene un solo caso de prueba.
- Los videos se habían usado durante el desarrollo antes de separar los grupos, así que la cifra puede ser optimista.
- 0 de 59 no significa que no vaya a haber falsos positivos.
- No se ha probado con consultas simultáneas ni con catálogos grandes.
- La confianza es una heurística, no una probabilidad.
- `/clear-all` no tiene autenticación: no expongas el servicio.

## Próximos pasos

- Evaluar con videos nuevos y reales.
- Estudiar coincidencias de un solo hash con un umbral más exigente.
- Reducir el tiempo de extracción y huellas.
- Proteger las operaciones destructivas.