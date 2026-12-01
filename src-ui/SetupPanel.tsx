import { useEffect, useState } from "react";
import { useCompanionStore, useStatusStore, useUIStore } from "./stores";

const API = "/api";

/** The model Locket is built around. */
const INKLING = "inkling-2-mini:latest";
const MEMORY_MODEL = "nomic-embed-text:latest";

async function apiGet<T>(path: string): Promise<T> {
  const r = await fetch(`${API}${path}`);
  if (!r.ok) throw new Error(`${path}: ${r.status}`);
  return r.json();
}
async function apiPost<T>(path: string, body?: unknown): Promise<T> {
  const r = await fetch(`${API}${path}`, {
    method: "POST",
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!r.ok) throw new Error(`${path}: ${r.status}`);
  return r.json();
}

interface PullJob {
  id: string;
  model: string;
  status: string;
  progress_pct: number;
  bytes_done: number;
  bytes_total: number;
  error: string | null;
}

interface Tier {
  min_ram_gb: number;
  model: string;
  label: string;
  size_gb: number;
  ram_needed: string;
  why: string;
}

interface Hardware {
  platform: string;
  arch: string;
  total_ram_gb: number;
  available_ram_gb: number;
  gpu_hint: string;
  recommended_model: string;
  recommended_label: string;
  recommended_size_gb: number;
  recommended_why: string;
  tiers: Tier[];
  memory_model: string;
}

interface SystemStatus {
  ollama_installed?: boolean;
  ollama_running?: boolean;
  models?: string[];
  ready_to_chat?: boolean;
  [k: string]: unknown;
}

function gb(bytes: number): string {
  if (!bytes) return "";
  return `${(bytes / 1e9).toFixed(1)} GB`;
}

export function SetupPanel() {
  const showToast = useUIStore((s) => s.showToast);
  const { refreshAll } = useStatusStore();
  const { roster } = useCompanionStore();

  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [hw, setHw] = useState<Hardware | null>(null);
  const [job, setJob] = useState<PullJob | null>(null);
  const [busy, setBusy] = useState(false);
  const [installed, setInstalled] = useState<string[]>([]);

  async function load() {
    try {
      const st = await apiGet<SystemStatus>("/system/status");
      setStatus(st);
      try {
        setHw(await apiGet<Hardware>("/system/hardware"));
      } catch {
        setHw(null);
      }
      const models = await apiGet<{ name: string }[]>("/ollama/models");
      setInstalled(models.map((m) => m.name));
    } catch {
      setStatus(null);
    }
  }

  useEffect(() => {
    void load();
  }, []);

  // Poll the pull job while it runs.
  useEffect(() => {
    if (!job || job.status === "done" || job.status === "error" || job.status === "cancelled") {
      return;
    }
    const id = setInterval(async () => {
      try {
        const j = await apiGet<PullJob>(`/models/pull/${job.id}`);
        setJob(j);
        if (j.status === "done") {
          showToast("✓ Model installed");
          void load();
          void refreshAll();
        }
        if (j.status === "error") showToast(`✗ ${j.error ?? "install failed"}`, "err");
      } catch {
        /* keep polling */
      }
    }, 1500);
    return () => clearInterval(id);
  }, [job, showToast, refreshAll]);

  const ollamaRunning = status?.ollama_running ?? false;
  const hasInkling = installed.some((m) => m.startsWith("inkling-2-mini"));
  const hasMemory = installed.some((m) => m.startsWith("nomic-embed-text"));
  const chatModelReady = hw
    ? installed.some((m) => m === hw.recommended_model)
    : hasInkling;
  const done = ollamaRunning && chatModelReady && hasMemory;

  async function install(model: string) {
    setBusy(true);
    try {
      const res = await apiPost<{ job_id?: string; already_installed?: boolean }>("/models/pull", { model });
      if (res.already_installed) {
        showToast(`✓ ${model} is already installed`);
        void load();
      } else if (res.job_id) {
        setJob({
          id: res.job_id, model, status: "running", progress_pct: 0,
          bytes_done: 0, bytes_total: 0, error: null,
        });
      }
    } catch (e) {
      showToast(`✗ ${e}`, "err");
    } finally {
      setBusy(false);
    }
  }

  async function launchOllama() {
    try {
      await apiPost("/system/launch-ollama");
      showToast("Opening Ollama…");
      setTimeout(() => void load(), 4000);
    } catch (e) {
      showToast(`✗ ${e}`, "err");
    }
  }

  const steps = [
    {
      n: 1,
      title: "Install Ollama",
      body: "Ollama is the free, local engine Locket runs on. It never sends your conversations anywhere — it runs on this computer.",
      done: ollamaRunning,
      action: ollamaRunning ? null : (
        <>
          <a className="primary" href="https://ollama.com/download" target="_blank" rel="noreferrer">
            Download Ollama
          </a>
          <button className="secondary" onClick={() => void launchOllama()}>
            Open Ollama
          </button>
        </>
      ),
    },
    {
      n: 2,
      title: hw ? `Install ${hw.recommended_label}` : "Install the chat model",
      body: hw
        ? `${hw.recommended_why} It is about ${hw.recommended_size_gb} GB to download, and this machine has ${hw.total_ram_gb} GB of memory. ${hw.gpu_hint}`
        : "Inkling is the model Locket is built around. On a smaller machine we will pick something lighter.",
      done: hw ? installed.some((m) => m === hw.recommended_model) : hasInkling,
      action: hw && installed.some((m) => m === hw.recommended_model) ? null : (
        <button className="primary" disabled={busy}
          onClick={() => void install(hw ? hw.recommended_model : INKLING)}>
          {hw ? `Install ${hw.recommended_label}` : "Install Inkling"}
        </button>
      ),
    },
    {
      n: 3,
      title: "Install the memory model",
      body: "A small 274 MB model that lets Locket search what it remembers about you. Without it, memory still works, but search does not.",
      done: hasMemory,
      action: hasMemory ? null : (
        <button className="primary" disabled={busy} onClick={() => void install(MEMORY_MODEL)}>
          Install memory model
        </button>
      ),
    },
  ];

  return (
    <div className="panel" style={{ padding: "20px 24px", overflowY: "auto", maxWidth: 860 }}>
      <h2 style={{ marginBottom: 4 }}>Set up Locket</h2>
      <p style={{ color: "var(--text-muted)", fontSize: 13, marginTop: 0 }}>
        Three steps, once. Everything after this works offline, with no account and no subscription.
      </p>

      {job && job.status !== "done" && job.status !== "error" && job.status !== "cancelled" && (
        <div style={{
          border: "1px solid var(--border)", borderRadius: 10, padding: "12px 14px", margin: "14px 0",
          background: "var(--bg-secondary)",
        }}>
          <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, marginBottom: 6 }}>
            <span>Installing {job.model}</span>
            <span style={{ color: "var(--text-muted)" }}>
              {job.progress_pct > 0 ? `${job.progress_pct}%` : "starting…"}
              {job.bytes_total ? ` · ${gb(job.bytes_done)} / ${gb(job.bytes_total)}` : ""}
            </span>
          </div>
          <div style={{ height: 6, background: "var(--border)", borderRadius: 3, overflow: "hidden" }}>
            <div style={{ width: `${Math.max(2, job.progress_pct)}%`, height: "100%", background: "var(--accent, #6c8cff)" }} />
          </div>
          <p style={{ fontSize: 11, color: "var(--text-muted)", margin: "8px 0 0" }}>
            This is a one-time download. You can close the app and pick it up later — the download continues in Ollama.
          </p>
        </div>
      )}

      {steps.map((s) => (
        <div
          key={s.n}
          style={{
            display: "flex", gap: 14, alignItems: "flex-start", padding: "14px 0",
            borderBottom: "1px solid var(--border)",
          }}
        >
          <div
            style={{
              width: 26, height: 26, borderRadius: "50%", flexShrink: 0,
              background: s.done ? "#3f7d55" : "var(--bg-secondary)",
              border: "1px solid var(--border)",
              display: "flex", alignItems: "center", justifyContent: "center",
              fontSize: 12, fontWeight: 700, marginTop: 2,
            }}
          >
            {s.done ? "✓" : s.n}
          </div>
          <div style={{ flex: 1, minWidth: 0 }}>
            <div style={{ fontWeight: 600 }}>{s.title}</div>
            <p style={{ fontSize: 12.5, color: "var(--text-muted)", margin: "4px 0 10px", lineHeight: 1.5 }}>
              {s.body}
            </p>
            {s.action}
          </div>
        </div>
      ))}

      {hw && hw.tiers && (
        <div style={{ marginTop: 22 }}>
          <h3>Other sizes</h3>
          <p style={{ fontSize: 12.5, color: "var(--text-muted)", marginTop: 0 }}>
            The same app works with a lighter model if your machine is smaller, or a heavier one if it is not.
            Your companion keeps his personality whichever model you give him — it lives in his soul file, not in the model.
          </p>
          <div style={{ border: "1px solid var(--border)", borderRadius: 8, overflow: "hidden" }}>
            {hw.tiers.map((tier) => {
              const installedHere = installed.some((m) => m === tier.model);
              const recommended = tier.model === hw.recommended_model;
              return (
                <div
                  key={tier.model}
                  style={{
                    padding: "10px 12px", borderBottom: "1px solid var(--border)",
                    display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12,
                  }}
                >
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontWeight: 500 }}>
                      {tier.label}
                      {recommended && (
                        <span style={{ fontSize: 11, marginLeft: 8, color: "var(--text-muted)" }}>
                          recommended for this machine
                        </span>
                      )}
                    </div>
                    <div style={{ fontSize: 11, color: "var(--text-muted)" }}>
                      {tier.size_gb} GB · needs {tier.ram_needed} · {tier.why}
                    </div>
                  </div>
                  {installedHere ? (
                    <span style={{ fontSize: 12, color: "var(--text-muted)" }}>installed</span>
                  ) : (
                    <button className="secondary" style={{ fontSize: 11 }} disabled={busy}
                      onClick={() => void install(tier.model)}>
                      Install
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}

      <div style={{ marginTop: 20 }}>
        {done && roster.length === 0 && (
          <>
            <h3>Ready</h3>
            <p style={{ fontSize: 13, color: "var(--text-muted)" }}>
              Inkling is installed and running on this machine. Create him next — the soul templates in
              the Keeper Kit are a good place to start.
            </p>
            <button className="primary" onClick={() => useUIStore.getState().openWizard()}>
              ✦ Create him
            </button>
          </>
        )}
        {done && roster.length > 0 && (
          <p style={{ fontSize: 13, color: "var(--text-muted)" }}>
            Everything is installed. Your companions are in the sidebar.
          </p>
        )}
        {!done && (
          <p style={{ fontSize: 12.5, color: "var(--text-muted)" }}>
            Steps 2 and 3 need Ollama running. If the download button does nothing, open Ollama first — it
            starts the local server Locket talks to.
          </p>
        )}
      </div>
    </div>
  );
}
