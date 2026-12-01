---
version: 3.0
name: ShuttleScope
description: Bay Area employer shuttle coordination platform — Preserved tracking-bus splash header paired with a Linear-inspired obsidian workbench, EB Garamond editorial serif, and IBM Plex Mono telemetry.
colors:
  ink: "#F7F8F8"
  muted: "#9BA1A8"
  brand: "#5E6AD2"
  brand-fill: "#4E5AC7"
  brand-hover: "#424DB8"
  sage: "#B7C99B"
  copper: "#C68157"
  live: "#4EA776"
  canvas: "#08090A"
  surface: "#0F1011"
  elevated: "#16181B"
  splash: "#111714"
  tint: "#1A1D24"
  line: "rgba(255, 255, 255, 0.09)"
  accent: "#C68157"
  error: "#F28B82"
  scroll: "#3A3F47"
  scroll-hover: "#555C66"
  scroll-active: "#7D8590"
typography:
  body:
    fontFamily: '"EB Garamond", "Iowan Old Style", Georgia, serif'
  display:
    fontFamily: '"EB Garamond", "Iowan Old Style", Georgia, serif'
  data:
    fontFamily: '"IBM Plex Mono", ui-monospace, SFMono-Regular, Menlo, monospace'
rounded:
  DEFAULT: "8px"
spacing:
  panel-gap: "24px"
  page-max: "1480px"
components:
  button:
    height: "40px"
    rounded: "8px"
  panel:
    rounded: "12px"
---

# ShuttleScope Design System — Linear Obsidian & EB Garamond

## Overview

Bay Area commuter network behind a full-bleed dark splash authentication gate (`splash.html`). Signed-in views preserve the animated tracking-bus splash header (`#111714`) and transition into a dark, hairline-framed Linear-inspired obsidian workspace (`#08090A` / `#0F1011` / `#16181B`). English (en-US), Pacific times (`America/Los_Angeles`).

## Typography

- **Display & Editorial Copy:** `EB Garamond` (Roman & Italic) across hero headlines, section titles, navigation, hub titles, and body copy.
- **Data, Controls & Telemetry:** `IBM Plex Mono` (`tabular-nums`) for timestamps, coordinates, status tags, command shortcuts, seats, and schedules.

## Layout & Scrolling

Full-bleed horizontal chapters (`100%` viewport width background bands wrapping a `1480px` max-width editorial grid). Rather than stacking detached white cards, regions use `1px` architectural hairlines, background tone transitions, and generous vertical pacing.

At `1200px` and above: 3-zone network workbench (hub directory | geographic map | departure board). Below `1200px`: hub rail + stacked map/schedule. Below `760px`: single-column mobile flow with `44px+` touch targets and zero horizontal overflow.

## Elevation & Shapes

Flat, tactile, zero drop shadows outside map markers, zero frosted-glass blur. Crisp `4px` / `2px` architectural corners.

## Accessibility & Motion

- All dynamic content uses `textContent`.
- `prefers-reduced-motion: reduce` disables parallax, marquee loops, pulse rings, flip animations, and reveal transitions while preserving immediate visibility.
- `forced-colors: active` defers to system highlights and borders.
- Canonical feedback regions (`#network-status`, `#location-status`, `#coordinate-error`, `#map-status`, `#nearby-status`, `#directions-status`, `#directions-error`, `#fleet-status`, `#admin-status`, `#tracking-status`, `#account-error`) remain inline and polite.
