import { useLayoutEffect, useRef, useState } from "react";

const targetPageSize = 40;
type Direction = "next" | "prev";

export function useHeroPagination(count: number, browse: boolean) {
  const grid = useRef<HTMLDivElement>(null);
  const [pageSize, setPageSize] = useState(targetPageSize);
  const [pageOffset, setPageOffset] = useState(0);
  const [pageTurn, setPageTurn] = useState<{ dir: Direction; step: number } | null>(null);
  const hasMatches = count > 0;
  const pages = Math.max(1, Math.ceil(count / pageSize));
  const page = Math.min(Math.floor(pageOffset / pageSize), pages - 1);
  const start = page * pageSize;

  useLayoutEffect(() => {
    const element = grid.current;
    if (!element) return;
    const workspace = browse ? element.closest(".workspace") : null;
    const footer = browse ? document.querySelector(".site-footer") : element.parentElement?.querySelector(".selection-tray");
    let measuredWidth = 0;
    let measuredHeight = 0;
    const measurePage = () => {
      // Hidden tabs have no layout. Keep the last visible measurements until they return.
      if (!element.clientWidth) return;
      measuredWidth = element.clientWidth;
      measuredHeight = document.documentElement.clientHeight;
      const style = getComputedStyle(element);
      // The resolved auto-fill template lists a length for each column, including empty tracks.
      const columns = style.gridTemplateColumns.trim().split(/\s+/).length;
      let rows = Math.ceil(targetPageSize / columns);
      const card = element.firstElementChild;
      if (card) {
        const cardRect = card.getBoundingClientRect();
        const gap = Number.parseFloat(style.rowGap);
        if (cardRect.width > 0) {
          const gridRect = element.getBoundingClientRect();
          const spaceBelow = Number.parseFloat(style.paddingBottom)
            + (workspace ? workspace.getBoundingClientRect().bottom - gridRect.bottom : 0)
            + (footer?.getBoundingClientRect().height ?? 0);
          // Measure from the top of the page so scrolling does not change pagination.
          const available = measuredHeight - cardRect.top - window.scrollY - spaceBelow;
          rows = Math.max(rows, Math.floor((available + gap) / (cardRect.width + gap)));
        }
      }
      setPageSize(columns * rows);
    };
    measurePage();
    // A taller selection tray must not move the focused hero onto another page.
    const observer = new ResizeObserver(() => {
      if (browse || element.clientWidth !== measuredWidth || document.documentElement.clientHeight !== measuredHeight) measurePage();
    });
    observer.observe(element);
    if (browse && footer) observer.observe(footer);
    window.addEventListener("resize", measurePage);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", measurePage);
    };
  }, [browse, hasMatches]);

  function changePage(n: number, dir?: Direction) {
    setPageOffset(n * pageSize);
    setPageTurn(dir ? prev => ({ dir, step: (prev?.step ?? 0) + 1 }) : null);
  }
  const pageAnim = pageTurn ? `${pageTurn.dir}-${pageTurn.step % 2}` : undefined;

  return { grid, page, pages, start, pageSize, changePage, pageAnim };
}
