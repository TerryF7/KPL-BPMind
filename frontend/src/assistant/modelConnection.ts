export const providerNames = { openai: "OpenAI", deepseek: "DeepSeek", qwen: "千问", openrouter: "OpenRouter" };
export type Provider = keyof typeof providerNames;
export const defaultBaseUrls: Record<Provider, string> = {
  openai: "https://api.openai.com/v1",
  deepseek: "https://api.deepseek.com",
  qwen: "https://maas.qianwenaiapi.com/compatible-mode/v1",
  openrouter: "https://openrouter.ai/api/v1",
};
export const defaultModels: Record<Provider, string> = {
  openai: "gpt-6.2-sol",
  deepseek: "deepseek-flash",
  qwen: "qwen4-max",
  openrouter: "",
};

function isProvider(name: unknown): name is Provider {
  return typeof name === "string" && Object.hasOwn(providerNames, name);
}
export type ModelConnection = { id: string; provider: Provider; model: string; baseUrl: string };
export type Credentials = { provider: Provider; model: string; baseUrl: string; apiKey: string };

export function normalizeBaseUrl(raw: string): string | null {
  const value = raw.trim();
  if (!/^[!-~]{1,512}$/.test(value)) return null;
  const schemeEnd = value.indexOf("://");
  if (schemeEnd < 0) return null;
  const rawPath = value.slice(schemeEnd + 3).replace(/^[^/]*/, "");
  if (rawPath.split("/").includes("..")) return null;
  try {
    const url = new URL(value);
    if ((url.protocol !== "http:" && url.protocol !== "https:") || !url.hostname
        || url.username || url.password || url.search || url.hash) return null;
    const path = url.pathname.replace(/\/+$/, "");
    return `${url.origin}${path}`;
  } catch {
    return null;
  }
}

export function connectionHeaders(connection?: ModelConnection | null): Record<string, string> {
  return connection ? { "X-BPMind-Connection": connection.id } : {};
}

async function request(path: string, options: RequestInit) {
  const response = await fetch(`/api/ai/${path}`, { ...options, cache: "no-store", redirect: "error" });
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new Error(typeof error?.detail === "string" ? error.detail : "请确认本地 AI 服务已启动。");
  }
  return response;
}

function readConnection(body: unknown): ModelConnection {
  if (!body || typeof body !== "object" || !("connection" in body)) throw new Error("模型连接信息不完整，请重试。");
  const value = body.connection;
  if (!value || typeof value !== "object" || !("provider" in value) ||
      !isProvider(value.provider) ||
      !("model" in value) || typeof value.model !== "string" || !("id" in value) || typeof value.id !== "string")
    throw new Error("模型连接信息不完整，请重试。");
  const baseUrl = "baseUrl" in value && value.baseUrl !== undefined
    ? (typeof value.baseUrl === "string" ? normalizeBaseUrl(value.baseUrl) : null)
    : defaultBaseUrls[value.provider];
  if (!baseUrl) throw new Error("模型连接信息不完整，请重试。");
  return { provider: value.provider, model: value.model, baseUrl, id: value.id };
}

export async function savedConnection(signal: AbortSignal): Promise<ModelConnection | null> {
  const data = await (await request("status", { signal })).json();
  return data?.available === false ? null : readConnection(data);
}

export async function testModelConnection(input: Credentials | ModelConnection, signal: AbortSignal) {
  const headers = "apiKey" in input ? {
    Authorization: `Bearer ${input.apiKey}`, "X-BPMind-Provider": input.provider,
    "X-BPMind-Model": input.model, "X-BPMind-Base-Url": input.baseUrl,
  } : connectionHeaders(input);
  const response = await request("connection/test", { method: "POST", signal, headers });
  return readConnection(await response.json());
}

export async function restoreApiKey(id: string, signal: AbortSignal): Promise<string> {
  const response = await request("connection/restore-key", {
    method: "POST", signal, headers: { "X-BPMind-Connection": id },
  });
  const body = await response.json();
  if (typeof body?.apiKey !== "string" || !body.apiKey) throw new Error("无法恢复已保存的 API Key。");
  return body.apiKey;
}

export async function deleteConnection(connection: ModelConnection, signal: AbortSignal) {
  await request("connection", { method: "DELETE", headers: connectionHeaders(connection), signal });
}
