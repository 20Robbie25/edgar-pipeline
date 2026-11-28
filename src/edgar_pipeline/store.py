"""SQLite persistence for companies, filings, financial facts, and ratios."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS companies (
    cik TEXT PRIMARY KEY,
    ticker TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    exchange TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS filings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cik TEXT NOT NULL REFERENCES companies(cik) ON DELETE CASCADE,
    accession_number TEXT NOT NULL,
    form TEXT NOT NULL,
    filing_date TEXT NOT NULL,
    report_date TEXT,
    primary_document TEXT,
    accepted_at TEXT,
    UNIQUE (accession_number)
);

CREATE INDEX IF NOT EXISTS idx_filings_cik_date ON filings (cik, filing_date DESC);

CREATE TABLE IF NOT EXISTS financial_facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cik TEXT NOT NULL REFERENCES companies(cik) ON DELETE CASCADE,
    concept TEXT NOT NULL,
    fiscal_year INTEGER NOT NULL,
    fiscal_period TEXT NOT NULL,
    end_date TEXT NOT NULL,
    value REAL NOT NULL,
    unit TEXT NOT NULL DEFAULT 'USD',
    form TEXT,
    filed_date TEXT,
    UNIQUE (cik, concept, fiscal_year, fiscal_period, end_date)
);

CREATE INDEX IF NOT EXISTS idx_facts_cik_concept ON financial_facts (cik, concept, fiscal_year);

CREATE TABLE IF NOT EXISTS financial_ratios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cik TEXT NOT NULL REFERENCES companies(cik) ON DELETE CASCADE,
    fiscal_year INTEGER NOT NULL,
    net_margin REAL,
    debt_to_assets REAL,
    yoy_revenue_growth REAL,
    computed_at TEXT NOT NULL,
    UNIQUE (cik, fiscal_year)
);

CREATE TABLE IF NOT EXISTS ingest_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    tickers TEXT,
    companies_upserted INTEGER DEFAULT 0,
    filings_upserted INTEGER DEFAULT 0,
    facts_upserted INTEGER DEFAULT 0,
    error TEXT
);
"""


def utcnow() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


class Store:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        try:
            yield self._conn
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    def upsert_company(
        self,
        cik: str,
        ticker: str,
        name: str,
        exchange: str | None = None,
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO companies (cik, ticker, name, exchange, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(cik) DO UPDATE SET
                ticker = excluded.ticker,
                name = excluded.name,
                exchange = excluded.exchange,
                updated_at = excluded.updated_at
            """,
            (cik, ticker, name, exchange, utcnow()),
        )
        self._conn.commit()

    def upsert_filing(self, filing: dict[str, Any]) -> None:
        self._conn.execute(
            """
            INSERT INTO filings (
                cik, accession_number, form, filing_date, report_date,
                primary_document, accepted_at
            )
            VALUES (:cik, :accession_number, :form, :filing_date, :report_date,
                    :primary_document, :accepted_at)
            ON CONFLICT(accession_number) DO UPDATE SET
                form = excluded.form,
                filing_date = excluded.filing_date,
                report_date = excluded.report_date,
                primary_document = excluded.primary_document,
                accepted_at = excluded.accepted_at
            """,
            filing,
        )
        self._conn.commit()

    def upsert_fact(self, fact: dict[str, Any]) -> None:
        self._conn.execute(
            """
            INSERT INTO financial_facts (
                cik, concept, fiscal_year, fiscal_period, end_date,
                value, unit, form, filed_date
            )
            VALUES (:cik, :concept, :fiscal_year, :fiscal_period, :end_date,
                    :value, :unit, :form, :filed_date)
            ON CONFLICT(cik, concept, fiscal_year, fiscal_period, end_date) DO UPDATE SET
                value = excluded.value,
                unit = excluded.unit,
                form = excluded.form,
                filed_date = excluded.filed_date
            """,
            fact,
        )
        self._conn.commit()

    def replace_ratios(self, cik: str, rows: list[dict[str, Any]]) -> None:
        with self.transaction() as conn:
            conn.execute("DELETE FROM financial_ratios WHERE cik = ?", (cik,))
            conn.executemany(
                """
                INSERT INTO financial_ratios (
                    cik, fiscal_year, net_margin, debt_to_assets,
                    yoy_revenue_growth, computed_at
                )
                VALUES (:cik, :fiscal_year, :net_margin, :debt_to_assets,
                        :yoy_revenue_growth, :computed_at)
                """,
                rows,
            )

    def start_ingest_run(self, tickers: list[str]) -> int:
        cur = self._conn.execute(
            """
            INSERT INTO ingest_runs (started_at, status, tickers)
            VALUES (?, 'running', ?)
            """,
            (utcnow(), ",".join(tickers)),
        )
        self._conn.commit()
        return int(cur.lastrowid)

    def finish_ingest_run(
        self,
        run_id: int,
        status: str,
        companies: int = 0,
        filings: int = 0,
        facts: int = 0,
        error: str | None = None,
    ) -> None:
        self._conn.execute(
            """
            UPDATE ingest_runs
            SET finished_at = ?, status = ?, companies_upserted = ?,
                filings_upserted = ?, facts_upserted = ?, error = ?
            WHERE id = ?
            """,
            (utcnow(), status, companies, filings, facts, error, run_id),
        )
        self._conn.commit()

    def list_companies(self) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT cik, ticker, name, exchange, updated_at FROM companies ORDER BY ticker"
        ).fetchall()
        return [dict(r) for r in rows]

    def get_company(self, ticker: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT cik, ticker, name, exchange, updated_at FROM companies WHERE ticker = ?",
            (ticker,),
        ).fetchone()
        return dict(row) if row else None

    def list_filings(self, cik: str, limit: int = 25) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            """
            SELECT accession_number, form, filing_date, report_date,
                   primary_document, accepted_at
            FROM filings
            WHERE cik = ?
            ORDER BY filing_date DESC, accession_number DESC
            LIMIT ?
            """,
            (cik, limit),
        ).fetchall()
        return [dict(r) for r in rows]

    def list_facts(self, cik: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            """
            SELECT concept, fiscal_year, fiscal_period, end_date, value, unit, form, filed_date
            FROM financial_facts
            WHERE cik = ?
            ORDER BY fiscal_year DESC, concept
            """,
            (cik,),
        ).fetchall()
        return [dict(r) for r in rows]

    def list_ratios(self, cik: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            """
            SELECT fiscal_year, net_margin, debt_to_assets, yoy_revenue_growth, computed_at
            FROM financial_ratios
            WHERE cik = ?
            ORDER BY fiscal_year DESC
            """,
            (cik,),
        ).fetchall()
        return [dict(r) for r in rows]

    def facts_by_concept(self, cik: str) -> dict[str, dict[int, float]]:
        rows = self._conn.execute(
            """
            SELECT concept, fiscal_year, value
            FROM financial_facts
            WHERE cik = ? AND fiscal_period = 'FY'
            """,
            (cik,),
        ).fetchall()
        out: dict[str, dict[int, float]] = {}
        for row in rows:
            out.setdefault(row["concept"], {})[int(row["fiscal_year"])] = float(row["value"])
        return out
