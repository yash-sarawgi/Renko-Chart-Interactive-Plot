# 📊 Renko Chart Interactive Plot

A high-performance, TradingView-style **Renko charting engine + desktop application** built in Python, designed for traders who want **precision, flexibility, and visual clarity**.

---

## 🚀 Key Features

### 🧠 Core Engine

* Custom-built **RenkoEngine** (stateful, tick-driven)
* Supports:

  * **ATR-based bricks**
  * **Fixed brick size**
  * **% of Previous Day Close (dynamic per day)**
* Wick-aware bricks (TradingView-style)
* Handles multi-brick continuation moves

---

### 📉 Advanced Visualization

* TradingView-inspired UI (dark theme)
* Interactive:

  * Zoom (scroll)
  * Pan (right-drag)
  * Crosshair tracking
  * OHLC hover info
* Real-time **last price marker**
* Dynamic axis scaling

---

### 🧱 Shadow Brick (🔥 Highlight Feature)

* Displays **in-progress Renko brick**
* Shows:

  * Current formation
  * Direction bias
  * Progress toward next brick
* Mimics TradingView “ghost brick” behavior

---

### ⏯ Brick Replay Mode

* Replay price action **bar-by-bar**
* Watch bricks form in real time
* Adjustable speed (0.5× → 50×)
* Ideal for:

  * Strategy testing
  * Market structure understanding

---

### 📡 Data Sources

* **yFinance** (default)
* **Alpaca API** (optional)

Supports:

* Stocks (AAPL, RELIANCE.NS)
* Crypto (BTC-USD)
* Forex (EURUSD=X)

---

### 📤 Export

* Export Renko data to CSV:

  * `open_ts`
  * `close_ts`
  * OHLC
  * direction
  * brick size

---

## ⚙️ Installation

```bash
pip install customtkinter matplotlib yfinance pandas numpy
```

Optional (Alpaca):

```bash
pip install alpaca-trade-api
```

---

## ▶️ Usage

```bash
python renko_chart_app3.py
```

---

## 🧩 How It Works

### 1. Data Processing

* OHLCV data is fetched via API
* Each bar is expanded into synthetic ticks:

  * Bullish: `O → L → H → C`
  * Bearish: `O → H → L → C`

---

### 2. Renko Engine

* Anchor initialized using:

  ```
  floor(price / brick_size) * brick_size
  ```
* Bricks form when price crosses:

  * `+brick_size` → Up brick
  * `-brick_size` → Down brick

---

### 3. Dynamic Brick Logic (% Mode)

* At the start of each trading day:

  ```
  brick_size = prev_day_close × (X / 100)
  ```

---

### 4. Shadow Brick

* Tracks:

  * Current high/low
  * Directional progress
* Displays incomplete brick until confirmation

---

## 🧠 Use Cases

* Trend detection using noise-filtered price action
* Strategy backtesting (Renko-based systems)
* Volatility-adjusted charting
* Visual trade confirmation
* Intraday structure analysis

---

## ⚠️ Limitations

* Tick data is **synthetically generated** from OHLC bars
  → Not true market tick precision

* Reversal logic may differ slightly from TradingView in edge cases

* Large datasets may impact replay performance

---

## 🛠 Roadmap (V4)

* ✅ True TradingView parity (2-brick reversal logic)
* ⏳ Real tick data integration
* ⏳ Strategy backtesting module
* ⏳ Multi-symbol dashboard
* ⏳ Performance optimization (vectorized engine)
* ⏳ Metrics overlay (trend strength, volatility, signals)

---

## 📁 Project Structure

```
renko-chart-pro/
│
├── renko_chart_app3.py   # Main application (UI + engine)
├── renko_chart_app2.py   # Previous version
├── README.md
```

---

## Builder

**Yash Sarawgi**\
CFTe \| CMT Level III\
Trader & Equity Research

---

## Disclaimer

This project is intended for **educational and research purposes
only**.\
It does **not constitute financial advice or trading recommendations**.

---

## Contributing

Contributions, improvements, and feature requests are welcome.

If you find this project useful, consider **starring the repository**.

------------------------------------------------------------------------

## License & Usage Restrictions

This repository is licensed under **CC BY-NC 4.0**.

See the `LICENSE` file for details.
