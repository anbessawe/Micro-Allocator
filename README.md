# micro-allocator

A deterministic micro-investing allocator with a strict Decimal ledger,
paper/live isolation, an AI risk gate that fails safe to VETO, and a Streamlit
dashboard.

## Architecture

- `core/` — deterministic financial engine (no AI/network imports). Handles the
  SQLite ledger, paper vs. live isolation, tax escrow and wash-sale lockouts.
- `ai/` — Ollama risk gate. Defaults to `VETO` on any failure.
- `engines/` — allocation and security-radar engines.
- `ops/` — configuration loader, scorecard and notifications.
- `ui/` — Streamlit dashboard.
- `runner.py` — CLI entry point.

## Setup

```sh
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # then fill in credentials
```

## Usage

```sh
python runner.py                      # normal cycle
python runner.py --simulate-deposit 100
python runner.py --replay 2026-12-01
streamlit run ui/app.py
```

Paper mode (`ALPACA_PAPER=true`) uses `data/paper_ledger.db`. Live mode
(`ALPACA_PAPER=false`) uses `data/live_ledger.db` and requires Alpaca
credentials; live trading is never simulated.

## Tests

```sh
python -m pytest tests/ -q
```
