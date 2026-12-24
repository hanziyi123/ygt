"use strict";
const glyphs = {
  layout: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  history: "M3 11a9 9 0 1 1 2 7M3 5v6h6M12 7v5l3 2",
  help: "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M9 9a3 3 0 1 1 4 3q-1 .4-1 2M12 17h.01",
  info: "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M12 11v5M12 7.5h.01",
  settings: "M3 6h3m4 0h11M3 12h11m4 0h3M3 18h5m4 0h9 M10 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0M18 12a2 2 0 1 1-4 0 2 2 0 1 1 4 0M12 18a2 2 0 1 1-4 0 2 2 0 1 1 4 0",
  reset: "M3 5v6h6M3 11a9 9 0 1 1 2 7",
  table: "M3 4h18v16H3z M3 9h18M3 14h18M9 9v11",
  sheet: "M5 2h10l4 4v16H5z M14 2v5h5 M8 11h8m-8 4h8m-8 3h8M11 11v7",
  upload: "M12 16V3 M7 8l5-5 5 5M4 15v5h16v-5",
  download: "M12 3v13 M7 11l5 5 5-5M4 15v5h16v-5",
  minus: "M5 12h14",
  plus: "M5 12h14M12 5v14",
  play: "M6 4v16l13-8z",
  stop: "M5 5h14v14H5z",
  checkcircle: "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M7.5 12l3 3 6-6",
  down: "M6 9l6 6 6-6",
  image: "M3 4h18v16H3z M3 17l5-5 4 4 4-5 5 5 M15 8h.01",
  vector: "M3 3h5v5H3zM16 3h5v5h-5zM3 16h5v5H3zM16 16h5v5h-5z M8 5h8M5 8v8M19 8v8M8 19h8",
  network: "M6 4a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M16 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0M7 20a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M23 5a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M5.5 5.5l5.2 4.5M6.5 18.3l4.4-4.1M15 10l4-3.2",
  expand:"M3 9V4h5M16 4h5v5M3 15v5h5M16 20h5v-5",
  fit: "M4 9V4h5M15 4h5v5M4 15v5h5M15 20h5v-5M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0",
  search: "M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0M16 16l5 5",
  close: "M5 5l14 14M19 5L5 19",
  db:"M20 6a8 3 0 1 1-16 0 8 3 0 1 1 16 0M4 6v12a8 3 0 0 0 16 0V6 M4 12a8 3 0 0 0 16 0",
  calendar:"M3 5h18v16H3zM7 3v4M17 3v4M3 10h18M8 14h2M14 14h2M8 17h2",
  clock:"M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 6v6l4 2",
  pulse:"M2 12h5l3-8 4 16 3-8h5",
  link:"M10 7l2-2a5 5 0 0 1 7 7l-2 2M14 17l-2 2a5 5 0 0 1-7-7l2-2M8 16l8-8",
  branch:"M8 5a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M21 6a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M8 19a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M5.5 7.5v9M18 9c0 8-12 3-12 8",
  dots:"M6 12a2 2 0 1 1-4 0 2 2 0 1 1 4 0M22 12a2 2 0 1 1-4 0 2 2 0 1 1 4 0M9 12h.5m4 0h.5",
  arrow:"M3 12h18M15 6l6 6-6 6",
  next:"M9 6l6 6-6 6"
};
function icon(name) {
  return '<svg class="icon" aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="' + glyphs[name] + '"/></svg>';
}
document.querySelectorAll("[data-icon]").forEach(el => el.outerHTML = icon(el.dataset.icon));
