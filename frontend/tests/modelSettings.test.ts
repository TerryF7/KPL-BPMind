import assert from "node:assert/strict";
import { test, type TestContext } from "node:test";
import { act, createElement, useState } from "react";
import { defaultBaseUrls, type ModelConnection, type Provider } from "../src/assistant/modelConnection.ts";
import { button, click, loadComponent, render, typeInto } from "./dom.ts";

const { ModelSettings } = await loadComponent<typeof import("../src/assistant/ModelSettings")>("/src/assistant/ModelSettings.tsx");
const saved: ModelConnection = { id: "saved", provider: "openai", baseUrl: defaultBaseUrls.openai, model: "mock" };
const restored = "fixture-only";
type Request = { path: string; headers: Headers; signal: AbortSignal; method: string };

function pendingResponse() {
  let resolve!: (value: Response) => void;
  const promise = new Promise<Response>(done => { resolve = done; });
  return { promise, resolve };
}

function server(t: TestContext, respond: (request: Request) => Response | Promise<Response>) {
  const requests: Request[] = [];
  t.mock.method(globalThis, "fetch", async (path: string, options: RequestInit) => {
    const req = { path, headers: new Headers(options.headers), signal: options.signal!, method: options.method! };
    requests.push(req);
    return respond(req);
  });
  return requests;
}

function Panel({ initial = null, active = true }: { initial?: ModelConnection | null; active?: boolean }) {
  const [connection, onChange] = useState(initial);
  return createElement(ModelSettings, { active, connection, onChange, reading: false, statusError: "", onRetryStatus() {} });
}

function field(name: "model" | "baseUrl" | "apiKey") {
  return document.querySelector<HTMLInputElement>(`input[name="${name}"]`)!;
}

async function choose(provider: Provider) {
  const select = document.querySelector("select")!;
  await act(async () => {
    select.value = provider;
    select.dispatchEvent(new window.Event("change", { bubbles: true }));
  });
}

test("a restored key is scoped to the provider and normalized address, and unchanged saves only send the connection id", async t => {
  const requests = server(t, ({ path }) => path.endsWith("/restore-key") ?
    Response.json({ apiKey: restored }) : Response.json({ connection: saved }));
  await render(createElement(Panel, { initial: saved, active: false }));
  assert.equal(requests.length, 0);
  await render(createElement(Panel, { initial: saved }));
  assert.equal(field("apiKey").value, restored);
  await typeInto(field("baseUrl"), saved.baseUrl + "/");
  await click("保存连接");
  const save = requests.at(-1)!;
  assert.equal(save.path, "/api/ai/connection/test");
  assert.equal(save.headers.get("X-BPMind-Connection"), saved.id);
  assert.equal(save.headers.has("Authorization"), false);

  await typeInto(field("baseUrl"), "https://example.org/v1");
  assert.equal(field("apiKey").value, "");
  assert.ok(button("保存连接").disabled);
  await typeInto(field("apiKey"), "another-fixture");
  await choose("deepseek");
  assert.equal(field("apiKey").value, "");
  assert.equal(field("baseUrl").value, defaultBaseUrls.deepseek);
  await choose("openai");
  assert.equal(field("model").value, saved.model);
  assert.equal(field("apiKey").value, restored);
});

test("late key restoration cannot replace a typed key or follow a change of provider", async t => {
  const pending = pendingResponse();
  const requests = server(t, () => pending.promise);
  await render(createElement(Panel, { initial: saved }));
  const request = requests.at(-1)!;
  await typeInto(field("apiKey"), "typed");
  await act(async () => pending.resolve(Response.json({ apiKey: restored })));
  assert.equal(field("apiKey").value, "typed");
  await choose("qwen");
  assert.ok(request.signal.aborted);
  assert.equal(field("apiKey").value, "");
});

test("invalid model, address and key focus the first invalid field without sending a request", async t => {
  const requests = server(t, () => new Response(null, { status: 500 }));
  await render(createElement(Panel));
  await typeInto(field("model"), "bad id");
  await typeInto(field("baseUrl"), "bad url");
  await typeInto(field("apiKey"), "bad key");
  await click("保存连接");
  assert.equal(document.activeElement?.getAttribute("name"), "model");
  await typeInto(field("model"), "edited");
  await click("保存连接");
  assert.equal(document.activeElement?.getAttribute("name"), "baseUrl");
  await click("恢复默认");
  assert.equal(field("apiKey").value, "");
  await typeInto(field("apiKey"), "bad key");
  await click("保存连接");
  assert.equal(document.activeElement?.getAttribute("name"), "apiKey");
  assert.equal(requests.length, 0);
});

test("failed saves retain edits, retries run once, and deleting a connection clears the key", async t => {
  const saving = pendingResponse();
  let attempts = 0;
  const requests = server(t, ({ method }) => {
    if (method === "DELETE") return new Response(null, { status: 204 });
    return ++attempts === 1 ? Response.json({ detail: "模拟验证失败" }, { status: 400 }) : saving.promise;
  });
  await render(createElement(Panel));
  await typeInto(field("apiKey"), "typed");
  await typeInto(field("model"), "edited");
  await click("保存连接");
  assert.match(document.body.textContent!, /模拟验证失败/);
  assert.equal(field("model").value, "edited");
  assert.equal(field("apiKey").value, "typed");
  await click("保存连接");
  assert.ok(button("验证中…").disabled);
  await click("验证中…");
  assert.equal(attempts, 2);
  await act(async () => saving.resolve(Response.json({ connection: { ...saved, model: "edited" } })));
  assert.match(document.body.textContent!, /已连接/);
  assert.equal(field("apiKey").value, "typed");
  assert.equal(requests[1].headers.get("X-BPMind-Model"), "edited");
  await click("删除连接");
  assert.equal(requests.at(-1)?.method, "DELETE");
  assert.equal(requests.at(-1)?.headers.get("X-BPMind-Connection"), saved.id);
  assert.equal(field("apiKey").value, "");
  assert.match(document.body.textContent!, /未连接/);
});

test("unmount aborts a pending connection change", async t => {
  const requests = server(t, () => new Promise(() => {}));
  await render(createElement(Panel));
  await typeInto(field("apiKey"), "typed");
  await click("保存连接");
  await render(null);
  assert.equal(requests.length, 1);
  assert.ok(requests[0].signal.aborted);
});

test("a key restore failure can be retried by reopening settings without losing the saved id", async t => {
  let available = false;
  server(t, () => available ? Response.json({ apiKey: restored }) : new Response(null, { status: 503 }));
  await render(createElement(Panel, { initial: saved }));
  assert.match(document.body.textContent!, /无法回填 API Key/);
  assert.equal(field("apiKey").value, "");
  assert.equal(button("保存连接").disabled, false);
  await render(createElement(Panel, { initial: saved, active: false }));
  available = true;
  await render(createElement(Panel, { initial: saved }));
  assert.doesNotMatch(document.body.textContent!, /无法回填 API Key/);
  assert.equal(field("apiKey").value, restored);
});

test("a late response for a superseded connection cannot populate its replacement on the same endpoint", async t => {
  const pending = pendingResponse();
  const requests = server(t, ({ headers }) => headers.get("X-BPMind-Connection") === saved.id
    ? pending.promise : Response.json({ apiKey: "replacement" }));
  const props = { active: true, reading: false, statusError: "", onRetryStatus() {}, onChange() {} };
  await render(createElement(ModelSettings, { ...props, connection: saved }));
  const old = requests.at(-1)!;
  await render(createElement(ModelSettings, { ...props, connection: { ...saved, id: "replacement-id" } }));
  assert.ok(old.signal.aborted);
  await act(async () => pending.resolve(Response.json({ apiKey: restored })));
  assert.equal(field("apiKey").value, "replacement");
});
