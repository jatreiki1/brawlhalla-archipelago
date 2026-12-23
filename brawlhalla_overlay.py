"""Dark-mode always-on-top Tkinter overlay for the Brawlhalla Archipelago companion client.

Place this file next to `brawlhalla_client.py` and run:
    py .rawlhalla_overlay.py --server wss://archipelago.gg:PORT --slot YourSlot
"""

import argparse
import asyncio
import os
import threading
import tkinter as tk
from pathlib import Path
from typing import List, Optional

from brawlhalla_client import BrawlhallaAPClient

# Dark blue & black palette
BG = "#06090f"
SURFACE = "#0d1320"
SURFACE_ALT = "#131c2e"
BORDER = "#1e2a40"
TEXT = "#f1f5f9"
MUTED = "#8fa3bf"
ACCENT = "#3b82f6"
ACCENT_HOVER = "#2563eb"
SUCCESS = "#22c55e"
WARNING = "#f59e0b"
DANGER = "#ef4444"

FONT_FAMILY = "Segoe UI"


class BrawlhallaOverlay:
    def __init__(self, root: tk.Tk, server: str, slot: str, password: str, save_path: Path):
        self.root = root
        self.server = server
        self.slot = slot
        self.password = password
        self.save_path = save_path

        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.client: Optional[BrawlhallaAPClient] = None
        self.client_thread: Optional[threading.Thread] = None

        self.selected_legend: Optional[str] = None
        self.filter_mode = tk.StringVar(value="to_win")  # all | unlocked | to_win | won
        self.win_mode_var = tk.StringVar(value="ranked")
        self.search_var = tk.StringVar(value="")
        self.pinned_var = tk.BooleanVar(value=True)
        self.alpha_var = tk.DoubleVar(value=0.94)
        self.status_msg = tk.StringVar(value="Connecting...")
        self.row_widgets: List[tk.Widget] = []
        self._last_snapshot = None

        self._configure_window()
        self._build_ui()
        self._start_client()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(250, self._refresh)

    def _configure_window(self) -> None:
        self.root.title("Brawlhalla AP")
        self.root.geometry("310x520+40+80")
        self.root.minsize(270, 380)
        self.root.configure(bg=BG)
        self.root.wm_attributes("-topmost", True)
        self.root.wm_attributes("-alpha", self.alpha_var.get())

    def _build_ui(self) -> None:
        # Header card
        header = tk.Frame(self.root, bg=SURFACE, highlightbackground=BORDER, highlightthickness=1)
        header.pack(fill="x", padx=10, pady=(10, 6))

        top_row = tk.Frame(header, bg=SURFACE)
        top_row.pack(fill="x", padx=10, pady=(8, 2))

        self.dot = tk.Canvas(top_row, width=10, height=10, bg=SURFACE, highlightthickness=0)
        self.dot.pack(side="left", pady=2)
        self.dot_id = self.dot.create_oval(1, 1, 9, 9, fill=WARNING, outline="")

        tk.Label(
            top_row, text=f"Brawlhalla AP", fg=TEXT, bg=SURFACE,
            font=(FONT_FAMILY, 10, "bold")
        ).pack(side="left", padx=(6, 0))

        self.slot_label = tk.Label(
            top_row, text=self.slot, fg=MUTED, bg=SURFACE,
            font=(FONT_FAMILY, 8)
        )
        self.slot_label.pack(side="right")

        self.progress_label = tk.Label(
            header, text="Checks: 0 / 0   •   Unlocked: 0",
            fg=MUTED, bg=SURFACE, font=(FONT_FAMILY, 8), anchor="w"
        )
        self.progress_label.pack(fill="x", padx=10, pady=(0, 4))

        self.progress_bar = tk.Canvas(header, height=6, bg=SURFACE_ALT, highlightthickness=0)
        self.progress_bar.pack(fill="x", padx=10, pady=(0, 9))

        # Search + filter pills
        controls = tk.Frame(self.root, bg=BG)
        controls.pack(fill="x", padx=10, pady=(0, 6))

        search_wrap = tk.Frame(controls, bg=SURFACE, highlightbackground=BORDER, highlightthickness=1)
        search_wrap.pack(fill="x", pady=(0, 6))

        tk.Label(search_wrap, text="⌕", fg=MUTED, bg=SURFACE, font=(FONT_FAMILY, 9)).pack(side="left", padx=(8, 2))
        self.search_entry = tk.Entry(
            search_wrap, textvariable=self.search_var, bg=SURFACE, fg=TEXT,
            insertbackground=TEXT, relief="flat", font=(FONT_FAMILY, 9)
        )
        self.search_entry.pack(side="left", fill="x", expand=True, padx=(2, 8), pady=5)
        self.search_var.trace_add("write", lambda *_: self._force_redraw())

        pills = tk.Frame(controls, bg=BG)
        pills.pack(fill="x")
        self.pill_buttons = {}
        for key, label in (("to_win", "To Win"), ("unlocked", "Unlocked"), ("won", "Won"), ("all", "All")):
            btn = tk.Button(
                pills, text=label, relief="flat", bd=0, cursor="hand2",
                font=(FONT_FAMILY, 8, "bold"), padx=8, pady=4,
                command=lambda k=key: self._set_filter(k)
            )
            btn.pack(side="left", expand=True, fill="x", padx=(0 if key == "to_win" else 3, 0))
            self.pill_buttons[key] = btn
        self._update_pill_styles()

        # Scrollable Legend list
        list_outer = tk.Frame(self.root, bg=SURFACE, highlightbackground=BORDER, highlightthickness=1)
        list_outer.pack(fill="both", expand=True, padx=10, pady=(0, 6))

        self.canvas = tk.Canvas(list_outer, bg=SURFACE, highlightthickness=0)
        self.scrollbar = tk.Scrollbar(list_outer, orient="vertical", command=self.canvas.yview, width=8)
        self.list_frame = tk.Frame(self.canvas, bg=SURFACE)

        self.list_window = self.canvas.create_window((0, 0), window=self.list_frame, anchor="nw")
        self.canvas.configure(yscrollcommand=self.scrollbar.set)

        self.canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar.pack(side="right", fill="y")

        self.list_frame.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.list_window, width=e.width))
        self.canvas.bind_all("<MouseWheel>", self._on_mousewheel)

        # Action panel
        footer = tk.Frame(self.root, bg=SURFACE, highlightbackground=BORDER, highlightthickness=1)
        footer.pack(fill="x", padx=10, pady=(0, 10))

        mode_row = tk.Frame(footer, bg=SURFACE)
        mode_row.pack(fill="x", padx=10, pady=(8, 6))

        self.ranked_btn = tk.Button(
            mode_row, text="Ranked", relief="flat", bd=0, cursor="hand2",
            font=(FONT_FAMILY, 8, "bold"), pady=4,
            command=lambda: self._set_mode("ranked")
        )
        self.casual_btn = tk.Button(
            mode_row, text="Casual", relief="flat", bd=0, cursor="hand2",
            font=(FONT_FAMILY, 8, "bold"), pady=4,
            command=lambda: self._set_mode("casual")
        )
        self.ranked_btn.pack(side="left", expand=True, fill="x", padx=(0, 3))
        self.casual_btn.pack(side="left", expand=True, fill="x", padx=(3, 0))
        self._update_mode_styles()

        btn_row = tk.Frame(footer, bg=SURFACE)
        btn_row.pack(fill="x", padx=10, pady=(0, 6))

        self.log_btn = tk.Button(
            btn_row, text="Log Win", bg=ACCENT, fg="#ffffff",
            activebackground=ACCENT_HOVER, activeforeground="#ffffff",
            relief="flat", bd=0, cursor="hand2",
            font=(FONT_FAMILY, 9, "bold"), pady=6, command=self._log_selected_win
        )
        self.log_btn.pack(side="left", expand=True, fill="x", padx=(0, 4))

        self.sync_btn = tk.Button(
            btn_row, text="Sync", bg=SURFACE_ALT, fg=TEXT,
            activebackground=BORDER, activeforeground=TEXT,
            relief="flat", bd=0, cursor="hand2",
            font=(FONT_FAMILY, 9), padx=12, pady=6, command=self._sync
        )
        self.sync_btn.pack(side="left")

        # Utility strip (Pin + Opacity + Feedback)
        util_row = tk.Frame(footer, bg=SURFACE)
        util_row.pack(fill="x", padx=10, pady=(0, 8))

        pin_cb = tk.Checkbutton(
            util_row, text="Pin", variable=self.pinned_var, command=self._toggle_pin,
            bg=SURFACE, fg=MUTED, selectcolor=SURFACE_ALT,
            activebackground=SURFACE, activeforeground=TEXT,
            font=(FONT_FAMILY, 8)
        )
        pin_cb.pack(side="left")

        scale = tk.Scale(
            util_row, from_=0.55, to=1.0, resolution=0.05, orient="horizontal",
            variable=self.alpha_var, command=lambda v: self.root.wm_attributes("-alpha", float(v)),
            bg=SURFACE, fg=MUTED, troughcolor=SURFACE_ALT, highlightthickness=0,
            showvalue=False, length=70, bd=0
        )
        scale.pack(side="right")

        self.toast = tk.Label(
            util_row, textvariable=self.status_msg, fg=MUTED, bg=SURFACE,
            font=(FONT_FAMILY, 7), anchor="w"
        )
        self.toast.pack(side="left", fill="x", expand=True, padx=6)

    def _on_mousewheel(self, event) -> None:
        self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def _set_filter(self, key: str) -> None:
        self.filter_mode.set(key)
        self._update_pill_styles()
        self._force_redraw()

    def _update_pill_styles(self) -> None:
        active = self.filter_mode.get()
        for key, btn in self.pill_buttons.items():
            if key == active:
                btn.configure(bg=ACCENT, fg="#ffffff")
            else:
                btn.configure(bg=SURFACE, fg=MUTED)

    def _set_mode(self, mode: str) -> None:
        if self.client and self.client.connected and not self.client.allowed_mode(mode):
            self.status_msg.set(f"{mode.title()} disabled by YAML")
            return
        self.win_mode_var.set(mode)
        self._update_mode_styles()

    def _update_mode_styles(self) -> None:
        mode = self.win_mode_var.get()
        for name, btn in (("ranked", self.ranked_btn), ("casual", self.casual_btn)):
            if name == mode:
                btn.configure(bg=ACCENT, fg="#ffffff")
            else:
                btn.configure(bg=SURFACE_ALT, fg=MUTED)

    def _toggle_pin(self) -> None:
        self.root.wm_attributes("-topmost", self.pinned_var.get())

    def _start_client(self) -> None:
        self.loop = asyncio.new_event_loop()
        self.client = BrawlhallaAPClient(self.server, self.slot, self.password, self.save_path)

        def runner() -> None:
            asyncio.set_event_loop(self.loop)
            try:
                self.loop.run_until_complete(self.client.run())
            except Exception as exc:
                self.root.after(0, lambda: self.status_msg.set(f"Error: {exc}"))

        self.client_thread = threading.Thread(target=runner, daemon=True)
        self.client_thread.start()

    def _log_selected_win(self) -> None:
        if not self.client or not self.loop or not self.client.connected:
            self.status_msg.set("Not connected")
            return
        if not self.selected_legend:
            self.status_msg.set("Select a Legend first")
            return
        legend = self.selected_legend
        mode = self.win_mode_var.get()
        if not self.client.allowed_mode(mode):
            self.status_msg.set(f"{mode.title()} disabled")
            return
        if legend not in self.client.unlocked:
            self.status_msg.set(f"{legend} is locked")
            return
        asyncio.run_coroutine_threadsafe(self.client.record_win(legend, mode), self.loop)
        self.status_msg.set(f"Logged {legend} ({mode})")
        self._force_redraw()

    def _sync(self) -> None:
        if self.client and self.loop and self.client.connected:
            asyncio.run_coroutine_threadsafe(self.client.send_json([{"cmd": "Sync"}]), self.loop)
            self.status_msg.set("Sync requested")
        else:
            self.status_msg.set("Not connected")

    def _force_redraw(self) -> None:
        self._last_snapshot = None

    def _draw_progress(self, done: int, total: int) -> None:
        w = max(self.progress_bar.winfo_width(), 1)
        self.progress_bar.delete("all")
        ratio = min(1.0, done / total) if total > 0 else 0.0
        fill_color = SUCCESS if ratio >= 1.0 else ACCENT
        if ratio > 0:
            self.progress_bar.create_rectangle(0, 0, int(w * ratio), 6, fill=fill_color, outline="")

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

    def _render_list(self, names: List[str]) -> None:
        for w in self.row_widgets:
            w.destroy()
        self.row_widgets.clear()

        if not self.client:
            return
        checked = set(self.client.state.checked_locations)
        unlocked = self.client.unlocked

        if not names:
            lbl = tk.Label(
                self.list_frame, text="No Legends match this filter",
                fg=MUTED, bg=SURFACE, font=(FONT_FAMILY, 8), pady=18
            )
            lbl.pack(fill="x")
            self.row_widgets.append(lbl)
            return

        for name in names:
            is_unlocked = name in unlocked
            is_won = self.client.location_ids.get(name) in checked
            is_sel = name == self.selected_legend

            row_bg = SURFACE_ALT if is_sel else SURFACE
            border = ACCENT if is_sel else BG

            row = tk.Frame(
                self.list_frame, bg=row_bg, cursor="hand2",
                highlightbackground=border, highlightthickness=1
            )
            row.pack(fill="x", padx=4, pady=2)

            badge_text = "✓" if is_won else ("●" if is_unlocked else "🔒")
            badge_color = SUCCESS if is_won else (ACCENT if is_unlocked else MUTED)
            name_color = TEXT if is_unlocked else MUTED

            b_lbl = tk.Label(row, text=badge_text, fg=badge_color, bg=row_bg, font=(FONT_FAMILY, 9, "bold"), width=2)
            b_lbl.pack(side="left", padx=(6, 2), pady=5)

            n_lbl = tk.Label(row, text=name, fg=name_color, bg=row_bg, font=(FONT_FAMILY, 9), anchor="w")
            n_lbl.pack(side="left", fill="x", expand=True, pady=5)

            tag_text = "WIN" if is_won else ("READY" if is_unlocked else "LOCKED")
            tag_color = SUCCESS if is_won else (ACCENT if is_unlocked else "#475569")
            t_lbl = tk.Label(row, text=tag_text, fg=tag_color, bg=row_bg, font=(FONT_FAMILY, 7, "bold"))
            t_lbl.pack(side="right", padx=(4, 8), pady=5)

            for widget in (row, b_lbl, n_lbl, t_lbl):
                widget.bind("<Button-1>", lambda e, n=name: self._select(n))
                widget.bind("<Double-Button-1>", lambda e, n=name: self._quick_log(n))

            self.row_widgets.append(row)

    def _select(self, name: str) -> None:
        self.selected_legend = name
        self._force_redraw()

    def _quick_log(self, name: str) -> None:
        self.selected_legend = name
        self._log_selected_win()

    def _refresh(self) -> None:
        if self.client:
            connected = self.client.connected
            self.dot.itemconfigure(self.dot_id, fill=SUCCESS if connected else WARNING)

            if connected:
                done = self.client.checked_count()
                goal = self.client.goal_count
                unlocked_count = len(self.client.unlocked)
                self.progress_label.configure(
                    text=f"Checks: {done} / {goal}   •   Unlocked: {unlocked_count}"
                )
                self._draw_progress(done, goal)

                # Auto-switch mode if YAML restricts it
                if self.client.win_mode == 1 and self.win_mode_var.get() != "ranked":
                    self.win_mode_var.set("ranked")
                    self._update_mode_styles()
                elif self.client.win_mode == 2 and self.win_mode_var.get() != "casual":
                    self.win_mode_var.set("casual")
                    self._update_mode_styles()

                snapshot = (
                    connected,
                    tuple(sorted(self.client.unlocked)),
                    tuple(self.client.state.checked_locations),
                    self.selected_legend,
                    self.filter_mode.get(),
                    self.search_var.get(),
                    done,
                    goal,
                )
                if snapshot != self._last_snapshot:
                    self._last_snapshot = snapshot
                    self._render_list(self._filtered_legends())

                if self.status_msg.get() == "Connecting...":
                    self.status_msg.set("Connected")

        self.root.after(250, self._refresh)

    def _on_close(self) -> None:
        self.root.destroy()


def main() -> None:
    parser = argparse.ArgumentParser(description="Brawlhalla Archipelago dark-mode overlay")
    parser.add_argument("--server", default=os.environ.get("AP_SERVER", "ws://localhost:38281"))
    parser.add_argument("--slot", default=os.environ.get("AP_SLOT", "Player1"))
    parser.add_argument("--password", default=os.environ.get("AP_PASSWORD", ""))
    parser.add_argument("--save", default="brawlhalla_save.json")
    args = parser.parse_args()

    root = tk.Tk()
    BrawlhallaOverlay(root, args.server, args.slot, args.password, Path(args.save))
    root.mainloop()


if __name__ == "__main__":
    main()
