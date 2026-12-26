# TaskDive interface foundations

Open [the specimen](../web/prototypes/design.html) directly in a browser. All assets are local.
[Tokens](../web/static/design/tokens.css) define the roles and [shared styles](../web/static/design/ui.css)
apply them. Import the shared sheet once. For the native HUD, use the same role names
and device-independent dimensions when mapping the values into Qt.

## Attention and trust

Keep the current target, the proposed change and the operator's next action visible together.
Use one primary action per decision. An indigo control indicates an available action.
Risk describes consequences and stays visible even when execution stops.

| Policy value | Shape and label | Ink on fill | Operator experience |
| --- | --- | --- | --- |
| `SAFE_READ` | Circle · Read only | #086650 on #DCF7EC | Show the source field and advance after inspection. |
| `REVERSIBLE_UI` | Square · Reversible | #2D50AC on #E7EFFF | Show the draft value and allow interruption. |
| `EXTERNAL_COMMIT` | Diamond · Approval required | #943B0B on #FFEED9 | Pause on a masked preview. Require a fresh approval after edits or target changes. |

Use `class="badge"` with `data-risk` set to the policy value and the label as text.
Keep the shape, label and action description together. Missing risk or missing target means
stop and show a reason. Reserve danger red for a failure or invalid input.
Never infer policy from button color. Show measured egress only when telemetry exists.
Show sample values as examples. Keep tokens intact in breadcrumbs, audit and replay.

## Layout and type

| Role | Specification | Placement |
| --- | --- | --- |
| Canvas, surface, inset | #F6F7FA, #FFFFFF, #EFF1F6 | Workspace, content, selected groups |
| Ink, muted | #171D30, #586278 | Headings and actions, supporting detail |
| Action, tint | #4247DA, #EDEEFF | Primary action, current location |
| Line, control | #DDE1EA, #798398 | Decorative separators, field boundaries |
| Danger | #B02843 on #FFEDF0 | Inline validation message and field |
| Page title | 26–32 px, 650 | One per view |
| Section, lead | 18 and 16 px, 650 | Panel titles, command text |
| Body, caption | 14 and 12 px, 400–600 | Instructions, status labels |
| Mono | 12 px Cascadia Mono or Consolas | Masked tokens, keycaps and timings |

Use the local Segoe UI family with system fallbacks. Preserve browser text scaling.
Space in 4, 8, 12, 16, 24 and 32 px increments. Use 8 px control corners, 14 px
panels and 20 px floating surfaces. Keep actions at least 40 px tall and allow wrapping.
Collapse side-by-side content in reading order when space runs out.

## Depth and motion

| Layer | Token | Behavior |
| --- | --- | --- |
| Page | Canvas | No shadow. Keep separators quiet. |
| Panel | `--elevation-1` | Light edge and short shadow for grouped content. |
| Popover | `--elevation-2` | Float over one panel. Return focus on dismiss. |
| Spotlight and approval | `--elevation-3` | White at 94% over a 24 px blur. Keep text fully opaque. |

Use a solid surface without blur support, for reduced transparency or higher contrast.
Anchor the highlight to the control bounds, ignore pointer input on the outline, and
keep the HUD clear of the active target. Use a 3 px focus ring with a contrasting gap.
Use 140 ms for hover feedback and 220 ms for state transitions. Disable motion on request.
Never attach a decision to a transition finishing or to a timeout.

Run `python -m pytest tests/test_design.py` to check token references, policy names
and a minimum 4.5:1 contrast ratio for the tested text pairs.
