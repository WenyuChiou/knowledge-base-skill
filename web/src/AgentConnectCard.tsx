import { useEffect, useId, useMemo, useRef, useState } from "react";
import { detectWebMcpAvailability, useWebMcpBridgeStatus } from "./webmcp";
import type { Translate } from "./i18n";
import type { Locale } from "./types";

export interface AgentConnectCardProps {
  locale: Locale;
  t: Translate;
  compact?: boolean;
  workspaceRoot?: string;
}

const DEFAULT_MCP_WORKSPACE_ROOT = "/path/to/your/workspace";

export function buildMcpClientConfigSnippet(workspaceRoot?: string): string {
  const rootArg = workspaceRoot?.trim() || DEFAULT_MCP_WORKSPACE_ROOT;
  const args = ["--root", rootArg];
  return JSON.stringify(
    {
      mcpServers: {
        "research-hub": {
          command: "research-hub-mcp",
          args,
        },
      },
    },
    null,
    2,
  );
}

export function AgentConnectCard({
  t,
  compact = false,
  workspaceRoot,
}: AgentConnectCardProps) {
  const rootInputId = useId();
  const availability = useMemo(() => detectWebMcpAvailability(), []);
  const bridgeStatus = useWebMcpBridgeStatus();
  const [customRoot, setCustomRoot] = useState("");
  const suppliedRoot = workspaceRoot?.trim() || "";
  const effectiveRoot = suppliedRoot || customRoot.trim();
  const snippet = useMemo(
    () => buildMcpClientConfigSnippet(effectiveRoot),
    [effectiveRoot],
  );
  const [copyState, setCopyState] = useState<"idle" | "copied" | "failed">("idle");
  const resetTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (resetTimerRef.current !== null) {
        window.clearTimeout(resetTimerRef.current);
      }
    };
  }, []);

  async function handleCopyConfig() {
    if (resetTimerRef.current !== null) {
      window.clearTimeout(resetTimerRef.current);
      resetTimerRef.current = null;
    }
    if (
      typeof navigator === "undefined" ||
      !navigator.clipboard ||
      typeof navigator.clipboard.writeText !== "function"
    ) {
      setCopyState("failed");
      return;
    }
    try {
      await navigator.clipboard.writeText(snippet);
      setCopyState("copied");
      resetTimerRef.current = window.setTimeout(() => {
        setCopyState("idle");
        resetTimerRef.current = null;
      }, 3000);
    } catch {
      setCopyState("failed");
    }
  }

  let webMcpLabel = t("agentConnectWebMcpStandby");
  let webMcpTone = "is-standby";
  let webMcpLed = "is-configured";
  if (bridgeStatus.attempted && bridgeStatus.registeredCount > 0 && bridgeStatus.failedCount === 0) {
    webMcpLabel = `${t("agentConnectWebMcpLive")} · ${bridgeStatus.registeredCount}`;
    webMcpTone = "is-live";
    webMcpLed = "is-ok";
  } else if (bridgeStatus.attempted && bridgeStatus.apiDetected && bridgeStatus.registeredCount === 0) {
    webMcpLabel = t("agentConnectWebMcpFailed");
    webMcpTone = "is-failed";
    webMcpLed = "is-warn";
  } else if (bridgeStatus.attempted && bridgeStatus.registeredCount > 0 && bridgeStatus.failedCount > 0) {
    webMcpLabel = `${t("agentConnectWebMcpPartial")} · ${bridgeStatus.registeredCount}`;
    webMcpTone = "is-live";
    webMcpLed = "is-warn";
  } else if (availability.available) {
    webMcpLabel = t("agentConnectWebMcpDetected");
    webMcpTone = "is-live";
    webMcpLed = "is-ok";
  }

  const statusText =
    copyState === "copied"
      ? t("agentConnectCopied")
      : copyState === "failed"
        ? t("agentConnectCopyFailed")
        : "";

  return (
    <section
      className={`agent-connect-card${compact ? " is-compact" : ""}`}
      aria-label={t("agentConnectTitle")}
    >
      <div className="agent-connect-head">
        <div>
          <h4 className="agent-connect-title">{t("agentConnectTitle")}</h4>
          <p className="agent-connect-desc">{t("agentConnectDesc")}</p>
        </div>
        <div className="agent-connect-badges">
          <span className={`agent-connect-pill ${webMcpTone}`}>
            <span className={`settings-led ${webMcpLed}`} aria-hidden="true" />
            <span>{webMcpLabel}</span>
          </span>
          <span className="agent-connect-pill is-stdio">
            <span className="settings-led is-configured" aria-hidden="true" />
            <span>{t("agentConnectStdioReady")}</span>
          </span>
        </div>
      </div>

      <div className="agent-connect-channels">
        <div className="agent-connect-channel">
          <div className="agent-connect-channel-title">
            {t("agentConnectWebMcpLabel")}
          </div>
          <p className="agent-connect-channel-copy">
            {t("agentConnectWebMcpHint")}
          </p>
        </div>
        <div className="agent-connect-channel">
          <div className="agent-connect-channel-title">
            {t("agentConnectStdioLabel")}
          </div>
          <p className="agent-connect-channel-copy">
            {t("agentConnectStdioHint")}
          </p>
        </div>
      </div>

      {!suppliedRoot && (
        <div className="agent-connect-root">
          <label className="agent-connect-root-label" htmlFor={rootInputId}>
            {t("agentConnectRootLabel")}
          </label>
          <input
            id={rootInputId}
            type="text"
            className="agent-connect-root-input"
            value={customRoot}
            onChange={(event) => setCustomRoot(event.target.value)}
            placeholder={t("agentConnectRootPlaceholder")}
            spellCheck={false}
            autoComplete="off"
          />
          {!effectiveRoot && (
            <p className="agent-connect-root-hint">{t("agentConnectRootHint")}</p>
          )}
        </div>
      )}

      <pre className="agent-connect-code" aria-label={t("agentConnectConfigLabel")}>
        <code>{snippet}</code>
      </pre>

      <div className="agent-connect-actions">
        <button
          type="button"
          className="button secondary small"
          onClick={() => void handleCopyConfig()}
        >
          {t("agentConnectCopy")}
        </button>
        <span
          className={`agent-connect-feedback${
            copyState === "copied"
              ? " is-ok"
              : copyState === "failed"
                ? " is-error"
                : ""
          }`}
          role="status"
          aria-live="polite"
        >
          {statusText}
        </span>
      </div>
    </section>
  );
}
