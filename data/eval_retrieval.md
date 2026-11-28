Recuperación sobre 16 preguntas con respuesta (eval_questions.jsonl): text 10, table 3, figure 3. Híbrida = RRF (k=60) sobre el top-20 de cada método.

| Método | Consulta | Hit@1 | Hit@3 | Hit@5 | MRR@5 |
|---|---|---|---|---|---|
| bm25 | pregunta original (es) | 0.19 | 0.38 | 0.50 | 0.31 |
| knn | pregunta original (es) | 0.94 | 1.00 | 1.00 | 0.97 |
| hybrid | pregunta original (es) | 0.38 | 0.69 | 0.81 | 0.55 |
| bm25 | consulta traducida (en) | 0.81 | 1.00 | 1.00 | 0.89 |
| knn | consulta traducida (en) | 0.81 | 1.00 | 1.00 | 0.90 |
| hybrid | consulta traducida (en) | 0.94 | 1.00 | 1.00 | 0.96 |
| **hybrid_mixed** (agente) | BM25: traducida (en) + kNN: original (es) | 1.00 | 1.00 | 1.00 | 1.00 |

Acuerdo entre BM25 y kNN por pregunta, y aciertos de la híbrida en cada grupo (aciertos / preguntas del grupo):

| Consulta | Corte | Los dos | Solo BM25 | Solo kNN | Ninguno |
|---|---|---|---|---|---|
| pregunta original (es) | Hit@1 | 3 (híbrida 3/3) | 0 | 12 (híbrida 3/12) | 1 (híbrida 0/1) |
| pregunta original (es) | Hit@5 | 8 (híbrida 8/8) | 0 | 8 (híbrida 5/8) | 0 |
| consulta traducida (en) | Hit@1 | 11 (híbrida 11/11) | 2 (híbrida 2/2) | 2 (híbrida 2/2) | 1 (híbrida 0/1) |
| consulta traducida (en) | Hit@5 | 16 (híbrida 16/16) | 0 | 0 | 0 |

Posición del primer chunk correcto en el top-5 (– = no aparece):

| Pregunta | Tipo | Esperado | bm25 es | knn es | hybrid es | bm25 en | knn en | hybrid en | hybrid_mixed |
|---|---|---|---|---|---|---|---|---|---|
| q01 | text | 3.2.8. SCTP | 1 | 1 | 1 | 1 | 2 | 1 | 1 |
| q02 | text | 3.3.8. Agriculture | 5 | 1 | 2 | 2 | 1 | 1 | 1 |
| q03 | text | 4. Security attacks in internet of thing | 2 | 1 | 1 | 1 | 1 | 1 | 1 |
| q04 | text | 5. Security issue address using machine  | – | 1 | 4 | 1 | 1 | 1 | 1 |
| q05 | text | 6. Security issue address using artifici | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| q06 | text | 7. Security issue address using blockcha | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| q07 | text | 8.1.3. Critical analysis of artificial i | – | 1 | – | 3 | 1 | 1 | 1 |
| q08 | text | 8.2. Research challenges | – | 1 | – | 1 | 1 | 1 | 1 |
| q09 | text | 9. Conclusion | – | 1 | 4 | 1 | 3 | 1 | 1 |
| q10 | text | 3.1. IoT infrastructure | – | 1 | 2 | 1 | 1 | 1 | 1 |
| q11 | table | Table 2 | – | 1 | 2 | 1 | 1 | 1 | 1 |
| q12 | table | Table 6 | – | 1 | 1 | 1 | 1 | 1 | 1 |
| q13 | table | Table 8 | 5 | 2 | 3 | 1 | 1 | 1 | 1 |
| q14 | figure | Fig. 1 | 2 | 1 | 2 | 1 | 1 | 1 | 1 |
| q15 | figure | Fig. 4 | – | 1 | – | 3 | 2 | 3 | 1 |
| q16 | figure | Fig. 7 | 2 | 1 | 1 | 1 | 1 | 1 | 1 |

Preguntas sin respuesta en el paper (4): no cuentan para los Hit@k. Puntaje del top-1 con la consulta en inglés (mín.–máx. y promedio):

| Método | Sin respuesta | Con respuesta |
|---|---|---|
| bm25 | 2.432–6.099 (prom. 3.894) | 2.761–17.068 (prom. 7.718) |
| knn | 0.735–0.782 (prom. 0.752) | 0.758–0.889 (prom. 0.834) |
| hybrid | 0.032–0.033 (prom. 0.032) | 0.032–0.033 (prom. 0.033) |

Latencia media por búsqueda: bm25 3 ms, knn 3 ms, hybrid 4 ms, hybrid_mixed 4 ms.
Caché de embeddings de consultas (Redis) en esta corrida: 100 aciertos, 0 fallos.
