import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ApiError, getRuns, getStats, TOKEN_KEY } from "../api";
import type { Run, RunFilters, Stats } from "../types";

const fmt = (n: number) => n.toLocaleString("es-MX");
const secs = (ms: number) => `${(ms / 1000).toFixed(1)} s`;
const toIso = (local: string) => (local ? new Date(local).toISOString() : undefined);

export default function Admin() {
  const [tokenInput, setTokenInput] = useState("");
  const [loggedIn, setLoggedIn] = useState(!!sessionStorage.getItem(TOKEN_KEY));
  const [stats, setStats] = useState<Stats | null>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  const [filters, setFilters] = useState<RunFilters>({ limit: 50, errors_only: false });
  const [fromLocal, setFromLocal] = useState("");
  const [toLocal, setToLocal] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function logout(message?: string) {
    sessionStorage.removeItem(TOKEN_KEY);
    setLoggedIn(false);
    setStats(null);
    setRuns([]);
    setError(message ?? null);
  }

  async function load() {
    setLoading(true);
    setError(null);
    const f: RunFilters = { ...filters, from: toIso(fromLocal), to: toIso(toLocal) };
    try {
      const [s, r] = await Promise.all([getStats({ from: f.from, to: f.to }), getRuns(f)]);
      setStats(s);
      setRuns(r);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) logout("Token incorrecto.");
      else setError(e instanceof Error ? e.message : "Error inesperado");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    if (loggedIn) load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loggedIn]);

  function login(e: FormEvent) {
    e.preventDefault();
    if (!tokenInput.trim()) return;
    sessionStorage.setItem(TOKEN_KEY, tokenInput.trim());
    setTokenInput("");
    setLoggedIn(true);
  }

  if (!loggedIn) {
    return (
      <main className="admin-login">
        <h1>Panel de administración</h1>
        {error && <div className="error-banner">{error}</div>}
        <form onSubmit={login}>
          <input type="password" placeholder="Token de administrador" value={tokenInput}
                 onChange={(e) => setTokenInput(e.target.value)} />
          <button type="submit">Entrar</button>
        </form>
      </main>
    );
  }

  return (
    <main className="admin">
      <header>
        <h1>Estadísticas</h1>
        <button onClick={() => logout()}>Salir</button>
      </header>

      {/* Filtros */}
      <section className="filters">
        <label>Desde <input type="datetime-local" value={fromLocal} onChange={(e) => setFromLocal(e.target.value)} /></label>
        <label>Hasta <input type="datetime-local" value={toLocal} onChange={(e) => setToLocal(e.target.value)} /></label>
        <label>
          <input type="checkbox" checked={!!filters.errors_only}
                 onChange={(e) => setFilters({ ...filters, errors_only: e.target.checked })} />
          Solo errores
        </label>
        <label>Modelo
          <select value={filters.model ?? ""} onChange={(e) => setFilters({ ...filters, model: e.target.value || undefined })}>
            <option value="">Todos</option>
            {stats?.by_model.map((m) => <option key={m.model} value={m.model}>{m.model}</option>)}
          </select>
        </label>
        <label>Límite
          <input type="number" min={1} max={500} value={filters.limit ?? 50}
                 onChange={(e) => setFilters({ ...filters, limit: Number(e.target.value) })} />
        </label>
        <button onClick={load} disabled={loading}>{loading ? "Cargando…" : "Aplicar"}</button>
      </section>

      {error && <div className="error-banner">{error}</div>}

      {stats && (
        <>
          {/* KPIs */}
          <section className="kpis">
            <Kpi label="Corridas" value={fmt(stats.total_runs)} />
            <Kpi label="Conversaciones" value={fmt(stats.total_conversations)} />
            <Kpi label="Tokens de entrada" value={fmt(stats.input_tokens)} />
            <Kpi label="Tokens de salida" value={fmt(stats.output_tokens)} />
            <Kpi label="Latencia promedio" value={secs(stats.avg_latency_ms)} />
            <Kpi label="Latencia p95" value={secs(stats.p95_latency_ms)} />
            <Kpi label="Cache hit" value={`${(stats.cache_hit_rate * 100).toFixed(1)} %`} />
            <Kpi label="Errores" value={fmt(stats.error_count)} />
          </section>

          {/* Gráficas */}
          <section className="charts">
            <div>
              <h2>Actividad por hora</h2>
              <ResponsiveContainer width="100%" height={220}>
                <BarChart data={stats.activity.map((a) => ({
                  hora: new Date(a.hour).toLocaleTimeString("es-MX", { hour: "2-digit", minute: "2-digit" }),
                  corridas: a.runs,
                }))}>
                  <CartesianGrid strokeDasharray="3 3" />
                  <XAxis dataKey="hora" />
                  <YAxis allowDecimals={false} />
                  <Tooltip />
                  <Bar dataKey="corridas" />
                </BarChart>
              </ResponsiveContainer>
            </div>
            <div>
              <h2>Latencia promedio por etapa</h2>
              <ResponsiveContainer width="100%" height={220}>
                <BarChart data={[
                  { etapa: "Recuperación", ms: stats.avg_retrieval_ms },
                  { etapa: "LLM", ms: stats.avg_llm_ms },
                ]}>
                  <CartesianGrid strokeDasharray="3 3" />
                  <XAxis dataKey="etapa" />
                  <YAxis />
                  <Tooltip formatter={(v) => `${fmt(Number(v))} ms`} />
                  <Bar dataKey="ms" />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </section>

          {/* Uso por modelo */}
          <section>
            <h2>Uso por modelo</h2>
            <table>
              <thead><tr><th>Modelo</th><th>Corridas</th><th>Tokens in</th><th>Tokens out</th></tr></thead>
              <tbody>
                {stats.by_model.map((m) => (
                  <tr key={m.model}>
                    <td>{m.model}</td><td>{fmt(m.runs)}</td>
                    <td>{fmt(m.input_tokens)}</td><td>{fmt(m.output_tokens)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        </>
      )}

      {/* Corridas */}
      <section>
        <h2>Corridas recientes</h2>
        <table className="runs">
          <thead>
            <tr>
              <th>Hora</th><th>Pregunta</th><th>Respuesta</th><th>Tokens in/out</th>
              <th>Latencia</th><th>Caché</th><th>Modelo</th>
            </tr>
          </thead>
          <tbody>
            {runs.map((r) => (
              <tr key={r.id} className={r.error ? "row-error" : ""}>
                <td>{new Date(r.created_at).toLocaleString("es-MX")}</td>
                <td>{r.question}</td>
                <td>
                  {r.error ? (
                    <span className="error-text">{r.error}</span>
                  ) : (
                    <details>
                      <summary>{(r.answer ?? "").slice(0, 60)}{(r.answer ?? "").length > 60 ? "…" : ""}</summary>
                      {r.answer}
                    </details>
                  )}
                </td>
                <td>{fmt(r.input_tokens)} / {fmt(r.output_tokens)}</td>
                <td>{secs(r.latency_ms)}</td>
                <td>{r.cache_hit ? "Sí" : "No"}</td>
                <td>{r.model}</td>
              </tr>
            ))}
            {runs.length === 0 && !loading && (
              <tr><td colSpan={7}>Sin corridas para estos filtros.</td></tr>
            )}
          </tbody>
        </table>
      </section>
    </main>
  );
}

function Kpi({ label, value }: { label: string; value: string }) {
  return (
    <div className="kpi">
      <span className="kpi-value">{value}</span>
      <span className="kpi-label">{label}</span>
    </div>
  );
}