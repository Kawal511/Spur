import { useEffect, useLayoutEffect, useRef, useState } from "react";

export const TICK = 60;
export const calm = () => typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;

/** A clock that plays recorded steps at reading speed. It waits at the end if more may still come. */
export function usePlay(end: number, startNow: boolean, more: boolean) {
  const [clock, setClock] = useState(() => (startNow && !calm() ? 0 : Infinity));
  const [on, setOn] = useState(true), [fast, setFast] = useState(false);
  const done = clock >= end && !more, moving = on && clock < end;
  useEffect(() => {
    if (!moving) return;
    const beat = setInterval(() => setClock((now) => Math.min(end, now + TICK * (fast ? 3 : 1))), TICK);
    return () => clearInterval(beat);
  }, [moving, end, fast]);
  return {
    clock, on, fast, done, moving,
    toggle: () => { if (done) { setClock(0); setOn(true); } else setOn(!on); },
    showAll: () => { setClock(Infinity); setOn(true); },
    faster: () => setFast(!fast),
  };
}

/** Keep the newest message in sight, unless the reader has scrolled up. */
export function useFollow(moving: boolean) {
  const box = useRef<HTMLDivElement>(null), follow = useRef(true);
  useLayoutEffect(() => {
    if (moving && follow.current && box.current) box.current.scrollTop = box.current.scrollHeight;
  });
  const onScroll = () => {
    const el = box.current;
    if (el) follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 60;
  };
  return { box, onScroll, again: () => { follow.current = true; } };
}
