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
    const footer = browse ? document.querySelector(".site-footer") : null;
    const measurePage = () => {
      if (!element.clientWidth) return;
      const style = getComputedStyle(element);
      // The resolved auto-fill template lists a length for each column, including empty tracks.
      const columns = style.gridTemplateColumns.trim().split(/\s+/).length;
      let rows = Math.ceil(targetPageSize / columns);
      const card = workspace && element.firstElementChild;
      if (workspace && card) {
        const cardRect = card.getBoundingClientRect();
        const gap = Number.parseFloat(style.rowGap);
        if (cardRect.width > 0) {
          const gridBottom = element.getBoundingClientRect().bottom;
          const spaceBelow = Number.parseFloat(style.paddingBottom)
            + (workspace.getBoundingClientRect().bottom - gridBottom)
            + (footer?.getBoundingClientRect().height ?? 0);
          // Measure from the top of the page so scrolling does not change pagination.
          const available = document.documentElement.clientHeight - cardRect.top - window.scrollY - spaceBelow;
          rows = Math.max(rows, Math.floor((available + gap) / (cardRect.width + gap)));
        }
      }
      setPageSize(columns * rows);
    };
    measurePage();
    const observer = new ResizeObserver(measurePage);
    observer.observe(element);
    if (footer) observer.observe(footer);
    if (browse) window.addEventListener("resize", measurePage);
    return () => {
      observer.disconnect();
      if (browse) window.removeEventListener("resize", measurePage);
    };
  }, [browse, hasMatches]);

  function changePage(n: number, dir?: Direction) {
    setPageOffset(n * pageSize);
    setPageTurn(dir ? prev => ({ dir, step: (prev?.step ?? 0) + 1 }) : null);
  }
  const pageAnim = pageTurn ? `${pageTurn.dir}-${pageTurn.step % 2}` : undefined;

  return { grid, page, pages, start, pageSize, changePage, pageAnim };
}
