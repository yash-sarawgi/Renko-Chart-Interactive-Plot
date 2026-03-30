#!/usr/bin/env python3
"""
Renko Chart Pro  v3
═══════════════════════════════════════════════════════════════════════
• Custom RenkoEngine — accurate TradingView-compatible Renko
• Dynamic brick size  — ATR | Fixed | % of PREV DAY close (per-day)
• Shadow Brick        — shows in-progress forming brick (TV-style)
• Brick Replay Mode   — watch bricks form one bar at a time
• Interactive chart   — scroll-zoom, right-drag pan, crosshair, OHLC hover
• Export CSV          — brick_open_ts, brick_close_ts, OHLCV + meta
═══════════════════════════════════════════════════════════════════════

Install:
    pip install customtkinter matplotlib yfinance pandas numpy
Optional Alpaca:
    pip install alpaca-trade-api
"""

import subprocess, sys, math

def _ensure(pkg, import_as=None):
    try:
        __import__(import_as or pkg)
    except ImportError:
        print(f"Installing {pkg}…")
        subprocess.check_call([sys.executable, "-m", "pip", "install", pkg,
                               "--break-system-packages", "-q"])

for _p, _i in [("customtkinter",None),("matplotlib",None),
               ("yfinance",None),("pandas",None),("numpy",None)]:
    _ensure(_p, _i)

import tkinter as tk
from tkinter import filedialog, messagebox
import customtkinter as ctk
import matplotlib
matplotlib.use("TkAgg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle, FancyBboxPatch
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
import matplotlib.ticker as mticker
import matplotlib.patheffects as pe
import pandas as pd
import numpy as np
import yfinance as yf
from datetime import datetime, timedelta
import threading, warnings
warnings.filterwarnings("ignore")

# ── Palette ────────────────────────────────────────────────────────────────────
TV = dict(
    bg      = "#131722",
    panel   = "#1e222d",
    border  = "#2a2e39",
    text    = "#b2b5be",
    text2   = "#787b86",
    up      = "#26a69a",
    dn      = "#ef5350",
    up_dim  = "#1a5c55",   # shadow up
    dn_dim  = "#7a2220",   # shadow dn
    wick    = "#636b7a",
    accent  = "#2962ff",
    grid    = "#1c2030",
    xhair   = "#758396",
    shadow_edge_up = "#26a69a",
    shadow_edge_dn = "#ef5350",
)
TF_MAP = {"1 Min":"1m","5 Min":"5m","15 Min":"15m","1 Hour":"1h","1 Day":"1d"}

# ══════════════════════════════════════════════════════════════════════════════
# CORE ENGINE
# ══════════════════════════════════════════════════════════════════════════════

class RenkoEngine:
    """
    Stateful TradingView-accurate Renko engine.

    Key properties matching TV 'Traditional' Renko:
    • Anchor = floor(first_price / brick_size) * brick_size
    • Each completed brick height = exactly brick_size
    • Wicks extend to actual high/low seen while forming each brick
    • Shadow brick = in-progress (incomplete) brick with live H/L tracking
    • Dynamic brick size: call set_brick_size() at any point (e.g. per day)
    """

    def __init__(self):
        self.reset()

    def reset(self):
        self.bricks: list[dict] = []
        self._level: float | None  = None   # top/bottom of last completed brick
        self._bs: float | None     = None   # current brick size
        self._form_ts              = None   # open timestamp of forming brick
        self._form_h: float | None = None   # max price seen in forming brick
        self._form_l: float | None = None   # min price seen in forming brick
        self._last_p: float | None = None
        self._last_ts              = None

    def set_brick_size(self, size: float):
        if size <= 0 or not math.isfinite(size):
            raise ValueError(f"brick_size must be finite > 0, got {size}")
        self._bs = float(size)

    def feed(self, ts, price: float) -> list[dict]:
        """
        Feed one price tick.
        Returns list of newly completed brick dicts (may be empty).
        """
        price = float(price)
        self._last_p  = price
        self._last_ts = ts

        if self._bs is None:
            raise RuntimeError("Set brick_size before feeding prices.")

        # ── First tick: anchor at brick boundary ──────────────────────────────
        if self._level is None:
            self._level  = math.floor(price / self._bs) * self._bs
            self._form_ts = ts
            self._form_h  = price
            self._form_l  = price
            return []

        # ── Track H/L of forming brick ────────────────────────────────────────
        self._form_h = max(self._form_h, price)
        self._form_l = min(self._form_l, price)

        new_bricks: list[dict] = []

        # ── Complete UP bricks ────────────────────────────────────────────────
        while self._level is not None and price >= self._level + self._bs:
            top = round(self._level + self._bs, 10)
            b = {
                "open_ts"    : self._form_ts,
                "close_ts"   : ts,
                "open"       : self._level,
                "close"      : top,
                "high"       : max(self._form_h, top),
                "low"        : min(self._form_l, self._level),
                "direction"  : 1,
                "is_reversal": 0,
                "brick_size" : self._bs,
            }
            new_bricks.append(b)
            self._level   = top
            self._form_ts = ts
            self._form_h  = price
            self._form_l  = price

        # ── Complete DOWN bricks ──────────────────────────────────────────────
        while self._level is not None and price <= self._level - self._bs:
            bot = round(self._level - self._bs, 10)
            b = {
                "open_ts"    : self._form_ts,
                "close_ts"   : ts,
                "open"       : self._level,
                "close"      : bot,
                "high"       : max(self._form_h, self._level),
                "low"        : min(self._form_l, bot),
                "direction"  : -1,
                "is_reversal": 0,
                "brick_size" : self._bs,
            }
            new_bricks.append(b)
            self._level   = bot
            self._form_ts = ts
            self._form_h  = price
            self._form_l  = price

        self.bricks.extend(new_bricks)
        return new_bricks

    def shadow(self) -> dict | None:
        """
        Returns the current in-progress (shadow / forming) brick.
        This is what TradingView shows as the 'ghost' brick being built.
        """
        if self._level is None or self._last_p is None or self._bs is None:
            return None
        p  = self._last_p
        bs = self._bs
        up_prog = (p - self._level) / bs        # positive = heading up
        dn_prog = (self._level - p) / bs        # positive = heading down

        if up_prog >= dn_prog:
            return {
                "open"      : self._level,
                "close"     : p,
                "high"      : max(self._form_h, p),
                "low"       : min(self._form_l, self._level),
                "direction" : 1,
                "progress"  : min(up_prog, 0.999),
                "next_level": self._level + bs,
            }
        else:
            return {
                "open"      : self._level,
                "close"     : p,
                "high"      : max(self._form_h, self._level),
                "low"       : min(self._form_l, p),
                "direction" : -1,
                "progress"  : min(dn_prog, 0.999),
                "next_level": self._level - bs,
            }

    def to_dataframe(self) -> pd.DataFrame:
        if not self.bricks:
            return pd.DataFrame()
        df = pd.DataFrame(self.bricks)
        df.set_index("close_ts", inplace=True)
        df.index.name = "datetime"
        return df


# ══════════════════════════════════════════════════════════════════════════════
# TICK BUILDER + BRICK RUNNER
# ══════════════════════════════════════════════════════════════════════════════

def normalise_cols(df: pd.DataFrame) -> pd.DataFrame:
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [c[0] for c in df.columns]
    rn = {}
    for c in df.columns:
        cl = c.lower()
        if   cl == "open":                  rn[c] = "Open"
        elif cl == "high":                  rn[c] = "High"
        elif cl == "low":                   rn[c] = "Low"
        elif cl in ("close","adj close"):   rn[c] = "Close"
        elif cl == "volume":                rn[c] = "Volume"
    return df.rename(columns=rn)

def strip_tz(df: pd.DataFrame) -> pd.DataFrame:
    if hasattr(df.index, "tz") and df.index.tz is not None:
        df.index = df.index.tz_localize(None)
    return df

def compute_atr(df: pd.DataFrame, period: int = 14) -> float:
    if len(df) < period + 1:
        raise ValueError(f"Need ≥ {period+1} bars for ATR({period}), got {len(df)}.")
    h  = df["High"].values.astype(float)
    l  = df["Low"].values.astype(float)
    c  = df["Close"].values.astype(float)
    pc = np.roll(c, 1); pc[0] = c[0]
    tr = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))
    atr = np.full(len(tr), np.nan)
    atr[period - 1] = tr[:period].mean()
    for i in range(period, len(tr)):
        atr[i] = (atr[i - 1] * (period - 1) + tr[i]) / period
    val = float(atr[~np.isnan(atr)][-1])
    if val <= 0 or not math.isfinite(val):
        raise ValueError(f"ATR({period}) = {val:.4g}. Extend date range.")
    return val

def bar_to_ticks(row: pd.Series, ts: pd.Timestamp) -> list[tuple]:
    """
    Expand one OHLCV bar to 4 price ticks using TradingView's sequence:
      Bullish → O, L, H, C
      Bearish → O, H, L, C
    Returns list of (ts, price) with 500µs offsets.
    """
    o, h, l, c = (float(row["Open"]), float(row["High"]),
                  float(row["Low"]),  float(row["Close"]))
    seq = [o, l, h, c] if c >= o else [o, h, l, c]
    return [(ts + pd.Timedelta(microseconds=i * 500), p) for i, p in enumerate(seq)]

def build_tick_sequence(df: pd.DataFrame) -> list[tuple]:
    """Convert full OHLCV DataFrame to ordered (ts, price) tick list."""
    df = strip_tz(df.copy())
    ticks = []
    for ts, row in df.iterrows():
        ticks.extend(bar_to_ticks(row, ts))
    return ticks

def run_engine_full(df_ohlcv: pd.DataFrame,
                    brick_method: str, params: dict) -> tuple["RenkoEngine", float, list]:
    """
    Run full Renko build. Returns (engine, final_brick_size, tick_seq).
    Handles ATR, FIXED, and dynamic PCT-per-day methods.
    """
    df = strip_tz(df_ohlcv.copy())
    eng = RenkoEngine()

    if brick_method == "ATR":
        period = params["period"]
        mult   = params["mult"]
        bs     = round(compute_atr(df, period) * mult, 10)
        eng.set_brick_size(bs)
        ticks = build_tick_sequence(df)
        for ts, price in ticks:
            eng.feed(ts, price)
        return eng, bs, ticks

    elif brick_method == "FIXED":
        bs = float(params["fixed"])
        eng.set_brick_size(bs)
        ticks = build_tick_sequence(df)
        for ts, price in ticks:
            eng.feed(ts, price)
        return eng, bs, ticks

    elif brick_method == "PCT":
        # ── Dynamic brick size per trading day ────────────────────────────────
        # Rule: at the START of each day,
        #       brick_size = previous trading day's LAST close * (pct / 100)
        # This means day-1 uses day-0's close, day-2 uses day-1's close, etc.
        pct = float(params["pct"]) / 100.0
        df["_date"] = df.index.normalize()  # date-only for grouping
        trading_days = list(dict.fromkeys(df["_date"]))  # ordered unique dates

        all_ticks = []
        prev_close = None
        final_bs   = None

        for day in trading_days:
            day_df = df[df["_date"] == day].drop(columns=["_date"])
            if day_df.empty:
                continue

            if prev_close is not None:
                # Use prev day's close to set today's brick size
                bs = round(float(prev_close) * pct, 10)
                if bs <= 0 or not math.isfinite(bs):
                    bs = round(float(day_df["Close"].iloc[0]) * pct, 10)
            else:
                # First day: use first bar's open as approximation
                bs = round(float(day_df["Close"].iloc[0]) * pct, 10)

            if bs <= 0 or not math.isfinite(bs):
                raise ValueError(f"Computed brick size {bs} for day {day} is invalid.")

            eng.set_brick_size(bs)
            final_bs = bs

            day_ticks = build_tick_sequence(day_df)
            for ts, price in day_ticks:
                eng.feed(ts, price)
            all_ticks.extend(day_ticks)

            # Store last close of this day for the next iteration
            prev_close = float(day_df["Close"].iloc[-1])

        df.drop(columns=["_date"], inplace=True, errors="ignore")
        return eng, final_bs or 0.0, all_ticks

    else:
        raise ValueError(f"Unknown brick method: {brick_method}")


# ══════════════════════════════════════════════════════════════════════════════
# CHART RENDERER
# ══════════════════════════════════════════════════════════════════════════════

def draw_brick(ax, x_idx: int, row: dict | pd.Series,
               alpha: float = 0.92, shadow: bool = False,
               shadow_progress: float = 0.0):
    """
    Draw one Renko brick at position x_idx.
    Shadow bricks are drawn with dashed border + reduced alpha.
    Returns the Rectangle patch added.
    """
    is_up   = int(row.get("direction", 1 if row["close"] >= row["open"] else -1)) > 0
    col     = TV["up"] if is_up else TV["dn"]
    ec      = TV["shadow_edge_up"] if is_up else TV["shadow_edge_dn"]
    y_bot   = min(float(row["open"]), float(row["close"]))
    y_top   = max(float(row["open"]), float(row["close"]))
    body_h  = y_top - y_bot

    if shadow:
        # Shadow brick: semi-transparent, dashed border, shows progress
        facecolor = TV["up_dim"] if is_up else TV["dn_dim"]
        rect = Rectangle(
            (x_idx - 0.40, y_bot), 0.80, max(body_h, 1e-9),
            linewidth=1.0, edgecolor=ec, linestyle="--",
            facecolor=facecolor, zorder=4, alpha=0.70,
        )
        ax.add_patch(rect)

        # Progress bar inside shadow (thin bright line showing how far to next brick)
        bs = row.get("brick_size", body_h) or body_h
        target = float(row.get("next_level", y_top if is_up else y_bot))
        prog_y = y_bot + shadow_progress * bs if is_up else y_top - shadow_progress * bs

        ax.plot([x_idx - 0.40, x_idx + 0.40],
                [prog_y, prog_y],
                color=col, lw=1.2, zorder=5, alpha=0.85)

        # Dashed level line at target brick boundary
        ax.axhline(target, color=col, lw=0.5, ls=":", alpha=0.35, zorder=3)

        # Wicks for shadow
        h_val = float(row.get("high", y_top))
        l_val = float(row.get("low",  y_bot))
        if h_val > y_top + 1e-9:
            ax.plot([x_idx, x_idx], [y_top, h_val],
                    color=TV["wick"], lw=0.8, zorder=3, alpha=0.6)
        if l_val < y_bot - 1e-9:
            ax.plot([x_idx, x_idx], [l_val, y_bot],
                    color=TV["wick"], lw=0.8, zorder=3, alpha=0.6)
        return rect

    else:
        # Normal completed brick
        rect = Rectangle(
            (x_idx - 0.42, y_bot), 0.84, max(body_h, 1e-9),
            linewidth=0.5, edgecolor=col,
            facecolor=col, zorder=2, alpha=alpha,
        )
        ax.add_patch(rect)

        # Wicks
        h_val = float(row.get("high", y_top))
        l_val = float(row.get("low",  y_bot))
        if h_val > y_top + 1e-9:
            ax.plot([x_idx, x_idx], [y_top, h_val],
                    color=TV["wick"], lw=0.9, zorder=1)
        if l_val < y_bot - 1e-9:
            ax.plot([x_idx, x_idx], [l_val, y_bot],
                    color=TV["wick"], lw=0.9, zorder=1)
        return rect


def render_full_chart(ax, bricks: list[dict], shadow: dict | None,
                      brick_size: float, symbol: str, brick_info: str,
                      view_start: int = 0, view_end: int | None = None):
    """
    Full chart render from scratch.
    bricks    : list of completed brick dicts
    shadow    : dict from engine.shadow() or None
    view_start/end : slice for zoom
    Returns brick_meta list for hover picking.
    """
    ax.clear()
    ax.set_facecolor(TV["bg"])
    ax.get_figure().patch.set_facecolor(TV["bg"])

    n = len(bricks)
    if n == 0:
        ax.text(0.5, 0.5, "No bricks — try a smaller brick size",
                ha="center", va="center", color=TV["text"], fontsize=12,
                transform=ax.transAxes)
        return []

    # Determine visible range
    v_start = max(0, view_start)
    v_end   = n if view_end is None else min(n, view_end)
    visible = bricks[v_start:v_end]
    offset  = v_start

    brick_meta = []  # (plot_x, brick_dict) for hover

    for i, b in enumerate(visible):
        x = offset + i
        draw_brick(ax, i, b)     # always plot at 0-based position
        brick_meta.append((i, b))

    # Shadow brick at position len(visible)
    shadow_x = len(visible)
    if shadow:
        shadow["brick_size"] = brick_size
        draw_brick(ax, shadow_x, shadow, shadow=True,
                   shadow_progress=shadow.get("progress", 0.0))

    # ── Axes ──────────────────────────────────────────────────────────────────
    x_max = shadow_x + 2 if shadow else len(visible) + 1
    ax.set_xlim(-1, x_max)

    all_lows  = [float(b["low"])  for b in visible]
    all_highs = [float(b["high"]) for b in visible]
    if shadow:
        all_lows.append(float(shadow.get("low",  shadow["close"])))
        all_highs.append(float(shadow.get("high", shadow["open"])))

    if all_lows and all_highs:
        pad = brick_size * 2.5
        ax.set_ylim(min(all_lows) - pad, max(all_highs) + pad)

    # ── X-axis datetime labels ─────────────────────────────────────────────────
    nv   = len(visible)
    step = max(1, nv // 14)
    xticks, xlbls = [], []
    for xi in range(0, nv, step):
        xticks.append(xi)
        ts = visible[xi].get("close_ts") or visible[xi].get("open_ts")
        try:
            fmt = "%b %d\n%H:%M" if ts.hour != 0 else "%b %d\n'%y"
            xlbls.append(ts.strftime(fmt))
        except Exception:
            xlbls.append(str(ts)[:10])
    ax.set_xticks(xticks)
    ax.set_xticklabels(xlbls, fontsize=7, color=TV["text2"])

    # ── Y-axis (right) ────────────────────────────────────────────────────────
    ax.yaxis.tick_right()
    ax.yaxis.set_label_position("right")
    ax.yaxis.set_major_formatter(mticker.FormatStrFormatter("%.5g"))
    ax.tick_params(axis="y", colors=TV["text2"], labelsize=8)
    ax.tick_params(axis="x", colors=TV["text2"])

    # Grid
    ax.grid(True, color=TV["grid"], lw=0.5, zorder=0)
    for sp in ax.spines.values():
        sp.set_edgecolor(TV["border"])

    # ── Last price badge ───────────────────────────────────────────────────────
    last    = visible[-1]
    last_p  = float(shadow["close"] if shadow else last["close"])
    lcol    = TV["up"] if (shadow["direction"] if shadow else last["direction"]) > 0 else TV["dn"]
    ax.axhline(last_p, color=lcol, lw=0.6, ls="--", alpha=0.45, zorder=0)
    ax.annotate(
        f" {last_p:.5g} ",
        xy=(len(visible) - 0.4 + (1 if shadow else 0), last_p),
        fontsize=8, color="white", fontweight="bold", va="center",
        annotation_clip=False,
        bbox=dict(boxstyle="square,pad=0.25", fc=lcol, ec="none"),
    )

    # ── Title ─────────────────────────────────────────────────────────────────
    up_n = sum(1 for b in bricks if int(b.get("direction", 1)) > 0)
    dn_n = n - up_n
    ax.set_title(
        f"  {symbol}   |   Brick {brick_size:.5g}  ({brick_info})   |   "
        f"{n} bricks  ▲{up_n}  ▼{dn_n}"
        + ("   ◈ Shadow" if shadow else ""),
        color=TV["text"], fontsize=9, loc="left", pad=8,
        fontfamily="monospace",
    )

    return brick_meta


# ══════════════════════════════════════════════════════════════════════════════
# MAIN APPLICATION
# ══════════════════════════════════════════════════════════════════════════════

class RenkoApp(ctk.CTk):

    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        self.title("Renko Chart Pro  v3  |  Shadow + Replay")
        self.geometry("1560x900")
        self.minsize(1100, 660)
        self.configure(fg_color="#0b0d18")
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        # ── App state ──────────────────────────────────────────────────────────
        self.df_ohlcv   : pd.DataFrame | None = None
        self.bricks     : list[dict]          = []
        self.tick_seq   : list[tuple]         = []  # (ts, price) full sequence
        self._engine    : RenkoEngine | None  = None
        self.brick_size : float               = 1.0
        self.brick_info : str                 = ""
        self.symbol     : str                 = ""

        self._brick_meta = []  # (x, brick_dict) for hover
        self._fetch_thread = None
        self._refresh_job  = None

        # ── Crosshair state ────────────────────────────────────────────────────
        self._xhair_v = None
        self._xhair_h = None
        self._pan_active = False
        self._pan_x0     = None
        self._pan_xlim0  = None

        # ── Replay state ───────────────────────────────────────────────────────
        self._replay_active  = False
        self._replay_paused  = False
        self._replay_engine  : RenkoEngine | None = None
        self._replay_tick_i  = 0          # current tick index in self.tick_seq
        self._replay_job     = None
        self._replay_bar_i   = 0          # OHLCV bar index for replay
        self._replay_bars    : list       = []  # pre-grouped: [(bar_ts, ticks)]

        self._build_layout()

    # ════════════════════════════════════════════════════════ LAYOUT ══════════

    def _build_layout(self):
        self.sidebar = ctk.CTkScrollableFrame(
            self, width=296, corner_radius=0,
            fg_color="#0e1120",
            scrollbar_button_color="#1e222d",
            scrollbar_button_hover_color="#2a2e39",
        )
        self.sidebar.pack(side="left", fill="y", padx=(2, 0), pady=2)

        self.chart_outer = ctk.CTkFrame(
            self, corner_radius=6, fg_color=TV["bg"],
            border_width=1, border_color=TV["border"])
        self.chart_outer.pack(side="right", fill="both", expand=True, padx=2, pady=2)

        self._build_controls()
        self._build_chart_area()

    # ════════════════════════════════════════════════════════ CONTROLS ════════

    def _sec(self, lbl):
        ctk.CTkFrame(self.sidebar, height=1, fg_color="#1e222d").pack(
            fill="x", padx=6, pady=(14, 0))
        ctk.CTkLabel(self.sidebar, text=lbl,
                     font=ctk.CTkFont("Courier", 10, "bold"),
                     text_color=TV["accent"]).pack(anchor="w", padx=10, pady=(3, 4))

    def _lbl(self, txt, parent=None):
        p  = parent or self.sidebar
        px = 8 if parent else 10
        ctk.CTkLabel(p, text=txt, font=ctk.CTkFont(size=9),
                     text_color="#6878a0").pack(anchor="w", padx=px)

    def _ent(self, default="", placeholder="", parent=None, pw=False):
        p  = parent or self.sidebar
        px = 8 if parent else 10
        e = ctk.CTkEntry(p, placeholder_text=placeholder,
                         fg_color="#0d1022", border_color="#252d45",
                         text_color="#d1d4dc", show="*" if pw else "")
        e.pack(fill="x", padx=px, pady=(1, 5))
        if default:
            e.insert(0, default)
        return e

    def _sub(self):
        return ctk.CTkFrame(self.sidebar, fg_color="#090c1c", corner_radius=6,
                            border_width=1, border_color="#252d45")

    def _build_controls(self):
        s = self.sidebar

        # ── Data Source ───────────────────────────────────────────────────────
        self._sec("⚙  DATA SOURCE")
        self.src_var = ctk.StringVar(value="yFinance")
        r = ctk.CTkFrame(s, fg_color="transparent")
        r.pack(fill="x", padx=10, pady=(0, 4))
        for v in ("yFinance", "Alpaca"):
            ctk.CTkRadioButton(r, text=v, variable=self.src_var, value=v,
                               command=self._toggle_alpaca,
                               fg_color=TV["accent"]).pack(side="left", padx=10)

        self.alp_frame = self._sub()
        for lbl, attr, ph in [("API Key ID","alp_key","APCA-API-KEY-ID"),
                               ("Secret Key","alp_sec","APCA-SECRET-KEY")]:
            self._lbl(lbl, self.alp_frame)
            setattr(self, attr, ctk.CTkEntry(
                self.alp_frame, placeholder_text=ph, show="*",
                fg_color="#0d1022", border_color="#252d45", text_color="#d1d4dc"))
            getattr(self, attr).pack(fill="x", padx=8, pady=(0, 4))
        self.alp_paper = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(self.alp_frame, text="Paper trading",
                        variable=self.alp_paper, fg_color=TV["accent"]
                        ).pack(anchor="w", padx=8, pady=(0, 8))

        # ── Symbol ────────────────────────────────────────────────────────────
        self._sec("📈  SYMBOL")
        self._lbl("Ticker  (AAPL / BTC-USD / RELIANCE.NS)")
        self.sym_e = self._ent("AAPL")

        # ── Date Range ────────────────────────────────────────────────────────
        self._sec("📅  DATE RANGE")
        dr = ctk.CTkFrame(s, fg_color="transparent")
        dr.pack(fill="x", padx=10, pady=(0, 6))
        dr.columnconfigure((0, 1), weight=1)
        now = datetime.now()
        for col, lbl, attr, dd in [(0,"Start","start_e",365),(1,"End","end_e",0)]:
            f = ctk.CTkFrame(dr, fg_color="transparent")
            f.grid(row=0, column=col, sticky="ew",
                   padx=(0, 3) if col == 0 else (3, 0))
            ctk.CTkLabel(f, text=lbl, font=ctk.CTkFont(size=10),
                         text_color="#6878a0").pack(anchor="w")
            e = ctk.CTkEntry(f, fg_color="#0d1022", border_color="#252d45",
                              text_color="#d1d4dc")
            e.insert(0, (now - timedelta(days=dd)).strftime("%Y-%m-%d"))
            e.pack(fill="x")
            setattr(self, attr, e)

        # ── Timeframe ─────────────────────────────────────────────────────────
        self._sec("🕐  TIMEFRAME")
        self.tf_var = ctk.StringVar(value="1 Day")
        ctk.CTkOptionMenu(s, variable=self.tf_var, values=list(TF_MAP.keys()),
                          fg_color="#0d1022", button_color=TV["accent"],
                          button_hover_color="#1a50c8", text_color="#d1d4dc",
                          command=self._on_tf_change
                          ).pack(fill="x", padx=10, pady=(0, 2))
        self.tf_note = ctk.CTkLabel(s, text="", font=ctk.CTkFont(size=9),
                                     text_color="#505870", wraplength=262)
        self.tf_note.pack(anchor="w", padx=10)
        self._on_tf_change("1 Day")

        # ── Brick Size ────────────────────────────────────────────────────────
        self._sec("🧱  BRICK SIZE")
        self.bm_var = ctk.StringVar(value="ATR")
        for lbl, val in [("ATR  (Wilder ATR)", "ATR"),
                          ("% of Prev Day Close  (per-day dynamic)", "PCT"),
                          ("Fixed Price", "FIXED")]:
            ctk.CTkRadioButton(s, text=lbl, variable=self.bm_var, value=val,
                               command=self._show_brick_panel,
                               fg_color=TV["accent"]).pack(anchor="w", padx=14, pady=3)

        # ATR sub-panel
        self.atr_panel = self._sub()
        self._lbl("ATR Period", self.atr_panel)
        self.atr_period_e = self._ent("14", parent=self.atr_panel)
        self._lbl("Multiplier  (brick = ATR × mult)", self.atr_panel)
        self.atr_mult_e   = self._ent("1.0", parent=self.atr_panel)

        # PCT sub-panel
        self.pct_panel = self._sub()
        ctk.CTkLabel(self.pct_panel,
                     text="Brick size recalculated at START of\n"
                          "each trading day:\n"
                          "  brick = prev_day_close × (X / 100)\n\n"
                          "e.g.  1.0 = 1%  of prev close\n"
                          "       0.5 = 0.5%  (finer bricks)",
                     font=ctk.CTkFont("Courier", 9), text_color="#6878a0",
                     justify="left").pack(anchor="w", padx=8, pady=(8, 2))
        self._lbl("X  (percentage, e.g. 1.0 for 1%)", self.pct_panel)
        self.pct_e = self._ent("1.0", parent=self.pct_panel)

        # Fixed sub-panel
        self.fixed_panel = self._sub()
        self._lbl("Brick Size  (price units)", self.fixed_panel)
        self.fixed_e = self._ent(placeholder="e.g.  1.0  or  0.50",
                                  parent=self.fixed_panel)

        self._show_brick_panel()

        # ── Renko Mode ────────────────────────────────────────────────────────
        self._sec("📊  RENKO MODE")
        self.mode_var = ctk.StringVar(value="wicks")
        mr = ctk.CTkFrame(s, fg_color="transparent")
        mr.pack(fill="x", padx=12, pady=(0, 2))
        for m in ("wicks", "normal"):
            ctk.CTkRadioButton(mr, text=m, variable=self.mode_var, value=m,
                               fg_color=TV["accent"]).pack(side="left", padx=8)
        ctk.CTkLabel(s, text="'wicks' = TradingView default (recommended)",
                     font=ctk.CTkFont(size=9), text_color="#505870",
                     ).pack(anchor="w", padx=14)

        # ── Actions ───────────────────────────────────────────────────────────
        self._sec("▶  ACTIONS")
        self.fetch_btn = ctk.CTkButton(
            s, text="  Fetch & Plot →", height=40,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color=TV["accent"], hover_color="#1a50c8",
            command=self._on_fetch)
        self.fetch_btn.pack(fill="x", padx=10, pady=(0, 4))

        self.export_btn = ctk.CTkButton(
            s, text="  Export CSV ↓", height=34,
            font=ctk.CTkFont(size=12),
            fg_color="#1b4a20", hover_color="#2e7d32",
            state="disabled", command=self._on_export)
        self.export_btn.pack(fill="x", padx=10, pady=(0, 4))

        self.refresh_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(s, text="Auto Refresh (30 s)",
                        variable=self.refresh_var,
                        command=self._toggle_auto_refresh,
                        fg_color=TV["accent"]).pack(anchor="w", padx=14, pady=(2,8))

        # ── Replay Controls ───────────────────────────────────────────────────
        self._sec("⏯  BRICK REPLAY")
        replay_box = ctk.CTkFrame(s, fg_color="#090c1c", corner_radius=6,
                                   border_width=1, border_color="#252d45")
        replay_box.pack(fill="x", padx=10, pady=(0, 4))

        ctk.CTkLabel(replay_box,
                     text="Watch bricks form bar-by-bar with\nlive shadow brick (like TradingView)",
                     font=ctk.CTkFont(size=9), text_color="#6878a0",
                     justify="left").pack(anchor="w", padx=8, pady=(6, 4))

        # Speed
        speed_row = ctk.CTkFrame(replay_box, fg_color="transparent")
        speed_row.pack(fill="x", padx=8, pady=(0, 4))
        ctk.CTkLabel(speed_row, text="Speed:", font=ctk.CTkFont(size=10),
                     text_color="#8898b0").pack(side="left")
        self.speed_var = ctk.StringVar(value="5×")
        ctk.CTkOptionMenu(speed_row, variable=self.speed_var,
                          values=["0.5×","1×","2×","5×","10×","25×","50×"],
                          width=80, fg_color="#0d1022",
                          button_color=TV["accent"],
                          button_hover_color="#1a50c8",
                          text_color="#d1d4dc").pack(side="left", padx=8)

        btn_row = ctk.CTkFrame(replay_box, fg_color="transparent")
        btn_row.pack(fill="x", padx=8, pady=(0, 6))
        self.replay_play_btn = ctk.CTkButton(
            btn_row, text="▶ Play", width=70, height=30,
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color="#1b4a20", hover_color="#2e7d32",
            command=self._replay_play)
        self.replay_play_btn.pack(side="left", padx=(0, 4))
        self.replay_pause_btn = ctk.CTkButton(
            btn_row, text="⏸", width=40, height=30,
            fg_color="#3a3a10", hover_color="#5a5a18",
            state="disabled", command=self._replay_pause)
        self.replay_pause_btn.pack(side="left", padx=(0, 4))
        self.replay_stop_btn = ctk.CTkButton(
            btn_row, text="⏹", width=40, height=30,
            fg_color="#4a1010", hover_color="#6a1818",
            state="disabled", command=self._replay_stop)
        self.replay_stop_btn.pack(side="left", padx=(0, 4))

        self.replay_progress_lbl = ctk.CTkLabel(
            replay_box, text="Bar 0 / 0",
            font=ctk.CTkFont("Courier", 9), text_color="#4a5870")
        self.replay_progress_lbl.pack(anchor="w", padx=8, pady=(0, 6))

        # Progress bar
        self.replay_pbar = ctk.CTkProgressBar(replay_box, height=4,
                                               progress_color=TV["accent"])
        self.replay_pbar.pack(fill="x", padx=8, pady=(0, 8))
        self.replay_pbar.set(0)

        # ── Status ────────────────────────────────────────────────────────────
        self._sec("ℹ  STATUS")
        self.status_lbl = ctk.CTkLabel(
            s, text="Ready", wraplength=265, justify="left",
            font=ctk.CTkFont("Courier", 10), text_color="#9098b0")
        self.status_lbl.pack(anchor="w", padx=10, pady=(0, 4))
        self.info_lbl = ctk.CTkLabel(
            s, text="", wraplength=265, justify="left",
            font=ctk.CTkFont("Courier", 9), text_color="#4a5870")
        self.info_lbl.pack(anchor="w", padx=10, pady=(0, 14))

    # ── Panel / toggle helpers ─────────────────────────────────────────────────

    def _show_brick_panel(self):
        for p in (self.atr_panel, self.pct_panel, self.fixed_panel):
            p.pack_forget()
        {"ATR":   self.atr_panel,
         "PCT":   self.pct_panel,
         "FIXED": self.fixed_panel}[self.bm_var.get()].pack(
            fill="x", padx=10, pady=(2, 4))

    def _toggle_alpaca(self):
        if self.src_var.get() == "Alpaca":
            self.alp_frame.pack(fill="x", padx=10, pady=(0, 4))
        else:
            self.alp_frame.pack_forget()

    def _on_tf_change(self, val):
        tf = TF_MAP.get(val, "1d")
        deltas = {"1m":5,"5m":59,"15m":59,"1h":728,"1d":730}
        notes  = {"1m":"⚠ yFinance: max ~7 days for 1m",
                  "5m":"⚠ yFinance: max ~60 days for 5m",
                  "15m":"⚠ yFinance: max ~60 days for 15m",
                  "1h":"","1d":""}
        self.start_e.delete(0,"end")
        self.start_e.insert(0,(datetime.now()-timedelta(
            days=deltas.get(tf,365))).strftime("%Y-%m-%d"))
        self.tf_note.configure(text=notes.get(tf,""))

    # ════════════════════════════════════════════════════════ CHART ═══════════

    def _build_chart_area(self):
        # Hover info bar
        self.hover_bar = ctk.CTkLabel(
            self.chart_outer,
            text="  Hover for OHLC info  |  Scroll to zoom  |  Right-drag to pan",
            font=ctk.CTkFont("Courier", 9), text_color="#3a4560", anchor="w")
        self.hover_bar.pack(side="top", fill="x", padx=4, pady=(2, 0))

        # Toolbar strip
        tb = ctk.CTkFrame(self.chart_outer, fg_color="#0e1120", height=36)
        tb.pack(side="bottom", fill="x")

        plt.style.use("dark_background")
        self.fig, self.ax = plt.subplots(figsize=(11, 7))
        self.fig.patch.set_facecolor(TV["bg"])
        self.fig.subplots_adjust(left=0.01, right=0.92, top=0.93, bottom=0.09)
        self.ax.set_facecolor(TV["bg"])
        self.ax.set_title("Configure settings → Fetch & Plot",
                          color=TV["text2"], fontsize=10)
        for sp in self.ax.spines.values():
            sp.set_edgecolor(TV["border"])

        self.canvas = FigureCanvasTkAgg(self.fig, master=self.chart_outer)
        self.canvas.draw()
        self.canvas.get_tk_widget().pack(fill="both", expand=True, padx=2, pady=2)

        nav = NavigationToolbar2Tk(self.canvas, tb)
        nav.config(background="#0e1120")
        for ch in nav.winfo_children():
            try:
                ch.config(background="#0e1120", fg=TV["text"],
                          activebackground="#1e222d")
            except Exception:
                pass
        nav.update()

        self.canvas.mpl_connect("motion_notify_event",  self._on_mouse_move)
        self.canvas.mpl_connect("scroll_event",          self._on_scroll)
        self.canvas.mpl_connect("button_press_event",    self._on_btn_press)
        self.canvas.mpl_connect("button_release_event",  self._on_btn_release)
        self.canvas.mpl_connect("axes_leave_event",      self._on_axes_leave)

    # ── Mouse ──────────────────────────────────────────────────────────────────

    def _on_mouse_move(self, event):
        if event.inaxes != self.ax:
            self._clear_xhair(); return
        x, y = event.xdata, event.ydata
        if x is None: return

        if self._xhair_v:
            self._xhair_v.set_xdata([x, x])
        else:
            self._xhair_v = self.ax.axvline(x, color=TV["xhair"],
                                             lw=0.7, ls="--", zorder=6)
        if self._xhair_h:
            self._xhair_h.set_ydata([y, y])
        else:
            self._xhair_h = self.ax.axhline(y, color=TV["xhair"],
                                             lw=0.7, ls="--", zorder=6)

        # Pan
        if self._pan_active and self._pan_x0 is not None:
            dx = x - self._pan_x0
            lo, hi = self._pan_xlim0
            self.ax.set_xlim(lo - dx, hi - dx)

        # Hover OHLC
        xi = int(round(x))
        if 0 <= xi < len(self._brick_meta):
            _, b = self._brick_meta[xi]
            col  = TV["up"] if int(b.get("direction", 1)) > 0 else TV["dn"]
            ts   = b.get("close_ts") or b.get("open_ts")
            try:   ts_s = ts.strftime("%Y-%m-%d  %H:%M")
            except: ts_s = str(ts)[:16]
            dir_s = "▲ Bull" if int(b.get("direction",1)) > 0 else "▼ Bear"
            bs_s  = f"  brick={b.get('brick_size',self.brick_size):.5g}"
            info  = (f"  {ts_s}  |  {dir_s}  |  "
                     f"O {b['open']:.5g}  H {b['high']:.5g}  "
                     f"L {b['low']:.5g}  C {b['close']:.5g}"
                     f"{bs_s}  |  #{xi+1}")
            self.hover_bar.configure(text=info, text_color=col)
        else:
            self.hover_bar.configure(text=f"   y = {y:.5g}",
                                     text_color=TV["text2"])
        self.canvas.draw_idle()

    def _on_axes_leave(self, _):
        self._clear_xhair()
        self.hover_bar.configure(
            text="  Hover for OHLC info  |  Scroll to zoom  |  Right-drag to pan",
            text_color="#3a4560")
        self.canvas.draw_idle()

    def _clear_xhair(self):
        for a in ("_xhair_v", "_xhair_h"):
            obj = getattr(self, a, None)
            if obj:
                try: obj.remove()
                except Exception: pass
                setattr(self, a, None)

    def _on_scroll(self, event):
        if event.inaxes != self.ax or event.xdata is None: return
        f = 0.82 if event.button == "up" else 1.22
        xc = event.xdata
        lo, hi = self.ax.get_xlim()
        self.ax.set_xlim(xc - (xc - lo) * f, xc + (hi - xc) * f)
        self.canvas.draw_idle()

    def _on_btn_press(self, event):
        if event.button == 3 and event.inaxes == self.ax:
            self._pan_active = True
            self._pan_x0     = event.xdata
            self._pan_xlim0  = self.ax.get_xlim()

    def _on_btn_release(self, event):
        if event.button == 3:
            self._pan_active = False
            self._pan_x0     = None

    # ════════════════════════════════════════════════════════ FETCH ═══════════

    def _on_fetch(self):
        if self._fetch_thread and self._fetch_thread.is_alive(): return
        self._replay_stop()
        self.fetch_btn.configure(state="disabled", text="  Working…")
        self._safe_status("⏳ Fetching…", "#f0a500")
        self._fetch_thread = threading.Thread(target=self._fetch_worker, daemon=True)
        self._fetch_thread.start()

    def _fetch_worker(self):
        try:
            symbol = self.sym_e.get().strip().upper()
            start  = self.start_e.get().strip()
            end    = self.end_e.get().strip()
            tf_key = self.tf_var.get()
            tf     = TF_MAP[tf_key]
            source = self.src_var.get()
            bm     = self.bm_var.get()

            if not symbol: raise ValueError("Ticker symbol is empty.")
            try:
                dt_s = datetime.strptime(start, "%Y-%m-%d")
                dt_e = datetime.strptime(end,   "%Y-%m-%d")
            except ValueError:
                raise ValueError("Dates must be YYYY-MM-DD.")
            if dt_s >= dt_e:
                raise ValueError("Start must be before End.")

            self._safe_status("⏳ Downloading OHLCV…", "#f0a500")
            raw = self._yf_fetch(symbol, start, end, tf) if source == "yFinance" \
                  else self._alpaca_fetch(symbol, start, end, tf)

            if raw is None or raw.empty:
                raise ValueError(f"No data for {symbol} ({start}→{end}, {tf_key}).")

            df = strip_tz(normalise_cols(raw))
            for c in ("Open","High","Low","Close"):
                if c not in df.columns:
                    raise ValueError(f"Column '{c}' missing.")
            df.dropna(subset=["Open","High","Low","Close"], inplace=True)
            if df.empty: raise ValueError("All rows NaN after cleanup.")
            self.df_ohlcv = df

            self._safe_status("⚙ Computing brick size…", "#f0a500")

            # ── Gather params ─────────────────────────────────────────────────
            if bm == "ATR":
                period = self._to_int(self.atr_period_e.get(), "ATR Period", 1, 500)
                mult   = self._to_float(self.atr_mult_e.get(), "ATR Mult", 0.001, 1000)
                params = {"period": period, "mult": mult}
            elif bm == "PCT":
                pct = self._to_float(self.pct_e.get(), "% value", 0.0001, 100)
                params = {"pct": pct}
            else:
                fv = self._to_float(self.fixed_e.get(), "Fixed Brick", 1e-12, 1e15)
                params = {"fixed": fv}

            # ── Validate range ────────────────────────────────────────────────
            price_range = float(df["High"].max() - df["Low"].min())

            self._safe_status("⚙ Building Renko…", "#f0a500")
            eng, final_bs, tick_seq = run_engine_full(df, bm, params)

            if not eng.bricks:
                raise ValueError(
                    f"Zero bricks formed. Price range = {price_range:.5g}.\n"
                    "Reduce brick size or widen the date range.")

            self._engine    = eng
            self.bricks     = eng.bricks.copy()
            self.tick_seq   = tick_seq
            self.brick_size = final_bs
            self.symbol     = symbol

            # Label for title
            if bm == "ATR":
                self.brick_info = f"ATR({params['period']})×{params['mult']}"
            elif bm == "PCT":
                self.brick_info = f"{params['pct']}%/day dynamic"
            else:
                self.brick_info = "Fixed"

            # ── Prepare replay bar list ───────────────────────────────────────
            # Group tick_seq back into OHLCV bars (every 4 ticks = 1 bar)
            self._replay_bars = [tick_seq[i:i+4] for i in range(0, len(tick_seq), 4)]

            n    = len(self.bricks)
            up_n = sum(1 for b in self.bricks if b.get("direction",1) > 0)
            info = (
                f"Symbol  : {symbol}\n"
                f"Source  : {source}\n"
                f"TF      : {tf_key}  ({len(df)} bars)\n"
                f"Brick   : {final_bs:.6g}  [{bm}]\n"
                f"Bricks  : {n}  (▲{up_n}  ▼{n-up_n})\n"
                f"From    : {eng.bricks[0]['open_ts'].strftime('%Y-%m-%d')}\n"
                f"To      : {eng.bricks[-1]['close_ts'].strftime('%Y-%m-%d')}"
            )
            sym    = symbol
            binfo  = self.brick_info
            itext  = info

            self.after(0, lambda: self._finish_plot(sym, binfo, itext))

        except Exception as exc:
            msg = str(exc)
            self.after(0, lambda m=msg: (
                self._status(f"❌  {m}", "#ef5350"),
                self.fetch_btn.configure(state="normal", text="  Fetch & Plot →"),
            ))

    def _finish_plot(self, symbol, brick_info, info_text):
        self._clear_xhair()
        shadow = self._engine.shadow() if self._engine else None
        self._brick_meta = render_full_chart(
            self.ax, self.bricks, shadow,
            self.brick_size, symbol, brick_info)
        self.canvas.draw()
        self._status("✅  Chart ready — ◈ shadow brick visible", TV["up"])
        self.info_lbl.configure(text=info_text)
        self.fetch_btn.configure(state="normal", text="  Fetch & Plot →")
        self.export_btn.configure(state="normal")
        self.replay_play_btn.configure(state="normal")
        self.replay_pbar.set(0)
        total = len(self._replay_bars)
        self.replay_progress_lbl.configure(text=f"Bar 0 / {total}")

    # ════════════════════════════════════════════════════════ REPLAY ══════════

    def _replay_play(self):
        if not self._replay_bars or not self.df_ohlcv is not None:
            messagebox.showinfo("No Data", "Fetch data first.")
            return

        if self._replay_paused and self._replay_active:
            # Resume
            self._replay_paused = False
            self.replay_pause_btn.configure(text="⏸")
            self._replay_step()
            return

        # Fresh start
        self._replay_stop()
        self._replay_active  = True
        self._replay_paused  = False
        self._replay_bar_i   = 0

        # Build a fresh engine for replay
        self._replay_engine = RenkoEngine()
        bm     = self.bm_var.get()
        params = self._get_params()

        if bm in ("ATR", "FIXED"):
            if bm == "ATR":
                atr_v = compute_atr(self.df_ohlcv, params["period"])
                bs    = round(atr_v * params["mult"], 10)
            else:
                bs = float(params["fixed"])
            self._replay_engine.set_brick_size(bs)
        else:
            # PCT: will be set dynamically, init with first-day estimate
            pct = float(params["pct"]) / 100.0
            first_close = float(self.df_ohlcv["Close"].iloc[0])
            self._replay_engine.set_brick_size(round(first_close * pct, 10))
            self._replay_pct    = pct
            # Precompute per-day brick sizes
            df = strip_tz(self.df_ohlcv.copy())
            df["_date"] = df.index.normalize()
            days = list(dict.fromkeys(df["_date"]))
            daily_closes = {}
            for i, day in enumerate(days):
                day_df = df[df["_date"] == day]
                if not day_df.empty:
                    daily_closes[day] = float(day_df["Close"].iloc[-1])
            self._replay_day_closes = daily_closes
            self._replay_days       = days
            df.drop(columns=["_date"], inplace=True, errors="ignore")

        self.replay_play_btn.configure(state="disabled")
        self.replay_pause_btn.configure(state="normal", text="⏸")
        self.replay_stop_btn.configure(state="normal")
        self._status("▶ Replaying…", "#f0a500")

        # Clear chart for replay
        self.ax.clear()
        self.ax.set_facecolor(TV["bg"])
        self.canvas.draw()

        self._replay_step()

    def _replay_step(self):
        if not self._replay_active or self._replay_paused:
            return

        df    = strip_tz(self.df_ohlcv.copy())
        bm    = self.bm_var.get()
        total = len(self._replay_bars)

        if self._replay_bar_i >= total:
            self._replay_finish()
            return

        # ── Process one bar ───────────────────────────────────────────────────
        bar_ticks = self._replay_bars[self._replay_bar_i]

        # For PCT mode: update brick size at day boundaries
        if bm == "PCT" and hasattr(self, "_replay_days"):
            bar_ts = bar_ticks[0][0]
            bar_date = bar_ts.normalize() if hasattr(bar_ts, "normalize") else bar_ts
            try:
                bar_date = pd.Timestamp(bar_ts).normalize()
                day_idx  = self._replay_days.index(bar_date) if bar_date in self._replay_days else -1
                if day_idx > 0:
                    prev_day = self._replay_days[day_idx - 1]
                    prev_close = self._replay_day_closes.get(prev_day)
                    if prev_close:
                        new_bs = round(prev_close * self._replay_pct, 10)
                        if new_bs > 0:
                            self._replay_engine.set_brick_size(new_bs)
            except Exception:
                pass

        for ts, price in bar_ticks:
            self._replay_engine.feed(ts, price)

        # ── Render current state ──────────────────────────────────────────────
        cur_bricks = self._replay_engine.bricks
        shadow     = self._replay_engine.shadow()

        # Use last known brick size for title
        cur_bs    = self._replay_engine._bs or self.brick_size
        pct_done  = (self._replay_bar_i + 1) / total

        self._brick_meta = render_full_chart(
            self.ax, cur_bricks, shadow,
            cur_bs, self.symbol, self.brick_info)
        self.canvas.draw_idle()

        # Update progress
        self.replay_pbar.set(pct_done)
        self.replay_progress_lbl.configure(
            text=f"Bar {self._replay_bar_i+1} / {total}   "
                 f"Bricks: {len(cur_bricks)}")

        self._replay_bar_i += 1

        # ── Schedule next step ────────────────────────────────────────────────
        speed_map = {"0.5×":2000,"1×":800,"2×":400,"5×":150,
                     "10×":80,"25×":30,"50×":10}
        delay = speed_map.get(self.speed_var.get(), 150)
        self._replay_job = self.after(delay, self._replay_step)

    def _replay_pause(self):
        if not self._replay_active: return
        if self._replay_paused:
            # Resume
            self._replay_paused = False
            self.replay_pause_btn.configure(text="⏸")
            self._replay_step()
        else:
            # Pause
            self._replay_paused = True
            self.replay_pause_btn.configure(text="▶")
            if self._replay_job:
                self.after_cancel(self._replay_job)
                self._replay_job = None
            self._status("⏸ Paused", "#f0a500")

    def _replay_stop(self):
        self._replay_active = False
        self._replay_paused = False
        if self._replay_job:
            self.after_cancel(self._replay_job)
            self._replay_job = None
        self._replay_bar_i  = 0
        self._replay_engine = None
        self.replay_play_btn.configure(state="normal" if self._replay_bars else "disabled")
        self.replay_pause_btn.configure(state="disabled", text="⏸")
        self.replay_stop_btn.configure(state="disabled")
        self.replay_pbar.set(0)
        if self._replay_bars:
            self.replay_progress_lbl.configure(
                text=f"Bar 0 / {len(self._replay_bars)}")

    def _replay_finish(self):
        self._replay_active = False
        if self._replay_job:
            self.after_cancel(self._replay_job)
            self._replay_job = None
        self.replay_play_btn.configure(state="normal")
        self.replay_pause_btn.configure(state="disabled", text="⏸")
        self.replay_stop_btn.configure(state="disabled")
        self.replay_pbar.set(1.0)
        self._status("✅  Replay complete", TV["up"])

    def _get_params(self) -> dict:
        bm = self.bm_var.get()
        if bm == "ATR":
            return {"period": self._to_int(self.atr_period_e.get(),"ATR Period",1,500),
                    "mult":   self._to_float(self.atr_mult_e.get(),"ATR Mult",0.001,1000)}
        elif bm == "PCT":
            return {"pct": self._to_float(self.pct_e.get(),"% value",0.0001,100)}
        else:
            return {"fixed": self._to_float(self.fixed_e.get(),"Fixed Brick",1e-12,1e15)}

    # ════════════════════════════════════════════════════════ DATA FETCHERS ═══

    def _yf_fetch(self, symbol, start, end, tf):
        try:
            df = yf.download(symbol, start=start, end=end,
                             interval=tf, progress=False, auto_adjust=True)
            return df
        except Exception as e:
            raise ValueError(f"yFinance error: {e}")

    def _alpaca_fetch(self, symbol, start, end, tf):
        try:
            import alpaca_trade_api as tradeapi
        except ImportError:
            raise ValueError("Run: pip install alpaca-trade-api")
        key    = self.alp_key.get().strip()
        secret = self.alp_sec.get().strip()
        if not key or not secret:
            raise ValueError("Enter Alpaca Key and Secret.")
        base = ("https://paper-api.alpaca.markets" if self.alp_paper.get()
                else "https://api.alpaca.markets")
        atf  = {"1m":"1Min","5m":"5Min","15m":"15Min",
                "1h":"1Hour","1d":"1Day"}.get(tf,"1Day")
        try:
            api  = tradeapi.REST(key, secret, base, api_version="v2")
            bars = api.get_bars(symbol, atf, start=start, end=end,
                                adjustment="raw").df
            bars.rename(columns={"o":"Open","h":"High","l":"Low",
                                  "c":"Close","v":"Volume"}, inplace=True)
            bars.index = pd.to_datetime(bars.index)
            return bars.dropna()
        except Exception as e:
            raise ValueError(f"Alpaca error: {e}")

    # ════════════════════════════════════════════════════════ EXPORT ══════════

    def _on_export(self):
        if not self.bricks:
            messagebox.showwarning("No Data","Fetch and plot first."); return
        path = filedialog.asksaveasfilename(
            title="Save Renko CSV", defaultextension=".csv",
            filetypes=[("CSV","*.csv"),("All","*.*")],
            initialfile=f"{self.symbol}_Renko_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv")
        if not path: return
        try:
            rows = []
            for i, b in enumerate(self.bricks):
                rows.append({
                    "brick_num"          : i + 1,
                    "symbol"             : self.symbol,
                    "timeframe"          : self.tf_var.get(),
                    "brick_open_timestamp" : b["open_ts"],
                    "brick_close_timestamp": b["close_ts"],
                    "open"               : b["open"],
                    "high"               : b["high"],
                    "low"                : b["low"],
                    "close"              : b["close"],
                    "direction"          : b.get("direction", 1),
                    "is_reversal"        : b.get("is_reversal", 0),
                    "brick_size"         : b.get("brick_size", self.brick_size),
                    "brick_method"       : self.bm_var.get(),
                })
            pd.DataFrame(rows).to_csv(path, index=False)
            messagebox.showinfo("Exported ✓",
                                f"Saved {len(rows)} bricks to:\n{path}")
        except Exception as e:
            messagebox.showerror("Export Error", str(e))

    # ════════════════════════════════════════════════════════ HELPERS ═════════

    def _status(self, msg, color="#9098b0"):
        self.status_lbl.configure(text=msg, text_color=color)
        self.update_idletasks()

    def _safe_status(self, msg, color="#9098b0"):
        self.after(0, lambda m=msg, c=color: self._status(m, c))

    @staticmethod
    def _to_float(val, name="", lo=None, hi=None):
        try:    v = float(str(val).replace(",",".").strip())
        except: raise ValueError(f"'{name}' must be a number, got: {val!r}")
        if lo is not None and v < lo: raise ValueError(f"'{name}' < {lo}")
        if hi is not None and v > hi: raise ValueError(f"'{name}' > {hi}")
        return v

    @staticmethod
    def _to_int(val, name="", lo=None, hi=None):
        try:    v = int(str(val).strip())
        except: raise ValueError(f"'{name}' must be integer, got: {val!r}")
        if lo is not None and v < lo: raise ValueError(f"'{name}' < {lo}")
        if hi is not None and v > hi: raise ValueError(f"'{name}' > {hi}")
        return v

    def _toggle_auto_refresh(self):
        if self.refresh_var.get(): self._sched_refresh()
        elif self._refresh_job:
            self.after_cancel(self._refresh_job)
            self._refresh_job = None

    def _sched_refresh(self):
        if self.refresh_var.get():
            self._on_fetch()
            self._refresh_job = self.after(30_000, self._sched_refresh)

    def _on_close(self):
        self._replay_stop()
        if self._refresh_job: self.after_cancel(self._refresh_job)
        plt.close("all")
        self.destroy()


# ── Entry ──────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print("═" * 56)
    print("  Renko Chart Pro  v3  |  Shadow + Replay")
    print("  Custom engine — TV-accurate + dynamic % per day")
    print("═" * 56)
    RenkoApp().mainloop()
