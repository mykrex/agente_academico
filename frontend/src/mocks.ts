import type { AskResponse, Run, Stats } from "./types";

export function mockAsk(question: string, sessionId: string | null): AskResponse {
  const base = {
    session_id: sessionId ?? crypto.randomUUID(),
    latency_ms: 1200 + Math.round(Math.random() * 800),
    cache_hit: Math.random() < 0.2,
    run_id: crypto.randomUUID(),
  };
  // Escribe "fuera" en la pregunta para simular una pregunta que el paper no responde
  if (question.toLowerCase().includes("fuera")) {
    return { ...base, answer: { answer: "No está en el artículo.", citations: [], found_in_paper: false } };
  }
  return {
    ...base,
    answer: {
      answer: `Respuesta simulada a: "${question}". Según el artículo, este es un texto de ejemplo con información relevante.`,
      citations: [
        { section: "2. Methods / 2.1 Data collection", page: 2, chunk_id: "mock-1", kind: "text" },
        { section: "3. Results", page: 4, chunk_id: "mock-2", kind: "table" },
      ],
      found_in_paper: true,
    },
  };
}

export function mockStats(): Stats {
  return {
    total_runs: 92,
    total_conversations: 17,
    input_tokens: 38381,
    output_tokens: 10421,
    avg_latency_ms: 21400,
    p95_latency_ms: 64800,
    avg_retrieval_ms: 180,
    avg_llm_ms: 21050,
    cache_hit_rate: 0.15,
    error_count: 2,
    by_model: [{ model: "nemotron-3-nano:4b", runs: 92, input_tokens: 38381, output_tokens: 10421 }],
    activity: Array.from({ length: 24 }, (_, i) => ({
      hour: new Date(Date.now() - (23 - i) * 3600_000).toISOString(),
      runs: Math.floor(Math.random() * 8),
    })),
  };
}

export function mockRuns(): Run[] {
  return Array.from({ length: 30 }, (_, i) => {
    const failed = i % 11 === 5;
    return {
      id: `run-${i}`,
      created_at: new Date(Date.now() - i * 900_000).toISOString(),
      conversation_id: `conv-${Math.floor(i / 3)}`,
      question: `¿Pregunta de ejemplo número ${i}?`,
      answer: failed ? null : `Respuesta de ejemplo ${i}, con un texto algo más largo para probar cómo se ve truncado en la tabla.`,
      found_in_paper: failed ? null : i % 7 !== 0,
      input_tokens: 300 + i * 10,
      output_tokens: 80 + i,
      latency_ms: 15000 + i * 500,
      retrieval_ms: 150 + i,
      llm_ms: 14800 + i * 500,
      cache_hit: i % 6 === 0,
      model: "nemotron-3-nano:4b",
      error: failed ? "TimeoutError: Ollama no respondió en 120 s" : null,
    };
  });
}
