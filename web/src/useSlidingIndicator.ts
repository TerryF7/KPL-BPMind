import { useLayoutEffect, useRef, useState, type CSSProperties, type RefObject } from "react";

type GlideGeometry = { x: number; y: number; w: number; h: number };

export function useSlidingIndicator<T extends HTMLElement>(
  containerRef: RefObject<T | null>,
  activeKey: string,
  selector: string,
) {
  const [geometry, setGeometry] = useState<GlideGeometry | null>(null);
  const [animate, setAnimate] = useState(false);
  const previousKey = useRef(activeKey);

  useLayoutEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    const measure = (shouldAnimate: boolean) => {
      const target = container.querySelector<HTMLElement>(selector);
      if (!target) {
        setGeometry(null);
        return;
      }
      setAnimate(shouldAnimate);
      setGeometry(prev => {
        const next = {
          x: target.offsetLeft,
          y: target.offsetTop,
          w: target.offsetWidth,
          h: target.offsetHeight,
        };
        if (prev && prev.x === next.x && prev.y === next.y && prev.w === next.w && prev.h === next.h) {
          return prev;
        }
        return next;
      });
    };

    const keyChanged = previousKey.current !== activeKey;
    previousKey.current = activeKey;
    measure(keyChanged);

    const observer = new ResizeObserver(() => measure(false));
    observer.observe(container);
    let cancelled = false;
    document.fonts?.ready.then(() => {
      if (!cancelled) measure(false);
    }).catch(() => {});

    return () => {
      cancelled = true;
      observer.disconnect();
    };
  }, [containerRef, activeKey, selector]);

  const style: CSSProperties | undefined = geometry ? {
    transform: `translate3d(${geometry.x}px, ${geometry.y}px, 0)`,
    width: `${geometry.w}px`,
    height: `${geometry.h}px`,
  } : undefined;

  return { ready: geometry !== null, animate, style };
}
