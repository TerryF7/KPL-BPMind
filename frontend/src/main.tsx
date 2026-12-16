import { StrictMode, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { Simulator } from "./app/Simulator";
import { localSimulator } from "./app/localSimulator";

function mount(app: ReactNode) {
  createRoot(document.getElementById("root")!).render(<StrictMode>{app}</StrictMode>);
}

// Vite removes the local entry and its entire dependency graph from static builds.
if ((import.meta.env.DEV || import.meta.env.MODE === "local-app") &&
    ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname)) {
  void localSimulator(import("./assistant/AssistantExtension")).then(mount);
} else {
  mount(<Simulator/>);
}
