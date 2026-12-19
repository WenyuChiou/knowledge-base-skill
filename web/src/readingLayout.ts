import { useEffect, useRef, useState } from "react";

// Match the reading desk and mobile sidebar breakpoints in library.css.
export function useCompactReadingLayout(
  beforeChange?: (compact: boolean) => void,
  maxWidth: 760 | 1080 = 1080,
) {
  const query = `(max-width: ${maxWidth}px)`;
  const callback = useRef(beforeChange);
  callback.current = beforeChange;
  const [compact, setCompact] = useState(
    () =>
      typeof window.matchMedia === "function" &&
      window.matchMedia(query).matches,
  );
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const media = window.matchMedia(query);
    setCompact(media.matches);
    const change = (event: MediaQueryListEvent) => {
      callback.current?.(event.matches);
      setCompact(event.matches);
    };
    media.addEventListener("change", change);
    return () => media.removeEventListener("change", change);
  }, [query]);
  return compact;
}
