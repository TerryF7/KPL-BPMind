import { RefreshCw, Settings2 } from "lucide-react";
import { ModelSettings } from "./ModelSettings";
import { SettingsSwitch } from "./SettingsSwitch";
import { featureNames, localAssistant, type AssistantSettings, type Feature } from "./useAssistantSettings";
import "./assistant.css";

const features: Feature[] = ["recommendations", "chat", "winEstimate"];
const descriptions = {
  recommendations: "每手高亮 3–5 个合法英雄，可查看推荐理由。",
  chat: "在 BP 模拟台提问，回复引用提问时的局面。",
  winEstimate: "按已选阵容估算双方胜率，随已确认的禁选更新。",
};

export function AiAssistant({ settings, active }: { settings: AssistantSettings; active: boolean }) {
  return <div className="ai-workspace">
    <section className="ai-section panel" aria-labelledby="ai-settings-title">
      <header className="ai-section-head">
        <h2 id="ai-settings-title">助手设置</h2>
      </header>
      <div className="ai-master-switch">
        <SettingsSwitch label="AI 辅助" checked={settings.enabled} onChange={settings.toggleEnabled}/>
      </div>
      <div className="ai-feature-list" role="group" aria-label="BP 辅助功能">
        {features.map(feature => <div className="ai-feature" key={feature}>
          <SettingsSwitch label={featureNames[feature]} description={descriptions[feature]}
            checked={settings.features[feature]} disabled={!settings.enabled}
            onChange={value => settings.toggleFeature(feature, value)}/>
        </div>)}
      </div>
    </section>
    <section className="ai-section panel" aria-labelledby="model-settings-title">
      {localAssistant ? <ModelSettings active={active} connection={settings.connection} onChange={settings.changeConnection}/>
        : <>
          <header className="ai-section-head">
            <h2 id="model-settings-title">模型连接</h2>
          </header>
          <p className="ai-notice">请在本地开发版配置模型连接并使用 BP 辅助功能。</p>
        </>}
      {settings.statusError && <p className="ai-notice ai-status-error" role="status">
        <span>{settings.statusError}</span>
        <button type="button" className="text-button" onClick={settings.refresh}><RefreshCw size={12} aria-hidden="true"/>重试</button>
      </p>}
    </section>
  </div>;
}

export function BPAssistantNotice({ settings, onSettings }: { settings: AssistantSettings; onSettings: () => void }) {
  if (settings.connection || !Object.values(settings.features).some(Boolean)) return null;
  return <section className="ai-bp-notice panel" aria-label="AI 辅助连接提示">
    <p className="ai-setup-note">
      <Settings2 size={15} aria-hidden="true"/>
      <span>{settings.statusError || "AI 辅助已开启，使用前请先连接模型。"}</span>
    </p>
    <button type="button" className="secondary-pill" onClick={onSettings}>前往设置</button>
  </section>;
}
