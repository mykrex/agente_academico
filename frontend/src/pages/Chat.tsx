import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { ApiError, ask } from "../api";
import type { Citation } from "../types";

interface Message {
  role: "user" | "assistant";
  text: string;
  citations?: Citation[];
  found?: boolean;
  latencyMs?: number;
  cacheHit?: boolean;
}

const SESSION_KEY = "session_id";
const MESSAGES_KEY = "chat_messages";
const EXAMPLES = [
  "¿Cuáles son las tres tecnologías emergentes que los autores concluyen que pueden hacer más seguros los sistemas IoT?",
  "¿Qué ejemplo dan los autores de una decisión que debe tomarse antes de que ocurra el evento, para justificar el uso de aprendizaje automático en IoT?",
  "¿Qué modelos de aprendizaje automático se compararon para predecir ataques como DoS, escaneo y espionaje en sensores IoT?",
  "¿Qué cuatro áreas de aplicación IoT se conectan a la red blockchain en la figura?",
  "¿Qué porcentaje de exactitud alcanza el mejor modelo de ML para detectar ataques DoS en el survey?",
];

const KIND_LABEL: Record<Citation["kind"], string> = { text: "Texto", table: "Tabla", figure: "Figura" };

export default function Chat() {
  const [messages, setMessages] = useState<Message[]>(
    () => JSON.parse(sessionStorage.getItem(MESSAGES_KEY) ?? "[]")
  );
  const [sessionId, setSessionId] = useState<string | null>(() => sessionStorage.getItem(SESSION_KEY));
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    sessionStorage.setItem(MESSAGES_KEY, JSON.stringify(messages));
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, busy]);

  useEffect(() => {
    if (!busy) return;
    setElapsed(0);
    const id = setInterval(() => setElapsed((s) => s + 1), 1000);
    return () => clearInterval(id);
  }, [busy]);

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    void send(input);
  }

  async function send(raw: string) {
    const question = raw.trim();
    if (!question || busy) return;

    setMessages((m) => [...m, { role: "user", text: question }]);
    setInput("");
    setBusy(true);
    setError(null);

    try {
      const res = await ask({ question, session_id: sessionId });
      setSessionId(res.session_id);
      sessionStorage.setItem(SESSION_KEY, res.session_id);
      setMessages((m) => [
        ...m,
        {
          role: "assistant",
          text: res.answer.answer,
          citations: res.answer.citations,
          found: res.answer.found_in_paper,
          latencyMs: res.latency_ms,
          cacheHit: res.cache_hit,
        },
      ]);
    } catch (err) {
      setMessages((m) => m.slice(0, -1)); // quitar la pregunta que falló
      setInput(question);                  // devolverla al cuadro de texto
      if (err instanceof ApiError && err.status === 429) {
        setError("Demasiadas preguntas seguidas. Espera un momento e intenta de nuevo.");
      } else if (err instanceof ApiError && err.status === 0) {
        setError(err.message);
      } else {
        setError(`El servidor respondió con un error: ${err instanceof Error ? err.message : "desconocido"}`);
      }
    } finally {
      setBusy(false);
    }
  }

  function newConversation() {
    setMessages([]);
    setSessionId(null);
    setError(null);
    sessionStorage.removeItem(SESSION_KEY);
    sessionStorage.removeItem(MESSAGES_KEY);
  }

  return (
    <main className="chat">
      <header>
        <h1>Agente académico</h1>
        <button onClick={newConversation} disabled={busy}>Nueva conversación</button>
      </header>

      <section className="messages">
        {messages.length === 0 && (
          <div className="empty">
            <p>Escribe tu pregunta sobre el artículo, o prueba un ejemplo:</p>
            <ul className="examples">
              {EXAMPLES.map((q) => (
                <li key={q}>
                  <button type="button" onClick={() => send(q)} disabled={busy}>{q}</button>
                </li>
              ))}
            </ul>
          </div>
        )}

        {messages.map((m, i) => (
          <div key={i} className={`bubble ${m.role} ${m.found === false ? "not-found" : ""}`}>
            <p>{m.text}</p>

            {m.role === "assistant" && m.found !== false && m.citations && m.citations.length > 0 && (
              <ul className="citations">
                {m.citations.map((c) => (
                  <li key={c.chunk_id}>
                    <span className="kind">{KIND_LABEL[c.kind]}</span> § {c.section} · p. {c.page}
                  </li>
                ))}
              </ul>
            )}

            {m.role === "assistant" && m.found === false && (
              <small>Sin evidencia en el artículo.</small>
            )}

            {m.role === "assistant" && m.latencyMs !== undefined && (
              <small className="meta">
                {(m.latencyMs / 1000).toFixed(1)} s{m.cacheHit ? " · desde caché" : ""}
              </small>
            )}
          </div>
        ))}

        {busy && (
          <div className="bubble assistant loading">
            <p>Buscando en el artículo y redactando la respuesta… {elapsed} s</p>
          </div>
        )}
        <div ref={bottomRef} />
      </section>

      {error && (
        <div className="error-banner" role="alert">
          {error} <button onClick={() => setError(null)}>×</button>
        </div>
      )}

      <form onSubmit={onSubmit}>
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Escribe tu pregunta…"
          disabled={busy}
        />
        <button type="submit" disabled={busy || !input.trim()}>Enviar</button>
      </form>
    </main>
  );
}