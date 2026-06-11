"""
gui.py — Modern CustomTkinter UI for the Robot Automata Simulator  v2.1

Fixes & new features vs v2.0:
  ✅ Manual-control keyboard bindings now work reliably (focus-independent,
     keys bound on root after short delay so CTk internals are fully loaded).
  ✅ Click-to-place packages on the grid (left-click toggles a 📦 on any cell).
  ✅ Command-insert buttons in the Script panel — one click appends any command
     to the text editor so users can build scripts without typing.
  ✅ "CLEAR SCRIPT" button to wipe the editor in one click.
"""

from __future__ import annotations

import math
import threading
import time
import tkinter as tk
from typing import Optional

import customtkinter as ctk

from validator import (
    GRID_SIZE, MAX_ENERGY,
    AutomatonStatus, Command, Direction, RobotState, TransitionResult,
    execute_sequence, parse_commands, transition,
)

# ─────────────────────────────────────────────
#  Palette
# ─────────────────────────────────────────────

P = {
    "bg":          "#0d1117",
    "panel":       "#161b22",
    "card":        "#1c2230",
    "accent":      "#58a6ff",
    "accent_dim":  "#1f3d6b",
    "green":       "#3fb950",
    "green_dim":   "#1a3a21",
    "red":         "#f85149",
    "red_dim":     "#3d1a1a",
    "yellow":      "#e3b341",
    "yellow_dim":  "#3d2e0a",
    "purple":      "#bc8cff",
    "fg":          "#e6edf3",
    "fg2":         "#8b949e",
    "fg3":         "#484f58",
    "border":      "#30363d",
    "gl":          "#1e2631",   # grid line
    "galt":        "#141a24",   # grid alt cell
    "efull":       "#3fb950",
    "emid":        "#e3b341",
    "elow":        "#f85149",
}

CELL   = 60
PAD    = 30
CW     = CELL * GRID_SIZE + 2 * PAD
CH     = CELL * GRID_SIZE + 2 * PAD

FM     = ("Courier New", 11)
FC     = ("Courier New", 12, "bold")
FT     = ("Segoe UI",    13, "bold")
FS     = ("Segoe UI",    10)
FTiny  = ("Courier New",  9)

DEFAULT_ITEMS: list[tuple[int, int]] = [(2, 3), (5, 6), (1, 7), (6, 1)]


# ─────────────────────────────────────────────
#  ViewModel
# ─────────────────────────────────────────────

class RobotViewModel:
    def __init__(self) -> None:
        self._state   = RobotState()
        self._log:     list[str]                     = []
        self._history: list[tuple[RobotState, str]]  = []
        self._obs:     list                          = []
        self._running  = False
        self._thread:  Optional[threading.Thread]    = None
        self._items:   list[tuple[int, int]]         = list(DEFAULT_ITEMS)

    # observers
    def subscribe(self, cb) -> None:       self._obs.append(cb)
    def _notify(self)        -> None:
        for cb in self._obs:
            try: cb(self._state)
            except Exception: pass

    # accessors
    @property
    def state(self)          -> RobotState:              return self._state
    @property
    def log(self)            -> list[str]:               return list(self._log)
    @property
    def state_history(self)  -> list[tuple[RobotState, str]]: return list(self._history)
    @property
    def item_positions(self) -> list[tuple[int, int]]:   return list(self._items)

    # package placement
    def toggle_item(self, gx: int, gy: int) -> None:
        pos = (gx, gy)
        if pos in self._items: self._items.remove(pos)
        else:                  self._items.append(pos)
        self._notify()

    # reset
    def reset(self) -> None:
        self._running = False
        self._state   = RobotState()
        self._log.clear()
        self._history.clear()
        self._items = list(DEFAULT_ITEMS)
        self._notify()

    # single manual step
    def step(self, cmd: Command) -> TransitionResult:
        result = transition(self._state, cmd)
        self._state = result.new_state
        self._log.append(result.log_entry)
        self._history.append((result.new_state, result.log_entry))
        if cmd == Command.PICK and not result.rejected:
            pos = (self._state.x, self._state.y)
            if pos in self._items:
                self._items.remove(pos)
        self._notify()
        return result

    # async script run
    def run_script(self, text: str, delay_ms: int,
                   on_done, root: tk.Tk,
                   item_snapshot: list[tuple[int, int]]) -> tuple[bool, str]:
        if self._running:
            return False, "Already running."
        commands, errors = parse_commands(text)
        if errors:   return False, "\n".join(errors)
        if not commands: return False, "No commands found."

        self._running = True
        self._state   = RobotState()
        self._log.clear()
        self._history.clear()
        self._items = list(item_snapshot)
        self._notify()

        def _worker():
            for state, result in execute_sequence(commands):
                if not self._running: break
                self._state = state
                self._log.append(result.log_entry)
                self._history.append((state, result.log_entry))
                if state.last_command == Command.PICK and not result.rejected:
                    pos = (state.x, state.y)
                    if pos in self._items: self._items.remove(pos)
                root.after(0, self._notify)
                time.sleep(delay_ms / 1000.0)
                if result.rejected or result.accepted: break
            self._running = False
            root.after(0, on_done)

        self._thread = threading.Thread(target=_worker, daemon=True)
        self._thread.start()
        return True, ""

    def stop_run(self) -> None:
        self._running = False


# ─────────────────────────────────────────────
#  Grid Canvas  — click to place/remove packages
# ─────────────────────────────────────────────

class GridCanvas(tk.Canvas):
    """
    8×8 grid with (0,0) at bottom-left.
    Left-click any cell → toggle a 📦 package there.
    """

    def __init__(self, parent, vm: RobotViewModel, **kwargs):
        super().__init__(parent, width=CW, height=CH,
                         bg=P["bg"], highlightthickness=0,
                         cursor="crosshair", **kwargs)
        self.vm = vm
        self._ax = self._ay = 0.0
        self._animating = False
        self._hover: Optional[tuple[int, int]] = None

        vm.subscribe(self._on_state)
        self.bind("<Button-1>",  self._on_click)
        self.bind("<Motion>",    self._on_hover)
        self.bind("<Leave>",     lambda _: self._set_hover(None))
        self._draw_all(vm.state)

    # coord helpers
    def _center(self, gx, gy):
        return (PAD + gx * CELL + CELL / 2,
                CH  - PAD - gy * CELL - CELL / 2)

    def _pix2grid(self, px, py):
        gx = (px - PAD) // CELL
        gy = (CH - PAD - py) // CELL
        return (int(gx), int(gy)) if 0 <= gx < GRID_SIZE and 0 <= gy < GRID_SIZE else None

    # interaction
    def _on_click(self, e):
        cell = self._pix2grid(e.x, e.y)
        if cell: self.vm.toggle_item(*cell)

    def _on_hover(self, e):
        self._set_hover(self._pix2grid(e.x, e.y))

    def _set_hover(self, cell):
        if cell != self._hover:
            self._hover = cell
            self._draw_all(self.vm.state)

    # state observer
    def _on_state(self, s: RobotState):
        tx, ty = self._center(s.x, s.y)
        if not self._animating:
            self._animate(s, tx, ty)
        else:
            self._ax, self._ay = tx, ty
            self._draw_all_at(s, tx, ty)

    def _animate(self, s, tx, ty, steps=8):
        self._animating = True
        dx = (tx - self._ax) / steps
        dy = (ty - self._ay) / steps
        def frame(n):
            if n <= 0:
                self._ax, self._ay = tx, ty
                self._animating = False
                self._draw_all_at(s, tx, ty)
                return
            self._ax += dx;  self._ay += dy
            self._draw_all_at(s, self._ax, self._ay)
            self.after(16, lambda: frame(n - 1))
        frame(steps)

    # draw
    def _draw_all(self, s):
        cx, cy = self._center(s.x, s.y)
        self._ax, self._ay = cx, cy
        self._draw_all_at(s, cx, cy)

    def _draw_all_at(self, s, rx, ry):
        self.delete("all")
        self._bg(s)
        self._boxes()
        self._robot(s, rx, ry)
        self._labels()

    def _bg(self, s):
        for gx in range(GRID_SIZE):
            for gy in range(GRID_SIZE):
                x1 = PAD + gx * CELL
                y1 = CH  - PAD - (gy + 1) * CELL
                fill = P["bg"] if (gx + gy) % 2 == 0 else P["galt"]
                # hover highlight
                if self._hover == (gx, gy):
                    fill = "#1f2d3d"
                self.create_rectangle(x1, y1, x1+CELL, y1+CELL,
                                      fill=fill, outline=P["gl"], width=1)

        # robot cell
        x1 = PAD + s.x * CELL
        y1 = CH  - PAD - (s.y + 1) * CELL
        self.create_rectangle(x1, y1, x1+CELL, y1+CELL,
                              fill="", outline=P["accent"], width=2)

        # hover cell border (if not robot cell)
        if self._hover and self._hover != (s.x, s.y):
            hx, hy = self._hover
            x1 = PAD + hx * CELL
            y1 = CH  - PAD - (hy + 1) * CELL
            self.create_rectangle(x1, y1, x1+CELL, y1+CELL,
                                  fill="", outline=P["yellow"], width=1, dash=(4, 3))

        # outer status border
        bc = (P["green"] if s.status == AutomatonStatus.ACCEPTED
              else P["red"] if s.status == AutomatonStatus.REJECTED
              else P["border"])
        self.create_rectangle(PAD-2, PAD-2, CW-PAD+2, CH-PAD+2,
                              fill="", outline=bc, width=2)

        # click hint
        self.create_text(CW - PAD, CH - PAD + 14,
                         text="click to place / remove  📦",
                         fill=P["fg3"], font=FTiny, anchor="e")

    def _boxes(self):
        r = CELL * 0.22
        for (ix, iy) in self.vm.item_positions:
            cx, cy = self._center(ix, iy)
            self.create_rectangle(cx-r, cy-r, cx+r, cy+r,
                                  fill=P["yellow_dim"], outline=P["yellow"], width=2)
            self.create_text(cx, cy, text="📦", font=("Segoe UI Emoji", 14))

    def _robot(self, s, rx, ry):
        r = CELL * 0.32
        self.create_oval(rx-r+3, ry-r+3, rx+r+3, ry+r+3,
                         fill="#000000", outline="", stipple="gray50")
        body = (P["green"] if s.status == AutomatonStatus.ACCEPTED
                else P["red"] if s.status == AutomatonStatus.REJECTED
                else P["accent"])
        self.create_oval(rx-r, ry-r, rx+r, ry+r,
                         fill=body, outline=P["fg"], width=2)

        ad = {Direction.NORTH:90, Direction.EAST:0,
              Direction.SOUTH:270, Direction.WEST:180}[s.direction]
        a = math.radians(ad)
        tip = (rx + r*.65*math.cos(a),    ry - r*.65*math.sin(a))
        b1  = (rx + r*.3 *math.cos(a+math.pi*.75), ry - r*.3 *math.sin(a+math.pi*.75))
        b2  = (rx + r*.3 *math.cos(a-math.pi*.75), ry - r*.3 *math.sin(a-math.pi*.75))
        self.create_polygon(*tip, *b1, *b2, fill="#ffffff", outline="")

        if s.holding:
            hr = r * .28
            self.create_rectangle(rx-hr, ry-r-hr*2-4, rx+hr, ry-r-4,
                                  fill=P["yellow"], outline=P["yellow_dim"], width=1)

    def _labels(self):
        for gx in range(GRID_SIZE):
            self.create_text(PAD + gx*CELL + CELL//2, CH - PAD + 12,
                             text=str(gx), fill=P["fg3"], font=FTiny)
        for gy in range(GRID_SIZE):
            self.create_text(PAD - 14, CH - PAD - gy*CELL - CELL//2,
                             text=str(gy), fill=P["fg3"], font=FTiny)


# ─────────────────────────────────────────────
#  Telemetry Panel
# ─────────────────────────────────────────────

class TelemetryPanel(ctk.CTkFrame):
    def __init__(self, parent, vm: RobotViewModel, **kwargs):
        super().__init__(parent, fg_color=P["panel"], corner_radius=12, **kwargs)
        self.vm = vm
        self._build()
        vm.subscribe(self._update)

    def _build(self):
        self.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(self, text="TELEMETRY",
                     font=("Courier New", 11, "bold"),
                     text_color=P["fg2"]).grid(row=0, column=0, padx=16, pady=(14,4), sticky="w")
        ctk.CTkFrame(self, height=1, fg_color=P["border"]).grid(row=1, column=0, sticky="ew", padx=12)

        self._pos   = self._row("POSITION",   "(0, 0)",  2)
        self._dir   = self._row("HEADING",    "▲ NORTH", 3)
        self._inv   = self._row("INVENTORY",  "EMPTY",   4)
        self._tasks = self._row("TASKS DONE", "0",       5)
        self._turns = self._row("TURN COUNT", "0 / 2",   6)
        self._stat  = self._row("STATUS",     "IDLE",    7)

        ctk.CTkFrame(self, height=1, fg_color=P["border"]).grid(
            row=8, column=0, sticky="ew", padx=12, pady=(6,0))
        ctk.CTkLabel(self, text="ENERGY", font=FTiny,
                     text_color=P["fg2"]).grid(row=9, column=0, padx=16, pady=(10,2), sticky="w")
        ef = ctk.CTkFrame(self, fg_color="transparent")
        ef.grid(row=10, column=0, padx=16, pady=(0,14), sticky="w")
        self._eblocks: list[ctk.CTkFrame] = []
        for i in range(MAX_ENERGY):
            b = ctk.CTkFrame(ef, width=28, height=28, fg_color=P["efull"], corner_radius=6)
            b.grid(row=0, column=i, padx=3)
            self._eblocks.append(b)

    def _row(self, lbl, val, row):
        ctk.CTkLabel(self, text=lbl, font=("Courier New", 9),
                     text_color=P["fg3"]).grid(row=row, column=0, padx=16, pady=(6,0), sticky="w")
        v = ctk.CTkLabel(self, text=val, font=("Courier New", 12, "bold"),
                         text_color=P["fg"])
        v.grid(row=row, column=0, padx=16, sticky="e")
        return v

    def _update(self, s: RobotState):
        self._pos.configure(text=f"({s.x}, {s.y})")
        self._dir.configure(text=f"{s.direction.arrow} {s.direction.name}")
        self._inv.configure(text="📦 HOLDING" if s.holding else "EMPTY",
                            text_color=P["yellow"] if s.holding else P["fg"])
        self._tasks.configure(text=str(s.tasks_completed))
        self._turns.configure(text=f"{s.turn_count} / 2")
        txt, col = {
            AutomatonStatus.IDLE:     ("IDLE",     P["fg2"]),
            AutomatonStatus.RUNNING:  ("RUNNING",  P["accent"]),
            AutomatonStatus.ACCEPTED: ("ACCEPTED", P["green"]),
            AutomatonStatus.REJECTED: ("REJECTED", P["red"]),
        }.get(s.status, ("?", P["fg2"]))
        self._stat.configure(text=txt, text_color=col)
        cols = [P["efull"], P["emid"], P["elow"]]
        for i, b in enumerate(self._eblocks):
            b.configure(fg_color=cols[min(2, MAX_ENERGY - s.energy)]
                        if i < s.energy else P["card"])


# ─────────────────────────────────────────────
#  Script Panel  (editor + insert buttons + run controls)
# ─────────────────────────────────────────────

class ScriptPanel(ctk.CTkFrame):
    """
    Text editor for command scripts.

    NEW: A row of command-insert buttons sits above the editor.
    Clicking any of them appends that command on a new line in the editor,
    so users can build scripts entirely by clicking.
    """

    def __init__(self, parent, vm: RobotViewModel, root: tk.Tk, **kwargs):
        super().__init__(parent, fg_color=P["panel"], corner_radius=12, **kwargs)
        self.vm   = vm
        self.root = root
        self._build()
        vm.subscribe(self._on_state)

    def _build(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)   # editor expands

        # ── Header ────────────────────────────
        hdr = ctk.CTkFrame(self, fg_color="transparent")
        hdr.grid(row=0, column=0, padx=12, pady=(14, 4), sticky="ew")
        hdr.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(hdr, text="COMMAND SCRIPT", font=FT,
                     text_color=P["fg2"]).grid(row=0, column=0, sticky="w")
        ctk.CTkButton(
            hdr, text="✕  CLEAR", width=80, height=26, corner_radius=6,
            fg_color=P["card"], border_color=P["red"], border_width=1,
            font=FTiny, text_color=P["red"],
            command=self._clear_editor,
        ).grid(row=0, column=1, sticky="e")

        # ── Command-insert buttons ─────────────
        self._build_insert_buttons()

        # ── Editor ────────────────────────────
        self._editor = ctk.CTkTextbox(
            self, font=FC,
            fg_color=P["bg"], text_color=P["fg"],
            border_color=P["border"], border_width=1, corner_radius=8,
        )
        self._editor.grid(row=2, column=0, padx=12, pady=4, sticky="nsew")
        self._editor.insert("0.0", _EXAMPLE_SCRIPT)

        # ── Speed slider ──────────────────────
        sr = ctk.CTkFrame(self, fg_color="transparent")
        sr.grid(row=3, column=0, padx=12, pady=4, sticky="ew")
        sr.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(sr, text="SPEED", font=FTiny,
                     text_color=P["fg3"]).grid(row=0, column=0, padx=(0, 8))
        self._speed = ctk.CTkSlider(sr, from_=50, to=1200, number_of_steps=30,
                                    fg_color=P["card"], button_color=P["accent"],
                                    progress_color=P["accent_dim"])
        self._speed.set(500)
        self._speed.grid(row=0, column=1, sticky="ew")
        self._slbl = ctk.CTkLabel(sr, text="500ms", font=FTiny,
                                  text_color=P["fg2"], width=52)
        self._slbl.grid(row=0, column=2, padx=(8, 0))
        self._speed.configure(command=lambda v: self._slbl.configure(text=f"{int(v)}ms"))

        # ── Run / Stop / Reset ────────────────
        br = ctk.CTkFrame(self, fg_color="transparent")
        br.grid(row=4, column=0, padx=12, pady=(4, 14), sticky="ew")
        br.grid_columnconfigure((0, 1, 2), weight=1)

        self._run_btn = ctk.CTkButton(br, text="▶  RUN",
                                      fg_color=P["accent"], hover_color="#3d8fd4",
                                      font=FC, corner_radius=8, command=self._run)
        self._run_btn.grid(row=0, column=0, padx=4, sticky="ew")

        self._stop_btn = ctk.CTkButton(br, text="⏹  STOP",
                                       fg_color=P["card"], hover_color=P["red_dim"],
                                       border_color=P["red"], border_width=1,
                                       font=FC, corner_radius=8,
                                       command=self._stop, state="disabled")
        self._stop_btn.grid(row=0, column=1, padx=4, sticky="ew")

        self._reset_btn = ctk.CTkButton(br, text="↺  RESET",
                                        fg_color=P["card"], hover_color=P["bg"],
                                        border_color=P["border"], border_width=1,
                                        font=FC, corner_radius=8, command=self._reset)
        self._reset_btn.grid(row=0, column=2, padx=4, sticky="ew")

    def _build_insert_buttons(self):
        """
        Two rows of buttons.  Clicking any button appends that command
        on a new line in the script editor — no typing needed.
        """
        wrap = ctk.CTkFrame(self, fg_color=P["card"], corner_radius=8)
        wrap.grid(row=1, column=0, padx=12, pady=(0, 4), sticky="ew")

        ctk.CTkLabel(wrap, text="INSERT →", font=("Courier New", 8),
                     text_color=P["fg3"]).grid(row=0, column=0, padx=(8, 4), pady=6)

        cmds = [
            ("START",    Command.START,    P["green"]),
            ("FORWARD",  Command.FORWARD,  P["accent"]),
            ("BACKWARD", Command.BACKWARD, P["accent"]),
            ("LEFT",     Command.LEFT,     P["purple"]),
            ("RIGHT",    Command.RIGHT,    P["purple"]),
            ("PICK",     Command.PICK,     P["yellow"]),
            ("DROP",     Command.DROP,     P["yellow"]),
            ("RECHARGE", Command.RECHARGE, P["accent"]),
            ("STOP",     Command.STOP,     P["red"]),
        ]

        # Split into two rows of ~5
        row1 = cmds[:5]
        row2 = cmds[5:]

        for r_idx, row in enumerate([row1, row2]):
            for c_idx, (lbl, cmd, color) in enumerate(row):
                ctk.CTkButton(
                    wrap,
                    text=lbl,
                    width=72, height=26,
                    corner_radius=5,
                    fg_color=P["bg"],
                    hover_color=P["panel"],
                    border_color=color, border_width=1,
                    font=("Courier New", 9, "bold"),
                    text_color=color,
                    command=lambda c=cmd: self._insert_cmd(c),
                ).grid(row=r_idx, column=c_idx + 1, padx=2, pady=3, sticky="ew")

    def _insert_cmd(self, cmd: Command) -> None:
        """Append the command on a new line in the editor."""
        current = self._editor.get("0.0", "end").rstrip("\n")
        if current:
            self._editor.insert("end", f"\n{cmd.value}")
        else:
            self._editor.insert("end", cmd.value)
        self._editor.see("end")

    def _clear_editor(self) -> None:
        self._editor.delete("0.0", "end")

    # run controls
    def _run(self):
        text     = self._editor.get("0.0", "end")
        delay    = int(self._speed.get())
        snapshot = self.vm.item_positions
        ok, err  = self.vm.run_script(text, delay, self._on_done, self.root, snapshot)
        if not ok:
            self._show_err(err)
            return
        self._run_btn.configure(state="disabled")
        self._stop_btn.configure(state="normal")

    def _stop(self):
        self.vm.stop_run()
        self._on_done()

    def _reset(self):
        self.vm.stop_run()
        self.vm.reset()
        self._on_done()

    def _on_done(self):
        self._run_btn.configure(state="normal")
        self._stop_btn.configure(state="disabled")

    def _on_state(self, s: RobotState):
        if s.status in (AutomatonStatus.ACCEPTED, AutomatonStatus.REJECTED):
            self._on_done()

    def _show_err(self, msg: str):
        w = ctk.CTkToplevel(self)
        w.title("Parse Error")
        w.geometry("460x220")
        w.configure(fg_color=P["panel"])
        ctk.CTkLabel(w, text="⚠  Parse Error", font=FT,
                     text_color=P["red"]).pack(padx=20, pady=(20, 8))
        tb = ctk.CTkTextbox(w, fg_color=P["bg"], text_color=P["red"], font=FM)
        tb.pack(fill="both", expand=True, padx=16, pady=8)
        tb.insert("0.0", msg)
        tb.configure(state="disabled")


# ─────────────────────────────────────────────
#  Manual Control Panel
#  FIX: bindings attached to root via `after` so they survive CTk init
# ─────────────────────────────────────────────

class ManualControlPanel(ctk.CTkFrame):
    """
    Always-visible command buttons (no toggle required to click).
    Optional keyboard mode — bindings are registered on the ROOT window
    after a short delay so CustomTkinter's own key handling is fully set up.
    """

    def __init__(self, parent, vm: RobotViewModel, root: tk.Tk, **kwargs):
        super().__init__(parent, fg_color=P["panel"], corner_radius=12, **kwargs)
        self.vm   = vm
        self.root = root
        self._kb  = False
        self._build()

    def _build(self):
        self.grid_columnconfigure(0, weight=1)

        # header + keyboard toggle
        hdr = ctk.CTkFrame(self, fg_color="transparent")
        hdr.grid(row=0, column=0, padx=12, pady=(14, 6), sticky="ew")
        hdr.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(hdr, text="MANUAL CONTROL", font=FT,
                     text_color=P["fg2"]).grid(row=0, column=0, sticky="w")
        self._sw = ctk.CTkSwitch(
            hdr, text="Keyboard", font=FS,
            fg_color=P["card"], progress_color=P["accent"],
            command=self._toggle_kb,
        )
        self._sw.grid(row=0, column=1, sticky="e")

        # D-pad
        pad = ctk.CTkFrame(self, fg_color="transparent")
        pad.grid(row=1, column=0, pady=(0, 4))
        bk = dict(width=46, height=46, corner_radius=8,
                  fg_color=P["card"], hover_color=P["accent_dim"],
                  border_color=P["border"], border_width=1,
                  font=("Segoe UI", 15))
        ctk.CTkButton(pad, text="▲", **bk,
                      command=lambda: self._send(Command.FORWARD)).grid(row=0, column=1, padx=2, pady=2)
        ctk.CTkButton(pad, text="◀", **bk,
                      command=lambda: self._send(Command.LEFT)).grid(row=1, column=0, padx=2, pady=2)
        ctk.CTkButton(pad, text="▼", **bk,
                      command=lambda: self._send(Command.BACKWARD)).grid(row=1, column=1, padx=2, pady=2)
        ctk.CTkButton(pad, text="▶", **bk,
                      command=lambda: self._send(Command.RIGHT)).grid(row=1, column=2, padx=2, pady=2)

        # command buttons
        self._build_cmd_buttons()

        # hint
        ctk.CTkLabel(
            self,
            text="↑↓←→ Move  SPACE=PICK  ENTER=DROP\n S=START  X=STOP  R=RECHARGE",
            font=("Courier New", 8), text_color=P["fg3"], justify="left",
        ).grid(row=4, column=0, padx=14, pady=(2, 12), sticky="w")

    def _build_cmd_buttons(self):
        f = ctk.CTkFrame(self, fg_color="transparent")
        f.grid(row=2, column=0, padx=10, pady=(4, 4), sticky="ew")
        for c in range(5): f.grid_columnconfigure(c, weight=1)

        rows = [
            [("START", Command.START, P["green"]),
             ("FWD",   Command.FORWARD,  P["accent"]),
             ("BACK",  Command.BACKWARD, P["accent"]),
             ("LEFT",  Command.LEFT,     P["purple"]),
             ("RIGHT", Command.RIGHT,    P["purple"])],
            [("PICK",  Command.PICK,     P["yellow"]),
             ("DROP",  Command.DROP,     P["yellow"]),
             ("⚡RCH", Command.RECHARGE, P["accent"]),
             ("STOP",  Command.STOP,     P["red"])],
        ]
        for ri, row in enumerate(rows):
            for ci, (lbl, cmd, color) in enumerate(row):
                ctk.CTkButton(
                    f, text=lbl, height=32, corner_radius=6,
                    fg_color=P["bg"], hover_color=P["card"],
                    border_color=color, border_width=1,
                    font=("Courier New", 9, "bold"), text_color=color,
                    command=lambda c=cmd: self._send(c),
                ).grid(row=ri, column=ci, padx=2, pady=2, sticky="ew")

    def _send(self, cmd: Command):
        self.vm.step(cmd)

    # ── Keyboard fix ─────────────────────────
    # We use root.bind_all (not root.bind) so the binding fires regardless of
    # which widget has focus — a known issue with CustomTkinter's CTkTextbox
    # consuming key events before they reach the root window.

    def _toggle_kb(self):
        self._kb = bool(self._sw.get())
        if self._kb:
            # Schedule after 50 ms so CTk internal bindings are settled
            self.root.after(50, self._bind_keys)
        else:
            self._unbind_keys()

    _KEY_MAP = {
        "<Up>":     Command.FORWARD,
        "<Down>":   Command.BACKWARD,
        "<Left>":   Command.LEFT,
        "<Right>":  Command.RIGHT,
        "<space>":  Command.PICK,
        "<Return>": Command.DROP,
        "s":        Command.START,
        "x":        Command.STOP,
        "r":        Command.RECHARGE,
    }

    def _bind_keys(self):
        for key, cmd in self._KEY_MAP.items():
            # bind_all ensures focus doesn't matter
            self.root.bind_all(key, lambda e, c=cmd: self._kb_send(c), add=False)

    def _unbind_keys(self):
        for key in self._KEY_MAP:
            try:
                self.root.unbind_all(key)
            except Exception:
                pass

    def _kb_send(self, cmd: Command):
        # Only fire if keyboard mode is still on
        if self._kb:
            self._send(cmd)


# ─────────────────────────────────────────────
#  Log Panel
# ─────────────────────────────────────────────

class LogPanel(ctk.CTkFrame):
    def __init__(self, parent, vm: RobotViewModel, **kwargs):
        super().__init__(parent, fg_color=P["panel"], corner_radius=12, **kwargs)
        self.vm = vm
        self._build()
        vm.subscribe(self._update)

    def _build(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        hdr = ctk.CTkFrame(self, fg_color="transparent")
        hdr.grid(row=0, column=0, padx=12, pady=(10, 4), sticky="ew")
        hdr.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(hdr, text="EXECUTION LOG", font=FT,
                     text_color=P["fg2"]).grid(row=0, column=0, sticky="w")
        ctk.CTkButton(hdr, text="Clear", width=60, height=26, corner_radius=6,
                      fg_color=P["card"], border_color=P["border"], border_width=1,
                      font=FS, text_color=P["fg2"],
                      command=self._clear).grid(row=0, column=1, sticky="e")
        self._box = ctk.CTkTextbox(
            self, font=FM, fg_color=P["bg"], text_color=P["fg"],
            border_color=P["border"], border_width=1, corner_radius=8, state="disabled",
        )
        self._box.grid(row=1, column=0, padx=12, pady=(0, 12), sticky="nsew")

    def _update(self, s: RobotState):
        self._box.configure(state="normal")
        self._box.delete("0.0", "end")
        self._box.insert("0.0", "\n".join(self.vm.log))
        self._box.see("end")
        self._box.configure(state="disabled")

    def _clear(self):
        self._box.configure(state="normal")
        self._box.delete("0.0", "end")
        self._box.configure(state="disabled")


# ─────────────────────────────────────────────
#  Diagnostics Tab
# ─────────────────────────────────────────────

class DiagnosticsTab(ctk.CTkFrame):
    def __init__(self, parent, vm: RobotViewModel, **kwargs):
        super().__init__(parent, fg_color=P["bg"], **kwargs)
        self.vm = vm
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self._build()
        vm.subscribe(self._update)

    def _build(self):
        ctk.CTkLabel(self, text="FORMAL LANGUAGE & STATE DIAGNOSTICS",
                     font=("Courier New", 13, "bold"),
                     text_color=P["accent"]).grid(
            row=0, column=0, padx=24, pady=(20, 8), sticky="w")
        pane = ctk.CTkFrame(self, fg_color=P["panel"], corner_radius=12)
        pane.grid(row=1, column=0, padx=16, pady=8, sticky="nsew")
        pane.grid_columnconfigure(0, weight=1)
        pane.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(pane,
                     text="State = (step, cmd, pos, dir, energy, holding, moved, turns, tasks, status)",
                     font=("Courier New", 10),
                     text_color=P["fg3"]).grid(row=0, column=0, padx=16, pady=(12, 4), sticky="w")
        self._table = ctk.CTkTextbox(
            pane, font=("Courier New", 11),
            fg_color=P["bg"], text_color=P["fg"],
            border_color=P["border"], border_width=1,
            corner_radius=8, state="disabled",
        )
        self._table.grid(row=1, column=0, padx=12, pady=(0, 12), sticky="nsew")

    def _update(self, s: RobotState):
        hdr = (f"{'Step':>4}  {'Cmd':>10}  {'Pos':>7}  {'Dir':>5}  "
               f"{'E':>2}  {'Hold':>5}  {'Moved':>5}  {'Turns':>5}  "
               f"{'Tasks':>5}  {'Status':>10}")
        lines = [hdr, "─" * 82]
        for st, _ in self.vm.state_history:
            cmd_s = st.last_command.value if st.last_command else "—"
            pos   = f"({st.x},{st.y})"
            lines.append(
                f"{st.step_index:>4}  {cmd_s:>10}  {pos:>7}  "
                f"{st.direction.name[:1]:>5}  {st.energy:>2}  "
                f"{'YES' if st.holding   else 'NO':>5}  "
                f"{'YES' if st.has_moved else 'NO':>5}  "
                f"{st.turn_count:>5}  {st.tasks_completed:>5}  "
                f"{st.status.name:>10}"
            )
        self._table.configure(state="normal")
        self._table.delete("0.0", "end")
        self._table.insert("0.0", "\n".join(lines))
        self._table.see("end")
        self._table.configure(state="disabled")


# ─────────────────────────────────────────────
#  App
# ─────────────────────────────────────────────

class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        self.title("AUTOMATA ROBOT SIMULATOR  //  v2.1")
        self.geometry("1440x920")
        self.minsize(1100, 760)
        self.configure(fg_color=P["bg"])
        self.vm = RobotViewModel()
        self._build()

    def _build(self):
        self.grid_columnconfigure(0, weight=0)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # ── Sidebar ───────────────────────────
        sb = ctk.CTkFrame(self, fg_color=P["panel"], width=295, corner_radius=0)
        sb.grid(row=0, column=0, sticky="nsew")
        sb.grid_propagate(False)
        sb.grid_columnconfigure(0, weight=1)
        sb.grid_rowconfigure(1, weight=1)

        logo = ctk.CTkFrame(sb, fg_color=P["bg"], corner_radius=0)
        logo.grid(row=0, column=0, sticky="ew")
        ctk.CTkLabel(logo, text="◈ ROBOT\nAUTOMATA",
                     font=("Courier New", 16, "bold"),
                     text_color=P["accent"], justify="left").grid(
            row=0, column=0, padx=20, pady=14, sticky="w")
        ctk.CTkLabel(logo, text="DFA SIMULATOR v2.1",
                     font=FTiny, text_color=P["fg3"]).grid(
            row=1, column=0, padx=20, pady=(0, 14), sticky="w")

        scroll = ctk.CTkScrollableFrame(sb, fg_color="transparent",
                                        scrollbar_button_color=P["border"])
        scroll.grid(row=1, column=0, sticky="nsew")
        scroll.grid_columnconfigure(0, weight=1)

        TelemetryPanel(scroll, self.vm).grid(row=0, column=0, padx=8, pady=(8, 4), sticky="ew")
        ManualControlPanel(scroll, self.vm, self).grid(row=1, column=0, padx=8, pady=4, sticky="ew")

        # ── Main area ─────────────────────────
        main = ctk.CTkFrame(self, fg_color=P["bg"], corner_radius=0)
        main.grid(row=0, column=1, sticky="nsew")
        main.grid_columnconfigure(0, weight=1)
        main.grid_rowconfigure(0, weight=1)

        tabs = ctk.CTkTabview(
            main,
            fg_color=P["bg"],
            segmented_button_fg_color=P["panel"],
            segmented_button_selected_color=P["accent"],
            segmented_button_selected_hover_color="#3d8fd4",
            segmented_button_unselected_color=P["panel"],
            segmented_button_unselected_hover_color=P["card"],
            text_color=P["fg"],
            border_color=P["border"],
        )
        tabs.grid(row=0, column=0, padx=16, pady=16, sticky="nsew")

        # Tab 1
        t1 = tabs.add("⬡  SIMULATOR")
        t1.grid_columnconfigure(0, weight=1)
        t1.grid_columnconfigure(1, weight=0)
        t1.grid_rowconfigure(0, weight=1)

        card = ctk.CTkFrame(t1, fg_color=P["panel"], corner_radius=12)
        card.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        GridCanvas(card, self.vm).pack(padx=16, pady=16)

        right = ctk.CTkFrame(t1, fg_color="transparent")
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(0, weight=1)
        right.grid_rowconfigure(1, weight=1)
        ScriptPanel(right, self.vm, self).grid(row=0, column=0, sticky="nsew", pady=(0, 8))
        LogPanel(right, self.vm).grid(row=1, column=0, sticky="nsew")

        # Tab 2
        t2 = tabs.add("⎔  DIAGNOSTICS")
        t2.grid_columnconfigure(0, weight=1)
        t2.grid_rowconfigure(0, weight=1)
        DiagnosticsTab(t2, self.vm).grid(row=0, column=0, sticky="nsew")


# ─────────────────────────────────────────────
#  Default script
# ─────────────────────────────────────────────

_EXAMPLE_SCRIPT = """# Valid script — satisfies ALL 9 rules
# 1) Navigate east then north to loop start (3,3)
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
"""