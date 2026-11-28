import type { AskRequest, AskResponse, Run, RunFilters, Stats } from "./types";
import { mockAsk, mockRuns, mockStats } from "./mocks";

const USE_MOCK = import.meta.env.VITE_USE_MOCK === "true";
export const TOKEN_KEY = "admin_token";

export class ApiError extends Error {
  status: number; // 0 = no hubo conexión
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

const delay = (ms: number) => new Promise((r) => setTimeout(r, ms));

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`/api${path}`, init);
  } catch {
    throw new ApiError(0, "No se pudo conectar con el servidor.");
  }
  if (!res.ok) {
    let detail = `Error ${res.status}`;
    try {
      const body = await res.json();
      if (body?.detail) {
        detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
      }
    } catch {
      /* respuesta sin JSON */
    }
    throw new ApiError(res.status, detail);
  }
  return (await res.json()) as T;
}

function toQuery(filters: RunFilters): string {
  const params = new URLSearchParams();
  Object.entries(filters).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== "") params.set(key, String(value));
  });
  const s = params.toString();
  return s ? `?${s}` : "";
}

function adminHeaders(): HeadersInit {
  return { "X-Admin-Token": sessionStorage.getItem(TOKEN_KEY) ?? "" };
}

// En modo mock, el token "incorrecto" simula un 401
function checkMockToken() {
  const t = sessionStorage.getItem(TOKEN_KEY);
  if (!t || t === "incorrecto") throw new ApiError(401, "Token inválido");
}

export async function ask(req: AskRequest): Promise<AskResponse> {
  if (USE_MOCK) {
    await delay(1500);
    const q = req.question.toLowerCase();
    if (q.includes("error500")) throw new ApiError(500, "Error simulado del servidor");
    if (q.includes("error429")) throw new ApiError(429, "Rate limit simulado");
    return mockAsk(req.question, req.session_id);
  }
  return request<AskResponse>("/ask", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });
}

export async function getStats(filters: Pick<RunFilters, "from" | "to">): Promise<Stats> {
  if (USE_MOCK) {
    await delay(400);
    checkMockToken();
    return mockStats();
  }
  return request<Stats>(`/admin/stats${toQuery(filters)}`, { headers: adminHeaders() });
}

export async function getRuns(filters: RunFilters): Promise<Run[]> {
  if (USE_MOCK) {
    await delay(400);
    checkMockToken();
    let runs = mockRuns();
    if (filters.errors_only) runs = runs.filter((r) => r.error);
    if (filters.model) runs = runs.filter((r) => r.model === filters.model);
    return runs.slice(0, filters.limit ?? 50);
  }
  return request<Run[]>(`/admin/runs${toQuery(filters)}`, { headers: adminHeaders() });
}