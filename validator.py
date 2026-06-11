"""
validator.py — Core DFA/Automaton Engine for Robot Command Sequences  v2.2

Implements ALL 9 rules as an Augmented Finite State Machine.
Zero UI imports — fully testable as a pure Python module.

Rules enforced:
  1.  Sequence must start with START and end with STOP.
  2.  At least one FORWARD or BACKWARD before STOP.
  3.  PICK must precede DROP; no consecutive PICKs without a DROP.
  4.  (superseded by Rule 8)
  5.  No more than 2 consecutive turns (LEFT/RIGHT) without a move or RECHARGE.
  6.  Movement costs 1 energy; 0 energy → REJECT. RECHARGE restores to 3.
  7.  No immediate reversal: FORWARD cannot directly follow BACKWARD and vice versa.
  8.  At least 2 complete PICK→DROP task cycles before STOP  (overrides Rule 4).
  9.  At least one counter-clockwise loop: (FORWARD, LEFT) × 4 must appear
      somewhere in the sequence before STOP.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Callable, Generator, Optional


# ─────────────────────────────────────────────
#  Enumerations
# ─────────────────────────────────────────────

class Command(str, Enum):
    START    = "START"
    STOP     = "STOP"
    FORWARD  = "FORWARD"
    BACKWARD = "BACKWARD"
    LEFT     = "LEFT"
    RIGHT    = "RIGHT"
    PICK     = "PICK"
    DROP     = "DROP"
    RECHARGE = "RECHARGE"

    @classmethod
    def from_str(cls, s: str) -> "Command":
        try:
            return cls(s.strip().upper())
        except ValueError:
            raise ValueError(f"Unknown command: '{s}'")


class Direction(Enum):
    NORTH = 0
    EAST  = 1
    SOUTH = 2
    WEST  = 3

    def turn_left(self)  -> "Direction": return Direction((self.value - 1) % 4)
    def turn_right(self) -> "Direction": return Direction((self.value + 1) % 4)

    def delta(self) -> tuple[int, int]:
        return {
            Direction.NORTH: (0,  1),
            Direction.EAST:  (1,  0),
            Direction.SOUTH: (0, -1),
            Direction.WEST:  (-1, 0),
        }[self]

    @property
    def arrow(self) -> str:
        return {Direction.NORTH: "▲", Direction.EAST: "▶",
                Direction.SOUTH: "▼", Direction.WEST: "◀"}[self]


class AutomatonStatus(Enum):
    IDLE     = auto()
    RUNNING  = auto()
    ACCEPTED = auto()
    REJECTED = auto()


# ─────────────────────────────────────────────
#  CCW-loop detector (Rule 9)
#
#  A CCW loop = (FORWARD, LEFT) repeated exactly 4 times in a row.
#  We track progress through those 8 sub-steps using a small sub-state
#  counter (ccw_progress: 0–8). Any interruption resets it to 0.
#  Once it reaches 8 the flag ccw_done is set permanently.
#
#  ccw_progress encoding:
#    0          → not started / reset
#    1          → saw FORWARD  (step 1 of pair 1)
#    2          → saw LEFT     (step 2 of pair 1) — 1 pair done
#    3          → saw FORWARD  (step 1 of pair 2)
#    4          → saw LEFT     (step 2 of pair 2) — 2 pairs done
#    5          → saw FORWARD  (step 1 of pair 3)
#    6          → saw LEFT     (step 2 of pair 3) — 3 pairs done
#    7          → saw FORWARD  (step 1 of pair 4)
#    8          → saw LEFT     (step 2 of pair 4) — LOOP COMPLETE ✓
# ─────────────────────────────────────────────

def _advance_ccw(progress: int, done: bool, cmd: Command) -> tuple[int, bool]:
    """
    Given current CCW sub-state (progress, done) and the latest command,
    return updated (progress, done).
    RECHARGE is transparent — preserves CCW progress so robot can refuel mid-loop.
    """
    if done:
        return progress, True
    if cmd == Command.RECHARGE:
        return progress, False   # neutral pass-through
    expected = Command.FORWARD if (progress % 2 == 0) else Command.LEFT
    if cmd == expected:
        new_progress = progress + 1
        if new_progress == 8:
            return 8, True
        return new_progress, False
    else:
        if cmd == Command.FORWARD:
            return 1, False
        return 0, False


# ─────────────────────────────────────────────
#  Immutable State Snapshot
# ─────────────────────────────────────────────

@dataclass(frozen=True)
class RobotState:
    x: int = 0
    y: int = 0
    direction: Direction = Direction.NORTH
    energy: int = 3
    holding: bool = False
    has_moved: bool = False
    turn_count: int = 0
    tasks_completed: int = 0
    started: bool = False
    status: AutomatonStatus = AutomatonStatus.IDLE
    step_index: int = 0
    last_command: Optional[Command] = None
    message: str = ""

    # Rule 7: track last movement direction to detect immediate reversal
    last_move: Optional[Command] = None   # FORWARD | BACKWARD | None

    # Rule 9: CCW loop tracking
    ccw_progress: int = False             # 0–8 (sub-step counter)
    ccw_done: bool = False                # True once loop completed

    MAX_ENERGY: int = field(default=3, compare=False, hash=False)


@dataclass 
class TransitionResult:
    new_state: RobotState
    accepted: bool
    rejected: bool
    error: Optional[str] = None
    log_entry: str = ""


# ─────────────────────────────────────────────
#  DFA Constants
# ─────────────────────────────────────────────

GRID_SIZE              = 8
MAX_ENERGY             = 3
MAX_TURNS_WITHOUT_MOVE = 2
MIN_TASKS              = 2          # Rule 8


# ─────────────────────────────────────────────
#  Helpers
# ─────────────────────────────────────────────

def _reject(state: RobotState, reason: str, cmd: Command) -> TransitionResult:
    new = RobotState(
        x = state.x, 
        y = state.y, 
        direction = state.direction,
        energy = state.energy, 
        holding = state.holding,
        has_moved = state.has_moved,
        turn_count = state.turn_count,
        tasks_completed = state.tasks_completed,
        started = state.started,
        status = AutomatonStatus.REJECTED,
        step_index = state.step_index + 1,
        last_command = cmd, last_move = state.last_move,
        ccw_progress = state.ccw_progress, 
        ccw_done = state.ccw_done,
        message = reason,
    )
    return TransitionResult(
        new_state = new,
        accepted = False, 
        rejected = True,
        error = reason,
        log_entry = f"REJECT @ step {state.step_index + 1} [{cmd.value}]: {reason}",
    )


# ─────────────────────────────────────────────
#  Transition Function  (pure — no side effects)
# ─────────────────────────────────────────────

def transition(state: RobotState, cmd: Command) -> TransitionResult:
    """
    Pure function: (RobotState, Command) → TransitionResult.
    Enforces all 9 rules.
    """

    # Guard: terminal state
    if state.status in (AutomatonStatus.ACCEPTED, AutomatonStatus.REJECTED):
        return _reject(state, "Sequence already terminated.", cmd)

    step = state.step_index + 1

    # ─── Rule 1a: must START first ─────────────────────────────────────
    if not state.started:
        if cmd != Command.START:
            return _reject(state, "Sequence must begin with START.", cmd)
        new = RobotState(
            x = 0, y = 0, 
            direction = Direction.NORTH,
            energy = MAX_ENERGY, 
            holding=False,
            has_moved = False, 
            turn_count = 0,
            tasks_completed = 0, 
            started=True,
            status = AutomatonStatus.RUNNING,
            step_index = step, 
            last_command = cmd, 
            last_move = None,
            ccw_progress = 0, 
            ccw_done = False,
            message = "Robot initialized at (0,0) facing NORTH.",
        )
        return TransitionResult(new, False, False,
                                log_entry=f"step {step} [START]: Robot initialized.")

    # Rule 1a cont.: no duplicate START
    if cmd == Command.START:
        return _reject(state, "START can only appear once, at the beginning.", cmd)

    # ─── Rule 1b: STOP ─────────────────────────────────────────────────
    if cmd == Command.STOP:
        if not state.has_moved:
            return _reject(state,
                           "Rule 2: Robot must perform at least one movement before STOP.", cmd)
        if state.tasks_completed < MIN_TASKS:
            return _reject(state,
                           f"Rule 8: Robot must complete at least {MIN_TASKS} PICK→DROP cycles "
                           f"before STOP (completed: {state.tasks_completed}).", cmd)
        if not state.ccw_done:
            return _reject(state,
                           "Rule 9: Robot must complete at least one counter-clockwise loop "
                           "(FORWARD→LEFT) × 4 before STOP.", cmd)
        new = RobotState(
            x = state.x, y = state.y, 
            direction = state.direction,
            energy = state.energy, 
            holding = state.holding,
            has_moved = state.has_moved, 
            turn_count = state.turn_count,
            tasks_completed = state.tasks_completed, 
            started = state.started,
            status = AutomatonStatus.ACCEPTED,
            step_index = step, last_command = cmd,
            last_move = state.last_move,
            ccw_progress = state.ccw_progress,
            ccw_done = state.ccw_done,
            message=f"ACCEPTED — {state.tasks_completed} tasks, CCW loop ✓",
        )
        return TransitionResult(
            new, accepted=True, rejected=False,
            log_entry=(f"step {step} [STOP]: ACCEPTED — "
                       f"{state.tasks_completed} task(s), CCW loop ✓"),
        )

    # ─── RECHARGE ──────────────────────────────────────────────────────
    if cmd == Command.RECHARGE:
        cp, cd = _advance_ccw(state.ccw_progress, state.ccw_done, cmd)
        new = RobotState(
            x=state.x, y=state.y, direction=state.direction,
            energy=MAX_ENERGY, holding=state.holding,
            has_moved=state.has_moved, turn_count=0,
            tasks_completed=state.tasks_completed, started=state.started,
            status=AutomatonStatus.RUNNING,
            step_index=step, last_command=cmd, last_move=state.last_move,
            ccw_progress=cp, ccw_done=cd,
            message="⚡ Energy recharged to 3/3. Turn counter reset.",
        )
        return TransitionResult(new, False, False,
                                log_entry=f"⚡ step {step} [RECHARGE]: E→3/3, turns reset.")

    # ─── FORWARD / BACKWARD ────────────────────────────────────────────
    if cmd in (Command.FORWARD, Command.BACKWARD):

        # Rule 6: energy check
        if state.energy <= 0:
            return _reject(state, "Rule 6: Insufficient energy to move (0/3).", cmd)

        # Rule 7: no immediate reversal
        if (state.last_move == Command.FORWARD  and cmd == Command.BACKWARD) or \
           (state.last_move == Command.BACKWARD and cmd == Command.FORWARD):
            pair = f"{state.last_move.value}→{cmd.value}"
            return _reject(state,
                           f"Rule 7: Immediate reversal not allowed ({pair}).", cmd)

        dx, dy = state.direction.delta()
        if cmd == Command.BACKWARD:
            dx, dy = -dx, -dy

        nx, ny = state.x + dx, state.y + dy
        if not (0 <= nx < GRID_SIZE and 0 <= ny < GRID_SIZE):
            return _reject(state,
                           f"Out-of-bounds: ({nx},{ny}) is outside the 8×8 grid.", cmd)

        cp, cd = _advance_ccw(state.ccw_progress, state.ccw_done, cmd)
        new = RobotState(
            x = nx, y = ny, 
            direction = state.direction,
            energy = state.energy - 1, 
            holding = state.holding,
            has_moved = True,
            turn_count = 0,
            tasks_completed = state.tasks_completed, 
            started = state.started,
            status = AutomatonStatus.RUNNING,
            step_index = step, 
            last_command = cmd, 
            last_move = cmd,
            ccw_progress = cp, 
            ccw_done = cd,
            message=f"Moved to ({nx},{ny}). Energy: {state.energy - 1}/3.",
        )
        ccw_note = "CCW loop complete!" if (cd and not state.ccw_done) else \
                   f" [CCW {cp}/8]"   if not cd else ""
        return TransitionResult(
            new, False, False,
            log_entry=(f"step {step} [{cmd.value}]: "
                       f"({state.x},{state.y})→({nx},{ny}), E={state.energy-1}/3{ccw_note}"),
        )

    # ─── LEFT / RIGHT ──────────────────────────────────────────────────
    if cmd in (Command.LEFT, Command.RIGHT):
        # Rule 5: max 2 consecutive turns
        if state.turn_count >= MAX_TURNS_WITHOUT_MOVE:
            return _reject(state,
                           f"Rule 5: Exceeded {MAX_TURNS_WITHOUT_MOVE} consecutive turns "
                           f"without a movement.", cmd)
        new_dir = state.direction.turn_left() if cmd == Command.LEFT else state.direction.turn_right()
        cp, cd  = _advance_ccw(state.ccw_progress, state.ccw_done, cmd)
        new = RobotState(
            x = state.x,
            y = state.y, 
            direction = new_dir,
            energy = state.energy,
            holding = state.holding,
            has_moved = state.has_moved, 
            turn_count = state.turn_count + 1,
            tasks_completed=  state.tasks_completed, 
            started = state.started,
            status = AutomatonStatus.RUNNING,
            step_index = step,
            last_command = cmd, 
            last_move = state.last_move,
            ccw_progress = cp, 
            ccw_done = cd,
            message=f"Turned {cmd.value}. Now facing {new_dir.name}.",
        )
        ccw_note = " CCW loop complete!" if (cd and not state.ccw_done) else \
                   f" [CCW {cp}/8]"   if not cd else ""
        return TransitionResult(
            new, False, False,
            log_entry=(f"↩step {step} [{cmd.value}]: "
                       f"Facing {new_dir.name}, turns={state.turn_count + 1}{ccw_note}"),
        )

    # ─── PICK ──────────────────────────────────────────────────────────
    if cmd == Command.PICK:
        if state.holding:
            return _reject(state,
                           "Rule 3: Cannot PICK — already holding an item (DROP first).", cmd)
        cp, cd = _advance_ccw(state.ccw_progress, state.ccw_done, cmd)
        new = RobotState(
            x = state.x, 
            y = state.y, 
            direction = state.direction,
            energy = MAX_ENERGY, 
            holding = True,          # auto-recharge on PICK
            has_moved = state.has_moved, turn_count=0,  # recharge also resets turn counter
            tasks_completed = state.tasks_completed, 
            started = state.started,
            status = AutomatonStatus.RUNNING,
            step_index = step, 
            last_command = cmd, 
            last_move = state.last_move,
            ccw_progress = cp, ccw_done = cd,
            message=f"Item picked up. ⚡ Auto-recharged to {MAX_ENERGY}/3.",
        )
        return TransitionResult(new, False, False,
                                log_entry=f"⚡ step {step} [PICK]: Holding item. Energy auto-recharged → {MAX_ENERGY}/3.")

    # ─── DROP ──────────────────────────────────────────────────────────
    if cmd == Command.DROP:
        if not state.holding:
            return _reject(state,
                           "Rule 3: Cannot DROP — not currently holding an item.", cmd)
        cp, cd = _advance_ccw(state.ccw_progress, state.ccw_done, cmd)
        new = RobotState(
            x = state.x, 
            y = state.y, 
            direction = state.direction,
            energy = state.energy, 
            holding = False,
            has_moved = state.has_moved, 
            turn_count = state.turn_count,
            tasks_completed = state.tasks_completed + 1, 
            started = state.started,
            status = AutomatonStatus.RUNNING,
            step_index = step, last_command = cmd, 
            last_move = state.last_move,
            ccw_progress = cp, ccw_done = cd,
            message=f"Dropped. Tasks: {state.tasks_completed + 1}.",
        )
        return TransitionResult(
            new, False, False,
            log_entry=f"step {step} [DROP]: Task #{state.tasks_completed + 1} complete.",
        )

    return _reject(state, f"Unhandled command: {cmd}", cmd)


# ─────────────────────────────────────────────
#  Sequence Parser
# ─────────────────────────────────────────────

def parse_commands(text: str) -> tuple[list[Command], list[str]]:
    commands: list[Command] = []
    errors:   list[str]     = []
    for i, line in enumerate(text.strip().splitlines(), 1):
        token = line.strip()
        if not token or token.startswith("#"):
            continue
        try:
            commands.append(Command.from_str(token))
        except ValueError as e:
            errors.append(f"Line {i}: {e}")
    return commands, errors


# ─────────────────────────────────────────────
#  Step Generator
# ─────────────────────────────────────────────

def execute_sequence(
    commands: list[Command],
    on_step: Optional[Callable[[RobotState, TransitionResult, int], None]] = None,
) -> Generator[tuple[RobotState, TransitionResult], None, None]:
    state = RobotState()
    for i, cmd in enumerate(commands):
        result = transition(state, cmd)
        state  = result.new_state
        if on_step:
            on_step(state, result, i)
        yield state, result
        if result.rejected or result.accepted:
            break