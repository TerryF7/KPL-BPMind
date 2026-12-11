import { Cable, ChartColumn, ListChecks, MessagesSquare, RefreshCw, SlidersHorizontal, type LucideIcon } from "lucide-react";
import { ModelSettings } from "./ModelSettings";
import { SettingsSwitch } from "./SettingsSwitch";
import { featureNames, localAssistant, type AssistantSettings, type Feature } from "./useAssistantSettings";
import "./assistant.css";

const features = [
  { key: "recommendations", icon: ListChecks, description: "每手高亮 3–5 个可用英雄，点选查看理由。" },
  { key: "chat", icon: MessagesSquare, description: "在模拟台提问，按提问时的局面获得建议。" },
  { key: "winEstimate", icon: ChartColumn, description: "根据已选阵容估算双方胜率，随禁选进度更新。" },
] satisfies { key: Feature; icon: LucideIcon; description: string }[];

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
          {features.map(({ key, icon: Icon, description }) => <div className="ai-feature" key={key}>
            <Icon className="ai-feature-icon" size={32} aria-hidden="true"/>
            <SettingsSwitch label={featureNames[key]} description={description}
              checked={settings.features[key]} disabled={!settings.enabled}
              onChange={value => settings.toggleFeature(key, value)}/>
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
