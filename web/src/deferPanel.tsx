import { useEffect, useState, type ComponentType } from "react";
import { pickLocale, translator } from "./i18n";
import type { Locale } from "./types";

/** Hidden pages stay mounted to preserve drafts. Fetch a panel on first use,
 * then keep passing it fresh props even while its parent is hidden. */
export function deferPanel<P extends object>(load: () => Promise<ComponentType<P>>) {
  return function DeferredPanel(props: P & { when?: boolean; locale?: Locale }) {
    const { when = true, locale = "en" } = props;
    const [Panel, setPanel] = useState<ComponentType<P> | null>(null);
    const [failed, setFailed] = useState(false);
    useEffect(() => {
      if (!when || Panel || failed) return;
      let current = true;
      load().then(
        (component) => { if (current) setPanel(() => component); },
        () => { if (current) setFailed(true); },
      );
      return () => { current = false; };
    }, [when, Panel, failed]);

    if (Panel) return <Panel {...props} />;
    if (!when) return null;
    if (failed) return (
      <div role="alert">
        {pickLocale(locale, {
          en: "This tool could not load.",
          "zh-TW": "無法載入這項工具。",
          "zh-CN": "无法加载此工具。",
        })}{" "}
        <button type="button" className="button secondary small" onClick={() => setFailed(false)}>
          {translator(locale)("retry")}
        </button>
      </div>
    );
    return <p role="status" className="small muted">{pickLocale(locale, {
      en: "Loading tool…",
      "zh-TW": "正在載入工具…",
      "zh-CN": "正在加载工具…",
    })}</p>;
  };
}

export const DeferredSyncHooksPanel = deferPanel(
  () => import("./SyncHooksBar").then((module) => module.SyncHooksPanel),
);
