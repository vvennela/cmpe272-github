---
version: 2.1
name: ShuttleScope
description: Bay Area employer shuttle coordination and multimodal commute platform — Pacific Fog & Timber editorial design system with splash authentication gate.
colors:
  ink: "#151D19"
  muted: "#54605A"
  brand: "#245643"
  brand-hover: "#1A4032"
  sage: "#B7C99B"
  copper: "#C68157"
  canvas: "#EEECE1"
  surface: "#F7F5EE"
  stone: "#E5E2D6"
  tint: "#E3EAE0"
  line: "#CFCBC0"
  accent: "#C68157"
  error: "#B03A2E"
  scroll: "#8F9992"
  scroll-hover: "#636E67"
  scroll-active: "#33433A"
typography:
  body:
    fontFamily: '"Bricolage Grotesque", "Avenir Next", "Segoe UI", -apple-system, sans-serif'
  display:
    fontFamily: '"Fraunces", "Iowan Old Style", "Baskerville", Georgia, serif'
  data:
    fontFamily: '"IBM Plex Mono", ui-monospace, SFMono-Regular, Menlo, monospace'
rounded:
  DEFAULT: "4px"
spacing:
  panel-gap: "24px"
  page-max: "1480px"
components:
  button:
    height: "42px"
    rounded: "4px"
  panel:
    rounded: "4px"
---

# ShuttleScope Design System — Pacific Fog & Timber

## Overview

A product surface for Bay Area commuters choosing a pickup hub, inspecting live shuttle arrivals, and planning door-to-desk multimodal trips across BART, bus, and employer shuttles. English (en-US), Pacific schedule times (`America/Los_Angeles`).

North Star: independent editorial cartography paired with transit-dispatch clarity. Instead of boxed-in SaaS cards, pages flow across alternating full-bleed bands of Deep Forest Ink (`#151D19`), Warm Parchment (`#EEECE1`), Crisp Linen (`#F7F5EE`), and Mineral Stone (`#E5E2D6`), anchored by fine `1px` architectural rules and expressive editorial serif headlines.

Runtime ownership: `backend/static/dashboard.css` `:root` is the canonical token source. Frontmatter mirrors those variables by the same names. Google map polylines and overlays read `--brand` and `--accent` from computed style, keeping the map synchronized with CSS.

## Colors

- **Deep Forest Ink (`#151D19`)** & **Secondary Forest (`#26332C`)**: Full-bleed opening stage, header navigation, admin telemetry header, auth split showcase, and footer. Paired with `#EEECE1` text, Muted Sage (`#B7C99B`), and Burnt Copper (`#C68157`).
- **Warm Parchment (`#EEECE1`)**, **Crisp Linen (`#F7F5EE`)**, & **Mineral Stone (`#E5E2D6`)**: Daylight reading, map, schedules, directions, and operations bands. Paired with Deep Forest Ink (`#151D19`) text and Pine (`#245643`) interactive states.
- **Burnt Copper (`#C68157`)**: Active vehicle markers, route pulses, and primary warm focal accents.
- **Error Clay (`#B03A2E`)**: Always paired with accessible text labels and field association.

## Typography

- **Display:** `Fraunces` (optical serif with Italic WONK/SOFT accents, falling back to `Iowan Old Style` / `Georgia`) for editorial headings and page titles with tight leading (`0.98–1.08`).
- **Functional UI & Body:** `Bricolage Grotesque` (expressive ink-trap grotesque, falling back to `Avenir Next` / `Segoe UI`) for navigation, controls, forms, and route steps.
- **Data & Schedules:** `IBM Plex Mono` with `tabular-nums` for Pacific clock times, hub counts, split-flap badges, GPS timestamps, and coordinates.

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
