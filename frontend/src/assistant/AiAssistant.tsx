import { ChartColumn, ListChecks, MessagesSquare, RefreshCw, SlidersHorizontal, type LucideIcon } from "lucide-react";
import { ModelSettings } from "./ModelSettings";
import { SettingsSwitch } from "../ui/SettingsSwitch";
import { featureNames, type AssistantSettings, type Feature } from "./useAssistantSettings";
import "./assistant-settings.css";

const features = [
  { key: "winEstimate", icon: ChartColumn, description: "使用本地 KPL 历史模型，首选后随禁选更新。实验性预测，无需 API Key。" },
  { key: "recommendations", icon: ListChecks, description: "单选和禁用最多置顶 5 名英雄，连选一次推荐 2 名，点选查看理由。" },
  { key: "chat", icon: MessagesSquare, description: "核对分路、查询赛事和选手数据。连接模型后还可询问 BP 建议。" },
] satisfies { key: Feature; icon: LucideIcon; description: string }[];

export default function AiAssistant({ settings, active, analysisError, chatError, onRetry }: {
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
              checked={settings.enabled && settings.features[key]} disabled={!settings.enabled}
              onChange={value => settings.toggleFeature(key, value)}/>
          </div>)}
        </div>
        {settings.enabled && (analysisError || chatError) && <div className="ai-feature-feedback">
          <div role="status">
            {analysisError && <p>{analysisError === chatError ? "BP 分析与咨询" : "BP 分析"} · {analysisError}</p>}
            {chatError && chatError !== analysisError && <p>{featureNames.chat} · {chatError}</p>}
          </div>
          <button type="button" className="text-button" onClick={onRetry}><RefreshCw size={12} aria-hidden="true"/>返回模拟台重试</button>
        </div>}
      </div>
    </section>
    {settings.enabled && <section className="panel" aria-labelledby="model-settings-title">
      <ModelSettings active={active} connection={settings.connection} onChange={settings.changeConnection}
        reading={settings.readingConnection} statusError={settings.statusError} onRetryStatus={settings.refresh}/>
    </section>}
  </div>;
}
