import type { Page } from "./types";

type Icon = Page | "search" | "panel" | "help" | "refresh" | "plus" | "menu" | "folder" | "action" | "external";
const tint = { fill: "currentColor", fillOpacity: 0.13 };
const marks: Record<Icon, React.ReactNode> = {
  overview: <>
    <rect x="3" y="3" width="7" height="10" rx="1.6" {...tint} />
    <rect x="14" y="3" width="7" height="6" rx="1.6" />
    <rect x="3" y="17" width="7" height="4" rx="1.5" />
    <rect x="14" y="13" width="7" height="8" rx="1.6" {...tint} />
  </>,
  literature: <>
    <path d="M12 6Q8 3 2 4.5v14Q7 17 12 20q5-3 10-1.5v-14Q16 3 12 6Z" {...tint} />
    <path d="M12 6v14M5.5 9l3 .5m-3 3 3 .5M15.5 9.5l3-.5m-3 4 3-.5" />
  </>,
  evidence: <>
    <path d="M15 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11a2 2 0 0 1 2 2v3M7 7h7m-7 4h2" />
    <circle cx="15.5" cy="14.5" r="4.5" {...tint} />
    <path d="m19 18 3 3" />
  </>,
  design: <>
    <path d="M3 3v18h18M7 16v-3m6 3V9m6 7V5" />
    <path d="M7 16v-3m6 3V9m6 7V5" opacity=".16" strokeWidth="5" />
  </>,
  manuscript: <>
    <path d="M18 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9M7 8h3M7 12h1" />
    <path d="m11 16 1-4 8-8a1.9 1.9 0 0 1 2.7 2.7l-8 8-3.7 1.3ZM18 6l2.7 2.7" {...tint} />
  </>,
  review: <>
    <path d="m12 2 8 3v6q0 7-8 11-8-4-8-11V5Z" {...tint} />
    <path d="m8.5 11.5 2.5 2.6 5-5.2" />
  </>,
  search: <><circle cx="10" cy="10" r="7" /><path d="m15.5 15.5 5.5 5.5" /></>,
  panel: <><rect x="2.5" y="4" width="19" height="16" rx="2.5" /><path d="M14 4h5q2.5 0 2.5 2.5v11Q21.5 20 19 20h-5Z" {...tint} /></>,
  help: <><circle cx="12" cy="12" r="9.5" /><path d="M9 9a3 3 0 1 1 4 2.8q-1 .4-1 1.7M12 17h.01" /></>,
  refresh: <path d="M21 12a9 9 0 1 1-2.6-6.4L21 8m0-5v5h-5" />,
  plus: <path d="M12 4v16M4 12h16" />,
  menu: <path d="M3 6h18M3 12h18M3 18h18" />,
  folder: <path d="M2 7a3 3 0 0 1 3-3h4l3 3h7a3 3 0 0 1 3 3v7a3 3 0 0 1-3 3H5a3 3 0 0 1-3-3Z" {...tint} />,
  external: <path d="M5 19 19 5M7 5h12v12" />,
  action: <path d="m5 6 6 6-6 6m8 0h6"/>,
};

export function WorkspaceIcon({ name, size = 20 }: { name: Icon; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      {marks[name]}
    </svg>
  );
}

export function searchModifier() {
  return /Mac|iPhone|iPad|iPod/.test(navigator.platform) ? "⌘" : "Ctrl";
}
