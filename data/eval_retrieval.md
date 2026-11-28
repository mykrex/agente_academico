Recuperación sobre 5 preguntas con respuesta (eval_questions.sample.jsonl); top-5, híbrida = RRF (k=60) sobre el top-20 de cada método.

| Método | Consulta | Hit@5 | MRR@5 |
|---|---|---|---|
| bm25 | pregunta original (es) | 0.40 | 0.30 |
| knn | pregunta original (es) | 1.00 | 0.85 |
| hybrid | pregunta original (es) | 0.80 | 0.64 |
| bm25 | consulta traducida (en) | 1.00 | 0.87 |
| knn | consulta traducida (en) | 1.00 | 0.87 |
| hybrid | consulta traducida (en) | 1.00 | 0.87 |

Preguntas sin respuesta en el paper (1): no cuentan para Hit@5. Puntaje del top-1 (consulta en inglés) frente al promedio de las preguntas con respuesta:

| Método | top-1 sin respuesta | top-1 con respuesta (promedio) |
|---|---|---|
| bm25 | 3.818 | 6.321 |
| knn | 0.812 | 0.847 |
| hybrid | 0.033 | 0.033 |

Latencia media por búsqueda: bm25 6 ms, knn 64 ms, hybrid 5 ms.
Caché de embeddings de consultas (Redis) en esta corrida: 21 aciertos, 3 fallos.
