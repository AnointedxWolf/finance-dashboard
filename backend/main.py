import io
import os
from pathlib import Path

import pandas as pd
import truststore
truststore.inject_into_ssl()

from anthropic import Anthropic
from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env", override=True)

API_KEY = os.getenv("ANTHROPIC_API_KEY")
if not API_KEY:
    raise RuntimeError("ANTHROPIC_API_KEY is not set.")

MODEL = "claude-haiku-4-5-20251001"
DEMO_CSV = PROJECT_ROOT / "data" / "demo.csv"
FRONTEND_DIR = PROJECT_ROOT / "frontend"
REQUIRED_COLUMNS = {"date", "description", "category", "amount"}

client = Anthropic(api_key=API_KEY, max_retries=3)
app = FastAPI(title="Personal Finance Dashboard")

INSIGHTS_TOOL = {
    "name": "submit_insights",
    "description": "Submit financial insights for the spending data.",
    "input_schema": {
        "type": "object",
        "properties": {
            "insights": {"type": "string"},
            "tips": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["insights", "tips"],
    },
}


def load_and_validate(source) -> pd.DataFrame:
    df = pd.read_csv(source)
    # Normalise column names so "Date" and "date" both work
    df.columns = df.columns.str.strip().str.lower()
    missing = REQUIRED_COLUMNS - set(df.columns)
    if missing:
        raise ValueError(f"Missing required columns: {sorted(missing)}")
    if df.empty:
        raise ValueError("CSV contains no data rows.")
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df["amount"] = pd.to_numeric(df["amount"], errors="coerce")
    df = df.dropna(subset=["date", "amount"])
    if df.empty:
        raise ValueError("No valid rows after parsing date and amount columns.")
    return df


def aggregate(df: pd.DataFrame) -> dict:
    # Split into expense rows (negative amount) and income rows (positive)
    expenses = df[df["amount"] < 0].copy()
    income_df = df[df["amount"] > 0].copy()

    # --- Spending by category ---
    # groupby("category") groups rows with the same category together.
    # .sum() totals the amounts within each group, then .abs() flips the
    # negatives to positive so the chart shows dollar values, not -$1450.
    spending_by_category: dict = {}
    if not expenses.empty:
        spending_by_category = (
            expenses.groupby("category")["amount"]
            .sum()
            .abs()
            .round(2)
            .sort_values(ascending=False)
            .to_dict()
        )
        spending_by_category = {k: float(v) for k, v in spending_by_category.items()}

    # --- Monthly cashflow ---
    # dt.to_period("M") collapses 2026-01-03 → Period("2026-01") so every
    # January date lands in the same bucket when we groupby.
    if not expenses.empty:
        expenses["month"] = expenses["date"].dt.to_period("M")
    if not income_df.empty:
        income_df["month"] = income_df["date"].dt.to_period("M")

    monthly_exp = (
        expenses.groupby("month")["amount"].sum().abs().to_dict()
        if not expenses.empty else {}
    )
    monthly_inc = (
        income_df.groupby("month")["amount"].sum().to_dict()
        if not income_df.empty else {}
    )
    months = sorted(set(monthly_exp.keys()) | set(monthly_inc.keys()))
    monthly_cashflow = {
        str(m): {
            "income": round(float(monthly_inc.get(m, 0)), 2),
            "expenses": round(float(monthly_exp.get(m, 0)), 2),
        }
        for m in months
    }

    # --- Top merchants ---
    top_merchants: list = []
    if not expenses.empty:
        exp = expenses.copy()
        exp["abs_amount"] = exp["amount"].abs()
        top_df = (
            exp.groupby("description")
            .agg(total=("abs_amount", "sum"), count=("abs_amount", "count"))
            .reset_index()
            .sort_values("total", ascending=False)
            .head(5)
            .rename(columns={"description": "name"})
        )
        top_df["total"] = top_df["total"].round(2).astype(float)
        top_df["count"] = top_df["count"].astype(int)
        top_merchants = top_df.to_dict("records")

    # --- Summary stats ---
    total_income = round(float(income_df["amount"].sum()), 2) if not income_df.empty else 0.0
    total_expenses = round(float(expenses["amount"].abs().sum()), 2) if not expenses.empty else 0.0
    net_savings = round(total_income - total_expenses, 2)
    savings_rate = round(net_savings / total_income, 4) if total_income > 0 else 0.0

    return {
        "spending_by_category": spending_by_category,
        "monthly_cashflow": monthly_cashflow,
        "top_merchants": top_merchants,
        "summary_stats": {
            "total_income": total_income,
            "total_expenses": total_expenses,
            "net_savings": net_savings,
            "savings_rate": savings_rate,
        },
    }


def get_insights(data: dict) -> dict:
    stats = data["summary_stats"]
    top = [f"{m['name']} (${m['total']:.2f}, {m['count']}x)" for m in data["top_merchants"]]
    prompt = (
        f"3-month spending data:\n"
        f"Spending by category: {data['spending_by_category']}\n"
        f"Monthly cashflow: {data['monthly_cashflow']}\n"
        f"Total income: ${stats['total_income']} | Expenses: ${stats['total_expenses']} | "
        f"Net savings: ${stats['net_savings']} | Savings rate: {stats['savings_rate'] * 100:.1f}%\n"
        f"Top merchants: {', '.join(top)}"
    )
    response = client.messages.create(
        model=MODEL,
        max_tokens=1024,
        tools=[INSIGHTS_TOOL],
        tool_choice={"type": "tool", "name": "submit_insights"},
        system=(
            "You are a friendly personal finance coach. Provide specific, actionable advice. "
            "Be encouraging but honest. Keep insights to 2-3 short paragraphs."
        ),
        messages=[{"role": "user", "content": prompt}],
    )
    tool_block = next((b for b in response.content if b.type == "tool_use"), None)
    if tool_block is None:
        raise ValueError("Claude did not return a tool_use block.")
    return tool_block.input


def build_response(df: pd.DataFrame) -> dict:
    data = aggregate(df)
    try:
        ai = get_insights(data)
        data["insights"] = ai.get("insights", "")
        data["tips"] = ai.get("tips", [])
    except Exception as exc:
        data["insights"] = f"AI insights temporarily unavailable: {exc}"
        data["tips"] = []
    return data


@app.get("/api/demo")
async def load_demo():
    try:
        df = load_and_validate(DEMO_CSV)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Demo data error: {exc}")
    return JSONResponse(build_response(df))


@app.post("/api/upload")
async def upload_csv(file: UploadFile = File(...)):
    if not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only .csv files are accepted.")
    raw = await file.read()
    try:
        # utf-8-sig handles Excel CSVs that start with a BOM (byte-order mark)
        df = load_and_validate(io.StringIO(raw.decode("utf-8-sig")))
    except UnicodeDecodeError:
        raise HTTPException(status_code=422, detail="Could not decode file. Ensure it is UTF-8 encoded.")
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Invalid CSV: {exc}")
    return JSONResponse(build_response(df))


app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
