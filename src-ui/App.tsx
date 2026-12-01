import { useEffect } from "react";

declare global {
  interface Window {
    __cardioExportFormat?: "json" | "png";
    __cardioOpenImport?: () => void;
    __locketTriggerExport?: () => void;
  }
}
import { useTranslation } from "react-i18next";
import {
  useCompanionStore,
  useStatusStore,
  useUIStore,
} from "./stores";
import { Sidebar } from "./Sidebar";
import { ChatPanel } from "./ChatPanel";
import { MemoryPanel } from "./MemoryPanel";
import { SettingsPanel } from "./SettingsPanel";
import { ModelsPanel } from "./ModelsPanel";
import { CardIOPanel } from "./CardIOPanel";
import { CompanionWizard } from "./CompanionWizard";
import { BackupPanel } from "./BackupPanel";
import { EditCompanionPanel } from "./EditCompanionPanel";
import { InnerLifePanel } from "./InnerLifePanel";
import { DiaryPanel } from "./DiaryPanel";
import { KeeperPanel } from "./KeeperPanel";
import { SetupPanel } from "./SetupPanel";

function StatusBar() {
  const { ollama, appInfo } = useStatusStore();

  return (
    <div className="status-bar">
      <div className="status-bar-status">
        {ollama?.healthy ? (
          <>
            <span className="dot ok" />
            <span>Ollama connected</span>
            <span className="dim" style={{ fontFamily: "SF Mono, Menlo, monospace" }}>· {ollama.url}</span>
          </>
        ) : ollama === null ? (
          <>
            <span className="dot warn" />
            <span>Checking Ollama…</span>
          </>
        ) : (
          <>
            <span className="dot err" />
            <span>Ollama unreachable</span>
            <span className="dim">· {ollama.error ?? ollama.url}</span>
          </>
        )}
      </div>
      <div className="status-bar-version">
        <span className="dim">Locket</span>
        <span className="dim">v{appInfo?.version ?? "…"}</span>
        <span className="dim">·</span>
        <span className="dim">{appInfo?.platform ?? ""}</span>
      </div>
    </div>
  );
}

function Tabs() {
  const { t } = useTranslation();
  const { activeTab, setTab } = useUIStore();
  const tabs = [
    { id: "chat", label: t("nav.chat") },
    { id: "setup", label: "Set up" },
    { id: "keep", label: "Keep him" },
    { id: "memory", label: t("nav.memory") },
    { id: "diary", label: t("nav.diary", "Diary") },
    { id: "inner", label: t("nav.inner", "Inner life") },
    { id: "models", label: t("nav.models") },
    { id: "cards", label: t("nav.cards") },
    { id: "settings", label: t("nav.settings") },
  ] as const;
  return (
    <div className="tabs">
      {tabs.map((tt) => (
        <button
          key={tt.id}
          className={`tab ${tt.id === activeTab ? "active" : ""}`}
          onClick={() => setTab(tt.id)}
        >
          {tt.label}
        </button>
      ))}
    </div>
  );
}

function Toast() {
  const toast = useUIStore((s) => s.toast);
  if (!toast) return null;
  return (
    <div className={`toast ${toast.kind}`} key={toast.id}>
      {toast.text}
    </div>
  );
}

export default function App() {
  const { refreshAll } = useStatusStore();
  const { activeTab, showWizard, closeWizard, showBackup, closeBackup, editingId, closeEditor, showToast } = useUIStore();
  const { fetchRoster } = useCompanionStore();

  useEffect(() => {
    void refreshAll();
    void fetchRoster();
  }, [refreshAll, fetchRoster]);

  // Expose a single export trigger for the native menu (File → Export Active Card…)
  // and the Cmd/Ctrl-Shift-E shortcut. Replaces the old flow that opened a
  // hidden pywebview window just to receive the file download.
  useEffect(() => {
    window.__locketTriggerExport = () => {
      const id = useCompanionStore.getState().activeId;
      if (!id) return;
      const c = useCompanionStore.getState().roster.find((x) => x.id === id);
      if (!c) return;
      const fmt = window.__cardioExportFormat || "json";
      const url = `/api/companions/${id}/export?format=${fmt}`;
      const a = document.createElement("a");
      a.href = url;
      a.download = `${c.name.replace(/[^A-Za-z0-9_-]+/g, "_") || "companion"}.${fmt}`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
    };
    return () => {
      delete window.__locketTriggerExport;
    };
  }, []);

  // Global keyboard shortcuts (Cmd/Ctrl-N, Cmd/Ctrl-E, Cmd/Ctrl-1..6)
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      const mod = e.metaKey || e.ctrlKey;
      if (!mod) return;
      const k = e.key.toLowerCase();
      if (k === "n" && !e.shiftKey) { e.preventDefault(); useUIStore.getState().openWizard(); return; }
      if (k === "e" && !e.shiftKey) {
        e.preventDefault();
        const id = useCompanionStore.getState().activeId;
        if (id) useUIStore.getState().openEditor(id);
        return;
      }
      if (k === "i" && !e.shiftKey) {
        e.preventDefault();
        useUIStore.getState().setTab("cards");
        return;
      }
      if (k === "e" && e.shiftKey) {
        e.preventDefault();
        window.__locketTriggerExport?.();
        return;
      }
      if (k === "b" && !e.shiftKey) {
        e.preventDefault();
        useUIStore.getState().openBackup();
        return;
      }
      if (k === "r" && !e.shiftKey) {
        e.preventDefault();
        window.location.reload();
        return;
      }
      if (k >= "1" && k <= "6" && !e.shiftKey) {
        e.preventDefault();
        const tabs = ["chat", "memory", "keep", "models", "cards", "settings"] as const;
        useUIStore.getState().setTab(tabs[parseInt(k) - 1]);
        return;
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, []);

  // (v0.15 — the wizard no longer needs server-side quiz constants.
  // It loads Enneagram types + quiz questions on its own.)

  // First run: if Ollama is not set up yet, open the setup walkthrough
  // rather than an empty chat window. Only once — after that the user
  // picks their own tab.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const r = await fetch("/api/system/status");
        if (!r.ok) return;
        const st = await r.json();
        const empty = !(st.models_installed || []).some(
          (m: string) => !m.startsWith("nomic-embed") && !m.includes("image") && !m.includes("z-image")
        );
        if (!cancelled && !st.setup_complete && empty) {
          useUIStore.getState().setTab("setup");
        }
      } catch {
        /* the banner handles an offline server */
      }
    })();
    return () => { cancelled = true; };
  }, []);

  // Heartbeat poll — every 5s. Detects when the FastAPI server is offline
  // and shows a clear banner instead of a hanging spinner.
  const { checkHeartbeat } = useStatusStore();
  useEffect(() => {
    void checkHeartbeat();
    const id = setInterval(() => { void checkHeartbeat(); }, 5000);
    return () => clearInterval(id);
  }, [checkHeartbeat]);

  return (
    <div className="app">
      <Sidebar />
      <div className="main">
        {!useStatusStore.getState().apiOnline && (
          <div className="api-offline-banner">
            <span className="api-offline-icon">⚠</span>
            <span><strong>Server offline</strong> — the Locket API isn't responding. Restart the app to recover. Recent changes are still saved locally.</span>
          </div>
        )}
        <StatusBar />
        <Tabs />
        {activeTab === "chat" && <ChatPanel />}
        {activeTab === "setup" && <SetupPanel />}
        {activeTab === "memory" && <MemoryPanel />}
        {activeTab === "diary" && <DiaryPanel />}
        {activeTab === "inner" && <InnerLifePanel />}
        {activeTab === "keep" && <KeeperPanel />}
        {activeTab === "models" && <ModelsPanel />}
        {activeTab === "cards" && <CardIOPanel />}
        {activeTab === "settings" && <SettingsPanel />}
      </div>
      {showWizard && (
        <CompanionWizard
          onClose={closeWizard}
          onCreated={() => {
            closeWizard();
            showToast("✦ Companion created");
          }}
        />
      )}
      {showBackup && (
        <BackupPanel
          onClose={closeBackup}
          showToast={(msg) => showToast(msg, "ok")}
        />
      )}
      {editingId && (
        <EditCompanionPanel
          companionId={editingId}
          onClose={closeEditor}
        />
      )}
      <Toast />
    </div>
  );
}
