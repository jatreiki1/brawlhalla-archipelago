"""Standalone desktop GUI client for the Brawlhalla Archipelago integration.

No terminal commands required to connect, log wins, sync inventory, or launch
with a double-click (on Windows, launch with `pythonw.exe brawlhalla_app.py` or
use `Launch_Brawlhalla_AP.bat`).
"""

import asyncio
import json
import os
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox
from typing import Any, Dict, List, Optional

from brawlhalla_client import BrawlhallaAPClient


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


CONFIG_PATH = app_dir() / "brawlhalla_gui_config.json"
DEFAULT_REPLAY_DIR = Path.home() / "BrawlhallaReplays"

# Dark-mode liquid-glass inspired dark blue & black palette
BG = "#05080f"
CARD = "#0c1322"
CARD_ALT = "#121c30"
CARD_HOVER = "#18253f"
BORDER = "#1e2e4a"
BORDER_ACTIVE = "#3b82f6"
TEXT = "#f1f5f9"
MUTED = "#8da2c0"
DIM = "#526582"
ACCENT = "#3b82f6"
ACCENT_HOVER = "#2563eb"
SUCCESS = "#22c55e"
WARNING = "#f59e0b"
DANGER = "#ef4444"

FONT = "Segoe UI"


class BrawlhallaDesktopApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.cfg = self._load_config()

        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.client: Optional[BrawlhallaAPClient] = None
        self.worker_thread: Optional[threading.Thread] = None
        self.connected_once = False

        self.selected_legend: Optional[str] = None
        self.filter_mode = tk.StringVar(value="to_win")
        self.win_mode = tk.StringVar(value="ranked")
        self.search_var = tk.StringVar(value="")
        self.status_var = tk.StringVar(value="Enter room details and click Connect.")

        self.server_var = tk.StringVar(value=self.cfg.get("server", "wss://archipelago.gg:38281"))
        self.slot_var = tk.StringVar(value=self.cfg.get("slot", ""))
        self.password_var = tk.StringVar(value=self.cfg.get("password", ""))
        self.save_var = tk.StringVar(value=self.cfg.get("save", str(app_dir() / "brawlhalla_save.json")))
        self.replay_dir_var = tk.StringVar(value=self.cfg.get("replay_dir", str(DEFAULT_REPLAY_DIR)))
        self.auto_watch_var = tk.BooleanVar(value=bool(self.cfg.get("auto_watch", False)))
        self.auto_send_var = tk.BooleanVar(value=bool(self.cfg.get("auto_send", False)))
        self._watch_stop = threading.Event()
        self._watch_thread: Optional[threading.Thread] = None
        self._seen_replays = set()
        self._pending_replay_legend: Optional[str] = None

        self.row_widgets: List[tk.Widget] = []
        self.log_widgets: List[tk.Widget] = []
        self._last_roster_snapshot = None
        self._last_log_len = -1

        self._configure_window()
        self._build_layout()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(200, self._tick)

        # Auto-connect if saved slot & server look configured
        if bool(self.cfg.get("auto_connect", False)) and self.server_var.get().strip() and self.slot_var.get().strip():
            self.root.after(300, self._connect)
        if self.auto_watch_var.get():
            self.root.after(600, self._start_replay_watch)

    def _load_config(self) -> Dict[str, Any]:
        if CONFIG_PATH.exists():
            try:
                return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            except Exception:
                return {}
        return {}

    def _save_config(self) -> None:
        payload = {
            "server": self.server_var.get().strip(),
            "slot": self.slot_var.get().strip(),
            "password": self.password_var.get(),
            "save": self.save_var.get().strip() or (f"brawlhalla_save_{self.slot_var.get().strip()}.json" if self.slot_var.get().strip() else "brawlhalla_save.json"),
            "auto_connect": bool(self.cfg.get("auto_connect", False)),
            "replay_dir": self.replay_dir_var.get().strip() or str(DEFAULT_REPLAY_DIR),
            "auto_watch": bool(self.auto_watch_var.get()),
            "auto_send": bool(self.auto_send_var.get()),
        }
        tmp = CONFIG_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp, CONFIG_PATH)

    def _configure_window(self) -> None:
        self.root.title("Brawlhalla Archipelago")
        self.root.geometry("920x600")
        self.root.minsize(760, 500)
        self.root.configure(bg=BG)

    def _build_layout(self) -> None:
        # Top bar: Connection & quick controls
        topbar = tk.Frame(self.root, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        topbar.pack(fill="x", padx=14, pady=(14, 10))

        row1 = tk.Frame(topbar, bg=CARD)
        row1.pack(fill="x", padx=12, pady=(10, 8))

        self.status_dot = tk.Canvas(row1, width=12, height=12, bg=CARD, highlightthickness=0)
        self.status_dot.pack(side="left", pady=2)
        self.dot_oval = self.status_dot.create_oval(1, 1, 11, 11, fill=WARNING, outline="")

        tk.Label(
            row1, text="BRAWLHALLA AP", fg=TEXT, bg=CARD,
            font=(FONT, 11, "bold")
        ).pack(side="left", padx=(8, 16))

        self.conn_label = tk.Label(
            row1, text="Disconnected", fg=MUTED, bg=CARD, font=(FONT, 9)
        )
        self.conn_label.pack(side="left")

        self.goal_badge = tk.Label(
            row1, text="Goal: —", fg=MUTED, bg=CARD_ALT,
            font=(FONT, 8, "bold"), padx=10, pady=3
        )
        self.goal_badge.pack(side="right")

        row2 = tk.Frame(topbar, bg=CARD)
        row2.pack(fill="x", padx=12, pady=(0, 10))

        self._make_field(row2, "Room / Server", self.server_var, width=34)
        self._make_field(row2, "Slot", self.slot_var, width=16)
        self._make_field(row2, "Password", self.password_var, width=14, show="*")
        self._make_field(row2, "Save File", self.save_var, width=20)

        self.connect_btn = tk.Button(
            row2, text="Connect", bg=ACCENT, fg="#ffffff",
            activebackground=ACCENT_HOVER, activeforeground="#ffffff",
            relief="flat", bd=0, cursor="hand2", font=(FONT, 9, "bold"),
            padx=16, pady=6, command=self._connect
        )
        self.connect_btn.pack(side="left", padx=(8, 4), anchor="s")

        self.sync_btn = tk.Button(
            row2, text="Sync", bg=CARD_ALT, fg=TEXT,
            activebackground=CARD_HOVER, activeforeground=TEXT,
            relief="flat", bd=0, cursor="hand2", font=(FONT, 9),
            padx=12, pady=6, command=self._sync
        )
        self.sync_btn.pack(side="left", anchor="s")

        # Main split: Left = Legend Roster, Right = Match Logger & Feed
        main = tk.Frame(self.root, bg=BG)
        main.pack(fill="both", expand=True, padx=14, pady=(0, 10))

        left = tk.Frame(main, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        left.pack(side="left", fill="both", expand=True, padx=(0, 7))

        right = tk.Frame(main, bg=BG, width=310)
        right.pack(side="right", fill="y", padx=(7, 0))
        right.pack_propagate(False)

        self._build_roster_panel(left)
        self._build_right_panel(right)

        # Bottom status strip
        status_bar = tk.Frame(self.root, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        status_bar.pack(fill="x", padx=14, pady=(0, 14))
        tk.Label(
            status_bar, textvariable=self.status_var, fg=MUTED, bg=CARD,
            font=(FONT, 9), anchor="w", padx=12, pady=7
        ).pack(fill="x")

    def _make_field(self, parent: tk.Widget, label: str, var: tk.StringVar, width: int = 20, show: str = "") -> None:
        box = tk.Frame(parent, bg=CARD)
        box.pack(side="left", padx=(0, 8))
        tk.Label(box, text=label, fg=MUTED, bg=CARD, font=(FONT, 7, "bold"), anchor="w").pack(fill="x")
        entry = tk.Entry(
            box, textvariable=var, width=width, show=show,
            bg=CARD_ALT, fg=TEXT, insertbackground=TEXT,
            relief="flat", font=(FONT, 9), highlightthickness=1,
            highlightbackground=BORDER, highlightcolor=ACCENT
        )
        entry.pack(ipady=4)

    def _build_roster_panel(self, parent: tk.Widget) -> None:
        head = tk.Frame(parent, bg=CARD)
        head.pack(fill="x", padx=12, pady=(12, 8))

        tk.Label(head, text="Legend Pool", fg=TEXT, bg=CARD, font=(FONT, 11, "bold")).pack(side="left")
        self.count_label = tk.Label(head, text="0 / 0 won", fg=MUTED, bg=CARD, font=(FONT, 9))
        self.count_label.pack(side="right")

        self.bar_canvas = tk.Canvas(parent, height=7, bg=CARD_ALT, highlightthickness=0)
        self.bar_canvas.pack(fill="x", padx=12, pady=(0, 10))

        # Search + filter pills
        ctrl = tk.Frame(parent, bg=CARD)
        ctrl.pack(fill="x", padx=12, pady=(0, 8))

        search_entry = tk.Entry(
            ctrl, textvariable=self.search_var,
            bg=CARD_ALT, fg=TEXT, insertbackground=TEXT,
            relief="flat", font=(FONT, 9), highlightthickness=1,
            highlightbackground=BORDER, highlightcolor=ACCENT
        )
        search_entry.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))
        self.search_var.trace_add("write", lambda *_: self._invalidate_roster())

        self.filter_btns: Dict[str, tk.Button] = {}
        for key, label in (("to_win", "To Win"), ("unlocked", "Unlocked"), ("won", "Won"), ("all", "All")):
            b = tk.Button(
                ctrl, text=label, relief="flat", bd=0, cursor="hand2",
                font=(FONT, 8, "bold"), padx=9, pady=5,
                command=lambda k=key: self._set_filter(k)
            )
            b.pack(side="left", padx=(3, 0))
            self.filter_btns[key] = b
        self._refresh_filter_styles()

        # Scrollable rows
        list_wrap = tk.Frame(parent, bg=CARD)
        list_wrap.pack(fill="both", expand=True, padx=12, pady=(0, 12))

        self.roster_canvas = tk.Canvas(list_wrap, bg=CARD, highlightthickness=0)
        sb = tk.Scrollbar(list_wrap, orient="vertical", command=self.roster_canvas.yview, width=10)
        self.roster_inner = tk.Frame(self.roster_canvas, bg=CARD)

        self.roster_win = self.roster_canvas.create_window((0, 0), window=self.roster_inner, anchor="nw")
        self.roster_canvas.configure(yscrollcommand=sb.set)

        self.roster_canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        self.roster_inner.bind("<Configure>", lambda e: self.roster_canvas.configure(scrollregion=self.roster_canvas.bbox("all")))
        self.roster_canvas.bind("<Configure>", lambda e: self.roster_canvas.itemconfigure(self.roster_win, width=e.width))
        self.roster_canvas.bind_all("<MouseWheel>", self._on_wheel)

    def _build_right_panel(self, parent: tk.Widget) -> None:
        # Action card
        action = tk.Frame(parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        action.pack(fill="x", pady=(0, 10))

        tk.Label(action, text="Log Match Win", fg=TEXT, bg=CARD, font=(FONT, 10, "bold")).pack(anchor="w", padx=12, pady=(12, 4))

        self.selected_label = tk.Label(
            action, text="No Legend selected", fg=MUTED, bg=CARD,
            font=(FONT, 12, "bold"), anchor="w"
        )
        self.selected_label.pack(fill="x", padx=12, pady=(0, 8))

        mode_row = tk.Frame(action, bg=CARD)
        mode_row.pack(fill="x", padx=12, pady=(0, 8))

        self.ranked_btn = tk.Button(
            mode_row, text="Ranked", relief="flat", bd=0, cursor="hand2",
            font=(FONT, 9, "bold"), pady=6, command=lambda: self._set_mode("ranked")
        )
        self.casual_btn = tk.Button(
            mode_row, text="Casual", relief="flat", bd=0, cursor="hand2",
            font=(FONT, 9, "bold"), pady=6, command=lambda: self._set_mode("casual")
        )
        self.ranked_btn.pack(side="left", expand=True, fill="x", padx=(0, 4))
        self.casual_btn.pack(side="left", expand=True, fill="x", padx=(4, 0))
        self._refresh_mode_styles()

        self.log_btn = tk.Button(
            action, text="Send Victory Check", bg=ACCENT, fg="#ffffff",
            activebackground=ACCENT_HOVER, activeforeground="#ffffff",
            relief="flat", bd=0, cursor="hand2", font=(FONT, 10, "bold"),
            pady=9, command=self._log_win
        )
        self.log_btn.pack(fill="x", padx=12, pady=(0, 12))

        watch_box = tk.Frame(action, bg=CARD_ALT, highlightbackground=BORDER, highlightthickness=1)
        watch_box.pack(fill="x", padx=12, pady=(0, 12))

        tk.Checkbutton(
            watch_box, text="Replay Auto-Watch", variable=self.auto_watch_var,
            command=self._toggle_replay_watch, bg=CARD_ALT, fg=TEXT,
            selectcolor=CARD, activebackground=CARD_ALT, activeforeground=TEXT,
            font=(FONT, 9, "bold")
        ).pack(anchor="w", padx=8, pady=(6, 2))

        tk.Checkbutton(
            watch_box, text="Auto-Send on new replay (else arm)", variable=self.auto_send_var,
            command=self._save_config, bg=CARD_ALT, fg=MUTED,
            selectcolor=CARD, activebackground=CARD_ALT, activeforeground=TEXT,
            font=(FONT, 8)
        ).pack(anchor="w", padx=8, pady=(0, 4))

        dir_row = tk.Frame(watch_box, bg=CARD_ALT)
        dir_row.pack(fill="x", padx=8, pady=(0, 8))
        tk.Entry(
            dir_row, textvariable=self.replay_dir_var, bg=CARD, fg=TEXT,
            insertbackground=TEXT, relief="flat", font=(FONT, 8),
            highlightbackground=BORDER, highlightthickness=1
        ).pack(side="left", fill="x", expand=True, ipady=3, padx=(0, 4))
        tk.Button(
            dir_row, text="Apply", bg=CARD, fg=TEXT, relief="flat", bd=0,
            cursor="hand2", font=(FONT, 8, "bold"), padx=8, pady=3,
            command=self._restart_replay_watch
        ).pack(side="left")

        # Recent wins log card
        history = tk.Frame(parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        history.pack(fill="both", expand=True)

        tk.Label(history, text="Recent Matches", fg=TEXT, bg=CARD, font=(FONT, 10, "bold")).pack(anchor="w", padx=12, pady=(12, 6))

        log_canvas = tk.Canvas(history, bg=CARD, highlightthickness=0)
        log_canvas.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.log_inner = tk.Frame(log_canvas, bg=CARD)
        log_canvas.create_window((0, 0), window=self.log_inner, anchor="nw")
        self.log_inner.bind("<Configure>", lambda e: log_canvas.configure(scrollregion=log_canvas.bbox("all")))
        self.log_canvas = log_canvas

    def _on_wheel(self, event) -> None:
        self.roster_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def _set_filter(self, key: str) -> None:
        self.filter_mode.set(key)
        self._refresh_filter_styles()
        self._invalidate_roster()

    def _refresh_filter_styles(self) -> None:
        active = self.filter_mode.get()
        for k, btn in self.filter_btns.items():
            btn.configure(bg=ACCENT if k == active else CARD_ALT, fg="#ffffff" if k == active else MUTED)

    def _set_mode(self, mode: str) -> None:
        if self.client and self.client.connected and not self.client.allowed_mode(mode):
            self.status_var.set(f"{mode.title()} wins are disabled by this seed's settings.")
            return
        self.win_mode.set(mode)
        self._refresh_mode_styles()

    def _refresh_mode_styles(self) -> None:
        mode = self.win_mode.get()
        for key, btn in (("ranked", self.ranked_btn), ("casual", self.casual_btn)):
            btn.configure(bg=ACCENT if key == mode else CARD_ALT, fg="#ffffff" if key == mode else MUTED)

    def _invalidate_roster(self) -> None:
        self._last_roster_snapshot = None

    def _connect(self) -> None:
        server = self.server_var.get().strip()
        slot = self.slot_var.get().strip()
        password = self.password_var.get()
        default_save = app_dir() / (f"brawlhalla_save_{slot}.json" if slot else "brawlhalla_save.json")
        save_path = Path(self.save_var.get().strip() or str(default_save))

        if not server or not slot:
            messagebox.showwarning("Missing Info", "Enter both a room/server address and your slot name.")
            return

        self._save_config()
        self.connected_once = False
        self.status_var.set(f"Connecting to {server} as {slot}...")

        self.loop = asyncio.new_event_loop()
        self.client = BrawlhallaAPClient(server, slot, password, save_path)

        def worker() -> None:
            asyncio.set_event_loop(self.loop)
            try:
                self.loop.run_until_complete(self.client.run())
            except Exception as exc:
                self.root.after(0, lambda err=exc: self.status_var.set(f"Connection error: {err}"))

        self.worker_thread = threading.Thread(target=worker, daemon=True)
        self.worker_thread.start()

    def _sync(self) -> None:
        if self.client and self.loop and self.client.connected:
            asyncio.run_coroutine_threadsafe(self.client.send_json([{"cmd": "Sync"}]), self.loop)
            self.status_var.set("Requested inventory sync from Archipelago.")
        else:
            self.status_var.set("Connect to a room first.")

    def _log_win(self) -> None:
        if not self.client or not self.loop or not self.client.connected:
            self.status_var.set("Not connected to Archipelago.")
            return
        if not self.selected_legend:
            self.status_var.set("Pick a Legend from the list first.")
            return
        legend = self.selected_legend
        mode = self.win_mode.get()
        if not self.client.allowed_mode(mode):
            self.status_var.set(f"{mode.title()} wins are disabled by this seed.")
            return
        if legend not in self.client.unlocked:
            self.status_var.set(f"{legend} is locked.")
            return
        asyncio.run_coroutine_threadsafe(self.client.record_win(legend, mode), self.loop)
        self.status_var.set(f"Recorded {mode} win with {legend}.")
        self._invalidate_roster()

    def _draw_progress(self, done: int, total: int) -> None:
        w = max(self.bar_canvas.winfo_width(), 1)
        self.bar_canvas.delete("all")
        ratio = min(1.0, done / total) if total > 0 else 0.0
        if ratio > 0:
            self.bar_canvas.create_rectangle(0, 0, int(w * ratio), 7, fill=SUCCESS if ratio >= 1.0 else ACCENT, outline="")

    def _filtered_legends(self) -> List[str]:
        if not self.client:
            return []
        q = self.search_var.get().strip().casefold()
        filt = self.filter_mode.get()
        checked = set(self.client.state.checked_locations)
        unlocked = self.client.unlocked
        out = []
        for name in self.client.legends:
            if q and q not in name.casefold():
                continue
            is_unlocked = name in unlocked
            is_won = self.client.location_ids.get(name) in checked
            if filt == "unlocked" and not is_unlocked:
                continue
            if filt == "to_win" and (not is_unlocked or is_won):
                continue
            if filt == "won" and not is_won:
                continue
            out.append(name)
        return out

    def _render_roster(self, names: List[str]) -> None:
        for w in self.row_widgets:
            w.destroy()
        self.row_widgets.clear()

        if not self.client or not self.client.legends:
            lbl = tk.Label(
                self.roster_inner, text="Connect to load your Legend pool.",
                fg=MUTED, bg=CARD, font=(FONT, 9), pady=24
            )
            lbl.pack(fill="x")
            self.row_widgets.append(lbl)
            return

        checked = set(self.client.state.checked_locations)
        unlocked = self.client.unlocked

        for name in names:
            is_unlocked = name in unlocked
            is_won = self.client.location_ids.get(name) in checked
            is_sel = name == self.selected_legend

            bg = CARD_HOVER if is_sel else CARD_ALT
            border = BORDER_ACTIVE if is_sel else BORDER

            row = tk.Frame(self.roster_inner, bg=bg, cursor="hand2", highlightbackground=border, highlightthickness=1)
            row.pack(fill="x", pady=3)

            icon = "✓" if is_won else ("●" if is_unlocked else "🔒")
            icon_fg = SUCCESS if is_won else (ACCENT if is_unlocked else DIM)

            l_icon = tk.Label(row, text=icon, fg=icon_fg, bg=bg, font=(FONT, 10, "bold"), width=3)
            l_icon.pack(side="left", pady=7)

            l_name = tk.Label(row, text=name, fg=TEXT if is_unlocked else MUTED, bg=bg, font=(FONT, 10, "bold" if is_sel else "normal"), anchor="w")
            l_name.pack(side="left", fill="x", expand=True, pady=7)

            badge = "WON" if is_won else ("UNLOCKED" if is_unlocked else "LOCKED")
            badge_fg = SUCCESS if is_won else (ACCENT if is_unlocked else DIM)
            l_badge = tk.Label(row, text=badge, fg=badge_fg, bg=bg, font=(FONT, 8, "bold"), padx=10)
            l_badge.pack(side="right", pady=7)

            for widget in (row, l_icon, l_name, l_badge):
                widget.bind("<Button-1>", lambda e, n=name: self._select_legend(n))
                widget.bind("<Double-Button-1>", lambda e, n=name: self._quick_win(n))

            self.row_widgets.append(row)

    def _select_legend(self, name: str) -> None:
        self.selected_legend = name
        self.selected_label.configure(text=name, fg=TEXT)
        self._invalidate_roster()

    def _quick_win(self, name: str) -> None:
        self._select_legend(name)
        self._log_win()

    def _render_logs(self) -> None:
        if not self.client:
            return
        logs = self.client.state.match_log
        if len(logs) == self._last_log_len:
            return
        self._last_log_len = len(logs)

        for w in self.log_widgets:
            w.destroy()
        self.log_widgets.clear()

        for entry in reversed(logs[-25:]):
            line = f"✓ {entry.get('legend', '?')}  ·  {entry.get('mode', '').title()}"
            lbl = tk.Label(
                self.log_inner, text=line, fg=TEXT, bg=CARD_ALT,
                font=(FONT, 8), anchor="w", padx=8, pady=5
            )
            lbl.pack(fill="x", pady=2)
            self.log_widgets.append(lbl)

    def _tick(self) -> None:
        if self.client:
            connected = self.client.connected
            self.status_dot.itemconfigure(self.dot_oval, fill=SUCCESS if connected else WARNING)

            if connected:
                done = self.client.checked_count()
                goal = self.client.goal_count
                unlocked = len(self.client.unlocked)
                self.conn_label.configure(text=f"Connected as {self.client.slot}", fg=SUCCESS)
                self.count_label.configure(text=f"{done} / {len(self.client.legends)} won  •  {unlocked} unlocked")
                self.goal_badge.configure(
                    text="VALHALLA CHAMPION" if self.client.state.goal_sent else f"Goal: {done} / {goal}",
                    fg=SUCCESS if self.client.state.goal_sent else TEXT
                )
                self._draw_progress(done, max(goal, 1))

                if self.client.win_mode == 1 and self.win_mode.get() != "ranked":
                    self.win_mode.set("ranked")
                    self._refresh_mode_styles()
                elif self.client.win_mode == 2 and self.win_mode.get() != "casual":
                    self.win_mode.set("casual")
                    self._refresh_mode_styles()

                if not self.connected_once:
                    self.connected_once = True
                    self.status_var.set(f"Authenticated as {self.client.slot}. Double-click a Legend to log a win.")
            else:
                self.conn_label.configure(text="Connecting / Offline", fg=WARNING)

            snap = (
                connected,
                tuple(sorted(self.client.unlocked)),
                tuple(self.client.state.checked_locations),
                self.selected_legend,
                self.filter_mode.get(),
                self.search_var.get(),
            )
            if snap != self._last_roster_snapshot:
                self._last_roster_snapshot = snap
                self._render_roster(self._filtered_legends())

            self._render_logs()

        self.root.after(200, self._tick)

    def _on_close(self) -> None:
        self._stop_replay_watch()
        self._save_config()
        self.root.destroy()

    def _toggle_replay_watch(self) -> None:
        self._save_config()
        if self.auto_watch_var.get():
            self._start_replay_watch()
        else:
            self._stop_replay_watch()
            self.status_var.set("Replay auto-watch paused.")

    def _restart_replay_watch(self) -> None:
        self._save_config()
        self._seen_replays.clear()
        if self.auto_watch_var.get():
            self._start_replay_watch()
            self.status_var.set("Replay watcher restarted with updated folder.")

    def _stop_replay_watch(self) -> None:
        self._watch_stop.set()
        self._watch_thread = None

    def _start_replay_watch(self) -> None:
        self._stop_replay_watch()
        replay_dir = Path(self.replay_dir_var.get().strip() or str(DEFAULT_REPLAY_DIR))
        if not replay_dir.exists():
            self.status_var.set(f"Replay folder not found: {replay_dir}")
            return
        self._seen_replays = {p.name for p in replay_dir.glob("*.replay")}
        stop_event = threading.Event()
        self._watch_stop = stop_event

        def loop_watch() -> None:
            while not stop_event.is_set():
                try:
                    current = {p.name for p in replay_dir.glob("*.replay")}
                    new_files = sorted(current - self._seen_replays)
                    self._seen_replays = current
                    for name in new_files:
                        self.root.after(0, lambda fn=name: self._on_new_replay(fn))
                except Exception as exc:
                    self.root.after(0, lambda err=exc: self.status_var.set(f"Replay watch error: {err}"))
                stop_event.wait(2.5)

        t = threading.Thread(target=loop_watch, daemon=True)
        self._watch_thread = t
        t.start()
        self.status_var.set(f"Watching {replay_dir} for new .replay files.")

    def _on_new_replay(self, filename: str) -> None:
        if not self.client or not self.loop or not self.client.connected:
            self.status_var.set(f"Replay detected ({filename}), but client is offline.")
            return

        candidate = self.selected_legend
        checked = set(self.client.state.checked_locations)
        if not candidate or candidate not in self.client.unlocked or self.client.location_ids.get(candidate) in checked:
            # Fallback to first unlocked Legend not yet checked
            for legend in self.client.legends:
                if legend in self.client.unlocked and self.client.location_ids.get(legend) not in checked:
                    candidate = legend
                    break

        if not candidate:
            self.status_var.set(f"Replay detected ({filename}); no unchecked unlocked Legend.")
            return

        self._select_legend(candidate)
        mode = self.win_mode.get()
        if not self.client.allowed_mode(mode):
            self.status_var.set(f"Replay {filename} armed for {candidate} ({mode} blocked by YAML).")
            return

        if self.auto_send_var.get():
            asyncio.run_coroutine_threadsafe(self.client.record_win(candidate, mode), self.loop)
            self.status_var.set(f"Auto-sent {mode} win for {candidate} ({filename}).")
            self._invalidate_roster()
        else:
            self._pending_replay_legend = candidate
            self.status_var.set(f"Replay {filename} detected — click Send Victory Check for {candidate}.")



def main() -> None:
    root = tk.Tk()
    BrawlhallaDesktopApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
