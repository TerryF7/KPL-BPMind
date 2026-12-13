import { useSyncExternalStore } from "react";

const compact = window.matchMedia("(max-width: 680px)");

function subscribe(notify: () => void) {
  compact.addEventListener("change", notify);
  return () => compact.removeEventListener("change", notify);
}

export function useCompactLayout() {
  return useSyncExternalStore(subscribe, () => compact.matches);
}
