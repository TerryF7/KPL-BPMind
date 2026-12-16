import { ChartColumn, ListChecks, MessagesSquare, RefreshCw, SlidersHorizontal, UsersRound, type LucideIcon } from "lucide-react";
import { ModelSettings } from "./ModelSettings";
import { SettingsSwitch } from "../ui/SettingsSwitch";
import { featureNames, type AssistantSettings, type Feature } from "./useAssistantSettings";
import "./assistant-settings.css";

const features = [
  { key: "winEstimate", icon: ChartColumn, description: "使用本地 KPL 历史模型，首选后随禁选更新。实验性预测，无需 API Key。" },
  { key: "recommendations", icon: ListChecks, description: "单选和禁用最多置顶 5 名英雄，连选一次推荐 2 名，点选查看理由。" },
  { key: "multiAgent", icon: UsersRound, description: "每手均可请阵容、对手两方评审。开启「本手推荐」后自动会商，每手最多 2 次模型请求，可能计费。" },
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
            <div className="ai-feature-content">
              <SettingsSwitch label={featureNames[key]}
                description={key === "recommendations" && settings.features.multiAgent
                  ? "连接模型后，每次确认禁选都会自动会商，并在英雄池标明各方建议。" : description}
                checked={settings.enabled && settings.features[key]} disabled={!settings.enabled}
                onChange={value => settings.toggleFeature(key, value)}/>
              {key === "multiAgent" && settings.enabled && settings.features.multiAgent &&
                <div className="ai-review-policy">
                  <div className="ai-review-choices" role="group" aria-label="会商方式">
                    {(["dual", "adaptive"] as const).map(mode =>
                      <button type="button" key={mode} aria-pressed={settings.strategy === mode}
                        onClick={() => settings.changeStrategy(mode)}>{mode === "dual" ? "每手双 Agent" : "自适应"}</button>)}
                  </div>
                  <span className="settings-switch-desc">{settings.strategy === "dual"
                    ? "两方独立评审，保留分歧。"
                    : "根据争抢、两队出场记录和末选空间，自动选择单 Agent 或双 Agent。"}</span>
                </div>}
            </div>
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
