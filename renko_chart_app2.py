#!/usr/bin/env python3
"""
Renko Chart Pro  v2
═══════════════════════════════════════════════════════════════
• Data   : yFinance  |  Alpaca API (optional)
• Brick  : ATR  |  10% of Previous Day Close  |  Fixed Price
• Chart  : TradingView-style  +  interactive zoom/pan/crosshair
• Export : CSV  (brick_open_ts, brick_close_ts, OHLCV, meta)
═══════════════════════════════════════════════════════════════

Install:
    pip install customtkinter matplotlib yfinance renkodf pandas numpy
Optional:
    pip install alpaca-trade-api
"""

# ── Auto-install ───────────────────────────────────────────────────────────────
import subprocess, sys

def _ensure(pkg, import_as=None):
    try:
        __import__(import_as or pkg)
    except ImportError:
        print(f"Installing {pkg} …")
        subprocess.check_call([sys.executable, "-m", "pip", "install", pkg,
                               "--break-system-packages", "-q"])

for _p, _i in [("customtkinter", None), ("matplotlib", None),
               ("yfinance", None),      ("renkodf", None),
               ("pandas", None),        ("numpy", None)]:
    _ensure(_p, _i)

# ── Imports ────────────────────────────────────────────────────────────────────
import tkinter as tk
from tkinter import filedialog, messagebox
import customtkinter as ctk
import matplotlib
matplotlib.use("TkAgg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
import matplotlib.ticker as mticker
import pandas as pd
import numpy as np
import yfinance as yf
from datetime import datetime, timedelta
import threading
import warnings
warnings.filterwarnings("ignore")

try:
    from renkodf import Renko as RenkoLib
    RENKODF_OK = True
except ImportError:
    RENKODF_OK = False

# ── Palette ────────────────────────────────────────────────────────────────────
TV = dict(
    bg     = "#131722",
    panel  = "#1e222d",
    border = "#2a2e39",
    text   = "#b2b5be",
    text2  = "#787b86",
    up     = "#26a69a",
    dn     = "#ef5350",
    wick   = "#636b7a",
    accent = "#2962ff",
    grid   = "#1c2030",
    xhair  = "#758396",
)

TF_MAP = {"1 Min":"1m","5 Min":"5m","15 Min":"15m","1 Hour":"1h","1 Day":"1d"}

# ── Core logic ─────────────────────────────────────────────────────────────────

def normalise_cols(df: pd.DataFrame) -> pd.DataFrame:
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [c[0] for c in df.columns]
    rn = {}
    for c in df.columns:
        cl = c.lower()
        if   cl == "open":                  rn[c] = "Open"
        elif cl == "high":                  rn[c] = "High"
        elif cl == "low":                   rn[c] = "Low"
        elif cl in ("close", "adj close"):  rn[c] = "Close"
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
    if val <= 0 or not np.isfinite(val):
        raise ValueError(f"ATR({period}) returned {val:.4g}. Extend the date range.")
    return val

def prev_day_close_from_df(df: pd.DataFrame) -> float:
    """
    Extracts previous calendar-day closing price directly from
    the already-fetched OHLCV dataframe — no extra download needed.
    Works for any timeframe (daily, intraday).
    """
    df = strip_tz(df.copy())
    # Resample to daily to get end-of-day closes per calendar day
    daily = df["Close"].resample("D").last().dropna()
    if len(daily) >= 2:
        # second-to-last full day
        return float(daily.iloc[-2])
    # Fallback: use first bar's close (only 1 day of data or less)
    return float(df["Close"].iloc[0])

def ohlcv_to_ticks(df: pd.DataFrame) -> pd.DataFrame:
    """
    Expand each OHLCV bar into 4 tick prices using TradingView's
    simulation sequence:
        Bullish bar → O, L, H, C
        Bearish bar → O, H, L, C
    500µs micro-offsets ensure unique timestamps.
    """
    rows = []
    df = strip_tz(df.copy())
    for ts, row in df.iterrows():
        o = float(row["Open"]); h = float(row["High"])
        l = float(row["Low"]);  c = float(row["Close"])
        seq = [o, l, h, c] if c >= o else [o, h, l, c]
        for i, p in enumerate(seq):
            rows.append((ts + pd.Timedelta(microseconds=i * 500), p))
    tdf = pd.DataFrame(rows, columns=["datetime", "close"])
    tdf.set_index("datetime", inplace=True)
    return tdf

def build_renko(tick_df: pd.DataFrame, brick_size: float,
                mode: str = "wicks") -> pd.DataFrame:
    if RENKODF_OK:
        try:
            r   = RenkoLib(tick_df, brick_size=brick_size)
            out = r.renko_df(mode, utils_columns=True)
            out = strip_tz(out)
            # renkodf can return empty frame (or crash) when price range < brick_size
            if out is None or out.empty:
                return _builtin_renko(tick_df, brick_size)
            return out
        except (IndexError, KeyError, ValueError):
            # renkodf internal crash = 0 bricks formed; fall back gracefully
            return _builtin_renko(tick_df, brick_size)
    return _builtin_renko(tick_df, brick_size)

def _builtin_renko(tick_df: pd.DataFrame, brick_size: float) -> pd.DataFrame:
    prices = tick_df["close"].values.astype(float)
    tss    = list(tick_df.index)
    if not len(prices):
        return pd.DataFrame()
    curr   = np.floor(prices[0] / brick_size) * brick_size
    bricks = []
    for ts, price in zip(tss, prices):
        while price >= curr + brick_size:
            top = curr + brick_size
            bricks.append({"datetime": ts, "open": curr, "high": top,
                            "low": curr, "close": top,
                            "direction": 1, "is_reversal": 0})
            curr = top
        while price <= curr - brick_size:
            bot = curr - brick_size
            bricks.append({"datetime": ts, "open": curr, "high": curr,
                            "low": bot, "close": bot,
                            "direction": -1, "is_reversal": 0})
            curr = bot
    if not bricks:
        return pd.DataFrame()
    return pd.DataFrame(bricks).set_index("datetime")

# ── Chart renderer ─────────────────────────────────────────────────────────────

def render_renko(ax, df: pd.DataFrame, brick_size: float,
                 symbol: str = "", brick_info: str = ""):
    """
    Draw TradingView-style Renko chart.
    Returns list of (x_idx, row_series, direction_int) for hover picking.
    """
    ax.clear()
    ax.set_facecolor(TV["bg"])
    ax.get_figure().patch.set_facecolor(TV["bg"])

    n = len(df)
    if n == 0:
        ax.text(0.5, 0.5, "No bricks — try a smaller brick size",
                ha="center", va="center", color=TV["text"], fontsize=12,
                transform=ax.transAxes)
        return []

    # Direction from column or open/close comparison
    if "direction" in df.columns:
        dirs = df["direction"].astype(int).tolist()
    else:
        dirs = [1 if row["close"] >= row["open"] else -1
                for _, row in df.iterrows()]

    brick_meta = []   # (x_idx, row, dir)

    for i, (d, (idx, row)) in enumerate(zip(dirs, df.iterrows())):
        is_up = d > 0
        col   = TV["up"] if is_up else TV["dn"]
        y_bot = min(float(row["open"]), float(row["close"]))
        y_top = max(float(row["open"]), float(row["close"]))
        body_h = y_top - y_bot or brick_size  # guard zero-height

        rect = Rectangle((i - 0.42, y_bot), 0.84, body_h,
                          linewidth=0.5, edgecolor=col,
                          facecolor=col, zorder=2, alpha=0.92)
        ax.add_patch(rect)
        brick_meta.append((i, row, d))

        # Wicks
        h_val = float(row["high"]); l_val = float(row["low"])
        if h_val > y_top + brick_size * 1e-4:
            ax.plot([i, i], [y_top, h_val], color=TV["wick"], lw=0.9, zorder=1)
        if l_val < y_bot - brick_size * 1e-4:
            ax.plot([i, i], [l_val, y_bot], color=TV["wick"], lw=0.9, zorder=1)

    # Axes limits
    ax.set_xlim(-1, n + 1)
    pad = brick_size * 2.5
    ax.set_ylim(df["low"].min() - pad, df["high"].max() + pad)

    # X-tick labels (datetime)
    step   = max(1, n // 14)
    xticks = list(range(0, n, step))
    xlbls  = []
    for xi in xticks:
        ts = df.index[xi]
        try:
            fmt = "%b %d\n%H:%M" if ts.hour != 0 else "%b %d\n'%y"
            xlbls.append(ts.strftime(fmt))
        except Exception:
            xlbls.append(str(ts)[:10])
    ax.set_xticks(xticks)
    ax.set_xticklabels(xlbls, fontsize=7, color=TV["text2"])

    # Y-axis (right side)
    ax.yaxis.tick_right()
    ax.yaxis.set_label_position("right")
    ax.yaxis.set_major_formatter(mticker.FormatStrFormatter("%.5g"))
    ax.tick_params(axis="y", colors=TV["text2"], labelsize=8)
    ax.tick_params(axis="x", colors=TV["text2"])

    # Grid
    ax.grid(True, color=TV["grid"], lw=0.5, zorder=0)
    for sp in ax.spines.values():
        sp.set_edgecolor(TV["border"])

    # Last price badge
    last  = df.iloc[-1]
    lcol  = TV["up"] if dirs[-1] > 0 else TV["dn"]
    ax.axhline(float(last["close"]), color=lcol, lw=0.6, ls="--", alpha=0.45, zorder=0)
    ax.annotate(
        f" {last['close']:.5g} ",
        xy=(n - 0.4, float(last["close"])),
        fontsize=8, color="white", fontweight="bold", va="center",
        annotation_clip=False,
        bbox=dict(boxstyle="square,pad=0.25", fc=lcol, ec="none"),
    )

    # Chart title
    up_n = sum(1 for d in dirs if d > 0)
    dn_n = n - up_n
    ax.set_title(
        f"  {symbol}   |   Brick {brick_size:.5g}  ({brick_info})   |   "
        f"{n} bricks   ▲{up_n}  ▼{dn_n}",
        color=TV["text"], fontsize=9, loc="left", pad=8,
        fontfamily="monospace",
    )

    return brick_meta

# ── Application ────────────────────────────────────────────────────────────────

class RenkoApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        self.title("Renko Chart Pro  v2")
        self.geometry("1500x870")
        self.minsize(1100, 650)
        self.configure(fg_color="#0b0d18")
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.df_ohlcv  : pd.DataFrame | None = None
        self.df_renko  : pd.DataFrame | None = None
        self.brick_size: float = 1.0
        self._bricks   = []         # (x, row, dir) for hover
        self._fetch_thread = None
        self._refresh_job  = None
        self._xhair_v = None
        self._xhair_h = None
        self._pan_active  = False
        self._pan_x0      = None
        self._pan_xlim0   = None

        self._build_layout()

    # ── Layout ────────────────────────────────────────────────────────────────

    def _build_layout(self):
        self.sidebar = ctk.CTkScrollableFrame(
            self, width=292, corner_radius=0,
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

    # ── Sidebar helpers ───────────────────────────────────────────────────────

    def _sec(self, label):
        ctk.CTkFrame(self.sidebar, height=1, fg_color="#1e222d").pack(
            fill="x", padx=6, pady=(14, 0))
        ctk.CTkLabel(
            self.sidebar, text=label,
            font=ctk.CTkFont("Courier", 10, "bold"),
            text_color=TV["accent"],
        ).pack(anchor="w", padx=10, pady=(3, 4))

    def _lbl(self, txt, parent=None, small=False):
        p = parent or self.sidebar
        px = 8 if parent else 10
        ctk.CTkLabel(p, text=txt,
                     font=ctk.CTkFont(size=9 if small else 10),
                     text_color="#6878a0").pack(anchor="w", padx=px)

    def _make_entry(self, parent=None, placeholder="", default="", pw=False):
        p = parent or self.sidebar
        px = 8 if parent else 10
        e = ctk.CTkEntry(p, placeholder_text=placeholder,
                         fg_color="#0d1022", border_color="#252d45",
                         text_color="#d1d4dc",
                         show="*" if pw else "")
        e.pack(fill="x", padx=px, pady=(1, 5))
        if default:
            e.insert(0, default)
        return e

    # ── Control panel ─────────────────────────────────────────────────────────

    def _build_controls(self):
        s = self.sidebar

        # ── Data Source ───────────────────────────────────────────────────────
        self._sec("⚙  DATA SOURCE")
        self.src_var = ctk.StringVar(value="yFinance")
        src_row = ctk.CTkFrame(s, fg_color="transparent")
        src_row.pack(fill="x", padx=10, pady=(0, 4))
        for v in ("yFinance", "Alpaca"):
            ctk.CTkRadioButton(
                src_row, text=v, variable=self.src_var, value=v,
                command=self._toggle_alpaca, fg_color=TV["accent"],
            ).pack(side="left", padx=10)

        self.alp_frame = ctk.CTkFrame(s, fg_color="#090c1c", corner_radius=6,
                                       border_width=1, border_color="#252d45")
        self._lbl("API Key ID", self.alp_frame)
        self.alp_key = ctk.CTkEntry(self.alp_frame, placeholder_text="APCA-API-KEY-ID",
                                     show="*", fg_color="#0d1022",
                                     border_color="#252d45", text_color="#d1d4dc")
        self.alp_key.pack(fill="x", padx=8, pady=(0, 4))
        self._lbl("Secret Key", self.alp_frame)
        self.alp_sec = ctk.CTkEntry(self.alp_frame, placeholder_text="APCA-SECRET-KEY",
                                     show="*", fg_color="#0d1022",
                                     border_color="#252d45", text_color="#d1d4dc")
        self.alp_sec.pack(fill="x", padx=8, pady=(0, 4))
        self.alp_paper = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(self.alp_frame, text="Paper trading",
                        variable=self.alp_paper, fg_color=TV["accent"]
                        ).pack(anchor="w", padx=8, pady=(0, 8))

        # ── Symbol ────────────────────────────────────────────────────────────
        self._sec("📈  SYMBOL")
        self._lbl("Ticker  (AAPL / BTC-USD / RELIANCE.NS / EURUSD=X)")
        self.sym_e = self._make_entry(default="AAPL")

        # ── Date Range ────────────────────────────────────────────────────────
        self._sec("📅  DATE RANGE")
        dr = ctk.CTkFrame(s, fg_color="transparent")
        dr.pack(fill="x", padx=10, pady=(0, 6))
        dr.columnconfigure((0, 1), weight=1)
        now = datetime.now()
        for col, lbl, attr, ddays in [
            (0, "Start", "start_e", 365),
            (1, "End",   "end_e",   0),
        ]:
            f = ctk.CTkFrame(dr, fg_color="transparent")
            f.grid(row=0, column=col, sticky="ew",
                   padx=(0, 3) if col == 0 else (3, 0))
            ctk.CTkLabel(f, text=lbl, font=ctk.CTkFont(size=10),
                         text_color="#6878a0").pack(anchor="w")
            e = ctk.CTkEntry(f, fg_color="#0d1022", border_color="#252d45",
                              text_color="#d1d4dc")
            e.insert(0, (now - timedelta(days=ddays)).strftime("%Y-%m-%d"))
            e.pack(fill="x")
            setattr(self, attr, e)

        # ── Timeframe ─────────────────────────────────────────────────────────
        self._sec("🕐  TIMEFRAME")
        self.tf_var = ctk.StringVar(value="1 Day")
        ctk.CTkOptionMenu(
            s, variable=self.tf_var, values=list(TF_MAP.keys()),
            fg_color="#0d1022", button_color=TV["accent"],
            button_hover_color="#1a50c8", text_color="#d1d4dc",
            command=self._on_tf_change,
        ).pack(fill="x", padx=10, pady=(0, 2))
        self.tf_note = ctk.CTkLabel(s, text="", font=ctk.CTkFont(size=9),
                                     text_color="#505870", wraplength=262)
        self.tf_note.pack(anchor="w", padx=10)
        self._on_tf_change("1 Day")

        # ── Brick Size ────────────────────────────────────────────────────────
        self._sec("🧱  BRICK SIZE METHOD")
        self.brick_var = ctk.StringVar(value="ATR")
        for lbl, val in [("ATR  (Wilder ATR)", "ATR"),
                          ("10% of Previous Day Close", "10PCT"),
                          ("Fixed Price", "FIXED")]:
            ctk.CTkRadioButton(
                s, text=lbl, variable=self.brick_var, value=val,
                command=self._show_brick_panel, fg_color=TV["accent"],
            ).pack(anchor="w", padx=14, pady=3)

        # Sub-panels (only one visible at a time)
        self.atr_panel = self._make_sub_panel()
        self._lbl("ATR Period", self.atr_panel)
        self.atr_period_e = self._make_entry(self.atr_panel, default="14")
        self._lbl("Multiplier  (brick = ATR × mult)", self.atr_panel)
        self.atr_mult_e   = self._make_entry(self.atr_panel, default="1.0")

        self.fixed_panel = self._make_sub_panel()
        self._lbl("Brick Size  (price units)", self.fixed_panel)
        self.fixed_e = self._make_entry(self.fixed_panel,
                                         placeholder="e.g.  1.0  or  0.50")

        self.pct_panel = self._make_sub_panel()
        ctk.CTkLabel(self.pct_panel,
                     text="Brick = (X%) × last full day's close",
                     font=ctk.CTkFont(size=9), text_color="#6878a0",
                     justify="left").pack(anchor="w", padx=8, pady=(8, 2))
        self._lbl("% of Prev Day Close", self.pct_panel)
        self.pct_e = ctk.CTkEntry(self.pct_panel, placeholder_text="e.g.  1  or  0.5  or  10",
                                   fg_color="#0d1022", border_color="#252d45",
                                   text_color="#d1d4dc")
        self.pct_e.pack(fill="x", padx=8, pady=(0, 6))
        self.pct_e.insert(0, "1")
        ctk.CTkLabel(self.pct_panel,
                     text="Tip: 10% is very large for most stocks.\n1%–2% is more typical.",
                     font=ctk.CTkFont(size=9), text_color="#505870",
                     justify="left").pack(anchor="w", padx=8, pady=(0, 8))

        self._show_brick_panel()   # ATR visible by default

        # ── Renko Mode ────────────────────────────────────────────────────────
        self._sec("📊  RENKO MODE")
        self.mode_var = ctk.StringVar(value="wicks")
        mr = ctk.CTkFrame(s, fg_color="transparent")
        mr.pack(fill="x", padx=12, pady=(0, 2))
        for m in ("wicks", "normal", "nongap"):
            ctk.CTkRadioButton(mr, text=m, variable=self.mode_var, value=m,
                               fg_color=TV["accent"]).pack(side="left", padx=6)
        ctk.CTkLabel(s, text="'wicks' = TradingView default",
                     font=ctk.CTkFont(size=9), text_color="#505870",
                     ).pack(anchor="w", padx=14)

        # ── Actions ───────────────────────────────────────────────────────────
        self._sec("▶  ACTIONS")
        self.fetch_btn = ctk.CTkButton(
            s, text="  Fetch & Plot →", height=40,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color=TV["accent"], hover_color="#1a50c8",
            command=self._on_fetch,
        )
        self.fetch_btn.pack(fill="x", padx=10, pady=(0, 4))

        self.export_btn = ctk.CTkButton(
            s, text="  Export CSV ↓", height=34,
            font=ctk.CTkFont(size=12),
            fg_color="#1b4a20", hover_color="#2e7d32",
            state="disabled", command=self._on_export,
        )
        self.export_btn.pack(fill="x", padx=10, pady=(0, 4))

        self.refresh_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(s, text="Auto Refresh (every 30 s)",
                        variable=self.refresh_var,
                        command=self._toggle_auto_refresh,
                        fg_color=TV["accent"],
                        ).pack(anchor="w", padx=14, pady=(4, 8))

        # ── Status ────────────────────────────────────────────────────────────
        self._sec("ℹ  STATUS")
        self.status_lbl = ctk.CTkLabel(
            s, text="Ready", wraplength=265, justify="left",
            font=ctk.CTkFont("Courier", 10), text_color="#9098b0",
        )
        self.status_lbl.pack(anchor="w", padx=10, pady=(0, 4))
        self.info_lbl = ctk.CTkLabel(
            s, text="", wraplength=265, justify="left",
            font=ctk.CTkFont("Courier", 9), text_color="#4a5870",
        )
        self.info_lbl.pack(anchor="w", padx=10, pady=(0, 14))

    def _make_sub_panel(self):
        return ctk.CTkFrame(self.sidebar, fg_color="#090c1c", corner_radius=6,
                            border_width=1, border_color="#252d45")

    # ── Brick panel switch ────────────────────────────────────────────────────

    def _show_brick_panel(self):
        for p in (self.atr_panel, self.fixed_panel, self.pct_panel):
            p.pack_forget()
        {"ATR": self.atr_panel,
         "FIXED": self.fixed_panel,
         "10PCT": self.pct_panel}[self.brick_var.get()].pack(
            fill="x", padx=10, pady=(2, 4))

    def _toggle_alpaca(self):
        if self.src_var.get() == "Alpaca":
            self.alp_frame.pack(fill="x", padx=10, pady=(0, 4))
        else:
            self.alp_frame.pack_forget()

    def _on_tf_change(self, val):
        tf = TF_MAP.get(val, "1d")
        deltas = {"1m": 5, "5m": 59, "15m": 59, "1h": 728, "1d": 730}
        notes  = {"1m":  "⚠ yFinance: max ~7 days for 1m",
                  "5m":  "⚠ yFinance: max ~60 days for 5m",
                  "15m": "⚠ yFinance: max ~60 days for 15m",
                  "1h": "", "1d": ""}
        self.start_e.delete(0, "end")
        self.start_e.insert(0, (datetime.now() - timedelta(
            days=deltas.get(tf, 365))).strftime("%Y-%m-%d"))
        self.tf_note.configure(text=notes.get(tf, ""))

    # ── Chart area ────────────────────────────────────────────────────────────

    def _build_chart_area(self):
        # Top hover / info bar
        self.hover_bar = ctk.CTkLabel(
            self.chart_outer,
            text="  Hover bricks for info  |  Scroll to zoom  |  Right-drag to pan  "
                 "|  Use toolbar for reset",
            font=ctk.CTkFont("Courier", 9),
            text_color="#3a4560", anchor="w",
        )
        self.hover_bar.pack(side="top", fill="x", padx=4, pady=(2, 0))

        # Bottom toolbar strip
        tb_bar = ctk.CTkFrame(self.chart_outer, fg_color="#0e1120",
                               height=36, corner_radius=0)
        tb_bar.pack(side="bottom", fill="x")

        # Matplotlib figure
        plt.style.use("dark_background")
        self.fig, self.ax = plt.subplots(figsize=(11, 7))
        self.fig.patch.set_facecolor(TV["bg"])
        self.fig.subplots_adjust(left=0.01, right=0.92, top=0.93, bottom=0.09)
        self.ax.set_facecolor(TV["bg"])
        self.ax.set_title("Configure settings and press  Fetch & Plot →",
                          color=TV["text2"], fontsize=10)
        for sp in self.ax.spines.values():
            sp.set_edgecolor(TV["border"])

        self.canvas = FigureCanvasTkAgg(self.fig, master=self.chart_outer)
        self.canvas.draw()
        self.canvas.get_tk_widget().pack(fill="both", expand=True, padx=2, pady=2)

        nav = NavigationToolbar2Tk(self.canvas, tb_bar)
        nav.config(background="#0e1120")
        for ch in nav.winfo_children():
            try:
                ch.config(background="#0e1120", fg=TV["text"],
                          activebackground="#1e222d")
            except Exception:
                pass
        nav.update()

        # Events
        self.canvas.mpl_connect("motion_notify_event",  self._on_mouse_move)
        self.canvas.mpl_connect("scroll_event",          self._on_scroll)
        self.canvas.mpl_connect("button_press_event",    self._on_btn_press)
        self.canvas.mpl_connect("button_release_event",  self._on_btn_release)
        self.canvas.mpl_connect("axes_leave_event",      self._on_axes_leave)

    # ── Mouse handlers ────────────────────────────────────────────────────────

    def _on_mouse_move(self, event):
        if event.inaxes != self.ax or not self._bricks:
            self._clear_xhair()
            return
        x, y = event.xdata, event.ydata
        if x is None:
            return

        # Crosshair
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

        # Pan (right-drag)
        if self._pan_active and self._pan_x0 is not None:
            dx = x - self._pan_x0
            lo, hi = self._pan_xlim0
            self.ax.set_xlim(lo - dx, hi - dx)

        # Hover info
        xi = int(round(x))
        if 0 <= xi < len(self._bricks):
            _, row, d = self._bricks[xi]
            col = TV["up"] if d > 0 else TV["dn"]
            try:
                ts_s = self.df_renko.index[xi].strftime("%Y-%m-%d  %H:%M")
            except Exception:
                ts_s = ""
            dir_s = "▲ Bull" if d > 0 else "▼ Bear"
            info  = (f"  {ts_s}  |  {dir_s}  |  "
                     f"O {row['open']:.5g}  H {row['high']:.5g}  "
                     f"L {row['low']:.5g}  C {row['close']:.5g}  "
                     f"  Brick #{xi+1}")
            self.hover_bar.configure(text=info, text_color=col)
        else:
            self.hover_bar.configure(
                text=f"   y = {y:.5g}", text_color=TV["text2"])

        self.canvas.draw_idle()

    def _on_axes_leave(self, _event):
        self._clear_xhair()
        self.hover_bar.configure(
            text="  Hover bricks for info  |  Scroll to zoom  |  Right-drag to pan",
            text_color="#3a4560")
        self.canvas.draw_idle()

    def _clear_xhair(self):
        if self._xhair_v:
            try: self._xhair_v.remove()
            except Exception: pass
            self._xhair_v = None
        if self._xhair_h:
            try: self._xhair_h.remove()
            except Exception: pass
            self._xhair_h = None

    def _on_scroll(self, event):
        if event.inaxes != self.ax or event.xdata is None:
            return
        factor = 0.82 if event.button == "up" else 1.22
        xc = event.xdata
        lo, hi = self.ax.get_xlim()
        self.ax.set_xlim(xc - (xc - lo) * factor, xc + (hi - xc) * factor)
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

    # ── Fetch / Plot ──────────────────────────────────────────────────────────

    def _on_fetch(self):
        if self._fetch_thread and self._fetch_thread.is_alive():
            return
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
            mode   = self.mode_var.get()
            bm     = self.brick_var.get()

            if not symbol:
                raise ValueError("Ticker symbol is empty.")
            try:
                dt_s = datetime.strptime(start, "%Y-%m-%d")
                dt_e = datetime.strptime(end,   "%Y-%m-%d")
            except ValueError:
                raise ValueError("Dates must be YYYY-MM-DD.")
            if dt_s >= dt_e:
                raise ValueError("Start must be before End date.")

            # ── Download ─────────────────────────────────────────────────────
            self._safe_status("⏳ Downloading OHLCV…", "#f0a500")
            if source == "yFinance":
                raw = self._yf_fetch(symbol, start, end, tf)
            else:
                raw = self._alpaca_fetch(symbol, start, end, tf)

            if raw is None or raw.empty:
                raise ValueError(
                    f"No data returned for {symbol} ({start}→{end}, {tf_key}).\n"
                    "Check symbol spelling and date/timeframe limits.")

            df_ohlcv = strip_tz(normalise_cols(raw))

            missing = [c for c in ("Open","High","Low","Close")
                       if c not in df_ohlcv.columns]
            if missing:
                raise ValueError(f"Missing columns after normalisation: {missing}")

            # Drop rows with any NaN in OHLC
            df_ohlcv.dropna(subset=["Open","High","Low","Close"], inplace=True)
            if df_ohlcv.empty:
                raise ValueError("All rows had NaN OHLC after cleaning.")

            self.df_ohlcv = df_ohlcv

            # ── Brick size ───────────────────────────────────────────────────
            self._safe_status("⚙ Computing brick size…", "#f0a500")

            if bm == "ATR":
                period = self._to_int(self.atr_period_e.get(), "ATR Period", 1, 500)
                mult   = self._to_float(self.atr_mult_e.get(), "ATR Multiplier", 0.001, 1000)
                atr_v  = compute_atr(df_ohlcv, period)
                brick_size = round(atr_v * mult, 10)
                brick_info = f"ATR({period})×{mult}"

            elif bm == "10PCT":
                pct_raw    = self.pct_e.get().strip() or "1"
                pct_val    = self._to_float(pct_raw, "% of Prev Day Close", 0.001, 100)
                pdc        = prev_day_close_from_df(df_ohlcv)
                brick_size = round(pdc * (pct_val / 100.0), 10)
                brick_info = f"{pct_val}% × {pdc:.5g}"

            elif bm == "FIXED":
                raw_val = self.fixed_e.get().strip()
                if not raw_val:
                    raise ValueError(
                        "Fixed brick size is empty.\n"
                        "Please enter a number in the Fixed Price field.")
                brick_size = self._to_float(raw_val, "Fixed Brick Size", 1e-12, 1e15)
                brick_info = "Fixed"

            else:
                raise ValueError(f"Unknown brick method '{bm}'")

            if not (brick_size > 0 and np.isfinite(brick_size)):
                raise ValueError(f"Brick size must be > 0, got: {brick_size}")

            self.brick_size = brick_size

            # Sanity check: price range vs brick size
            price_range = float(df_ohlcv["High"].max() - df_ohlcv["Low"].min())
            if price_range < brick_size:
                raise ValueError(
                    f"Brick size ({brick_size:.5g}) is larger than the full price "
                    f"range in the period ({price_range:.5g}).\n"
                    "Reduce brick size or widen the date range.")

            # ── Renko bricks ─────────────────────────────────────────────────
            self._safe_status(f"⚙ Building Renko  brick={brick_size:.5g}…", "#f0a500")
            ticks    = ohlcv_to_ticks(df_ohlcv)
            df_renko = build_renko(ticks, brick_size, mode)

            if df_renko is None or df_renko.empty:
                raise ValueError(
                    f"Zero bricks formed with brick={brick_size:.5g}.\n"
                    "Price movement is insufficient. Try a smaller brick size.")

            self.df_renko = df_renko

            # ── Summary ──────────────────────────────────────────────────────
            n    = len(df_renko)
            up_n = int((df_renko["direction"] > 0).sum()) \
                   if "direction" in df_renko.columns \
                   else sum(1 for _,r in df_renko.iterrows()
                            if r["close"] >= r["open"])
            info = (
                f"Symbol  : {symbol}\n"
                f"Source  : {source}\n"
                f"TF      : {tf_key}  ({len(df_ohlcv)} bars)\n"
                f"Brick   : {brick_size:.6g}  [{bm}]\n"
                f"Mode    : {mode}\n"
                f"Bricks  : {n}  (▲{up_n}  ▼{n-up_n})\n"
                f"From    : {df_renko.index[0].strftime('%Y-%m-%d')}\n"
                f"To      : {df_renko.index[-1].strftime('%Y-%m-%d')}"
            )
            b_info = brick_info
            sym    = symbol

            self.after(0, lambda: self._finish_plot(sym, b_info, info))

        except Exception as exc:
            msg = str(exc)
            self.after(0, lambda m=msg: (
                self._status(f"❌  {m}", "#ef5350"),
                self.fetch_btn.configure(state="normal", text="  Fetch & Plot →"),
            ))

    def _finish_plot(self, symbol, brick_info, info_text):
        self._clear_xhair()
        self._bricks = render_renko(
            self.ax, self.df_renko, self.brick_size, symbol, brick_info)
        self.canvas.draw()
        self._status("✅  Chart ready", TV["up"])
        self.info_lbl.configure(text=info_text)
        self.fetch_btn.configure(state="normal", text="  Fetch & Plot →")
        self.export_btn.configure(state="normal")

    # ── Data fetchers ─────────────────────────────────────────────────────────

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
            raise ValueError("Run:  pip install alpaca-trade-api")
        key    = self.alp_key.get().strip()
        secret = self.alp_sec.get().strip()
        if not key or not secret:
            raise ValueError("Enter both Alpaca API Key and Secret.")
        base = ("https://paper-api.alpaca.markets" if self.alp_paper.get()
                else "https://api.alpaca.markets")
        atf  = {"1m":"1Min","5m":"5Min","15m":"15Min",
                "1h":"1Hour","1d":"1Day"}.get(tf, "1Day")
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

    # ── Validation helpers ────────────────────────────────────────────────────

    @staticmethod
    def _to_float(val, name, lo=None, hi=None):
        try:
            v = float(str(val).replace(",", ".").strip())
        except ValueError:
            raise ValueError(f"'{name}' must be a number, got: {val!r}")
        if lo is not None and v < lo:
            raise ValueError(f"'{name}' = {v} is below minimum {lo}")
        if hi is not None and v > hi:
            raise ValueError(f"'{name}' = {v} is above maximum {hi}")
        return v

    @staticmethod
    def _to_int(val, name, lo=None, hi=None):
        try:
            v = int(str(val).strip())
        except ValueError:
            raise ValueError(f"'{name}' must be an integer, got: {val!r}")
        if lo is not None and v < lo:
            raise ValueError(f"'{name}' = {v} below minimum {lo}")
        if hi is not None and v > hi:
            raise ValueError(f"'{name}' = {v} above maximum {hi}")
        return v

    # ── Status helpers ────────────────────────────────────────────────────────

    def _status(self, msg, color="#9098b0"):
        self.status_lbl.configure(text=msg, text_color=color)
        self.update_idletasks()

    def _safe_status(self, msg, color="#9098b0"):
        self.after(0, lambda m=msg, c=color: self._status(m, c))

    # ── Export ────────────────────────────────────────────────────────────────

    def _on_export(self):
        if self.df_renko is None:
            messagebox.showwarning("No Data", "Fetch and plot first.")
            return
        symbol = self.sym_e.get().strip().upper()
        path   = filedialog.asksaveasfilename(
            title="Save Renko CSV",
            defaultextension=".csv",
            filetypes=[("CSV", "*.csv"), ("All", "*.*")],
            initialfile=f"{symbol}_Renko_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
        )
        if not path:
            return
        try:
            out = self.df_renko.copy()
            out.index.name = "brick_close_timestamp"
            out.reset_index(inplace=True)

            first_ts = (self.df_ohlcv.index[0]
                        if self.df_ohlcv is not None
                        else out["brick_close_timestamp"].iloc[0])
            out.insert(0, "brick_open_timestamp",
                       [first_ts] + list(out["brick_close_timestamp"].iloc[:-1]))
            out.insert(0, "brick_num", range(1, len(out) + 1))
            out["symbol"]     = symbol
            out["brick_size"] = self.brick_size
            out["timeframe"]  = self.tf_var.get()

            want = ["brick_num","symbol","timeframe",
                    "brick_open_timestamp","brick_close_timestamp",
                    "open","high","low","close",
                    "brick_size","direction","is_reversal","volume"]
            cols = [c for c in want if c in out.columns]
            cols += [c for c in out.columns if c not in cols]
            out[cols].to_csv(path, index=False)
            messagebox.showinfo("Exported ✓",
                                f"Saved {len(out)} bricks to:\n{path}")
        except Exception as e:
            messagebox.showerror("Export Error", str(e))

    # ── Auto-refresh ──────────────────────────────────────────────────────────

    def _toggle_auto_refresh(self):
        if self.refresh_var.get():
            self._sched_refresh()
        elif self._refresh_job:
            self.after_cancel(self._refresh_job)
            self._refresh_job = None

    def _sched_refresh(self):
        if self.refresh_var.get():
            self._on_fetch()
            self._refresh_job = self.after(30_000, self._sched_refresh)

    # ── Cleanup ───────────────────────────────────────────────────────────────

    def _on_close(self):
        if self._refresh_job:
            self.after_cancel(self._refresh_job)
        plt.close("all")
        self.destroy()


# ── Entry ──────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print("═" * 52)
    print("  Renko Chart Pro  v2")
    print(f"  renkodf : {'✓ loaded' if RENKODF_OK else '✗ using built-in engine'}")
    print("═" * 52)
    RenkoApp().mainloop()
