# Personal Finance Dashboard

Portfolio project #5 — a web app that loads a CSV of bank transactions, aggregates them with **Pandas**, and asks **Claude** for personalised financial insights.

## Features

- Load 90-transaction demo dataset or upload your own bank CSV
- Spending breakdown by category (horizontal bar chart)
- Month-by-month income vs. expenses (line chart)
- Top-5 merchants by total spend
- AI-generated insights and actionable tips via Claude Haiku
- Drag-and-drop CSV upload

## Stack

| Layer     | Technology |
|-----------|------------|
| Backend   | Python · FastAPI · Pandas · Anthropic SDK |
| Frontend  | Vanilla JS · Chart.js (CDN) |
| AI        | `claude-haiku-4-5-20251001` with tool use |

## Setup

```bash
python -m venv venv
venv\Scripts\activate        # Windows
pip install -r requirements.txt
cp .env.example .env         # add your ANTHROPIC_API_KEY
uvicorn backend.main:app --port 8003
```

Open http://localhost:8003

## CSV Format

Your CSV must have these four columns (header names are case-insensitive):

```
date,description,category,amount
2026-01-15,Paycheck - Acme Corp,Income,3200.00
2026-01-15,Rent Payment,Housing,-1450.00
2026-01-16,Whole Foods,Groceries,-94.27
```

- **date** — any format `pandas.to_datetime` understands (`YYYY-MM-DD` recommended)
- **description** — merchant or payee name
- **category** — free text; used for grouping (`Income`, `Housing`, `Groceries`, etc.)
- **amount** — positive = income, negative = expense

## How it works

1. FastAPI receives the CSV (file upload or reads `data/demo.csv`)
2. Pandas loads it into a **DataFrame** and runs three aggregations:
   - `groupby("category").sum()` → spending by category
   - `dt.to_period("M")` + `groupby("month")` → monthly cashflow
   - `groupby("description").agg(...)` → top merchants
3. The aggregated totals are sent to Claude Haiku using **tool use** — Claude is forced to return a validated JSON object (no free-form text parsing needed)
4. The response is returned as JSON; Chart.js renders the two charts in the browser

## Project structure

```
finance-dashboard/
├── backend/
│   └── main.py        # FastAPI app, Pandas aggregations, Claude insights
├── frontend/
│   └── index.html     # Single-file UI — Chart.js, drag-drop, fetch calls
├── data/
│   └── demo.csv       # 90-transaction sample dataset (Jan–Mar 2026)
├── requirements.txt
└── .env.example
```
