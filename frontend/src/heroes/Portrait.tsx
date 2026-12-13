import { useState } from "react";
import type { Hero } from "./catalog";

export function Portrait({ hero, eager = false }: { hero: Hero; eager?: boolean }) {
  const [failed, setFailed] = useState("");
  return failed === hero.avatar
    ? <span aria-hidden="true" className="portrait portrait-fallback">{hero.name.slice(0, 1)}</span>
    : <img className="portrait" src={hero.avatar} alt="" width={72} height={72}
        loading={eager ? "eager" : "lazy"} decoding="async" referrerPolicy="no-referrer"
        onError={() => setFailed(hero.avatar)} />;
}
