import { useId, useRef, type ReactNode } from "react";

export function SeriesMenu({ label, icon, children }: {
  label: string; icon: ReactNode;
  children: (activate: (action: () => void) => void) => ReactNode;
}) {
  const id = useId();
  const menu = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);

  function activate(action: () => void) {
    menu.current?.hidePopover();
    trigger.current?.focus();
    action();
  }

  return <>
    <button ref={trigger} type="button" className="toolbar-control" popoverTarget={id}
      onClick={event => {
        const bounds = event.currentTarget.getBoundingClientRect();
        menu.current?.style.setProperty("--trigger-bottom", bounds.bottom + "px");
        menu.current?.style.setProperty("--trigger-right", document.documentElement.clientWidth - bounds.right + "px");
      }}>{icon}{label}</button>
    <div ref={menu} id={id} className="series-menu" popover="auto" role="group" aria-label={label}>
      {children(activate)}
    </div>
  </>;
}
