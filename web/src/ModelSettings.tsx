import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { Cable, KeyRound, RefreshCw } from "lucide-react";
import {
  defaultBaseUrls, deleteConnection, normalizeBaseUrl, providerNames, restoreApiKey, testModelConnection,
  type ModelConnection, type Provider,
} from "./modelConnection";

const defaultOpenAIModel = "gpt-6-luna";

type SettingsDraft = { provider: Provider; model: string; baseUrl: string; apiKey?: string };

export function ModelSettings({ active, connection, onChange, reading, statusError, onRetryStatus }: {
  active: boolean;
  connection: ModelConnection | null;
  onChange: (connection: ModelConnection | null) => void;
  reading: boolean;
  statusError: string;
  onRetryStatus: () => void;
}) {
  const fieldId = useId();
  const providerId = `${fieldId}-provider`;
  const modelId = `${fieldId}-model`;
  const baseUrlId = `${fieldId}-baseurl`;
  const apiKeyId = `${fieldId}-apikey`;
  const [settingsDraft, setSettingsDraft] = useState<SettingsDraft | null>(null);
  const [restored, setRestored] = useState<{ id: string; key: string } | null>(null);
  const [restoreError, setRestoreError] = useState<{ id: string; text: string } | null>(null);
  const provider = settingsDraft?.provider ?? connection?.provider ?? "openai";
  const model = settingsDraft?.model ?? connection?.model ?? defaultOpenAIModel;
  const baseUrl = settingsDraft?.baseUrl ?? connection?.baseUrl ?? defaultBaseUrls[provider];
  const normalizedBaseUrl = normalizeBaseUrl(baseUrl);
  const showResetUrl = normalizedBaseUrl !== defaultBaseUrls[provider];
  const savedKey = connection?.provider === provider ? connection : null;
  const restoredKey = active && savedKey && restored?.id === savedKey.id ? restored.key : "";
  const apiKey = settingsDraft?.apiKey ?? restoredKey;
  const restoreId = active && savedKey && restored?.id !== savedKey.id ? savedKey.id : undefined;
  const savedForTest = savedKey && savedKey.model === model.trim() && savedKey.baseUrl === normalizedBaseUrl
    ? savedKey : null;
  const [operation, setOperation] = useState<"save" | "delete" | null>(null);
  const [failure, setFailure] = useState<{ operation: "save" | "delete"; message: string } | null>(null);
  const [touched, setTouched] = useState<Partial<Record<"model" | "baseUrl" | "apiKey", boolean>>>({});
  const busy = operation !== null;
  const savedValues = !!savedForTest && (!apiKey.trim() || apiKey === restoredKey);
  const connected = savedValues && failure?.operation !== "save" && !reading && !busy;
  let statusLabel = "未连接";
  if (operation === "save") statusLabel = "验证中";
  else if (operation === "delete") statusLabel = "删除中";
  else if (reading) statusLabel = "读取中";
  else if (connected) statusLabel = "已连接";
  else if (failure?.operation === "save") statusLabel = "验证失败";
  else if (statusError) statusLabel = "状态未知";
  else if (settingsDraft) statusLabel = "待保存";
  const actionMessage = busy || reading ? "" : failure?.message || (statusError && "请检查本地 AI 服务后重试。");
  const urlError = normalizedBaseUrl ? "" : "请输入完整的 HTTP 或 HTTPS 地址，去除空格、查询参数和片段。";
  const modelError = /^[!-~]+$/.test(model.trim()) ? "" : "请输入模型 ID，使用半角字符且不含空格。";
  const keyError = apiKey.trim() ? (/^[!-~]+$/.test(apiKey.trim()) ? "" : "密钥中含有空格或非半角字符。")
    : savedForTest ? "" : "请输入 API Key。";
  const keyNotice = (touched.apiKey && keyError) || (!apiKey && restoreError?.id === restoreId && restoreError?.text) || "";
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);

  useEffect(() => {
    if (!restoreId) return;
    const controller = new AbortController();
    restoreApiKey(restoreId, controller.signal).then(key => {
      if (!controller.signal.aborted) {
        setRestored({ id: restoreId, key });
        setRestoreError(null);
      }
    }).catch(() => {
      if (!controller.signal.aborted) setRestoreError({ id: restoreId, text: "无法回填 API Key，请重新打开此页面。" });
    });
    return () => controller.abort();
  }, [restoreId]);

  function edit(next: SettingsDraft) {
    setSettingsDraft(next);
    setFailure(null);
  }

  async function test(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending.current || !model.trim() || !baseUrl.trim()) return;
    if (modelError || !normalizedBaseUrl || keyError) {
      setTouched({ model: true, baseUrl: true, apiKey: true });
      const invalidField = modelError ? modelId : !normalizedBaseUrl ? baseUrlId : apiKeyId;
      document.getElementById(invalidField)?.focus();
      return;
    }
    const candidate = savedForTest && (!apiKey.trim() || apiKey === restoredKey) ? savedForTest
      : apiKey.trim() ? { provider, model: model.trim(), baseUrl: normalizedBaseUrl, apiKey: apiKey.trim() } : null;
    if (!candidate) return;
    const controller = new AbortController();
    pending.current = controller;
    setOperation("save");
    setFailure(null);
    try {
      const saved = await testModelConnection(candidate, controller.signal);
      if (!controller.signal.aborted) {
        if ("apiKey" in candidate) {
          setRestored({ id: saved.id, key: candidate.apiKey });
        }
        setSettingsDraft(null);
        setTouched({});
        onChange(saved);
      }
    } catch (cause) {
      if (!controller.signal.aborted) setFailure({ operation: "save",
        message: cause instanceof TypeError ? "无法访问本地 AI 服务，请确认服务已启动。" :
          cause instanceof Error ? cause.message : "连接失败，请重试。",
      });
    } finally {
      pending.current = null;
      if (!controller.signal.aborted) setOperation(null);
    }
  }

  async function forget() {
    if (!connection || pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setOperation("delete");
    setFailure(null);
    try {
      await deleteConnection(connection, controller.signal);
      if (!controller.signal.aborted) {
        setSettingsDraft(null);
        setTouched({});
        setRestored(null);
        setRestoreError(null);
        onChange(null);
      }
    } catch (cause) {
      if (!controller.signal.aborted) setFailure({ operation: "delete",
        message: cause instanceof Error ? cause.message : "删除失败，请重试。",
      });
    } finally {
      pending.current = null;
      if (!controller.signal.aborted) setOperation(null);
    }
  }

  return <form className="model-settings" aria-labelledby="model-settings-title" onSubmit={test} autoComplete="off">
    <header className="panel-heading">
      <h2 id="model-settings-title"><Cable size={17} aria-hidden="true"/>模型连接</h2>
      <span className={`model-status${connected ? " connected" : ""}`} role="status">
        {statusLabel}
      </span>
    </header>
    <div className="ai-panel-body">
      <div className="model-fields">
        <div className="model-field-row">
          <div className="model-field">
            <label htmlFor={providerId}>服务商</label>
            <select id={providerId} name="provider" className="branded-select field-surface provider-select" value={provider} disabled={busy} onChange={event => {
              const nextProvider = event.target.value as Provider;
              const reuseSaved = nextProvider === connection?.provider;
              setTouched({});
              edit({
                provider: nextProvider,
                model: reuseSaved ? connection.model : nextProvider === "openai" ? defaultOpenAIModel : "",
                baseUrl: reuseSaved ? connection.baseUrl : defaultBaseUrls[nextProvider],
              });
            }}>
              {Object.entries(providerNames).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
            </select>
          </div>
          <div className="model-field">
            <label htmlFor={modelId}>模型 ID</label>
            <input className="field-surface" id={modelId} name="model" required value={model} maxLength={160} spellCheck={false} autoCapitalize="none"
              placeholder={provider === "openai" ? defaultOpenAIModel : "例如 openai/gpt-4o-mini"} disabled={busy}
              aria-invalid={!!(touched.model && modelError)} aria-describedby={touched.model && modelError ? modelId + "-error" : undefined}
              onBlur={() => setTouched(previous => ({ ...previous, model: true }))}
              onChange={event => edit({ provider, model: event.target.value, baseUrl, apiKey: settingsDraft?.apiKey })}/>
            <small className="field-note error" id={modelId + "-error"} aria-live="polite">{touched.model && modelError}</small>
          </div>
        </div>
        <div className="model-field">
          <div className="model-field-head">
            <label htmlFor={baseUrlId}>API 地址</label>
            {showResetUrl && <button type="button" className="text-button model-reset-url" disabled={busy}
              onClick={() => { edit({ provider, model, baseUrl: defaultBaseUrls[provider], apiKey: settingsDraft?.apiKey }); }}>
              恢复默认
            </button>}
          </div>
          <input className="field-surface" id={baseUrlId} name="baseUrl" type="text" inputMode="url" required value={baseUrl} maxLength={512} disabled={busy}
            autoComplete="off" autoCapitalize="none" autoCorrect="off" spellCheck={false}
            aria-invalid={!!(touched.baseUrl && urlError)}
            aria-describedby={touched.baseUrl && urlError ? baseUrlId + "-error" : undefined}
            placeholder={defaultBaseUrls[provider]}
            onBlur={() => setTouched(previous => ({ ...previous, baseUrl: true }))}
            onChange={event => edit({ provider, model, baseUrl: event.target.value, apiKey: settingsDraft?.apiKey })}/>
          <small className="field-note error" id={baseUrlId + "-error"} aria-live="polite">{touched.baseUrl && urlError}</small>
        </div>
        <div className="model-field">
          <label htmlFor={apiKeyId}>API Key</label>
          <div className="field-surface model-secret-field">
            <input id={apiKeyId} name="apiKey" className="model-api-key" type="text" required={!savedForTest} maxLength={2048} value={apiKey} disabled={busy}
              autoComplete="off" autoCapitalize="none" autoCorrect="off" spellCheck={false}
              aria-invalid={!!(touched.apiKey && keyError)} aria-describedby={keyNotice ? apiKeyId + "-note" : undefined}
              onBlur={() => setTouched(previous => ({ ...previous, apiKey: true }))}
              placeholder={savedKey ? "••••••••••••••••" : `输入 ${providerNames[provider]} 的密钥`}
              onChange={event => edit({ provider, model, baseUrl, apiKey: event.target.value })}/>
            <KeyRound size={14} className="model-secret-icon" aria-hidden="true"/>
          </div>
          <small className="field-note error" id={apiKeyId + "-note"} aria-live="polite">{keyNotice}</small>
        </div>
      </div>
      <div className="model-actions">
        <button type="submit" className="primary"
          disabled={busy || !model.trim() || !baseUrl.trim() || (!apiKey.trim() && !savedForTest)}>
          {operation === "save" ? "验证中…" : savedValues ? "测试连接" : "保存连接"}
        </button>
        <div className="model-connection-feedback">
          <span role="status" className={failure ? "error" : undefined}>{actionMessage}</span>
          {statusError && <button type="button" className="text-button" disabled={busy || reading}
            aria-label="重新读取本机连接" onClick={() => { setFailure(null); onRetryStatus(); }}>
            <RefreshCw size={12} aria-hidden="true"/>{reading ? "读取中…" : "重试"}
          </button>}
        </div>
        {connection && <button type="button" className="quiet model-disconnect" disabled={busy} onClick={forget}>
          {operation === "delete" ? "删除中…" : "删除连接"}
        </button>}
      </div>
    </div>
  </form>;
}
