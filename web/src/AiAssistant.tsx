import { ChartColumn, ListChecks, MessagesSquare, RefreshCw, SlidersHorizontal, type LucideIcon } from "lucide-react";
import { ModelSettings } from "./ModelSettings";
import { SettingsSwitch } from "./SettingsSwitch";
import { featureNames, localAssistant, type AssistantSettings, type Feature } from "./useAssistantSettings";
import "./assistant-settings.css";

const features = [
  { key: "recommendations", icon: ListChecks, description: "每手置顶并高亮 3–5 名可用英雄，点选查看理由。" },
  { key: "chat", icon: MessagesSquare, description: "本地核对双方分路和本手补位。连接模型后还可自由提问。" },
  { key: "winEstimate", icon: ChartColumn, description: "根据已选阵容估算双方胜率，随禁选进度更新。" },
] satisfies { key: Feature; icon: LucideIcon; description: string }[];

export default function AiAssistant({ settings, active, analysisError, chatError, onRetry }: {
  settings: AssistantSettings; active: boolean; analysisError: string; chatError: string; onRetry: () => void;
}) {
  return <div className="ai-workspace">
    <section className="panel" aria-labelledby="ai-settings-title">
      <header className="panel-heading">
        <h2 id="ai-settings-title"><SlidersHorizontal size={17} aria-hidden="true"/>助手设置</h2>
        {!localAssistant && <span className="ai-meta-pill">仅本地版可用</span>}
      </header>
      <div className="ai-panel-body ai-preferences">
        {!localAssistant && <p className="ai-notice">在线版支持 BP 模拟、战队数据和英雄图鉴。请在本地运行 BPMind 使用咨询和分析。分路核对无需模型。</p>}
        <div className="ai-master-switch">
          <SettingsSwitch label="AI 辅助" checked={localAssistant && settings.enabled} disabled={!localAssistant} onChange={settings.toggleEnabled}/>
        </div>
        <div className="ai-feature-list" role="group" aria-label="BP 辅助功能">
          {features.map(({ key, icon: Icon, description }) => <div className="ai-feature" key={key}>
            <Icon className="ai-feature-icon" size={32} aria-hidden="true"/>
            <SettingsSwitch label={featureNames[key]} description={description}
              checked={localAssistant && settings.features[key]} disabled={!localAssistant || !settings.enabled}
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
    {localAssistant && <section className="panel" aria-labelledby="model-settings-title">
      <ModelSettings active={active} connection={settings.connection} onChange={settings.changeConnection}
        reading={settings.readingConnection} statusError={settings.statusError} onRetryStatus={settings.refresh}/>
    </section>}
  </div>;
}
