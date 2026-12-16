import { UnavailableTab } from "../ui/DeferredTab";
import { Simulator, type ExtensionProps } from "./Simulator";

function UnavailableAssistant({ tab, children }: ExtensionProps) {
  return children({
    page: <UnavailableTab name="AI 辅助"/>,
    dock: tab === "bp" && <p className="data-notice" role="status">AI 辅助未加载，可在「AI 辅助」页重试。</p>,
  });
}

// Only an import failure should fall back to the simulator. Keep render errors visible.
export function localSimulator(module: Promise<typeof import("../assistant/AssistantExtension")>) {
  return module.then(
    ({ AssistantExtension, fetchLocalLanes }) => <Simulator extension={AssistantExtension} loadLanes={fetchLocalLanes}/>,
    () => <Simulator extension={UnavailableAssistant}/>,
  );
}
