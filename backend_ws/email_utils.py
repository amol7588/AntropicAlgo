import smtplib
import os
import time
from typing import Dict, List, Optional, Any
import requests
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email import encoders
import fyers_config
from datetime import datetime

# Global state for throttling
_last_sent_times: Dict[str, float] = {}

# Throttling configuration (seconds)
# Alerts in this list will be throttled if sent within the specified interval
THROTTLE_CONFIG = {
    "ENTRY": 30,
    "EXIT": 30,
    "AVERAGE": 30,
    "HEARTBEAT": 60,
    "DURATION_ALERT": 300, # 5 mins
    "ERROR_WEBSOCKET_ERROR": 60,
    "ERROR_CRITICAL": 0,    # No throttle for critical errors
    "RISK_LIMIT": 0,         # No throttle for risk limits
    "SCANNER": 1800,          # 30 mins throttle per symbol
    "EOD": 0                  # No throttle — only fires once per day
}

# Persistent tracking for scanners to avoid duplicate emails for same symbol in short period
SENT_SCANNER_ALERTS = {} 

def _should_throttle(alert_type):
    """
    Check if an alert should be throttled based on its type and last sent time
    """
    now = time.time()
    interval = THROTTLE_CONFIG.get(alert_type, 10) # Default 10s throttle
    
    if interval == 0:
        return False
        
    last_sent = _last_sent_times.get(alert_type, 0)
    if now - last_sent < interval:
        return True
        
    _last_sent_times[alert_type] = now
    return False

def _send_email_common(msg, alert_type="ALERT", attachments=None):
    """
    Common helper to send email using configured SMTP settings
    """
    if _should_throttle(alert_type):
        print(f"DEBUG: Throttling {alert_type} email (sent too recently).")
        return False

    sender_email, sender_password, receiver_email, smtp_server, smtp_port = fyers_config.get_email_config()
    
    if not sender_email or not sender_password or not receiver_email:
        print(f"DEBUG: Email credentials not configured. Skipping {alert_type} email.")
        return False
        
    try:
        # Handle attachments if any
        if attachments:
            for file_path in attachments:
                if os.path.exists(file_path):
                    with open(file_path, "rb") as attachment:
                        part = MIMEBase("application", "octet-stream")
                        part.set_payload(attachment.read())
                        encoders.encode_base64(part)
                        part.add_header(
                            "Content-Disposition",
                            f"attachment; filename= {os.path.basename(file_path)}",
                        )
                        msg.attach(part)
                else:
                    print(f"WARNING: Attachment file {file_path} not found.")

        # Use a 10s timeout to prevent hanging the event loop/server
        server = smtplib.SMTP(smtp_server, smtp_port, timeout=10)
        server.starttls()
        server.login(sender_email, sender_password)
        text = msg.as_string()
        server.sendmail(sender_email, receiver_email, text)
        server.quit()
        
        print(f"✅ {alert_type} email alert sent to {receiver_email}")
        return True
    except Exception as e:
        print(f"❌ Failed to send {alert_type} email alert: {str(e)}")
        return False

def send_signal_email(trade_data, alert_type="ENTRY"):
    """
    Send an email notification for Entry or Exit alerts
    """
    sender_email, _, receiver_email, _, _ = fyers_config.get_email_config()
    
    msg = MIMEMultipart()
    msg['From'] = f"Algo Trading <{sender_email}>"
    msg['To'] = receiver_email
    
    if alert_type == "ENTRY":
        msg['Subject'] = f"🚀 SMC ENTRY: {trade_data.get('type', 'N/A').upper()} @ {trade_data.get('entry', 0)}"
        body = f"""
        🔔 NEW SMC TRADE DETECTED
        -------------------------
        Symbol: {trade_data.get('symbol', 'NIFTY')}
        Type: {trade_data.get('type', '').upper()}
        
        Spot Entry: {trade_data.get('entry')}
        Target: {trade_data.get('target')}
        Stop Loss: {trade_data.get('sl')}
        
        [Option Details]
        Strike: {trade_data.get('strike_price')}
        Est. Entry: {trade_data.get('option_entry')}
        Quantity: {trade_data.get('quantity')}
        
        Time: {trade_data.get('entry_time')}
        -------------------------
        Monitoring for exit...
        """
    elif alert_type == "AVERAGE":
        msg['Subject'] = f"📊 SMC AVERAGE: {trade_data.get('type', '').upper()} @ {trade_data.get('entry')}"
        body = f"""
        📊 SMC TRADE AVERAGED
        -------------------------
        Symbol: {trade_data.get('symbol', 'NIFTY')}
        Type: {trade_data.get('type', '').upper()}
        
        New Avg Spot: {trade_data.get('entry')}
        Target: {trade_data.get('target')}
        Stop Loss: {trade_data.get('sl')}
        
        [Option Details]
        Strike: {trade_data.get('strike_price')}
        New Avg Premium: {trade_data.get('option_avg_entry')}
        Total Quantity: {trade_data.get('quantity')}
        
        Time: {trade_data.get('average_time') or datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
        -------------------------
        Monitoring for exit...
        """
    else:
        # Calculate more accurate cash P&L if option prices exist
        opt_entry = trade_data.get('option_avg_entry') or trade_data.get('option_entry', 0)
        opt_exit = trade_data.get('option_exit', 0)
        qty = trade_data.get('quantity', 1)
        
        if opt_exit and opt_entry:
            cash_pnl = round((opt_exit - opt_entry) * qty, 2)
        else:
            # Fallback to points based estimate
            cash_pnl = round(trade_data.get('points', 0) * trade_data.get('delta', 1.0) * qty, 2)

        msg['Subject'] = f"✅ SMC EXIT: {trade_data.get('outcome')} ({trade_data.get('points')} pts)"
        body = f"""
        🏁 SMC TRADE CLOSED
        -------------------------
        Outcome: {trade_data.get('outcome')}
        Total Points: {trade_data.get('points')}
        
        [Financials]
        Estimated P&L: ₹{cash_pnl}
        Option Entry: {opt_entry}
        Option Exit: {opt_exit}
        Quantity: {qty}
        
        [Prices]
        Entry Spot: {trade_data.get('entry')}
        Exit Spot: {trade_data.get('exit_price')}
        Exit Time: {trade_data.get('exit_time')}
        -------------------------
        """
    
    msg.attach(MIMEText(body, 'plain'))
    return _send_email_common(msg, alert_type)

def send_system_check_email(system_status=None):
    """
    Send a comprehensive system check email
    """
    sender_email, _, receiver_email, _, _ = fyers_config.get_email_config()
    
    msg = MIMEMultipart()
    msg['From'] = f"Algo System Monitor 🛡️ <{sender_email}>"
    msg['To'] = receiver_email
    msg['Subject'] = f"🛡️ SYSTEM CHECK: Algo Trading | {datetime.now().strftime('%I:%M %p')}"
    
    auth_status = "Authenticated ✅" if fyers_config.is_authenticated() else "Not Authenticated ❌"
    
    # Extract status info if provided
    trading_status = "Inactive ⚪"
    pnl_str = "₹0.00"
    pos_count = 0
    signals_count = 0
    
    if system_status:
        trading_status = "Active 🟢" if system_status.get('is_live') else "Stopped 🔴"
        if system_status.get('is_daily_halted'): trading_status = "HALTED 🚫"
        
        pnl = system_status.get('daily_realized_pnl', 0.0)
        pnl_str = f"₹{pnl:,.2f}"
        pos_count = len(system_status.get('live_positions', []))
        signals_count = len(system_status.get('signal_history', []))

    body = f"""
    📊 ALGO SYSTEM STATUS CHECK
    ---------------------------------------
    Time: {datetime.now().strftime('%d %b %Y, %I:%M:%S %p')}
    
    [Trading Status]
    Session: {trading_status}
    Fyers API: {auth_status}
    
    [Performance Today]
    Realized P&L: {pnl_str}
    Open Positions: {pos_count}
    Total Signals: {signals_count}
    
    [Backend Info]
    Dashboard: {fyers_config.FRONTEND_DASHBOARD_URL}
    Environment: {os.getenv("APP_ENV", "local").upper()}
    ---------------------------------------
    This is an automated 15-minute integrity check.
    """
    
    msg.attach(MIMEText(body, 'plain'))
    return _send_email_common(msg, "HEARTBEAT") # Keep THROTTLE_CONFIG key as HEARTBEAT

def send_eod_email(summary_data, attachment_path=None):
    """
    Send an End of Day summary email with PNL
    """
    sender_email, _, receiver_email, _, _ = fyers_config.get_email_config()
    
    try:
        msg = MIMEMultipart("mixed")
        msg['From'] = f"Algo Trading 🤖 <{sender_email}>"
        msg['To'] = receiver_email
        
        ts = datetime.now().strftime("%d %b %Y")
        pnl = summary_data.get('cash_pl', 0)
        pnl_color = "#22c55e" if pnl >= 0 else "#ef4444"
        pnl_symbol = "+" if pnl >= 0 else ""
        
        msg['Subject'] = f"🏁 Day Done: {pnl_symbol}₹{pnl:.2f} P&L | {ts}"
        
        # Build per-trade rows
        trades = summary_data.get('trades', [])
        trade_rows_html = ""
        trade_rows_plain = ""
        for idx, t in enumerate(trades, 1):
            outcome = t.get('outcome', '')
            pts = t.get('points', 0) or 0
            cash = t.get('cash_pl', 0) or 0
            is_win = 'WIN' in outcome
            row_color = "#22c55e" if is_win else ("#ef4444" if 'LOSS' in outcome else "#94a3b8")
            pts_str = f"{'+' if pts >= 0 else ''}{pts:.1f}"
            cash_str = f"{'+' if cash >= 0 else ''}₹{cash:,.2f}"
            entry_time = t.get('entry_time', '')[-8:] if t.get('entry_time') else '-'
            exit_time  = t.get('exit_time',  '')[-8:] if t.get('exit_time')  else '-'
            trade_rows_html += f"""
                <tr style="border-top:1px solid #1e293b;">
                  <td style="padding:7px 6px;color:#64748b;">{idx}</td>
                  <td style="padding:7px 6px;color:#e2e8f0;">{t.get('type','').upper()}</td>
                  <td style="padding:7px 6px;color:#94a3b8;">{entry_time}</td>
                  <td style="padding:7px 6px;color:#94a3b8;">{exit_time}</td>
                  <td style="padding:7px 6px;color:{row_color};font-weight:bold;">{outcome}</td>
                  <td style="padding:7px 6px;text-align:right;color:{row_color};font-weight:bold;">{pts_str} pts</td>
                  <td style="padding:7px 6px;text-align:right;color:{row_color};">{cash_str}</td>
                </tr>"""
            trade_rows_plain += f"  {idx}. {t.get('type','').upper()} | {entry_time}→{exit_time} | {outcome} | {pts_str} pts | {cash_str}\n"

        trade_table_html = ""
        if trade_rows_html:
            trade_table_html = f"""
            <div style="margin-bottom:20px;">
              <p style="margin:0 0 8px;font-size:13px;color:#94a3b8;font-weight:bold;">Trade Breakdown</p>
              <table width="100%" style="font-size:12px;border-collapse:collapse;background:#0f172a;
                                         border-radius:8px;overflow:hidden;">
                <thead>
                  <tr style="background:#1e293b;">
                    <th style="padding:8px 6px;text-align:left;color:#64748b;">#</th>
                    <th style="padding:8px 6px;text-align:left;color:#64748b;">Type</th>
                    <th style="padding:8px 6px;text-align:left;color:#64748b;">Entry</th>
                    <th style="padding:8px 6px;text-align:left;color:#64748b;">Exit</th>
                    <th style="padding:8px 6px;text-align:left;color:#64748b;">Outcome</th>
                    <th style="padding:8px 6px;text-align:right;color:#64748b;">Points</th>
                    <th style="padding:8px 6px;text-align:right;color:#64748b;">P&L</th>
                  </tr>
                </thead>
                <tbody>{trade_rows_html}</tbody>
              </table>
            </div>"""

        # HTML body
        html_msg = MIMEMultipart("alternative")
        html_body = f"""
        <html><body style="font-family:Arial,sans-serif;background:#0f172a;color:#e2e8f0;padding:30px;">
          <div style="max-width:620px;margin:0 auto;background:#1e293b;border-radius:12px;
                      border:1px solid #334155;padding:28px;">

            <div style="font-size:28px;margin-bottom:4px;">📊</div>
            <h2 style="margin:0 0 6px;color:#f8fafc;font-size:20px;">Trading Day Complete</h2>
            <p style="margin:0 0 20px;color:#94a3b8;font-size:13px;">{ts} • Done for the day</p>

            <div style="background:#0f172a;border-radius:8px;padding:20px;margin-bottom:20px;text-align:center;">
              <p style="margin:0 0 4px;font-size:14px;color:#94a3b8;">Total Realized P&L</p>
              <h1 style="margin:0;font-size:36px;color:{pnl_color};">{pnl_symbol}₹{pnl:,.2f}</h1>
            </div>

            <div style="background:#1a1a2e;border:1px solid #334155;border-radius:8px;padding:14px;
                        margin-bottom:20px;">
              <table width="100%" style="font-size:14px;border-collapse:collapse;">
                <tr>
                  <td style="padding:8px 0;color:#64748b;">Total Trades</td>
                  <td style="text-align:right;color:#e2e8f0;font-weight:bold;">{summary_data.get('total_trades', 0)}</td>
                </tr>
                <tr>
                  <td style="padding:8px 0;color:#64748b;">Wins / Losses</td>
                  <td style="text-align:right;color:#e2e8f0;">
                    <span style="color:#22c55e;">{summary_data.get('wins', 0)}W</span> /
                    <span style="color:#ef4444;">{summary_data.get('losses', 0)}L</span>
                  </td>
                </tr>
                <tr>
                  <td style="padding:8px 0;color:#64748b;">Win Rate</td>
                  <td style="text-align:right;color:#e2e8f0;font-weight:bold;">{summary_data.get('win_rate', 0)}%</td>
                </tr>
                <tr>
                  <td style="padding:8px 0;color:#64748b;">Total Points</td>
                  <td style="text-align:right;color:{pnl_color};font-weight:bold;">{summary_data.get('total_points', 0):.2f} pts</td>
                </tr>
              </table>
            </div>

            {trade_table_html}

            <p style="margin:0;font-size:11px;color:#475569;text-align:center;">
              This is an automated EOD report from your SMC Live Terminal &nbsp;|&nbsp; {ts}
            </p>
          </div>
        </body></html>
        """
        
        plain_body = (
            f"Trading Day Complete - {ts}\n"
            f"----------------------------\n"
            f"Total P&L: {pnl_symbol}₹{pnl:.2f}\n"
            f"Total Trades: {summary_data.get('total_trades', 0)}\n"
            f"Wins: {summary_data.get('wins', 0)}\n"
            f"Losses: {summary_data.get('losses', 0)}\n"
            f"Win Rate: {summary_data.get('win_rate', 0)}%\n"
            f"Total Points: {summary_data.get('total_points', 0):.2f}\n"
            f"----------------------------\n"
            + (f"Trade Breakdown:\n{trade_rows_plain}" if trade_rows_plain else "")
            + "Done for the day."
        )

        html_msg.attach(MIMEText(plain_body, 'plain'))
        html_msg.attach(MIMEText(html_body, 'html'))
        msg.attach(html_msg)
        
        attachments = [attachment_path] if attachment_path else None
        return _send_email_common(msg, "EOD", attachments)
    except Exception as e:
        print(f"❌ Failed to prepare EOD email: {str(e)}")
        return False

def send_duration_alert(trade_data, duration_mins):
    """
    Send an email if a trade is open for more than the specified duration.
    """
    sender_email, _, receiver_email, _, _ = fyers_config.get_email_config()
        
    msg = MIMEMultipart()
    msg['From'] = f"Algo Trading <{sender_email}>"
    msg['To'] = receiver_email
    msg['Subject'] = f"⏳ LONG TRADE ALERT: Open > {duration_mins} mins"
    
    body = f"""
    ⏳ LONG RUNNING TRADE DETECTED
    -------------------------
    The following trade has been open for {duration_mins} minutes:
    
    Symbol: {trade_data.get('symbol', 'NIFTY')}
    Type: {str(trade_data.get('type', '')).upper()}
    Option: {trade_data.get('option_symbol', '')}
    
    Entry Time: {trade_data.get('entry_time', '')}
    Spot Entry: {trade_data.get('entry', '')}
    Option Entry: {trade_data.get('option_entry', '')}
    Quantity: {trade_data.get('quantity', '')}
    -------------------------
    Please review the position.
    """
    
    msg.attach(MIMEText(body, 'plain'))
    return _send_email_common(msg, "DURATION_ALERT")

def send_error_email(error_msg, category="CRITICAL"):
    """
    Send a system error email to the user
    """
    sender_email, _, receiver_email, _, _ = fyers_config.get_email_config()
    
    msg = MIMEMultipart()
    msg['From'] = f"Algo System Alert ⚠️ <{sender_email}>"
    msg['To'] = receiver_email
    msg['Subject'] = f"⚠️ SYSTEM {category}: Algo Trading Alert"
    
    body = f"""
    ⚠️ SYSTEM ALERT - {category}
    -------------------------
    Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
    
    The trading system encountered an issue:
    
    {error_msg}
    
    -------------------------
    Please check the server logs and terminal status immediately.
    """
    
    msg.attach(MIMEText(body, 'plain'))
    return _send_email_common(msg, f"ERROR_{category}")

def send_daily_limit_email(limit_type, current_val, limit_val):
    """
    Send an email when a daily risk limit is hit
    """
    sender_email, _, receiver_email, _, _ = fyers_config.get_email_config()
    
    msg = MIMEMultipart()
    msg['From'] = f"Risk Management 🛡️ <{sender_email}>"
    msg['To'] = receiver_email
    
    limit_name = "DAILY LOSS" if limit_type == "DAILY_LOSS" else "MAX TRADES"
    msg['Subject'] = f"🛡️ RISK LIMIT HIT: {limit_name}"
    
    body = f"""
    🛑 RISK MANAGEMENT ALERT
    -------------------------
    Limit Type: {limit_name}
    Current Value: {current_val}
    Limit Value: {limit_val}
    
    Trading has been HALTED for the rest of the day to protect capital.
    -------------------------
    Restart the session tomorrow or reset the Daily Guard if you wish to continue.
    """
    
    msg.attach(MIMEText(body, 'plain'))
    return _send_email_common(msg, "RISK_LIMIT")

def send_startup_notification():
    """
    Send a notification when the trading server starts up
    """
    sender_email, _, receiver_email, _, _ = fyers_config.get_email_config()
    
    # Get Public IP for remote monitoring
    try:
        public_ip = requests.get('https://api.ipify.org', timeout=5).text
    except Exception:
        public_ip = "Unknown (API Failed)"
        
    auth_status = "Authenticated ✅" if fyers_config.is_authenticated() else "Not Authenticated ❌"
    env = os.getenv("APP_ENV", "local").upper()
    
    msg = MIMEMultipart()
    msg['From'] = f"Algo System 🚀 <{sender_email}>"
    msg['To'] = receiver_email
    msg['Subject'] = f"🚀 SERVER STARTUP: SMC Algo Trading | {env}"
    
    body = f"""
    🚀 ALGO TRADING SERVER STARTED
    -------------------------------
    Time: {datetime.now().strftime('%Y-%m-%d %I:%M:%S %p')}
    Environment: {env}
    Public IP: {public_ip}
    
    [System Status]
    Fyers API: {auth_status}
    Dashboard: {fyers_config.FRONTEND_DASHBOARD_URL}
    
    [Active Configuration]
    SMTP Server: {fyers_config.SMTP_SERVER}
    Receiver: {receiver_email}
    -------------------------------
    The system is now ready to process requests.
    """
    
    msg.attach(MIMEText(body, 'plain'))
    return _send_email_common(msg, "STARTUP")

def send_scanner_alert_email(stock_data: Dict[str, Any], scanner_type: str = "SECTOR"):
    """
    Send an email alert for a stock detected by real-time scanners.
    scanner_type: 'SECTOR' or 'VOLUME'
    """
    symbol = stock_data.get('symbol', 'Unknown')
    now = time.time()
    
    # Per-symbol throttling for scanners (avoid spamming the same stock)
    last_sent = SENT_SCANNER_ALERTS.get(f"{scanner_type}_{symbol}", 0)
    if now - last_sent < 1800: # 30 mins
        return False
        
    sender_email, _, receiver_email, _, _ = fyers_config.get_email_config()
    
    msg = MIMEMultipart("alternative")
    msg['From'] = f"Algo Scanner 🔍 <{sender_email}>"
    msg['To'] = receiver_email
    
    if scanner_type == "SECTOR":
        msg['Subject'] = f"🚀 SECTOR MOMENTUM: {symbol.replace('NSE:', '').replace('-EQ', '')} (+{stock_data.get('pct_change', 0)}%)"
        body = f"""
        🔍 SECTORAL OPPORTUNITY DETECTED
        ---------------------------------
        Stock: {symbol}
        Sector: {stock_data.get('sector', 'N/A')}
        Momentum Score: {stock_data.get('momentum_score')}
        
        [Details]
        Current Price: ₹{stock_data.get('ltp')}
        RSI (15m): {stock_data.get('rsi')}
        Signal: {stock_data.get('signal', 'BUY')}
        Time: {datetime.now().strftime('%H:%M:%S')}
        ---------------------------------
        Check terminal for execution details.
        """
    else:
        msg['Subject'] = f"⚡ VOLUME SPIKE: {symbol.replace('NSE:', '').replace('-EQ', '')} ({stock_data.get('volume_multiple', 1)}x Max)"
        body = f"""
        ⚡ MASSIVE VOLUME SPIKE DETECTED
        ---------------------------------
        Stock: {symbol}
        Volume Multiple: {stock_data.get('volume_multiple')}x 
        
        [Technical Filters]
        Price: ₹{stock_data.get('price')}
        VWAP: {stock_data.get('vwap')} ({stock_data.get('vwap_signal')})
        RSI (1m): {stock_data.get('rsi')}
        Time: {stock_data.get('time')}
        ---------------------------------
        Large institutional activity suspected.
        """
        
    msg.attach(MIMEText(body, 'plain'))
    
    if _send_email_common(msg, "SCANNER"):
        SENT_SCANNER_ALERTS[f"{scanner_type}_{symbol}"] = now
        return True
    return False
