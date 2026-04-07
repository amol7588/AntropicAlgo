"""
Trade Journal — writes completed live trades to a daily Excel file.

File naming: journals/live_journal_YYYY-MM-DD.xlsx
Each completed trade (after full entry+exit cycle) is appended as a new row.
The file is created on the first trade of the day; subsequent trades append rows.
"""

import os
from datetime import datetime
from typing import Any, Dict, Optional

try:
    import openpyxl
    from openpyxl.styles import (
        Font, PatternFill, Alignment, Border, Side
    )
    from openpyxl.utils import get_column_letter
    OPENPYXL_AVAILABLE = True
except ImportError:
    OPENPYXL_AVAILABLE = False
    print("⚠️  openpyxl not installed — trade journal disabled. Run: pip install openpyxl")

import logger_utils
logger = logger_utils.get_logger("Journal")

JOURNAL_DIR = "journals"

# ── Column definitions ───────────────────────────────────────────────────────
COLUMNS = [
    "Date",
    "Entry Time",
    "Exit Time",
    "Strategy",
    "Setup / Direction",
    "Trade Symbol",
    "Spot Entry",
    "Spot Target",
    "Spot SL",
    "Spot Exit",
    "Option Symbol",
    "Option Entry (₹)",
    "Option Exit (₹)",
    "Quantity",
    "Gross P&L (₹)",
    "Option Points",
    "Outcome",
    "Notes",
]

# ── Colour palette ───────────────────────────────────────────────────────────
HEADER_BG  = "1E293B"   # dark slate
HEADER_FG  = "F1F5F9"   # near-white
WIN_BG     = "14532D"   # dark green
WIN_FG     = "86EFAC"   # light green text
LOSS_BG    = "7F1D1D"   # dark red
LOSS_FG    = "FCA5A5"   # light red text
NEUTRAL_BG = "1E293B"   # slate (for MANUAL / other)
NEUTRAL_FG = "CBD5E1"
ROW_EVEN   = "0F172A"
ROW_ODD    = "1E293B"
ROW_FG     = "E2E8F0"


def _thin_border():
    side = Side(style="thin", color="334155")
    return Border(left=side, right=side, top=side, bottom=side)


def _journal_path(date_str: Optional[str] = None) -> str:
    """Return the journal file path for a given date (default: today)."""
    os.makedirs(JOURNAL_DIR, exist_ok=True)
    d = date_str or datetime.now().strftime("%Y-%m-%d")
    return os.path.join(JOURNAL_DIR, f"live_journal_{d}.xlsx")


def _create_workbook(path: str):
    """Create a new workbook with header row and column widths."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Live Trade Journal"

    # ── Header row ──────────────────────────────────────────────────────────
    header_fill   = PatternFill("solid", fgColor=HEADER_BG)
    header_font   = Font(name="Calibri", bold=True, color=HEADER_FG, size=11)
    header_align  = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for col_idx, col_name in enumerate(COLUMNS, start=1):
        cell = ws.cell(row=1, column=col_idx, value=col_name)
        cell.font   = header_font
        cell.fill   = header_fill
        cell.alignment = header_align
        cell.border = _thin_border()

    ws.row_dimensions[1].height = 30

    # ── Column widths ────────────────────────────────────────────────────────
    col_widths = [12, 14, 14, 14, 16, 28, 12, 12, 12, 12, 32, 16, 15, 10, 14, 14, 12, 28]
    for idx, width in enumerate(col_widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width

    # Freeze header row
    ws.freeze_panes = "A2"

    wb.save(path)
    logger.info(f"📓 Created new trade journal: {path}")
    return wb


def _outcome_colors(outcome: str):
    outcome_upper = (outcome or "").upper()
    if "WIN" in outcome_upper:
        return WIN_BG, WIN_FG
    if "LOSS" in outcome_upper:
        return LOSS_BG, LOSS_FG
    return NEUTRAL_BG, NEUTRAL_FG


def append_trade(trade: Dict[str, Any]) -> bool:
    """
    Append one completed trade to today's Excel journal.

    Expected keys in `trade` dict (all optional except entry_time):
        entry_time      str   "YYYY-MM-DD HH:MM:SS"
        exit_time       str   "YYYY-MM-DD HH:MM:SS"
        strategy        str   e.g. "SMC Live"
        setup           str   e.g. "Bullish Order Block" | "Bearish OB"
        trade_symbol    str   e.g. "NSE:NIFTY50-INDEX"
        spot_entry      float
        spot_target     float
        spot_sl         float
        spot_exit       float
        option_symbol   str
        option_entry    float
        option_exit     float
        quantity        int
        gross_pnl       float
        option_points   float
        outcome         str   e.g. "WIN" | "LOSS" | "MANUAL"
        notes           str
    """
    if not OPENPYXL_AVAILABLE:
        logger.warning("⚠️  openpyxl unavailable — skipping journal entry.")
        return False

    try:
        # ── Determine file path for today ────────────────────────────────────
        entry_time_raw = trade.get("entry_time", "")
        date_str = str(entry_time_raw)[:10] if entry_time_raw else datetime.now().strftime("%Y-%m-%d")
        path = _journal_path(date_str)

        # ── Load or create workbook ──────────────────────────────────────────
        if os.path.exists(path):
            wb = openpyxl.load_workbook(path)
            ws = wb.active
        else:
            _create_workbook(path)
            wb = openpyxl.load_workbook(path)
            ws = wb.active

        row_num = ws.max_row + 1
        is_even = (row_num % 2 == 0)

        outcome = trade.get("outcome", "")
        bg_hex, fg_hex = _outcome_colors(outcome)
        row_bg   = PatternFill("solid", fgColor=bg_hex)
        row_font = Font(name="Calibri", color=fg_hex, size=10)
        center   = Alignment(horizontal="center", vertical="center")
        left_a   = Alignment(horizontal="left",   vertical="center")

        # ── Build row values (order matches COLUMNS list) ────────────────────
        opt_entry = trade.get("option_entry") or 0
        opt_exit  = trade.get("option_exit")  or 0
        qty       = trade.get("quantity")     or 0

        # Calculate gross P&L from option prices if not explicitly provided
        gross_pnl = trade.get("gross_pnl")
        if gross_pnl is None and opt_entry and opt_exit and qty:
            gross_pnl = round((opt_exit - opt_entry) * qty, 2)

        opt_points = trade.get("option_points")
        if opt_points is None and opt_entry and opt_exit:
            opt_points = round(opt_exit - opt_entry, 2)

        direction = trade.get("setup", "")
        if not direction:
            direction = f"{(trade.get('type') or trade.get('direction', '')).title()} OB"

        values = [
            date_str,                                              # Date
            str(entry_time_raw)[11:19] if entry_time_raw else "", # Entry Time
            str(trade.get("exit_time", ""))[11:19],               # Exit Time
            trade.get("strategy", "SMC Live"),                     # Strategy
            direction,                                             # Setup / Direction
            trade.get("trade_symbol", trade.get("symbol", "")),    # Trade Symbol
            trade.get("spot_entry",  trade.get("entry", "")),      # Spot Entry
            trade.get("spot_target", trade.get("target", "")),     # Spot Target
            trade.get("spot_sl",     trade.get("sl", "")),         # Spot SL
            trade.get("spot_exit",   trade.get("exit_price", "")), # Spot Exit
            trade.get("option_symbol", ""),                        # Option Symbol
            opt_entry if opt_entry is not None else "",            # Option Entry
            opt_exit if opt_exit is not None else "",              # Option Exit
            qty if qty is not None else "",                        # Quantity
            gross_pnl if gross_pnl is not None else "",            # Gross P&L
            opt_points if opt_points is not None else "",          # Option Points
            outcome,                                               # Outcome
            trade.get("notes", ""),                                # Notes
        ]

        for col_idx, val in enumerate(values, start=1):
            cell = ws.cell(row=row_num, column=col_idx, value=val)
            cell.fill   = row_bg
            cell.font   = row_font
            cell.border = _thin_border()
            cell.alignment = left_a if col_idx in (6, 11, 18) else center

        ws.row_dimensions[row_num].height = 22

        wb.save(path)
        logger.info(f"✅ Trade journal entry written → {path} (row {row_num}) | {outcome}")
        return True

    except Exception as e:
        logger.error(f"❌ Trade journal write failed: {e}")
        return False


def get_journal_path_for_date(date_str: Optional[str] = None) -> str:
    """Return the journal file path for a given date (YYYY-MM-DD)."""
    return _journal_path(date_str)
