import assert from "node:assert/strict";
import { after, afterEach, beforeEach } from "node:test";
import { JSDOM } from "jsdom";
import { act, createElement, StrictMode, type ReactNode } from "react";
import type { Root } from "react-dom/client";
import { createServer } from "vite";

// Node runs each test file in its own process. Vite loads the real TSX and CSS
// without starting the app server, database plugins or an API proxy.
const { window } = new JSDOM('<div id="root"></div>', { url: "http://localhost/", pretendToBeVisual: true });
Object.assign(globalThis, {
  window, document: window.document, localStorage: window.localStorage, location: window.location,
  requestAnimationFrame: window.requestAnimationFrame, IS_REACT_ACT_ENVIRONMENT: true,
  ResizeObserver: class { observe() {} disconnect() {} },
});
Object.assign(window, { matchMedia: () => Object.assign(new window.EventTarget(), { matches: false }) });
window.HTMLElement.prototype.hidePopover = () => {};
window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
window.HTMLDialogElement.prototype.close = function () {
  this.open = false;
  this.dispatchEvent(new window.Event("close"));
};

const vite = await createServer({
  configFile: false, server: { middlewareMode: true, ws: false, watch: null },
  optimizeDeps: { noDiscovery: true },
});
let root: Root;
beforeEach(async () => {
  window.history.replaceState(null, "", "/");
  localStorage.clear();
  const { createRoot } = await import("react-dom/client");
  root = createRoot(document.getElementById("root")!);
});
afterEach(async () => { await act(() => root.unmount()); });
after(async () => {
  await vite.close();
  window.close();
});

export function loadComponent<T>(path: string) {
  return vite.ssrLoadModule(path) as Promise<T>;
}

export async function render(content: ReactNode) {
  await act(async () => root.render(createElement(StrictMode, null, content)));
}

export function button(label: string) {
  const scope = document.querySelector("dialog[open]") ?? document;
  const target = [...scope.querySelectorAll("button")].find(el =>
    !el.closest("[hidden], dialog:not([open])") && (el.getAttribute("aria-label") ?? el.textContent.trim()) === label);
  assert.ok(target, "Missing button: " + label);
  return target;
}

export async function click(label: string) {
  await act(async () => button(label).click());
}

export async function typeInto(input: HTMLInputElement, value: string) {
  await act(async () => {
    // Simulate a native edit so React's controlled input tracker sees the change.
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")!.set!.call(input, value);
    input.dispatchEvent(new window.Event("input", { bubbles: true }));
  });
}
