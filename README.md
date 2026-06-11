# Robot Automata Simulator - V1.0

A production-grade desktop application simulating a **DFA-driven robot** on an 8×8 grid,
built with **CustomTkinter** (dark mode, rounded widgets) and a clean **MVVM architecture**.

---

## Quick Start

```bash
# 1. Create and activate a virtual environment (recommended)
python3 -m venv venv
source venv/bin/activate        # macOS / Linux
venv\Scripts\activate           # Windows

# 2. Install dependency
pip install customtkinter

# 3. Run the app
python3 app.py

# 4. Run unit tests (no display required)
python3 tests.py
```

---

## Project Structure

```
automata_robot/
├── app.py           — Entry point, launches the GUI
├── validator.py     — Pure DFA engine (zero UI imports, fully testable)
├── gui.py           — CustomTkinter UI: ViewModel, Canvas, Panels, App
├── tests.py         — 41 unit tests covering all 9 DFA rules
├── requirements.txt — Python dependencies
└── README.md
```

---

## Architecture

```
validator.py                        gui.py
────────────────────────            ─────────────────────────────────────
RobotState  (frozen dataclass)  ←── RobotViewModel  (observer pattern)
transition()        pure fn              ↕ subscribes
execute_sequence()  generator       GridCanvas          (coordinate-mapped canvas)
parse_commands()                    TelemetryPanel      (live state HUD)
_advance_ccw()      sub-automaton   ScriptPanel         (async script runner)
                                    ManualControlPanel  (keyboard + D-pad)
                                    LogPanel            (step-by-step log)
                                    DiagnosticsTab      (full state transition table)
```

**Key design decisions:**

- `validator.py` has **zero UI imports** — all logic is pure functions and frozen dataclasses.
- `RobotViewModel` uses an **observer pattern** — any UI panel subscribes to state changes.
- Script execution runs on a **background thread** — the GUI stays fluid at all speeds.
- Grid coordinate mapping: `(0,0)` = bottom-left, enforced by a single `_cell_center()` method.
- Every user action (keyboard, button, or script) routes through `transition()` — the automaton
  cannot be bypassed by the UI layer.

---

## The 9 DFA Rules

| # | Rule | Enforced At | Error if Violated |
|---|------|-------------|-------------------|
| 1 | Sequence must begin with `START` and end with `STOP` | Every command | Immediate REJECT |
| 2 | At least one `FORWARD` or `BACKWARD` before `STOP` | `STOP` | REJECT at STOP |
| 3 | `PICK` must precede `DROP`; no two consecutive `PICK` commands | `PICK` / `DROP` | Immediate REJECT |
| 4 | *(superseded by Rule 8)* | — | — |
| 5 | No more than 2 consecutive turns (`LEFT`/`RIGHT`) without a move or `RECHARGE` | `LEFT` / `RIGHT` | Immediate REJECT |
| 6 | Each move costs 1 energy; cannot move at 0 energy; `RECHARGE` restores to 3/3 | `FORWARD` / `BACKWARD` | Immediate REJECT |
| 7 | No immediate reversal — `FORWARD` cannot directly follow `BACKWARD` and vice versa | `FORWARD` / `BACKWARD` | Immediate REJECT |
| 8 | At least **2** complete `PICK→DROP` task cycles before `STOP` *(overrides Rule 4)* | `STOP` | REJECT at STOP |
| 9 | At least one counter-clockwise loop — `(FORWARD, LEFT) × 4` — before `STOP` | `STOP` | REJECT at STOP |

---

## Commands Reference

| Command    | Effect |
|------------|--------|
| `START`    | Initialise robot at (0, 0) facing NORTH, energy = 3/3 |
| `STOP`     | Terminate sequence — ACCEPT if all rules are satisfied |
| `FORWARD`  | Move 1 cell in the current facing direction (−1 energy) |
| `BACKWARD` | Move 1 cell opposite to the facing direction (−1 energy) |
| `LEFT`     | Rotate 90° counter-clockwise |
| `RIGHT`    | Rotate 90° clockwise |
| `PICK`     | Pick up an item — also **auto-recharges energy to 3/3** and resets the turn counter |
| `DROP`     | Drop the held item (+1 task completed) |
| `RECHARGE` | Restore energy to 3/3 and reset the turn counter |

> **Note:** `PICK` triggers an automatic recharge. You do not need a separate `RECHARGE`
> command between task cycles.

---

## UI Features

### Tab 1 — Simulator

- **8×8 grid canvas** with alternating cell shading and axis coordinate labels
- **Smooth robot animation** — 16 ms frame interpolation, no hard snaps
- **Placeable packages** — left-click any grid cell to place or remove a 📦
- **Status border** — green = ACCEPTED, red = REJECTED, neutral = running
- **Telemetry sidebar** — live position, heading arrow, colour-coded energy bar (green → amber → red), inventory status, task counter, turn count
- **Command-insert buttons** — click any command to append it to the script editor
- **Script panel** — write or paste commands; adjust step speed (50 ms – 1200 ms); Run / Stop / Reset
- **Execution log** — emoji-prefixed, step-by-step transition entries

### Tab 2 — Diagnostics

- Full **state transition table** showing every field of the state tuple at each step:
  `State = (step, cmd, pos, dir, energy, holding, moved, turns, tasks, ccw, status)`

### Manual Control (Sidebar)

Enable the **Keyboard** toggle to control the robot with hotkeys:

| Key | Command |
|-----|---------|
| `↑` | FORWARD |
| `↓` | BACKWARD |
| `←` | LEFT |
| `→` | RIGHT |
| `SPACE` | PICK |
| `ENTER` | DROP |
| `S` | START |
| `X` | STOP |
| `R` | RECHARGE |

D-pad and action buttons in the sidebar always work regardless of keyboard mode.

---

## Valid Example Script

The script below satisfies all 9 rules:

```
# Valid script — satisfies all 9 rules

# 1) Navigate east then north to loop start (3, 3)
START
RIGHT
FORWARD
FORWARD
FORWARD
RECHARGE
LEFT
FORWARD
FORWARD
FORWARD
RECHARGE

# 2) CCW loop: (FORWARD, LEFT) x4  [Rule 9]
FORWARD
LEFT
FORWARD
LEFT
RECHARGE
FORWARD
LEFT
FORWARD
LEFT

# 3) Task 1 — PICK auto-recharges energy to 3/3  [Rule 8]
PICK
FORWARD
DROP

# 4) Task 2 — PICK auto-recharges again  [Rule 8]
PICK
FORWARD
DROP

STOP
```

---

## Running the Tests

```bash
python3 tests.py
```

```
============================================================
  ROBOT AUTOMATA — ALL 9 RULES TEST SUITE
============================================================
Ran 41 tests in 0.004s
OK
```

Tests run headless (no display needed) and cover every accept and reject path for all 9 rules,
including CCW loop detection, auto-recharge on PICK, and immediate-reversal rejection.

---

## Requirements

```
customtkinter >= 5.2.0
Python >= 3.10
```

Install with:

```bash
pip install customtkinter
```

If `python3 app.py` reports CustomTkinter not found after installation, use:

```bash
python3 -m pip install customtkinter
python3 app.py
```

This ensures both commands use the same Python interpreter.