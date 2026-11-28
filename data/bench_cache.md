Latencia de POST /ask (5 preguntas de primer turno; 1 sin caché + 3 con caché cada una). Latencia = `latency_ms` de la respuesta (tiempo total dentro de la API).

| Caso | Requests | Promedio (ms) | p95 (ms) |
|---|---|---|---|
| Sin caché (corre el agente) | 5 | 11,980 | 13,064 |
| Con caché de Redis | 15 | 6.3 | 15.0 |

Con caché la respuesta es ~1,892 veces más rápida.

| Pregunta | Sin caché (ms) | Con caché, promedio (ms) |
|---|---|---|
| q02 (text) | 10,310 | 9.7 |
| q06 (text) | 13,064 | 6.3 |
| q12 (table) | 12,913 | 6.0 |
| q16 (figure) | 11,630 | 4.7 |
| q17 (none) | 11,984 | 5.0 |
