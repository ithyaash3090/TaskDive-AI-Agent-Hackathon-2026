---
name: TaskDive
description: A keyboard-first desktop console for preparing commands and inspecting runs.
colors:
  canvas: "#101014"
  surface: "#18181f"
  inset: "#22222a"
  line: "#32323d"
  control: "#707086"
  ink: "#edecf3"
  muted: "#b7b6c4"
  accent: "#b5a4ff"
  on-accent: "#171325"
  tint: "#302842"
  focus: "#c6b6ff"
  positive: "#6ce4b7"
  success-bg: "#17372f"
  danger: "#ff98aa"
  danger-bg: "#422433"
  commit: "#f4c27a"
  commit-bg: "#3a2c20"
typography:
  title:
    fontFamily: 'Geist, "Segoe UI", sans-serif'
    fontSize: "24px"
    fontWeight: 650
    lineHeight: 1.2
    letterSpacing: "-0.03em"
  body:
    fontFamily: 'Geist, "Segoe UI", sans-serif'
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.5
  caption:
    fontFamily: 'Geist, "Segoe UI", system-ui, sans-serif'
    fontSize: "0.75rem"
  mono:
    fontFamily: '"Cascadia Mono", Consolas, ui-monospace, monospace'
    fontSize: "0.75rem"
    fontWeight: 400
    lineHeight: 1.45
rounded:
  r-control: "6px"
  r-panel: "10px"
  r-hud: "12px"
spacing:
  space-1: "4px"
  space-2: "8px"
  space-3: "12px"
  space-4: "16px"
  space-6: "24px"
  space-8: "32px"
components:
  button-primary:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.on-accent}"
    rounded: "{rounded.r-control}"
    padding: "0 17px"
  button-secondary:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.r-control}"
    padding: "0 17px"
  button-danger:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.danger}"
    rounded: "{rounded.r-control}"
    padding: "0 17px"
  search:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.r-control}"
    width: "220px"
    height: "39px"
    padding: "0 12px"
  view-active:
    backgroundColor: "{colors.tint}"
    textColor: "{colors.accent}"
    rounded: "{rounded.r-control}"
    padding: "0 14px"
  completed:
    backgroundColor: "{colors.success-bg}"
    textColor: "{colors.positive}"
    rounded: "30px"
    padding: "5px 10px 5px 8px"
  external-commit:
    backgroundColor: "{colors.commit-bg}"
    textColor: "{colors.commit}"
    rounded: "{rounded.r-control}"
    padding: "3px 9px"
  inspector:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.r-panel}"
    padding: "14px"
  keycap:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.muted}"
    rounded: "5px"
    padding: "1px 5px"
---

# Design System: TaskDive

## Overview

**Creative North Star: "The Operator's Console"**

Keep the command, its consequence and the evidence in reading order. In Workflows, selecting a run keeps its row visible while the inspector shows the recorded steps.

A charcoal canvas frames compact lists and opaque command surfaces. Shortcut keys sit beside the action they trigger. Color helps an operator locate a decision, while text explains what will happen.

**Key Characteristics:**
- Lavender selection on a charcoal surface
- Labeled states with distinct outline icons or geometric markers
- Shared list borders and inset dividers

## Colors

The palette above records dark Workflows controls and the shared web approval pair. Follow the local theme variables for light mode and native equivalents. The browser follows the system until the operator chooses a theme. The native bar follows Windows app appearance.

### Primary
- **Lavender** fills the main action with dark lettering. Use the tint behind selected rows and pressed views, and the brighter focus color for keyboard outlines.

### Secondary
- **Amber** identifies external consequences in approval and caution in Workflows. **Mint** signals completed runs. **Rose** marks failed runs and destructive controls.

### Neutral
- **Charcoal** separates canvas, surface and inset. Use the quiet line color between rows and the stronger control border around inputs.

**The State Label Rule.** Pair each status color with a readable label and a distinct marker so the meaning survives a change of theme.

## Typography

Geist carries web headings, body copy and keycaps, with Segoe UI as fallback. Technical values use Cascadia Mono or Consolas in shared code styles.

### Hierarchy
- **Titles** lead Workflows at 24px. Dialog titles step down to 18px at weight 620.
- **Rows** place a 15px task name at weight 550 above a muted 13px timestamp at weight 420.
- **Body** uses 14px with 1.5 line height in Workflows and 1.55 in shared web views. Status labels use 12px on desktop.

## Layout

Center Workflows within 88% of the viewport, capped at 1080px. Leave 32px below the header. Separate the task list from the 210–248px starter column by 24px. An open inspector takes 240–320px with a 20px gap.

At 990px the container widens to 93%. At 860px the inspector stacks. At 724px the starters follow the list with a 16px gap and 18px outer margins. At 540px search expands on focus or entry and names wrap to two lines. At 390px the margins narrow to 14px.

## Elevation & Depth

Shared operating panels use solid fills and thin borders. In dark Workflows, lists and fields have a faint shadow (`0 4px 14px #00000012`). A selected theme lifts slightly (`inset 0 1px #ffffff12, 0 2px 4px #00000036`). Dialogs sit over a scrim with a wider shadow (`0 24px 96px #09051f38, inset 0 1px #ffffff12`).

## Shapes

Use the control radius for fields and buttons, the panel radius for lists and the HUD radius for command surfaces and dialogs. Keep stroke icons compact (typically 17–19px). Keycaps have a thicker bottom edge.

## Components

- **Workflows buttons** use a 36px minimum height and 8px icon gap. Hover lightens the primary fill, shades secondary controls and brings up the danger background for deletion. Busy buttons dim to 65%.
- **Search and filters** share a 39px desktop height. Focus changes the border and adds a 3px tint ring. Active filters use the selection tint.
- **Views and rows** keep selection visible through pressed and current states. Rows use 10px by 14px padding and a subtle hover fill. The inspector lists numbered steps with durations aligned to the right.
- **Status and risk** use different shapes. Workflows rounds each status into a pill. Shared risk badges use an open circle for reads, a square for reversible changes and a filled diamond for external commits.
- **Shortcut keys** use 11px Geist with 16px line height in the Workflows header. The key group hides at 724px while the launcher remains available.

## Do's and Don'ts

### Do:
- **Do** keep the 3px keyboard focus outline visible on action buttons.
- **Do** respect reduced motion by removing transitions and dialog entrance movement.

### Don't:
- **Don't** use a completed status to represent permission for an external action.
- **Don't** carry the specimen HUD blur into the opaque operating surfaces.
