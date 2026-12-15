import { StrictMode, type ComponentProps } from "react";
import { createRoot } from "react-dom/client";
import { Simulator } from "./app/Simulator";

function mount(extension?: ComponentProps<typeof Simulator>["extension"]) {
  createRoot(document.getElementById("root")!).render(
    <StrictMode><Simulator extension={extension}/></StrictMode>,
  );
}

// Vite removes the local entry and its entire dependency graph from static builds.
if (import.meta.env.DEV && ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname)) {
  void import("./assistant/AssistantExtension").then(({ assistantExtension }) => mount(assistantExtension));
} else {
  mount();
}
