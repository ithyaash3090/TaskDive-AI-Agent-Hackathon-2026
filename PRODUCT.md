# Product

<!-- impeccable:product-schema 1 -->

## Platform
web

## Users
Hackathon judges evaluate the working TaskDive prototype through scrubbed replays and synthetic examples. Windows operators use the native command bar and loopback Workflows app to prepare, run, and inspect desktop tasks.

## Product Purpose
TaskDive operates supported desktop applications from natural-language commands. Success means seeing what the agent targeted, understanding an external action before approval where policy requires it, and being able to inspect the result.

## Capabilities and Constraints
- The Windows command bar supports keyboard-first operation, command recall, and interruption.
- Workflows hands drafts to the native app, stores saved tasks on the device, and reads local run history.
- Audit distinguishes recorded measurements from missing evidence. Judge Replay uses scrubbed traces. The standalone HUD, approval, and privacy demos use fictional data.
- Keep screen and command processing local. Preserve loopback boundaries, policy decisions, and zero-egress controls.

## Evidence on Hand
See [the native HUD guide](docs/native-hud.md), [the Workflows guide](docs/studio.md), and [the replay traces](web/prototypes/traces).
