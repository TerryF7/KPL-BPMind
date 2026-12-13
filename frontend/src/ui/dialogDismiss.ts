import type { PointerEvent } from "react";

const supportsClosedBy = typeof HTMLDialogElement !== "undefined" && "closedBy" in HTMLDialogElement.prototype;

export const lightDismissProps = { closedby: "any" } as Record<string, string>;

function isOutsideDialog(event: PointerEvent<HTMLDialogElement>, dialog: HTMLDialogElement) {
  const rect = dialog.getBoundingClientRect();
  return event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom;
}

/**
 * Fallback for browsers without native `<dialog closedby="any">` support (e.g. Safari).
 * Requires both pointerdown and pointerup outside the dialog box so text-selection drags never dismiss.
 */
export function lightDismissHandlers() {
  if (supportsClosedBy) return {};
  let pressedOutside = false;
  return {
    onPointerDown(event: PointerEvent<HTMLDialogElement>) {
      pressedOutside = isOutsideDialog(event, event.currentTarget);
    },
    onPointerUp(event: PointerEvent<HTMLDialogElement>) {
      if (pressedOutside && isOutsideDialog(event, event.currentTarget)) {
        event.currentTarget.close();
      }
      pressedOutside = false;
    },
  };
}
