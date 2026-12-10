import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { KeyRound } from "lucide-react";
import {
  defaultBaseUrls, deleteConnection, normalizeBaseUrl, providerNames, restoreApiKey, testModelConnection,
  type ModelConnection, type Provider,
} from "./modelConnection";

const defaultOpenAIModel = "gpt-6-luna";

type SettingsDraft = { provider: Provider; model: string; baseUrl: string; apiKey?: string };

export function ModelSettings({ active, connection, onChange }: {
  active: boolean;
  connection: ModelConnection | null;
  onChange: (connection: ModelConnection | null) => void;
}) {
  const fieldId = useId();
  const providerId = `${fieldId}-provider`;
  const modelId = `${fieldId}-model`;
  const baseUrlId = `${fieldId}-baseurl`;
  const apiKeyId = `${fieldId}-apikey`;
  const errorId = `${fieldId}-error`;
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
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [urlTouched, setUrlTouched] = useState(false);
  const urlInvalid = urlTouched && !normalizedBaseUrl;
  const urlFormatError = urlInvalid ? "请填写有效的 API 地址（以 http:// 或 https:// 开头，不含空格或查询参数）。" : "";
  const activeError = error || urlFormatError || (restoreError && restoreError.id === restoreId ? restoreError.text : "");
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
    setError("");
  }

  async function test(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending.current || !model.trim() || !baseUrl.trim()) return;
    if (!normalizedBaseUrl) {
      setUrlTouched(true);
      setError("请填写有效的 API 地址（以 http:// 或 https:// 开头，不含空格或查询参数）。");
      return;
    }
    const candidate = savedForTest && (!apiKey.trim() || apiKey === restoredKey) ? savedForTest
      : apiKey.trim() ? { provider, model: model.trim(), baseUrl: normalizedBaseUrl, apiKey: apiKey.trim() } : null;
    if (!candidate) return;
    if ("apiKey" in candidate && (!/^[!-~]+$/.test(candidate.model) || !/^[!-~]+$/.test(candidate.apiKey))) {
      setError("请检查模型 ID 和 API Key 是否包含空格或非英文字符。");
      return;
    }
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    setError("");
    try {
      const saved = await testModelConnection(candidate, controller.signal);
      if (!controller.signal.aborted) {
        if ("apiKey" in candidate) {
          setRestored({ id: saved.id, key: candidate.apiKey });
          setSettingsDraft(null);
        }
        setUrlTouched(false);
        onChange(saved);
      }
    } catch (cause) {
      if (!controller.signal.aborted)
        setError(cause instanceof TypeError ? "无法访问本地 AI 服务，请确认服务已启动。" :
          cause instanceof Error ? cause.message : "连接失败，请重试。");
    } finally {
      pending.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  async function forget() {
    if (!connection || pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    setError("");
    try {
      await deleteConnection(connection, controller.signal);
      if (!controller.signal.aborted) {
        setSettingsDraft(null);
        setUrlTouched(false);
        setRestored(null);
        setRestoreError(null);
        onChange(null);
      }
    } catch (cause) {
      if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : "删除失败，请重试。");
    } finally {
      pending.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return <form className="model-settings" aria-labelledby="model-settings-title" onSubmit={test} autoComplete="off">
    <header className="ai-section-head">
      <h2 id="model-settings-title">模型连接</h2>
      <span className={`model-status${connection ? " connected" : ""}`} role="status">
        {connection ? "已连接" : "未连接"}
      </span>
    </header>
    <div className="model-fields">
      <div className="model-field-row">
        <div className="model-field">
          <label htmlFor={providerId}>服务商</label>
          <select id={providerId} name="provider" className="branded-select provider-select" value={provider} disabled={busy} onChange={event => {
            const nextProvider = event.target.value as Provider;
            const reuseSaved = nextProvider === connection?.provider;
            setUrlTouched(false);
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
          <input id={modelId} name="model" required value={model} maxLength={160} spellCheck={false} autoCapitalize="none"
            placeholder={provider === "openai" ? defaultOpenAIModel : "例如 openai/gpt-4o-mini"} disabled={busy}
            onChange={event => edit({ provider, model: event.target.value, baseUrl, apiKey: settingsDraft?.apiKey })}/>
        </div>
      </div>
      <div className="model-field">
        <div className="model-field-head">
          <label htmlFor={baseUrlId}>API 地址</label>
          {showResetUrl && <button type="button" className="text-button model-reset-url" disabled={busy}
            onClick={() => { setUrlTouched(false); edit({ provider, model, baseUrl: defaultBaseUrls[provider], apiKey: settingsDraft?.apiKey }); }}>
            恢复默认
          </button>}
        </div>
        <input id={baseUrlId} name="baseUrl" type="text" inputMode="url" required value={baseUrl} maxLength={512} disabled={busy}
          autoComplete="off" autoCapitalize="none" autoCorrect="off" spellCheck={false}
          aria-invalid={urlInvalid || undefined}
          aria-describedby={activeError ? errorId : undefined}
          placeholder={defaultBaseUrls[provider]}
          onBlur={() => setUrlTouched(true)}
          onChange={event => edit({ provider, model, baseUrl: event.target.value, apiKey: settingsDraft?.apiKey })}/>
      </div>
      <div className="model-field">
        <label htmlFor={apiKeyId}>API Key</label>
        <div className="model-secret-field">
          <input id={apiKeyId} name="apiKey" className="model-api-key" type="text" required={!savedForTest} maxLength={2048} value={apiKey} disabled={busy}
            autoComplete="off" autoCapitalize="none" autoCorrect="off" spellCheck={false}
            placeholder={savedKey ? "••••••••••••••••" : `输入 ${providerNames[provider]} 的密钥`}
            onChange={event => edit({ provider, model, baseUrl, apiKey: event.target.value })}/>
          <KeyRound size={14} className="model-secret-icon" aria-hidden="true"/>
        </div>
      </div>
    </div>
    <div className="model-footer">
      <div className="model-feedback" aria-live="polite">
        {activeError && <p id={errorId} className="error" role="alert">{activeError}</p>}
      </div>
      <div className="model-actions">
        <button type="submit" className="primary"
          disabled={busy || !model.trim() || !baseUrl.trim() || (!apiKey.trim() && !savedForTest)}>保存连接</button>
        {connection && <button type="button" className="text-button model-disconnect" disabled={busy} onClick={forget}>删除连接</button>}
      </div>
    </div>
  </form>;
}
