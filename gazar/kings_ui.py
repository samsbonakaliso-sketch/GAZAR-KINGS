from __future__ import annotations

import math
import tkinter as tk
from tkinter import ttk
from typing import Any, Mapping, Sequence

BG = "#070A12"
SECONDARY = "#0D1422"
PANEL = "#111B2B"
BORDER = "#26364D"
ACCENT = "#168BFF"
GOLD = "#D8AD45"
GREEN = "#20C997"
RED = "#F05252"
AMBER = "#F0B44D"
TEXT = "#F4F7FC"
MUTED = "#94A3B8"
FONT = "Segoe UI"
MONO = "Consolas"

LIGHT_BACKGROUNDS = {
    "#f8fafc": SECONDARY,
    "#ffffff": PANEL,
    "#f1f5f9": SECONDARY,
    "#e0f2fe": "#10233A",
    "#fef2f2": "#2A1620",
    "#fef9c3": "#2A2410",
}
DARK_BACKGROUNDS = {
    "#1e293b": BG,
    "#334155": BORDER,
}
DARK_TEXT = {
    "#1e293b": TEXT,
    "#334155": MUTED,
    "#64748b": MUTED,
    "#0369a1": ACCENT,
    "#059669": GREEN,
    "#dc2626": RED,
    "#ef4444": RED,
    "#f59e0b": AMBER,
    "#2563eb": ACCENT,
    "#0284c7": ACCENT,
    "#4f46e5": ACCENT,
    "#0f766e": ACCENT,
    "#7c3aed": GOLD,
}
ACCENT_BACKGROUNDS = {
    "#2563eb": ACCENT,
    "#0284c7": ACCENT,
    "#4f46e5": ACCENT,
    "#0f766e": ACCENT,
    "#7c3aed": GOLD,
    "#059669": GREEN,
    "#f59e0b": AMBER,
    "#dc2626": RED,
    "#ef4444": RED,
    "#64748b": BORDER,
}


def configure_styles() -> None:
    style = ttk.Style()
    style.theme_use("clam")
    style.configure("TNotebook", background=BG, borderwidth=0)
    style.configure(
        "TNotebook.Tab",
        background=PANEL,
        foreground=MUTED,
        padding=(10, 6),
        font=(FONT, 9, "bold"),
        borderwidth=0,
    )
    style.map(
        "TNotebook.Tab",
        background=[("selected", ACCENT)],
        foreground=[("selected", TEXT)],
    )
    style.configure(
        "Treeview",
        background=PANEL,
        fieldbackground=PANEL,
        foreground=TEXT,
        bordercolor=BORDER,
        rowheight=22,
        font=(FONT, 9),
    )
    style.configure(
        "Treeview.Heading",
        background=SECONDARY,
        foreground=GOLD,
        font=(FONT, 9, "bold"),
        borderwidth=1,
    )
    style.map("Treeview", background=[("selected", ACCENT)], foreground=[("selected", TEXT)])
    style.configure("TCombobox", fieldbackground=PANEL, background=PANEL, foreground=TEXT, arrowcolor=ACCENT)
    style.configure("Vertical.TScrollbar", background=PANEL, troughcolor=BG, arrowcolor=ACCENT)
    style.configure("Horizontal.TScrollbar", background=PANEL, troughcolor=BG, arrowcolor=ACCENT)
    style.configure("Kings.TFrame", background=PANEL)
    style.configure("Kings.TButton", background=ACCENT, foreground=TEXT, font=(FONT, 9, "bold"), borderwidth=0, padding=(10, 5))
    style.map("Kings.TButton", background=[("active", GOLD)])
    style.configure("Gold.TButton", background=GOLD, foreground=BG, font=(FONT, 9, "bold"), borderwidth=0, padding=(10, 5))
    style.map("Gold.TButton", background=[("active", AMBER)])
    style.configure("Danger.TButton", background=RED, foreground=TEXT, font=(FONT, 9, "bold"), borderwidth=0, padding=(10, 5))
    style.map("Danger.TButton", background=[("active", AMBER)])
    style.configure("Kings.TCheckbutton", background=PANEL, foreground=TEXT, font=(FONT, 9))


def _mapped_color(value: Any, mapping: dict[str, str]) -> str | None:
    if not isinstance(value, str):
        return None
    return mapping.get(value)


def apply_theme(widget: tk.Misc) -> None:
    try:
        children = list(widget.winfo_children())
    except tk.TclError:
        return
    for child in children:
        apply_theme(child)
    try:
        options = set(widget.keys())
    except tk.TclError:
        return
    for option in ("bg", "background", "activebackground", "disabledbackground", "selectbackground"):
        if option not in options:
            continue
        try:
            current = widget.cget(option)
        except tk.TclError:
            continue
        replacement = _mapped_color(current, ACCENT_BACKGROUNDS)
        if replacement is None:
            replacement = _mapped_color(current, LIGHT_BACKGROUNDS)
        if replacement is None:
            replacement = _mapped_color(current, DARK_BACKGROUNDS)
        if replacement is not None:
            try:
                widget.config(**{option: replacement})
            except tk.TclError:
                pass
    if "fg" in options or "foreground" in options:
        key = "fg" if "fg" in options else "foreground"
        try:
            current = widget.cget(key)
        except tk.TclError:
            current = None
        replacement = _mapped_color(current, DARK_TEXT)
        if replacement is not None:
            try:
                widget.config(**{key: replacement})
            except tk.TclError:
                pass
    if "insertbackground" in options:
        try:
            widget.config(insertbackground=TEXT)
        except tk.TclError:
            pass
    if isinstance(widget, tk.Text):
        try:
            widget.config(selectbackground=ACCENT, selectforeground=TEXT)
        except tk.TclError:
            pass


def panel(parent: tk.Misc, *, title: str | None = None, padx: int = 10, pady: int = 10) -> tk.Frame:
    frame = tk.Frame(parent, bg=PANEL, highlightbackground=BORDER, highlightthickness=1, padx=padx, pady=pady)
    if title:
        heading = tk.Label(frame, text=title, font=(FONT, 10, "bold"), fg=GOLD, bg=PANEL, anchor="w")
        heading.pack(fill=tk.X, pady=(0, 8))
    return frame


def metric_card(parent: tk.Misc, title: str, value: str, subtext: str) -> dict[str, Any]:
    frame = tk.Frame(parent, bg=PANEL, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=9)
    frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=4)
    title_label = tk.Label(frame, text=title, font=(FONT, 8, "bold"), fg=MUTED, bg=PANEL, anchor="w")
    title_label.pack(fill=tk.X)
    value_label = tk.Label(frame, text=value, font=(FONT, 16, "bold"), fg=TEXT, bg=PANEL, anchor="w")
    value_label.pack(fill=tk.X, pady=(3, 1))
    sub_label = tk.Label(frame, text=subtext, font=(FONT, 8), fg=ACCENT, bg=PANEL, anchor="w")
    sub_label.pack(fill=tk.X)
    return {"title": title_label, "val": value_label, "sub": sub_label, "frame": frame}


def action_button(parent: tk.Misc, text: str, command: Any, *, kind: str = "blue", width: int | None = None) -> tk.Button:
    colors = {
        "blue": (ACCENT, TEXT),
        "gold": (GOLD, BG),
        "green": (GREEN, BG),
        "amber": (AMBER, BG),
        "danger": (RED, TEXT),
        "muted": (BORDER, TEXT),
    }
    bg, fg = colors.get(kind, colors["blue"])
    button = tk.Button(
        parent,
        text=text,
        command=command,
        bg=bg,
        fg=fg,
        activebackground=GOLD,
        activeforeground=BG if kind != "danger" else TEXT,
        font=(FONT, 9, "bold"),
        relief="flat",
        bd=0,
        padx=10,
        pady=5,
        width=width,
        cursor="hand2",
    )
    return button


def scrollable_frame(parent: tk.Misc) -> tuple[tk.Frame, tk.Canvas]:
    canvas = tk.Canvas(parent, bg=BG, highlightthickness=0)
    scrollbar = ttk.Scrollbar(parent, orient=tk.VERTICAL, command=canvas.yview)
    canvas.configure(yscrollcommand=scrollbar.set)
    scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
    canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    inner = tk.Frame(canvas, bg=BG)
    window = canvas.create_window((0, 0), window=inner, anchor="nw")

    def _configure_canvas(event: tk.Event) -> None:
        canvas.itemconfig(window, width=event.width)

    def _configure_inner(_event: tk.Event) -> None:
        canvas.configure(scrollregion=canvas.bbox("all"))

    def _wheel(event: tk.Event) -> None:
        canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    canvas.bind("<Configure>", _configure_canvas)
    inner.bind("<Configure>", _configure_inner)
    canvas.bind_all("<MouseWheel>", _wheel)
    return inner, canvas


class KingsLogo(tk.Canvas):
    def __init__(self, parent: tk.Misc, *, size: int = 58) -> None:
        super().__init__(parent, width=size, height=size, bg=BG, highlightthickness=0)
        self._size = size
        self.bind("<Configure>", lambda _event: self.draw())

    def draw(self) -> None:
        self.delete("all")
        s = max(self.winfo_width(), self._size)
        cx = s / 2
        cy = s / 2
        self.create_oval(cx - s * 0.34, cy - s * 0.20, cx + s * 0.34, cy + s * 0.36, outline=ACCENT, width=2)
        self.create_oval(cx - s * 0.16, cy - s * 0.02, cx + s * 0.16, cy + s * 0.25, fill=SECONDARY, outline=GOLD, width=2)
        for offset in (-0.24, 0.0, 0.24):
            x = cx + s * offset
            self.create_line(x, cy + s * 0.20, x + s * 0.12, cy + s * 0.34, fill=ACCENT, width=2)
            self.create_line(x, cy + s * 0.20, x - s * 0.12, cy + s * 0.34, fill=ACCENT, width=2)
        self.create_polygon(
            cx - s * 0.28, cy - s * 0.22,
            cx - s * 0.16, cy - s * 0.38,
            cx, cy - s * 0.24,
            cx + s * 0.16, cy - s * 0.38,
            cx + s * 0.28, cy - s * 0.22,
            cx, cy - s * 0.10,
            fill=GOLD,
            outline=AMBER,
        )
        self.create_text(cx, cy + s * 0.10, text="G", font=(FONT, int(s * 0.22), "bold"), fill=TEXT)


def _candle_value(candle: Any, key: str, default: float = 0.0) -> float:
    if isinstance(candle, Mapping):
        value = candle.get(key, default)
    else:
        value = getattr(candle, key, default)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _candle_time(candle: Any) -> int:
    if isinstance(candle, Mapping):
        value = candle.get("time", 0)
    else:
        value = getattr(candle, "time", 0)
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


class CandleChart(tk.Canvas):
    def __init__(self, parent: tk.Misc, *, height: int = 320) -> None:
        super().__init__(parent, bg=BG, highlightthickness=0, height=height)
        self.candles: list[Any] = []
        self.last_price: float | None = None
        self.message = "WAITING FOR DATA"
        self.bind("<Configure>", lambda _event: self.draw())

    def set_candles(self, candles: Sequence[Any], last_price: float | None = None) -> None:
        self.candles = list(candles)[-160:]
        self.last_price = last_price
        self.message = "" if self.candles else "WAITING FOR DATA"
        self.draw()

    def clear(self, message: str = "WAITING FOR DATA") -> None:
        self.candles = []
        self.last_price = None
        self.message = message
        self.draw()

    def draw(self) -> None:
        self.delete("all")
        width = max(self.winfo_width(), 320)
        height = max(self.winfo_height(), 180)
        if not self.candles:
            self.create_text(width / 2, height / 2, text=self.message, font=(FONT, 11, "bold"), fill=MUTED)
            return
        highs = [_candle_value(c, "high") for c in self.candles]
        lows = [_candle_value(c, "low") for c in self.candles]
        upper = max(highs)
        lower = min(lows)
        if not math.isfinite(upper) or not math.isfinite(lower) or upper <= lower:
            self.create_text(width / 2, height / 2, text="DATA UNAVAILABLE", font=(FONT, 11, "bold"), fill=MUTED)
            return
        padding = (upper - lower) * 0.08
        upper += padding
        lower -= padding
        price_height = int(height * 0.78)
        volume_top = price_height + 6
        left = 8
        right = width - 72
        chart_width = max(right - left, 10)

        for index in range(5):
            y = 10 + (price_height - 20) * index / 4
            price = upper - (upper - lower) * (y - 10) / max(price_height - 20, 1)
            self.create_line(left, y, right, y, fill=BORDER, dash=(2, 4))
            self.create_text(width - 66, y, text=f"{price:,.2f}", anchor="w", font=(MONO, 8), fill=MUTED)

        counts = max(_candle_value(c, "volume") for c in self.candles)
        step = chart_width / len(self.candles)
        body_width = max(2, min(9, step * 0.62))
        for index, candle in enumerate(self.candles):
            open_price = _candle_value(candle, "open")
            close_price = _candle_value(candle, "close")
            high = _candle_value(candle, "high")
            low = _candle_value(candle, "low")
            volume = _candle_value(candle, "volume")
            x = left + step * (index + 0.5)
            y_high = 10 + (upper - high) / (upper - lower) * (price_height - 20)
            y_low = 10 + (upper - low) / (upper - lower) * (price_height - 20)
            y_open = 10 + (upper - open_price) / (upper - lower) * (price_height - 20)
            y_close = 10 + (upper - close_price) / (upper - lower) * (price_height - 20)
            color = GREEN if close_price >= open_price else RED
            self.create_line(x, y_high, x, y_low, fill=color, width=1)
            top = min(y_open, y_close)
            bottom = max(y_open, y_close)
            self.create_rectangle(x - body_width / 2, top, x + body_width / 2, max(bottom, top + 1), fill=color, outline=color)
            if counts > 0:
                volume_height = (volume / counts) * max(height - volume_top - 20, 1)
                self.create_rectangle(
                    x - body_width / 2,
                    height - 14 - volume_height,
                    x + body_width / 2,
                    height - 14,
                    fill=color,
                    outline="",
                )

        label_count = 5
        for index in range(label_count):
            position = int(len(self.candles) * index / max(label_count - 1, 1))
            timestamp = _candle_time(self.candles[position])
            if timestamp <= 0:
                label = "--:--"
            else:
                from datetime import datetime, timezone
                label = datetime.fromtimestamp(timestamp, timezone.utc).strftime("%m-%d %H:%M")
            x = left + step * (position + 0.5)
            self.create_text(x, height - 10, text=label, font=(MONO, 7), fill=MUTED, anchor="center")

        price = self.last_price if self.last_price is not None else self.candles[-1] and _candle_value(self.candles[-1], "close")
        if price and lower <= price <= upper:
            y = 10 + (upper - price) / (upper - lower) * (price_height - 20)
            self.create_line(left, y, right, y, fill=ACCENT, dash=(5, 3), width=1)
            self.create_rectangle(right + 2, y - 9, width - 2, y + 9, fill=ACCENT, outline=ACCENT)
            self.create_text(width - 68, y, text=f"{price:,.2f}", font=(MONO, 8, "bold"), fill=BG, anchor="w")
