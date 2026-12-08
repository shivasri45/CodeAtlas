---
name: CodeAtlas
description: A continuous topographic survey for learning coding concepts and exploring repository evidence.
colors:
  route-gold: "#efd066"
  gold-ink: "#292510"
  pine-masthead: "#204634"
  pine-masthead-dark: "#16382b"
  masthead-ink: "#f2f5e6"
  revision-blue: "#deedf0"
  revision-blue-dark: "#1e3640"
  waterway-blue: "#abcdd8"
  waterway-blue-dark: "#346276"
  survey-wash: "#e5ecc52b"
  survey-wash-dark: "#10271bb0"
  landmark-green: "#284f35"
  landmark-gold: "#f0cf60"
  landmark-blue: "#245978"
  landmark-label: "#f9fae9"
  landmark-label-ink: "#20390f"
  fallback-paper: "hsl(77 28% 94%)"
  fallback-paper-dark: "hsl(154 20% 12%)"
  panel-paper: "hsl(72 34% 98%)"
  panel-paper-dark: "hsl(151 21% 16%)"
  layer-green: "#e3ebd7"
  layer-green-dark: "#25392e"
  workspace-ink: "hsl(152 28% 15%)"
  workspace-ink-dark: "hsl(88 28% 92%)"
  rule-green: "hsl(102 19% 80%)"
  rule-green-dark: "hsl(133 16% 31%)"
  focus-green: "hsl(150 56% 27%)"
  focus-green-dark: "hsl(146 45% 70%)"
typography:
  display:
    fontFamily: "Source Sans 3, Segoe UI, system-ui, sans-serif"
    fontSize: "clamp(42px, 6.5vw, 78px)"
    fontWeight: 650
    lineHeight: 1
    letterSpacing: "-.037em"
  headline:
    fontFamily: "Source Sans 3, Segoe UI, system-ui, sans-serif"
    fontSize: "clamp(29px, 4vw, 43px)"
    fontWeight: 650
    lineHeight: 1.12
    letterSpacing: "-.037em"
  title:
    fontFamily: "Segoe UI Variable, Segoe UI, system-ui, sans-serif"
    fontSize: "17px"
    fontWeight: 650
    letterSpacing: "-.015em"
  body:
    fontFamily: "Segoe UI Variable, Segoe UI, system-ui, sans-serif"
    fontSize: "15px"
    lineHeight: 1.5
  label:
    fontFamily: "Segoe UI Variable, Segoe UI, system-ui, sans-serif"
    fontSize: "13px"
  landmark-label:
    fontFamily: "Segoe UI Variable, Segoe UI, system-ui, sans-serif"
    fontSize: "13px"
    fontWeight: 700
    lineHeight: 1.3
  mono:
    fontFamily: "Cascadia Mono, Consolas, monospace"
rounded:
  landmark-label: "4px"
  chip: "5px"
  control: "6px"
  frame: "12px"
spacing:
  control-gap: "7px"
  panel-inset: "18px"
  gutter: "clamp(20px, 4vw, 64px)"
components:
  button-primary:
    backgroundColor: "{colors.route-gold}"
    textColor: "{colors.gold-ink}"
    rounded: "{rounded.control}"
    padding: "7px 12px"
  button-secondary:
    backgroundColor: "{colors.panel-paper}"
    textColor: "{colors.workspace-ink}"
    rounded: "{rounded.control}"
    padding: "7px 12px"
  button-ghost:
    backgroundColor: "transparent"
    rounded: "{rounded.control}"
    padding: "7px 12px"
  text-field:
    backgroundColor: "{colors.panel-paper}"
    textColor: "{colors.workspace-ink}"
    rounded: "{rounded.control}"
    padding: "9px 11px"
  workspace-nav:
    backgroundColor: "{colors.pine-masthead}"
    textColor: "{colors.masthead-ink}"
  revision-toolbar:
    backgroundColor: "{colors.revision-blue}"
    height: "55px"
  status-chip:
    rounded: "{rounded.chip}"
    padding: "3px 7px"
  data-card:
    backgroundColor: "{colors.panel-paper}"
    rounded: "{rounded.frame}"
    padding: "{spacing.panel-inset}"
  landmark-trail:
    backgroundColor: "transparent"
  landmark-stop:
    rounded: "{rounded.control}"
    padding: "7px 5px 4px"
  landmark-marker:
    backgroundColor: "{colors.landmark-green}"
    size: "37px"
  landmark-label:
    backgroundColor: "{colors.landmark-label}"
    textColor: "{colors.landmark-label-ink}"
    typography: "{typography.landmark-label}"
    rounded: "{rounded.landmark-label}"
    padding: "3px 9px"
  landmark-detail:
    rounded: "{rounded.frame}"
    padding: "clamp(17px, 2.4vw, 27px)"
---

# Design System: CodeAtlas

## Overview

**Creative North Star: "The Coding Survey Atlas"**

CodeAtlas takes its visual cues from the folded green topographic map in its logo. A continuous survey sheet fills the viewport across the workspace. Contour lines, mineral blue waterways and fine gold roads remain visible around the floating header and between solid paper reading surfaces.

Overview introduces general coding concepts through six waypoints and short examples, available before import. The shared terrain gives each view a consistent setting. Revision controls, dependency graphs, metrics and source panels keep indexed repository evidence easy to read.

**Key Characteristics**

- A fixed, full-viewport topographic backdrop across all workspace views.
- A floating pine masthead, blue revision toolbar and gold primary actions.
- Solid paper reading surfaces and standalone labeled waypoints.
- Light and dark terrain washes paired with theme-specific interface colors.

## Colors

### Primary

- **Route gold** identifies primary actions, the current workspace underline, the wayfinding trail and the selected landmark label. Pair filled gold controls with gold ink.

### Secondary

- **Pine masthead** anchors workspace navigation in both themes. **Revision blue** groups repository, branch and commit selectors with symbol search. **Waterway blue** tints the rule between the two header bands.

### Tertiary

- **Survey washes** tint the same raster in both themes. The light wash softens the printed greens, waterways and roads, and the dark green wash deepens the terrain. Green, gold and blue landmark markers pair with distinct icons and written names.

### Neutral

- **Fallback paper** sits behind the terrain image. **Panel paper** holds controls and evidence, and **layer green** marks inset revision summaries. **Workspace ink** and **rule green** respond to the theme. Landmark labels keep light paper and dark ink in both themes, with route gold for selection.

**The Labeled Landmark Rule.** Pair each marker color with a distinct icon and visible name. Show selection with both a marker outline and a gold label.

## Typography

- **Display and headlines** use Source Sans 3 at weight 650. The atlas title uses the larger fluid scale. Other workspace titles use the compact headline scale.
- **Section titles and body** use Segoe UI Variable with Segoe UI and system fallbacks. Body copy starts at 15px. Compact controls, descriptions and labels use 13–14px.
- **Code identifiers** such as commit hashes use Cascadia Mono, with Consolas and monospace fallbacks. Data lists use tabular numerals where values align in columns.

## Layout

The floating header and main workspace share a 1350px maximum width and fluid gutters. Overview sets the title and selected landmark detail across the terrain, with a six-stop trail above the repository data. The trail bends around the two middle stops on wide screens. At 780px and below, the title, trail and detail stack in that order. The trail doubles back across two rows, with reading and keyboard focus order following the route from left to right on top and right to left below. At 650px and below, the masthead wraps, search fills its own row below the revision selectors, and repository sections stack with 17px page gutters.

## Elevation & Depth

The fixed terrain covers the viewport while the workspace scrolls. Use the 1536 × 1024 generated [terrain WebP](frontend/src/assets/survey-terrain.webp) and its accompanying [prompt record](frontend/src/assets/survey-terrain.webp.json). Tonal fills and one-pixel rules define the solid paper surfaces. The selected landmark detail mixes its group color into opaque paper. Short control transitions and the workspace fade respect reduced-motion preferences.

## Shapes

Frames and landmark details use 12px corners. Standard controls use 6px, chips 5px and landmark labels 4px. A rotated 37px marker forms a teardrop with an upright icon. Its button keeps a 64px minimum width and a 70px minimum height.

## Components

- **Buttons.** Gold marks the primary action. Secondary buttons use panel paper and a thin border. Ghost buttons use a transparent base and a tinted hover. Keyboard focus uses a 2px outline.
- **Fields.** Give text fields a visible label, a thin border and a panel paper fill. The repository, branch and commit selectors share a blue toolbar with symbol search. Their controls sit in 34px frames. Use the monospace stack for commit values.
- **Navigation.** Use the [folded map logo](frontend/public/codeatlas-logo.png) in the pine masthead. The current workspace receives a gold underline and heavier text. On narrow screens, the workspace icons drop away. At 365px and below, Graph and History shorten the visible labels while the buttons keep their full accessible names. The API status shows a dot and its text stays available to assistive technology.
- **Cards and status chips.** Use bordered paper cards for detail and pale green insets for revision summaries. Use compact outlined chips with readable state text for evidence and coverage.
- **Coding landmarks.** Modules, Functions, Classes, API routes, Tests and Dependencies are standalone buttons on the wayfinding trail. The guide prompts visitors to select a waypoint. Activating one sets its pressed state, updates the live definition and example, and brings the guide into view when needed. Keep keyboard focus on the button, marked by a dark outline and pale ring.
- **Dependency graph.** Use the graph's node shapes, relationship line styles and legend for indexed evidence. Keep its search, filtering and legend adjacent to the graph.

## Do's and Don'ts

### Do

- **Do** carry visible terrain and waterways through the workspace in both themes.
- **Do** place reading surfaces over the shared terrain and give each waypoint an icon, name and visible selected state.
- **Do** keep the selected repository and revision visible around evidence tools.

### Don't

- **Don't** use generic waypoint positions or decorative routes to represent repository relationships.
- **Don't** give routine secondary actions the gold primary fill.
