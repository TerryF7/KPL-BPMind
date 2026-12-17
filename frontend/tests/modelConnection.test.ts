import assert from "node:assert/strict";
import test from "node:test";
import { defaultBaseUrls, defaultModels, normalizeBaseUrl, providerNames, savedConnection } from "../src/assistant/modelConnection.ts";

test("default base URLs point to official provider endpoints", () => {
  assert.equal(defaultBaseUrls.openai, "https://api.openai.com/v1");
  assert.equal(defaultModels.openai, "gpt-6.2-sol");
  assert.equal(providerNames.deepseek, "DeepSeek");
  assert.equal(defaultBaseUrls.deepseek, "https://api.deepseek.com");
  assert.equal(defaultModels.deepseek, "deepseek-flash");
  assert.equal(defaultBaseUrls.qwen, "https://maas.qianwenaiapi.com/compatible-mode/v1");
  assert.equal(defaultModels.qwen, "qwen4-max");
  assert.equal(defaultBaseUrls.openrouter, "https://openrouter.ai/api/v1");
});

test("normalizeBaseUrl trims trailing slashes and accepts http/https endpoints", () => {
  assert.equal(normalizeBaseUrl(" https://api.openai.com/v1/ "), "https://api.openai.com/v1");
  assert.equal(normalizeBaseUrl("HTTPS://PROXY.EXAMPLE.COM:8443/openai/v1///"), "https://proxy.example.com:8443/openai/v1");
  assert.equal(normalizeBaseUrl("http://127.0.0.1:11434/v1/"), "http://127.0.0.1:11434/v1");
  assert.equal(normalizeBaseUrl("https://api.openai.com:443/v1"), "https://api.openai.com/v1");
});

test("normalizeBaseUrl rejects malformed, credentialed, or unsafe URLs", () => {
  for (const invalid of [
    "",
    "   ",
    "api.openai.com/v1",
    "ftp://proxy.example/v1",
    "javascript:alert(1)",
    "https://user:pass@proxy.example/v1",
    "https://proxy.example/v1?foo=bar",
    "https://proxy.example/v1#section",
    "https://proxy.example/foo/../v1",
    "https://proxy.example/v1 extra",
  ]) {
    assert.equal(normalizeBaseUrl(invalid), null, `expected ${invalid} to be rejected`);
  }
});

test("restores DeepSeek and Qwen profiles without accepting inherited provider names", async t => {
  for (const provider of ["deepseek", "qwen"] as const) {
    const connection = { id: "test", provider, model: defaultModels[provider], baseUrl: defaultBaseUrls[provider] };
    const mock = t.mock.method(globalThis, "fetch", async () => Response.json({ connection }));
    assert.deepEqual(await savedConnection(new AbortController().signal), connection);
    mock.mock.restore();
  }
  t.mock.method(globalThis, "fetch", async () => Response.json({
    connection: { id: "test", provider: "constructor", model: "test", baseUrl: "https://example.com" },
  }));
  await assert.rejects(savedConnection(new AbortController().signal), /模型连接信息不完整/);
});

test("saved connections without an endpoint cannot silently switch providers", async t => {
  t.mock.method(globalThis, "fetch", async () => Response.json({
    connection: { id: "test", provider: "openai", model: "test" },
  }));
  await assert.rejects(savedConnection(new AbortController().signal), /模型连接信息不完整/);
});
