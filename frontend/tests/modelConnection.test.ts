import assert from "node:assert/strict";
import test from "node:test";
import { defaultBaseUrls, normalizeBaseUrl } from "../src/assistant/modelConnection.ts";

test("default base URLs point to official provider endpoints", () => {
  assert.equal(defaultBaseUrls.openai, "https://api.openai.com/v1");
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
