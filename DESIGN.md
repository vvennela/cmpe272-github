---
version: alpha
name: ShuttleScope
description: A South Bay commuter dashboard inspired by transit wayfinding and route diagrams.
colors:
  ink: "#14181b"
  muted: "#576066"
  brand: "#0d5c4d"
  brand-hover: "#084439"
  canvas: "#f4f3ef"
  surface: "#ffffff"
  tint: "#edf4f2"
  line: "#d7d6ce"
  accent: "#d98218"
  error: "#b42318"
  scroll: "#9ca3a0"
  scroll-hover: "#707875"
  scroll-active: "#474f4d"
typography:
  body:
    fontFamily: '"Avenir Next", Avenir, "Segoe UI", -apple-system, sans-serif'
  display:
    fontFamily: '"Helvetica Neue", "Avenir Next", "Segoe UI", sans-serif'
  data:
    fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace'
rounded:
  DEFAULT: "6px"
spacing:
  panel-gap: "14px"
  page-max: "1520px"
components:
  button:
    height: "38px"
    rounded: "4px"
  panel:
    rounded: "6px"
---

# ShuttleScope design system

## Overview

A product surface for South Bay commuters choosing a pickup hub and checking a shuttle connection. Evidence: README.md proposal, database/example_network.sql, backend/routes/maps.py, and the requested first dashboard. English (en-US), Pacific schedule times; mobile at the pickup hub and desktop while planning. No Japan-market scope.

North Star: station wayfinding, pairing a Solari split-flap welcome bar, interactive SVG Bay Area corridor schematic, and continuous corridor ticker with the live hub/map/schedule workspace. Avoid marketing hero imagery, unrelated metric cards, and claims of real-time tracking. The commuter dashboard defines the shared visual language; account screens reuse its panels, buttons, typography and header.

Runtime ownership: backend/static/dashboard.css :root is the canonical token source. Frontmatter mirrors those variables by the same names; typography roles map to --font-body, --font-display, --font-data, DEFAULT radius maps to --radius. Google map feature styles read brand, ink and surface tokens from computed style, keeping the map synchronized with CSS. Update the documentation and runtime together. No build-time adapter or alternate theme.

## Colors

Light surfaces and slate-teal type keep the road map legible. Brand teal indicates selection and primary action; gold distinguishes stored shuttle positions. Error red is always paired with text. Focus uses a visible teal outline. Scrollbar tokens apply globally; forced-colors mode defers to system colors.

## Typography

System-installed Avenir/Segoe UI for prose, Trebuchet for the restrained headline, and system monospace for schedule times. No remote font dependency or font swap. Localized numeric and load-time formatting uses en-US and America/Los_Angeles. Stored schedule times are displayed as Pacific clock times without inventing operating dates.

Use direct, sentence-case headings and concise supporting copy. Avoid decorative eyebrow labels when the section heading already provides context; reserve small text for meaningful metadata, field labels, and status.

## Layout

Maximum 1600px page width. At 1200px and above: hub rail, geographic map, schedule rail. Below 1200px: hub rail and stacked map/schedule. Below 760px: one document-scrolling column; the hub choices remain paired. Map height is reserved before loading. All content panels have natural height; no global viewport clipping. Lists intentionally render all hubs because the existing network API returns the complete small network; revisit API pagination for a larger service.

## Elevation & Depth

Flat white panels on a matte stone canvas, separated by crisp 1px borders without drop shadows or translucent blur layers. Shadows are limited to map markers. The map stays below document controls. No floating dialogs or global overlay system is needed.

## Shapes

6px panel corners, 4px controls, and hairline-divided hub list rows with a 3px brand selection indicator. Filled hub markers, hollow stops, and square amber shuttle markers encode type through shape and color.

## Components

Shared action classes are .button, .primary, .secondary, .compact. Hover, focus, pressed, disabled and busy states are provided; busy labels retain width. Native details owns coordinate disclosure. Native inputs and the coordinates form own validation, inline errors, field association, and first-invalid focus. Account screens reuse these controls and a shared _header.html; admin and commute screens reuse native selects and time controls.

Canonical feedback: #network-status for loading/refresh/network errors; #location-status for nearest-hub lookup; #coordinate-error for invalid fields; #map-status for a missing map background. These persist inline with polite status announcements. Requests time out after 12 seconds; duplicate actions are blocked. Failed refresh preserves previous data; failed positions do not hide schedules.

Hub buttons use aria-pressed and preserve keyboard focus when selected. A committed hub is shareable through ?hub=. Coordinates and browser location are transient; never stored in URLs or localStorage. Location is requested only by an explicit action and sent only to the same-origin nearest-hub endpoint. Manual coordinates provide a permission-independent alternative.

Map markers mirror readable hub/schedule lists. View all and zoom buttons provide alternatives to dragging. Map access/load failures preserve hub and schedule lists, show an inline error and offer Retry map. Dashed lines show stop order, not computed roads. Positions have no timestamps in the API, so the interface explicitly says last reported and time unavailable. Capacity minus assigned riders is an estimate of availability, not a reservation.

Motion is limited to 150ms button color feedback; reduced motion disables app-owned transitions; map viewport behavior is owned by Google Maps. All dynamic data is inserted with textContent, including Google map marker and info-window content.

## Do's and Don'ts

- Do keep selection synchronized across hubs, map and schedule.
- Do provide loading, error, empty and partial-data recovery in the same panel structure.
- Don't label stored coordinates live or invent GPS freshness, route roads, or operating days.
- Don't expose the server Google API key. Hub/schedule lists and coordinate lookup remain available without map access; map rendering uses a separate restricted browser key.

### Canonical UI Map

| Capability | Canonical owner | Source of truth | Allowed variants | Verification |
|---|---|---|---|---|
| Form | native dashboard/account forms and their JS; shared _header.html for logout | DESIGN.md, AUTH.md and server validation | coordinates, geolocation, directions, signup/login/logout | backend tests, tests/test_directions.cjs, tests/test_account.cjs |
| Select/Listbox | native | dashboard/admin select elements | schedule constraint, ranking, route and driver choices | frontend and backend tests |
| Date | native | dashboard/admin time inputs | target time and shuttle schedule times | frontend and backend tests |
| Scrollbar | global dashboard.css baseline | :root scrollbar tokens | forced-colors system rendering | static audit and stylesheet inspection |

### Directions extension

The directions panel extends the same flat panel, action, error, and input system. It sits below the network workspace with form/results columns above 760px and natural document stacking below. Native radio buttons own four travel modes; no custom select/listbox is introduced. Body instructions are 15px; fields are 16px. No new palette or typography tokens.

The selected hub determines the destination. Hub/location changes, address edits, or mode changes abort outstanding work and clear old directions. Versions guard both API responses and asynchronous map loading; repeated submit is blocked. A successful refresh of an unchanged hub preserves directions. Request errors retain the address for retry. Empty routes and missing instructions have explicit recovery copy. Inline #directions-status and #directions-error announce results/errors; blank address validation focuses the input. Addresses are not stored in application state outside the current page or persisted in browser storage/URLs; explicit Google Maps navigation links carry the origin to Google. The form explains Google receives the address.

Provider contract: one Google map owns the network, address-lookup positions and calculated routes. The server Routes/Places key remains private; the browser-restricted Maps JavaScript key is exposed only as intended for that SDK. The SDK loads once on dashboard startup and a shared initialization promise prevents duplicate maps during simultaneous requests. Google attribution remains visible. Map load failures do not block the lists or instructions, and a retry recovers in place. Solid route geometry is cleared when hub/origin/mode changes; dashed stop-order lines remain distinct. The View route on map action fits the current trip, scrolls to the map heading and moves focus there. View all fits network, lookup location and any current route.

Advanced markers use descriptive titles, native gmp-click events and the shared palette. Hub markers persist across selection/refresh to preserve marker focus. Other overlays and their listeners are cleaned up when replaced. Network markers and trip geometry share the same map; no map elements are duplicated in the directions panel. Google map loads now happen at dashboard entry; this usage change is documented in README.md. Existing local keys continue to work. A production map ID can be configured; local development defaults to DEMO_MAP_ID.

### Account screens

The account screens reuse the dashboard's teal palette, flat panels and system fonts. Desktop pairs a compact transit-connection diagram with a form panel; below 760px they stack in document flow. Header controls wrap at narrow widths, and names wrap rather than clipping essential account actions. Each route has its own title and first-error focus. Shared header template owns guest links, signed-in name and POST logout; shared account template/JS owns signup and login fields, status, password toggles, and request recovery. See AUTH.md for domain and session rules.

Native forms use novalidate and server-side validation with JS enhancement; errors live in named inline regions and associate with fields. Password inputs start masked, allow autofill and paste, and have accessible show/hide buttons. Busy submit preserves button size and blocks duplicates. Safe non-password values survive errors. Rate-limit and database failures retain a recovery path. Logout uses the app-owned POST form. The account layout keeps the dashboard's global scrollbar and reduced-motion baseline; no new token palette is introduced.

### Team portal integration

The admin portal uses the same tokens, native controls, inline status messages and Google Maps provider. Its location picker supports map clicks, dragging and manual coordinates; address lookup retains the teammate's optional OpenStreetMap geocoder. Missing Google access keeps manual coordinates and operations usable. The employee commute preview draws dashed stop connections on the shared dashboard map, labels these as connections rather than roads, and clears the preview when the selected hub or directions change. Map preview navigation focuses the network heading. Native select controls own schedule/ranking/assignment choices and native time inputs own schedule times. Admin and employee mutations retain the teammate's authorization and CSRF checks.
