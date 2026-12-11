import { Cable, RefreshCw, SlidersHorizontal } from "lucide-react";
import { ModelSettings } from "./ModelSettings";
import { SettingsSwitch } from "./SettingsSwitch";
import { featureNames, localAssistant, type AssistantSettings, type Feature } from "./useAssistantSettings";
import "./assistant.css";

const features: Feature[] = ["recommendations", "chat", "winEstimate"];
const descriptions = {
  recommendations: "每手高亮 3–5 个可用英雄，点选查看理由。",
  chat: "在模拟台提问，按提问时的局面获得建议。",
  winEstimate: "根据已选阵容估算双方胜率，随禁选进度更新。",
};

export function AiAssistant({ settings, active, analysisError, chatError, onRetry }: {
  settings: AssistantSettings; active: boolean; analysisError: string; chatError: string; onRetry: () => void;
}) {
  return <div className="ai-workspace">
    <section className="panel" aria-labelledby="ai-settings-title">
      <header className="panel-heading">
        <h2 id="ai-settings-title"><SlidersHorizontal size={17} aria-hidden="true"/>助手设置</h2>
      </header>
      <div className="ai-panel-body ai-preferences">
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
        {(analysisError || chatError) && <div className="ai-feature-feedback">
          <div role="status">
            {analysisError && <p>{analysisError === chatError ? "BP 分析与咨询" : "BP 分析"} · {analysisError}</p>}
            {chatError && chatError !== analysisError && <p>{featureNames.chat} · {chatError}</p>}
          </div>
          <button type="button" className="text-button" onClick={onRetry}><RefreshCw size={12} aria-hidden="true"/>返回模拟台重试</button>
        </div>}
      </div>
    </section>
    <section className="panel" aria-labelledby="model-settings-title">
      {localAssistant ? <ModelSettings active={active} connection={settings.connection} onChange={settings.changeConnection}
        reading={settings.readingConnection} statusError={settings.statusError} onRetryStatus={settings.refresh}/>
        : <>
          <header className="panel-heading">
            <h2 id="model-settings-title"><Cable size={17} aria-hidden="true"/>模型连接</h2>
          </header>
          <p className="ai-panel-body ai-notice">请在本地开发版配置模型连接并使用 BP 辅助功能。</p>
        </>}
    </section>
  </div>;
}
