import { useEffect, useRef, useState } from "react";
import { deleteConnection, restoreApiKey, testModelConnection, type ModelConnection, type Provider } from "./modelConnection";
import { modelForm, providerDraft, type RestoredKey, type SettingsDraft } from "./modelForm";

export type ModelSettingsProps = {
  active: boolean;
  connection: ModelConnection | null;
  onChange: (connection: ModelConnection | null) => void;
  reading: boolean;
  statusError: string;
  onRetryStatus: () => void;
};
type Field = "model" | "baseUrl" | "apiKey";
type Operation = "save" | "delete";
type Failure = { operation: Operation; message: string };

function failureMessage(operation: Operation, cause: unknown) {
  if (operation === "save" && cause instanceof TypeError) return "无法访问本地 AI 服务，请确认服务已启动。";
  if (cause instanceof Error) return cause.message;
  return operation === "save" ? "连接失败，请重试。" : "删除失败，请重试。";
}

export function useModelSettings({ active, connection, onChange, reading, statusError, onRetryStatus }: ModelSettingsProps) {
  const [draft, setDraft] = useState<SettingsDraft | null>(null);
  const [touched, setTouched] = useState<Partial<Record<Field, boolean>>>({});
  const [restored, setRestored] = useState<RestoredKey | null>(null);
  const [failedRestoreId, setFailedRestoreId] = useState<string>();
  const [operation, setOperation] = useState<Operation | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);
  const pending = useRef<AbortController | null>(null);
  const form = modelForm(draft, connection, active ? restored : null);
  const restoreId = active ? form.restoreId : undefined;

  useEffect(() => () => pending.current?.abort(), []);
  useEffect(() => {
    if (!restoreId) return;
    const controller = new AbortController();
    restoreApiKey(restoreId, controller.signal).then(key => {
      if (controller.signal.aborted) return;
      setRestored({ id: restoreId, key });
      setFailedRestoreId(undefined);
    }).catch(() => {
      if (!controller.signal.aborted) setFailedRestoreId(restoreId);
    });
    return () => controller.abort();
  }, [restoreId]);

  function edit(next: SettingsDraft) {
    setDraft(next);
    setFailure(null);
  }

  async function apply(action: Operation) {
    if (pending.current) return;
    const { candidate } = form;
    const controller = new AbortController();
    pending.current = controller;
    setOperation(action);
    setFailure(null);
    try {
      let saved: ModelConnection | null = null;
      if (action === "save") {
        if (!candidate) return;
        saved = await testModelConnection(candidate, controller.signal);
      } else {
        if (!connection) return;
        await deleteConnection(connection, controller.signal);
      }
      if (controller.signal.aborted) return;
      if (!saved) setRestored(null);
      else if (candidate && "apiKey" in candidate) setRestored({ id: saved.id, key: candidate.apiKey });
      setFailedRestoreId(undefined);
      setDraft(null);
      setTouched({});
      onChange(saved);
    } catch (cause) {
      if (!controller.signal.aborted) setFailure({ operation: action, message: failureMessage(action, cause) });
    } finally {
      pending.current = null;
      if (!controller.signal.aborted) setOperation(null);
    }
  }

  const busy = operation !== null;
  const connected = form.unchanged && failure?.operation !== "save" && !reading && !busy;
  let statusLabel = "未连接";
  if (operation === "save") statusLabel = "验证中";
  else if (operation === "delete") statusLabel = "删除中";
  else if (reading) statusLabel = "读取中";
  else if (connected) statusLabel = "已连接";
  else if (failure?.operation === "save") statusLabel = "验证失败";
  else if (statusError) statusLabel = "状态未知";
  else if (draft) statusLabel = "待保存";

  const { provider, model, baseUrl } = form;
  return {
    form, touched, operation, busy, connected, statusLabel, failure,
    touch(field: Field) { setTouched(previous => ({ ...previous, [field]: true })); },
    validateAll() { setTouched({ model: true, baseUrl: true, apiKey: true }); },
    save: () => apply("save"), forget: () => apply("delete"),
    actionMessage: busy || reading ? "" : failure?.message || (statusError && "请检查本地 AI 服务后重试。"),
    keyNotice: restoreId && failedRestoreId === restoreId && !form.apiKey ? "无法回填 API Key，请重新打开此页面。" : "",
    retry() { setFailure(null); onRetryStatus(); },
    changeProvider(next: Provider) {
      setTouched({});
      edit(providerDraft(next, connection));
    },
    changeModel(model: string) { edit({ provider, model, baseUrl, apiKey: draft?.apiKey }); },
    changeUrl(baseUrl: string) { edit({ provider, model, baseUrl }); },
    changeKey(apiKey: string) { edit({ provider, model, baseUrl, apiKey }); },
  };
}
