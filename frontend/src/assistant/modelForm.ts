import {
  defaultBaseUrls, defaultModels, normalizeBaseUrl, type Credentials, type ModelConnection, type Provider,
} from "./modelConnection.ts";

export type SettingsDraft = Omit<Credentials, "apiKey"> & { apiKey?: string };
export type RestoredKey = { id: string; key: string };

export function providerDraft(provider: Provider, connection: ModelConnection | null): SettingsDraft {
  if (provider === connection?.provider) return { provider, model: connection.model, baseUrl: connection.baseUrl };
  return { provider, model: defaultModels[provider], baseUrl: defaultBaseUrls[provider] };
}

export function modelForm(draft: SettingsDraft | null, connection: ModelConnection | null, restored: RestoredKey | null) {
  const fields = draft ?? providerDraft(connection?.provider ?? "openai", connection);
  const { provider } = fields;
  const model = fields.model.trim();
  const baseUrl = normalizeBaseUrl(fields.baseUrl);
  // A key belongs to one provider and endpoint. Only the exact saved model can be tested by id alone.
  const source = connection?.provider === provider && connection.baseUrl === baseUrl ? connection : null;
  const restoredKey = source && restored?.id === source.id ? restored.key : "";
  const apiKey = fields.apiKey ?? restoredKey;
  const canTestById = model === source?.model;
  const unchanged = canTestById && (!apiKey.trim() || apiKey === restoredKey);

  const modelError = /^[!-~]+$/.test(model) ? "" : "请输入模型 ID，使用半角字符且不含空格。";
  const urlError = baseUrl ? "" : "请输入完整的 HTTP 或 HTTPS 地址，去除空格、查询参数和片段。";
  let keyError = "";
  if (apiKey.trim() && !/^[!-~]+$/.test(apiKey.trim())) keyError = "密钥中含有空格或非半角字符。";
  if (!apiKey.trim() && !canTestById) keyError = "请输入 API Key。";

  let candidate: Credentials | ModelConnection | null = null;
  if (baseUrl && !modelError && !keyError) {
    candidate = unchanged ? source : { provider, model, baseUrl, apiKey: apiKey.trim() };
  }
  return {
    ...fields, apiKey, candidate, canTestById, unchanged, modelError, urlError, keyError,
    showResetUrl: baseUrl !== defaultBaseUrls[provider],
    keySource: source?.id, restoreId: restoredKey ? undefined : source?.id,
    incomplete: !model || !fields.baseUrl.trim() || (!apiKey.trim() && !canTestById),
  };
}
