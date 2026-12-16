import { useId, type FormEvent } from "react";
import { Cable, KeyRound, RefreshCw } from "lucide-react";
import { defaultBaseUrls, defaultModels, providerNames, type Provider } from "./modelConnection";
import { useModelSettings, type ModelSettingsProps } from "./useModelSettings";

export function ModelSettings(props: ModelSettingsProps) {
  const { reading, connection, statusError } = props;
  const settings = useModelSettings(props);
  const { form, busy, operation, touched } = settings;
  const { provider, model, baseUrl, apiKey } = form;
  const modelError = touched.model && form.modelError;
  const urlError = touched.baseUrl && form.urlError;
  const keyError = touched.apiKey && form.keyError;
  const keyNotice = keyError || settings.keyNotice;
  const fieldId = useId();
  const providerId = `${fieldId}-provider`;
  const modelId = `${fieldId}-model`;
  const baseUrlId = `${fieldId}-baseurl`;
  const apiKeyId = `${fieldId}-apikey`;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || form.incomplete) return;
    if (!form.candidate) {
      settings.validateAll();
      const invalidField = form.modelError ? modelId : form.urlError ? baseUrlId : apiKeyId;
      document.getElementById(invalidField)?.focus();
      return;
    }
    void settings.save();
  }

  return <form className="model-settings" aria-labelledby="model-settings-title" onSubmit={submit} autoComplete="off">
    <header className="panel-heading">
      <h2 id="model-settings-title"><Cable size={17} aria-hidden="true"/>模型连接</h2>
      <span className={`meta-pill model-status${settings.connected ? " connected" : ""}`} role="status">
        {settings.statusLabel}
      </span>
    </header>
    <div className="ai-panel-body">
      <div className="model-fields">
        <div className="model-field-row">
          <div className="model-field">
            <label htmlFor={providerId}>服务商</label>
            <select id={providerId} name="provider" className="branded-select field-surface provider-select" value={provider} disabled={busy}
              onChange={event => settings.changeProvider(event.target.value as Provider)}>
              {Object.entries(providerNames).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
            </select>
          </div>
          <div className="model-field">
            <label htmlFor={modelId}>模型 ID</label>
            <input className="field-surface" id={modelId} name="model" required value={model} maxLength={160} spellCheck={false} autoCapitalize="none"
              placeholder={defaultModels[provider] || "例如 openai/gpt-4o-mini"} disabled={busy}
              aria-invalid={!!modelError} aria-describedby={modelError ? modelId + "-error" : undefined}
              onBlur={() => settings.touch("model")}
              onChange={event => settings.changeModel(event.target.value)}/>
            <small className="field-note error" id={modelId + "-error"} aria-live="polite">{modelError}</small>
          </div>
        </div>
        <div className="model-field">
          <div className="model-field-head">
            <label htmlFor={baseUrlId}>API 地址</label>
            {form.showResetUrl && <button type="button" className="text-button model-reset-url" disabled={busy}
              onClick={() => settings.changeUrl(defaultBaseUrls[provider])}>
              恢复默认
            </button>}
          </div>
          <input className="field-surface" id={baseUrlId} name="baseUrl" type="text" inputMode="url" required value={baseUrl} maxLength={512} disabled={busy}
            autoComplete="off" autoCapitalize="none" autoCorrect="off" spellCheck={false}
            aria-invalid={!!urlError}
            aria-describedby={urlError ? baseUrlId + "-error" : undefined}
            placeholder={defaultBaseUrls[provider]}
            onBlur={() => settings.touch("baseUrl")}
            onChange={event => settings.changeUrl(event.target.value)}/>
          <small className="field-note error" id={baseUrlId + "-error"} aria-live="polite">{urlError}</small>
        </div>
        <div className="model-field">
          <label htmlFor={apiKeyId}>API Key</label>
          <div className="field-surface model-secret-field">
            <input id={apiKeyId} name="apiKey" className="model-api-key" type="text" required={!form.canTestById} maxLength={2048} value={apiKey} disabled={busy}
              autoComplete="off" autoCapitalize="none" autoCorrect="off" spellCheck={false}
              aria-invalid={!!keyError} aria-describedby={keyNotice ? apiKeyId + "-note" : undefined}
              onBlur={() => settings.touch("apiKey")}
              placeholder={form.keySource ? "••••••••••••••••" : `输入 ${providerNames[provider]} 的密钥`}
              onChange={event => settings.changeKey(event.target.value)}/>
            <KeyRound size={14} className="model-secret-icon" aria-hidden="true"/>
          </div>
          <small className="field-note error" id={apiKeyId + "-note"} aria-live="polite">{keyNotice}</small>
        </div>
      </div>
      <div className="model-actions">
        <button type="submit" className="primary"
          disabled={busy || form.incomplete}>
          {operation === "save" ? "验证中…" : "保存连接"}
        </button>
        <div className="model-connection-feedback">
          <span role="status" className={settings.failure ? "error" : undefined}>{settings.actionMessage}</span>
          {statusError && <button type="button" className="text-button" disabled={busy || reading}
            aria-label="重新读取本机连接" onClick={settings.retry}>
            <RefreshCw size={12} aria-hidden="true"/>{reading ? "读取中…" : "重试"}
          </button>}
        </div>
        {connection && <button type="button" className="quiet model-disconnect" disabled={busy} onClick={settings.forget}>
          {operation === "delete" ? "删除中…" : "删除连接"}
        </button>}
      </div>
    </div>
  </form>;
}
