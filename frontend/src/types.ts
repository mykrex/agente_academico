export type ChunkKind = "text" | "table" | "figure";
 
export interface Citation {
  section: string;
  page: number;
  chunk_id: string;
  kind: ChunkKind;
}
 
export interface Answer {
  answer: string;
  citations: Citation[];
  found_in_paper: boolean;
}
 
// POST /api/ask
export interface AskRequest {
  question: string;
  session_id: string | null;
}
 
export interface AskResponse {
  answer: Answer;
  session_id: string;
  latency_ms: number;
  cache_hit: boolean;
  run_id: string;
}
 
// GET /api/admin/stats   (header X-Admin-Token)
export interface ModelUsage {
  model: string;
  runs: number;
  input_tokens: number;
  output_tokens: number;
}
 
export interface ActivityPoint {
  hour: string; // fecha ISO
  runs: number;
}
 
export interface Stats {
  total_runs: number;
  total_conversations: number;
  input_tokens: number;
  output_tokens: number;
  avg_latency_ms: number;
  p95_latency_ms: number;
  avg_retrieval_ms: number;
  avg_llm_ms: number;
  cache_hit_rate: number; // 0..1
  error_count: number;
  by_model: ModelUsage[];
  activity: ActivityPoint[];
}
 
// GET /api/admin/runs   (header X-Admin-Token)
export interface Run {
  id: string;
  created_at: string;
  conversation_id: string | null;
  question: string;
  answer: string | null;
  found_in_paper: boolean | null;
  input_tokens: number;
  output_tokens: number;
  latency_ms: number;
  retrieval_ms: number;
  llm_ms: number;
  cache_hit: boolean;
  model: string;
  error: string | null;
}
 
export interface RunFilters {
  limit?: number;
  errors_only?: boolean;
  model?: string;
  from?: string; // ISO
  to?: string;   // ISO
}
 