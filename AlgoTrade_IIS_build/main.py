from fastapi import FastAPI, HTTPException, Depends, WebSocket, WebSocketDisconnect
import asyncio
import json
from fastapi.responses import RedirectResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import List, Optional, Dict, Any
from datetime import datetime, time as dt_time
import time
import pytz
import uvicorn
import csv
import os
from fyers_apiv3 import fyersModel
import fyers_config
import auth_utils
from fastapi.security import OAuth2PasswordBearer
from fastapi import Depends
import email_utils
import whatsapp_utils
from backtest_engine import BacktestTradingEngine
import trade_journal
from dotenv import load_dotenv
import logger_utils

# Load environment variables
load_dotenv()

SENT_ALERTS = set() # Track sent email alerts to avoid duplicates
EOD_SENT_TODAY = set() # Track if EOD email was sent today
LAST_HEARTBEAT_TIME = datetime.min # Track last heartbeat email time

# Initialize global logger
logger = logger_utils.get_logger("MainApp")

app = FastAPI(
    title="Trading Algorithm API",
    description="API for algorithmic trading strategies",
    version="1.0.0"
)

# CORS middleware to allow dynamic origins from environment
allowed_origins = os.getenv("ALLOWED_ORIGINS", "http://localhost:4200,http://127.0.0.1:4200,http://188.241.61.69").split(",")

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.on_event("startup")
async def startup_event():
    """
    Handle startup tasks
    """
    logger.info("🚀 Trading Server starting up...")
    
    # Run startup notification in background to avoid blocking server start
    asyncio.create_task(send_startup_notification_task())
    
    # Start the 15-minute system check background task
    asyncio.create_task(system_check_loop())

async def send_startup_notification_task():
    """Background task to send startup notification"""
    try:
        # Wrap in a thread since it's synchronous and does network IO
        await asyncio.to_thread(email_utils.send_startup_notification)
    except Exception as e:
        logger.error(f"❌ Failed to send startup notification: {e}")


async def system_check_loop():
    """
    Background task to send system check email every 15 minutes
    """
    logger.info("⏳ System check loop started. Waiting 60s for initial systems to settle...")
    await asyncio.sleep(60) # Wait for initial systems to settle
    while True:
        try:
            # Import here to avoid circular dependencies if any, 
            # though they are already global in main.py
            status = live_engine.get_status()
            email_utils.send_system_check_email(system_status=status)
            logger.info("✅ 15-minute system check email sent.")
        except Exception as e:
            logger.error(f"❌ Failed to send system check email: {e}")
        
        await asyncio.sleep(15 * 60) # 15 minutes

@app.get("/api/health")
def health_check():
    return {"status": "ok", "message": "Trading API is running", "timestamp": datetime.now()}

# Models
class Trade(BaseModel):
    id: Optional[int] = None
    symbol: str
    strategy: str
    entry_price: float
    stop_loss: float
    target_price: float
    quantity: int
    status: str
    timestamp: datetime = datetime.now()

class Strategy(BaseModel):
    name: str
    description: str
    parameters: dict

class MarketData(BaseModel):
    symbol: str
    open: float
    high: float
    low: float
    close: float
    volume: int
    timestamp: datetime

class FyersAuthRequest(BaseModel):
    access_token: str

class FyersQuoteRequest(BaseModel):
    symbols: List[str]  # e.g., ["NSE:SBIN-EQ", "NSE:RELIANCE-EQ"]

class FyersHistoryRequest(BaseModel):
    symbol: str  # e.g., "NSE:SBIN-EQ"
    resolution: str  # "1", "5", "15", "30", "60", "D", "W", "M"
    date_format: str = "1"  # 1 for unix timestamp, 0 for standard
    range_from: str  # Unix timestamp or date string
    range_to: str  # Unix timestamp or date string
    cont_flag: str = "1"  # 1 for continuous data

class SmcBacktestRequest(BaseModel):
    symbol: str
    resolution: str
    date_from: str # YYYY-MM-DD
    date_to: str # YYYY-MM-DD
    quantity: int = 65
    delta: float = 0.60
    target: float = 20.0
    stop_loss: float = 40.0
    avg_trigger: float = 20.0
    avg_sl: float = 20.0       # Stop-loss distance used on the averaging leg (BUGFIX-3b: was silently dropped)
    option_price: float = 0.0
    metadata: Optional[Dict[str, Any]] = None
    enable_averaging: bool = True
    start_time: str = "09:15"
    end_time: str = "15:25"
    strike_offset: int = 100
    session_start_ts: Optional[float] = None
    signal_buffer_mins: Optional[int] = 5
    # Risk Parameters
    max_loss_points: int = 30
    max_trade_limit: int = 2
    enable_per_trade_max_loss: bool = True
    enable_daily_max_loss: bool = True
    halt_scanning_when_open: bool = True



class IdentifyStrikeRequest(BaseModel):
    symbol: str
    side: str # 'bullish' or 'bearish'
    delta_min: float = 0.60
    delta_max: float = 0.70
    strike_offset: Optional[int] = 100

class UserLogin(BaseModel):
    username: str
    password: str
    broker: Optional[str] = "fyers"

class Token(BaseModel):
    access_token: str
    token_type: str

class User(BaseModel):
    username: str
    email: Optional[str] = None
    full_name: Optional[str] = None
    disabled: Optional[bool] = None
    selected_broker: Optional[str] = "fyers"

# In-memory storage (replace with database in production)
trades_db: List[Trade] = []
strategies_db: List[Strategy] = []

# Mock user database (username: user_data)
# Note: Using credentials defined in fyers_config.py
users_db = {
    fyers_config.APP_USERNAME: {
        "username": fyers_config.APP_USERNAME,
        "full_name": "Amol User",
        "email": "amol@example.com",
        "hashed_password": auth_utils.get_password_hash(fyers_config.APP_PASSWORD),
        "disabled": False,
    },
    "admin": {
        "username": "admin",
        "full_name": "Administrator",
        "email": "admin@example.com",
        "hashed_password": auth_utils.get_password_hash("admin123"),
        "disabled": False,
    }
}

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="api/auth/login")

async def get_current_user(token: str = Depends(oauth2_scheme)):
    payload = auth_utils.decode_access_token(token)
    if payload is None:
        raise HTTPException(status_code=401, detail="Invalid authentication credentials")
    username: str = payload.get("sub")
    broker: str = payload.get("broker", "fyers")
    if username is None:
        raise HTTPException(status_code=401, detail="Invalid authentication credentials")
    user_dict = users_db.get(username)
    if user_dict is None:
        raise HTTPException(status_code=401, detail="User not found")
    
    user = User(**user_dict)
    user.selected_broker = broker
    return user

# Routes
@app.get("/")
def read_root():
    return {
        "message": "Trading Algorithm API",
        "version": "1.0.0",
        "endpoints": {
            "trades": "/api/trades",
            "strategies": "/api/strategies",
            "market_data": "/api/market-data/{symbol}"
        }
    }

@app.get("/api/trades")
def get_trades():
    """Get all trades"""
    return {"trades": trades_db, "count": len(trades_db)}

@app.post("/api/trades")
def create_trade(trade: Trade):
    """Create a new trade"""
    trade.id = len(trades_db) + 1
    trade.timestamp = datetime.now()
    trades_db.append(trade)
    return {"message": "Trade created successfully", "trade": trade}

@app.get("/api/trades/{trade_id}")
def get_trade(trade_id: int):
    """Get a specific trade by ID"""
    for trade in trades_db:
        if trade.id == trade_id:
            return trade
    raise HTTPException(status_code=404, detail="Trade not found")

@app.put("/api/trades/{trade_id}")
def update_trade(trade_id: int, updated_trade: Trade):
    """Update a trade"""
    for i, trade in enumerate(trades_db):
        if trade.id == trade_id:
            updated_trade.id = trade_id
            trades_db[i] = updated_trade
            return {"message": "Trade updated successfully", "trade": updated_trade}
    raise HTTPException(status_code=404, detail="Trade not found")

@app.delete("/api/trades/{trade_id}")
def delete_trade(trade_id: int):
    """Delete a trade"""
    for i, trade in enumerate(trades_db):
        if trade.id == trade_id:
            trades_db.pop(i)
            return {"message": "Trade deleted successfully"}
    raise HTTPException(status_code=404, detail="Trade not found")

@app.get("/api/fyers/market-status")
def get_market_status():
    """Check if the Indian market is currently open"""
    try:
        # Indian Standard Time (IST)
        ist = pytz.timezone('Asia/Kolkata')
        now_ist = datetime.now(ist)
        
        # Check for weekends (5 = Saturday, 6 = Sunday)
        if now_ist.weekday() >= 5:
            return {"open": False, "message": "Market Closed (Weekend)", "time": now_ist.strftime("%H:%M:%S")}
            
        # Market hours: 9:15 AM to 3:30 PM
        market_open = dt_time(9, 15)
        market_close = dt_time(15, 30)
        current_time = now_ist.time()
        
        if market_open <= current_time <= market_close:
            return {"open": True, "message": "Market matches Trading Hours", "time": now_ist.strftime("%H:%M:%S")}
        else:
            msg = "Market Closed (Before Hours)" if current_time < market_open else "Market Closed (After Hours)"
            return {"open": False, "message": msg, "time": now_ist.strftime("%H:%M:%S")}
            
    except Exception as e:
        return {"open": False, "message": f"Error: {str(e)}", "time": "??:??"}

@app.get("/api/strategies")
def get_strategies():
    """Get all trading strategies"""
    return {"strategies": strategies_db, "count": len(strategies_db)}

@app.post("/api/strategies")
def create_strategy(strategy: Strategy):
    """Create a new trading strategy"""
    strategies_db.append(strategy)
    return {"message": "Strategy created successfully", "strategy": strategy}

@app.get("/api/market-data/{symbol}")
def get_market_data(symbol: str):
    """Get market data for a symbol (placeholder)"""
    # This would connect to a real market data provider in production
    return {
        "symbol": symbol,
        "message": "Connect to real market data provider (e.g., Alpha Vantage, Yahoo Finance)",
        "placeholder_data": {
            "open": 100.0,
            "high": 105.0,
            "low": 99.0,
            "close": 103.0,
            "volume": 1000000
        }
    }

# Fyers API Authentication Endpoints
@app.post("/api/auth/login")
async def login(login_data: UserLogin):
    logger.info(f"🔑 Login attempt for user '{login_data.username}' with broker '{login_data.broker}'")
    user_dict = users_db.get(login_data.username)
    if not user_dict:
        raise HTTPException(status_code=401, detail="Incorrect username or password")
    
    if not auth_utils.verify_password(login_data.password, user_dict["hashed_password"]):
        raise HTTPException(status_code=401, detail="Incorrect username or password")
    
    access_token = auth_utils.create_access_token(data={"sub": login_data.username, "broker": login_data.broker})
    return {"access_token": access_token, "token_type": "bearer", "broker": login_data.broker}

@app.get("/api/auth/me", response_model=User)
async def read_users_me(current_user: User = Depends(get_current_user)):
    return current_user

# Fyers API Authentication Endpoints
@app.post("/api/fyers/auth")
def authenticate_fyers(auth_request: FyersAuthRequest):
    """
    Authenticate with Fyers API using access token
    
    To get your access token:
    1. Go to Fyers API dashboard
    2. Generate access token
    3. Use it here to initialize the session
    """
    try:
        fyers_config.initialize_fyers(auth_request.access_token)
        return {
            "success": True,
            "message": "Fyers API authenticated successfully"
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Authentication failed: {str(e)}")

@app.get("/api/fyers/status")
def get_fyers_status():
    """Check Fyers API authentication status"""
    return {
        "authenticated": fyers_config.is_authenticated(),
        "client_id": fyers_config.FYERS_CLIENT_ID if fyers_config.FYERS_CLIENT_ID != "YOUR_CLIENT_ID" else "Not configured"
    }

@app.post("/api/fyers/logout")
def logout_fyers():
    """Log out from Fyers and clear saved tokens"""
    fyers_config.logout()
    return {"success": True, "message": "Logged out and tokens cleared"}

@app.get("/api/fyers/funds")
def get_fyers_funds():
    """Get Fyers account funds and balance information"""
    try:
        fyers = fyers_config.get_fyers_session()
        funds = fyers.funds()
        return funds
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching funds: {str(e)}")

@app.get("/api/fyers/login-url")
def get_fyers_login_url():
    """
    Generate Fyers OAuth login URL
    
    This will also logout the current session to ensure a fresh token is created.
    """
    try:
        from fyers_apiv3 import fyersModel
        
        # Logout first to ensure we get a fresh login/token
        fyers_config.logout()
        
        session = fyersModel.SessionModel(
            client_id=fyers_config.FYERS_CLIENT_ID,
            secret_key=fyers_config.FYERS_SECRET_KEY,
            redirect_uri=fyers_config.FYERS_REDIRECT_URI,
            response_type="code",
            grant_type="authorization_code"
        )
        
        return {
            "success": True,
            "login_url": session.generate_authcode()
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error generating login URL: {str(e)}")

@app.get("/fyers/callback")
def fyers_callback(auth_code: str = None, code: str = None, s: str = None):
    """
    OAuth callback endpoint for Fyers authentication
    """
    # Some versions of Fyers or OAuth flows might send 'code' instead of 'auth_code'
    final_code = auth_code or code
    
    if not final_code:
        # Instead of JSON, redirect with error param
        return RedirectResponse(url=f"{fyers_config.FRONTEND_DASHBOARD_URL}?error=missing_auth_code")
    
    try:
        from fyers_apiv3 import fyersModel
        
        # 1. Initialize session model
        session = fyersModel.SessionModel(
            client_id=fyers_config.FYERS_CLIENT_ID,
            secret_key=fyers_config.FYERS_SECRET_KEY,
            redirect_uri=fyers_config.FYERS_REDIRECT_URI,
            response_type="code",
            grant_type="authorization_code"
        )
        
        # 2. Set the auth code (CRITICAL FIX: use final_code)
        session.set_token(final_code)
        
        # 3. Generate access token
        response = session.generate_token()
        logger.info(f"🔑 Fyers token response received for {final_code[:5]}...")
        
        if response.get('s') != 'ok':
            logger.error(f"❌ Fyers Auth failed: {response.get('message')}")
            # Redirect with error
            return RedirectResponse(url=f"{fyers_config.FRONTEND_DASHBOARD_URL}?error=auth_failed&msg={response.get('message', 'Unknown')}")
            
        access_token = response.get('access_token')
        
        # 4. Initialize the global session
        fyers_config.initialize_fyers(access_token)
        
        # Redirect back to the frontend dashboard
        return RedirectResponse(url=fyers_config.FRONTEND_DASHBOARD_URL)
        
    except Exception as e:
        logger.error(f"❌ Exception in Fyers callback: {str(e)}")
        # Redirect with exception info
        return RedirectResponse(url=f"{fyers_config.FRONTEND_DASHBOARD_URL}?error=exception&msg={str(e)}")

# Fyers Market Data Endpoints
@app.post("/api/fyers/quotes")
def get_fyers_quotes(request: FyersQuoteRequest):
    """
    Get real-time quotes for multiple symbols from Fyers
    
    Example symbols: ["NSE:SBIN-EQ", "NSE:RELIANCE-EQ", "NSE:NIFTY50-INDEX"]
    """
    try:
        fyers = fyers_config.get_fyers_session()
        
        data = {
            "symbols": ",".join(request.symbols)
        }
        
        response = fyers.quotes(data=data)
        
        if response.get('code') != 200:
            raise HTTPException(
                status_code=400,
                detail=f"Fyers API error: {response.get('message', 'Unknown error')}"
            )
        
        return {
            "success": True,
            "data": response.get('d', [])
        }
        
    except ValueError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching quotes: {str(e)}")

@app.post("/api/fyers/history")
def get_fyers_history(request: FyersHistoryRequest):
    """
    Get historical market data from Fyers
    
    Resolution options:
    - Intraday: "1", "5", "15", "30", "60" (minutes)
    - Daily and above: "D" (day), "W" (week), "M" (month)
    
    Example:
    {
        "symbol": "NSE:SBIN-EQ",
        "resolution": "D",
        "date_format": "1",
        "range_from": "1640995200",
        "range_to": "1672531199",
        "cont_flag": "1"
    }
    """
    try:
        fyers = fyers_config.get_fyers_session()
        
        data = {
            "symbol": request.symbol,
            "resolution": request.resolution,
            "date_format": int(request.date_format),
            "range_from": request.range_from,
            "range_to": request.range_to,
            "cont_flag": int(request.cont_flag)
        }
        response = fyers.history(data=data)
        
        if response.get('s') != 'ok':
            error_message = response.get('message', 'Unknown error')
            if isinstance(response.get('data'), dict):
                # Flatten complex error data if present
                detail_parts = [f"{k}: {v}" for k, v in response.get('data').items()]
                error_message = f"{error_message} ({', '.join(detail_parts)})"
            
            raise HTTPException(
                status_code=400,
                detail=f"Fyers API error: {error_message}"
            )
        
        # Format the response for easier consumption
        candles = response.get('candles', [])
        formatted_candles = []
        
        for candle in candles:
            if len(candle) >= 6:
                formatted_candles.append({
                    "timestamp": candle[0],
                    "open": candle[1],
                    "high": candle[2],
                    "low": candle[3],
                    "close": candle[4],
                    "volume": candle[5]
                })
        
        return {
            "success": True,
            "symbol": request.symbol,
            "resolution": request.resolution,
            "candles": formatted_candles,
            "count": len(formatted_candles)
        }
        
    except ValueError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching history: {str(e)}")

@app.get("/api/fyers/market-depth/{symbol}")
def get_market_depth(symbol: str):
    """
    Get market depth (order book) for a symbol
    
    Example: /api/fyers/market-depth/NSE:SBIN-EQ
    """
    try:
        fyers = fyers_config.get_fyers_session()
        
        data = {"symbol": symbol, "ohlcv_flag": "1"}
        response = fyers.depth(data=data)
        
        if response.get('code') != 200:
            raise HTTPException(
                status_code=400,
                detail=f"Fyers API error: {response.get('message', 'Unknown error')}"
            )
        
        return {
            "success": True,
            "data": response.get('d', {})
        }
        
    except ValueError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching market depth: {str(e)}")

@app.get("/api/fyers/test/profile")
def test_get_profile():
    """
    Test endpoint to get user profile from Fyers
    Tests if authentication is working
    """
    try:
        fyers = fyers_config.get_fyers_session()
        response = fyers.get_profile()
        
        if response.get('code') != 200:
            raise HTTPException(
                status_code=400,
                detail=f"Fyers API error: {response.get('message', 'Unknown error')}"
            )
        
        return {
            "success": True,
            "message": "Profile fetched successfully",
            "data": response.get('data', {})
        }
        
    except ValueError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching profile: {str(e)}")

@app.get("/api/fyers/test/funds")
def test_get_funds():
    """
    Test endpoint to get fund details from Fyers
    Shows available balance, margin, etc.
    """
    try:
        fyers = fyers_config.get_fyers_session()
        response = fyers.funds()
        
        if response.get('code') != 200:
            raise HTTPException(
                status_code=400,
                detail=f"Fyers API error: {response.get('message', 'Unknown error')}"
            )
        
        return {
            "success": True,
            "message": "Funds fetched successfully",
            "data": response.get('fund_limit', [])
        }
        
    except ValueError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching funds: {str(e)}")

@app.get("/api/fyers/test/holdings")
def test_get_holdings():
    """
    Test endpoint to get holdings from Fyers
    Shows all holdings in the account
    """
    try:
        fyers = fyers_config.get_fyers_session()
        response = fyers.holdings()
        
        if response.get('code') != 200:
            raise HTTPException(
                status_code=400,
                detail=f"Fyers API error: {response.get('message', 'Unknown error')}"
            )
        
        return {
            "success": True,
            "message": "Holdings fetched successfully",
            "data": response.get('holdings', [])
        }
        
    except ValueError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching holdings: {str(e)}")

@app.get("/api/fyers/test/positions")
def test_get_positions():
    """
    Test endpoint to get positions from Fyers
    Shows open positions
    """
    try:
        fyers = fyers_config.get_fyers_session()
        response = fyers.positions()
        
        if response.get('code') != 200:
            raise HTTPException(
                status_code=400,
                detail=f"Fyers API error: {response.get('message', 'Unknown error')}"
            )
        
        return {
            "success": True,
            "message": "Positions fetched successfully",
            "data": response.get('netPositions', [])
        }
        
    except ValueError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching positions: {str(e)}")

@app.get("/api/fyers/test/orders")
def test_get_orders():
    """
    Test endpoint to get order book from Fyers
    Shows all orders (pending, executed, cancelled)
    """
    try:
        fyers = fyers_config.get_fyers_session()
        response = fyers.orderbook()
        
        if response.get('code') != 200:
            raise HTTPException(
                status_code=400,
                detail=f"Fyers API error: {response.get('message', 'Unknown error')}"
            )
        
        return {
            "success": True,
            "message": "Orders fetched successfully",
            "data": response.get('orderBook', [])
        }
        
    except ValueError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching orders: {str(e)}")

@app.post("/api/fyers/test/quote")
def test_get_quote(request: FyersQuoteRequest):
    """
    Test endpoint to get quotes for symbols
    Example: {"symbols": ["NSE:SBIN-EQ", "NSE:RELIANCE-EQ"]}
    """
    try:
        fyers = fyers_config.get_fyers_session()
        
        data = {
            "symbols": ",".join(request.symbols)
        }
        
        response = fyers.quotes(data=data)
        
        if response.get('code') != 200:
            raise HTTPException(
                status_code=400,
                detail=f"Fyers API error: {response.get('message', 'Unknown error')}"
            )
        
        return {
            "success": True,
            "message": "Quotes fetched successfully",
            "data": response.get('d', [])
        }
        
    except ValueError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching quotes: {str(e)}")

def save_trades_to_csv(trades: List[Dict[str, Any]], symbol: str, file_path: str = "smc_forward_test_trades.csv"):
    """
    Saves completed trades to a CSV file on the backend.
    Supports updating existing rows if new metadata provides better price capture.
    """
    fieldnames = [
        "entry_time", "exit_time", "symbol", "type", "quantity", "entry", "exit_price", 
        "strike_price", "option_entry", "option_avg_entry", "option_exit", 
        "avg_price", "target", "sl", "outcome", "points"
    ]
    
    # helper to check if a value is "dummy"
    def is_dummy(val):
        if val is None: return True
        s = str(val).lower()
        return s in ['', '0', '0.0', 'none', 'running', '100', '100.0']

    # 1. Read all existing trades
    all_trades = {}
    if os.path.exists(file_path):
        try:
            with open(file_path, mode='r', newline='') as f:
                reader = csv.DictReader(f)
                for row in reader:
                    key = f"{row.get('entry_time')}_{row.get('symbol')}_{row.get('type')}"
                    all_trades[key] = row
        except Exception as e:
            print(f"Error reading CSV for merge in {file_path}: {e}")
    
    # 2. Process new trades and check for better data
    changed = False
    for t in trades:
        if t.get('outcome') == 'ACTIVE':
            continue
            
        key = f"{t.get('entry_time')}_{symbol}_{t.get('type')}"
        existing = all_trades.get(key)
        
        should_update = False
        if not existing:
            should_update = True
        else:
            # Check if we have better entry or exit premiums
            e_entry = existing.get('option_entry')
            n_entry = t.get('option_entry')
            e_exit = existing.get('option_exit')
            n_exit = t.get('option_exit')
            
            # Improvement if old was dummy and new is not
            if is_dummy(e_entry) and not is_dummy(n_entry):
                should_update = True
            elif is_dummy(e_exit) and not is_dummy(n_exit):
                should_update = True
            # Also update if numeric value significantly changed (e.g. from estimated to real)
            elif not is_dummy(n_exit) and not is_dummy(e_exit):
                try:
                    if abs(float(n_exit) - float(e_exit)) > 0.01:
                        should_update = True
                except: pass

        if should_update:
            save_trade = {k: t.get(k) for k in fieldnames if k != 'symbol'}
            save_trade['symbol'] = symbol
            all_trades[key] = save_trade
            changed = True
            
    if not changed:
        return
        
    # 3. Write all trades back, sorted by time
    try:
        sorted_trades = sorted(all_trades.values(), key=lambda x: str(x.get('entry_time', '')))
        with open(file_path, mode='w', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(sorted_trades)
    except Exception as e:
        print(f"Error updating CSV file {file_path}: {e}")

@app.get("/api/fyers/smc-forward-test-history")
def get_smc_forward_test_history():
    """
    Get all recorded forward test trades from the CSV file
    """
    try:
        file_path = "smc_forward_test_trades.csv"
        if not os.path.exists(file_path):
            return {"success": True, "trades": []}
            
        trades = []
        with open(file_path, mode='r', newline='') as f:
            reader = csv.DictReader(f)
            for row in reader:
                processed_row = {}
                for k, v in row.items():
                    if v is None or v == '':
                        processed_row[k] = None
                    else:
                        processed_row[k] = v
                        if k in ['entry', 'exit_price', 'target', 'sl', 'points', 'strike_price', 'quantity', 'option_entry', 'option_avg_entry', 'option_exit', 'avg_price']:
                            try:
                                processed_row[k] = float(v)
                            except ValueError:
                                pass
                trades.append(processed_row)
        
        # Sort by entry time descending (newest first)
        trades.sort(key=lambda x: str(x.get('entry_time', '')), reverse=True)
        
        return {"success": True, "trades": trades}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/fyers/smc-live-signal-history")
def get_smc_live_signal_history():
    """
    Get recorded live signals for TODAY ONLY from the dedicated CSV file
    """
    try:
        file_path = "smc_live_signals.csv"
        if not os.path.exists(file_path):
            return {"success": True, "trades": []}
            
        today_str = datetime.now().strftime("%Y-%m-%d")
        trades = []
        with open(file_path, mode='r', newline='') as f:
            reader = csv.DictReader(f)
            for row in reader:
                # Filter for today's records
                entry_time = row.get('entry_time', '')
                if not entry_time.startswith(today_str):
                    continue

                processed_row = {}
                for k, v in row.items():
                    if v is None or v == '':
                        processed_row[k] = None
                    else:
                        processed_row[k] = v
                        if k in ['entry', 'exit_price', 'target', 'sl', 'points', 'strike_price', 'quantity', 'option_entry', 'option_avg_entry', 'option_exit', 'avg_price']:
                            try:
                                processed_row[k] = float(v)
                            except ValueError:
                                pass
                trades.append(processed_row)
        
        # Sort by entry time descending (newest first)
        trades.sort(key=lambda x: str(x.get('entry_time', '')), reverse=True)
        
        return {"success": True, "trades": trades}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/fyers/check-live-signal")
def check_live_signal(request: SmcBacktestRequest, preloaded_candles=None):
    """
    Real-time SMC signal check for the Live Terminal.
    
    Returns only ACTIVE / ACTIVE_AVG signals (open positions).
    WIN / LOSS exits are intentionally NOT returned — the live terminal 
    tracks position state via the Fyers positions API, not signal history.
    
    Priority: most recent ACTIVE signal from today.

    KEY DESIGN: Injects a synthetic 'live candle' from the real-time spot price
    before running strategy. This prevents the race condition where Fyers history
    only returns COMPLETE candles — a trade that enters and resolves within one
    5-min window would otherwise never be seen as ACTIVE.
    """
    global LAST_HEARTBEAT_TIME, EOD_SENT_TODAY
    try:
        now = datetime.now()
        today_str = now.strftime("%Y-%m-%d")

        # 1. ── Check if Trading Day is OVER ──────────────────────────────
        try:
            m_close_time = datetime.strptime(request.end_time, "%H:%M").time()
            if now.time() >= m_close_time:
                # Day is over — Send EOD summary if not already sent
                if today_str not in EOD_SENT_TODAY:
                    logger.info(f"🕒 Market end time {request.end_time} reached. Sending EOD summary...")
                    
                    # Calculate today's PNL from signal history
                    history = get_smc_live_signal_history()
                    trades = history.get('trades', [])
                    
                    summary = {
                        "total_trades": 0, "wins": 0, "losses": 0, 
                        "total_points": 0.0, "cash_pl": 0.0, "win_rate": 0.0
                    }
                    
                    for t in trades:
                        res = t.get('outcome')
                        if res and res not in ["ACTIVE", "ACTIVE_AVG"]:
                            summary["total_trades"] += 1
                            if "WIN" in res: summary["wins"] += 1
                            elif "LOSS" in res: summary["losses"] += 1
                            
                            summary["total_points"] += t.get('points', 0)
                            
                            # Estimate Cash PNL
                            opt_entry = t.get('option_avg_entry') or t.get('option_entry', 0)
                            opt_exit = t.get('option_exit', 0)
                            qty = t.get('quantity', 1)
                            if opt_exit and opt_entry:
                                summary["cash_pl"] += (opt_exit - opt_entry) * qty
                            else:
                                summary["cash_pl"] += t.get('points', 0) * qty # Use trade quantity
                    
                    if summary["total_trades"] > 0:
                        summary["win_rate"] = round((summary["wins"] / summary["total_trades"]) * 100, 2)
                    
                    
                    # Attach the professional Excel journal if it exists for today
                    excel_path = trade_journal.get_journal_path_for_date(today_str)
                    if not os.path.exists(excel_path):
                        excel_path = "smc_forward_test_trades.csv" # Fallback
                        
                    email_utils.send_eod_email(summary, attachment_path=excel_path)
                    EOD_SENT_TODAY.add(today_str)
                
                return {
                    "success": True, 
                    "has_signal": False, 
                    "should_stop": True, 
                    "message": f"Trading day over ({request.end_time}). Scanning stopped automatically."
                }
        except Exception as e:
            logger.error(f"⚠️ EOD check failed: {e}")

        # 15-minute Heartbeat Notification handled by background task now

        from datetime import timedelta
        fyers = fyers_config.get_fyers_session()

        formatted_data = []
        if preloaded_candles:
            formatted_data = preloaded_candles
        else:
            now = datetime.now()
            # 7-day lookback: ensures OBs are detected even after 2-day market closures
            # (weekends, holidays). The extra historical signals generated are stale fast-trades
            # which are all correctly skipped by the exit-time freshness check.
            date_from = (now - timedelta(days=7)).strftime("%Y-%m-%d")
            date_to = now.strftime("%Y-%m-%d")

            history_data = {
                "symbol": request.symbol,
                "resolution": request.resolution,
                "date_format": 1,
                "range_from": date_from,
                "range_to": date_to,
                "cont_flag": 1
            }

            response = fyers.history(data=history_data)
            if response.get('s') != 'ok':
                # Fallback: UNIX timestamp format
                try:
                    d_from = int(datetime.strptime(date_from, "%Y-%m-%d").timestamp())
                    d_to = int(datetime.strptime(date_to, "%Y-%m-%d").timestamp())
                    history_data.update({"date_format": 0, "range_from": str(d_from), "range_to": str(d_to)})
                    response = fyers.history(data=history_data)
                except:
                    pass
            if response.get('s') != 'ok':
                return {"success": False, "has_signal": False, "signal": None,
                        "message": response.get('message', 'History fetch failed')}

        if preloaded_candles is not None:
            formatted_data = preloaded_candles
        else:
            candles = response.get('candles', [])
            if len(candles) < 25:
                return {"success": True, "has_signal": False, "signal": None,
                        "message": "Not enough candles"}

            formatted_data = [
                {"time": c[0], "open": c[1], "high": c[2], "low": c[3], "close": c[4]}
                for c in candles
            ]

        # ── Inject synthetic live candle from real-time spot price ────────
        #
        # ROOT CAUSE of missed signals:
        #   Fyers `.history()` only returns FULLY CLOSED candles. A new candle
        #   that is currently forming is NOT included. So the strategy sees the
        #   trade enter at candle N and immediately resolves it using candle N+1
        #   (the resolution candle) — both arrive together when N+1 finally closes.
        #   By that point the trade is WIN/LOSS, never ACTIVE.
        #
        # FIX:
        #   Fetch real-time spot price and build a synthetic "live candle" that
        #   represents the CURRENTLY FORMING bar. Since the spot price at this
        #   instant hasn't yet reached target/SL (we're mid-candle), the trade
        #   will remain ACTIVE and the order gets placed immediately.
        spot_price = None
        synthetic_candle_added = False
        
        if preloaded_candles is not None:
            # We already have live ticks compiled into the last candle via WebSocket!
            spot_price = formatted_data[-1]['close']
        else:
            try:
                spot_res = fyers.quotes({"symbols": request.symbol})
                if 'd' in spot_res and spot_res['d']:
                    spot_price = float(spot_res['d'][0]['v']['lp'])
                    last_c = formatted_data[-1]
                    candle_secs = int(request.resolution) * 60
                    synthetic = {
                        "time":  last_c["time"] + candle_secs,   # next candle slot
                        "open":  last_c["close"],
                        "high":  max(last_c["close"], spot_price),
                        "low":   min(last_c["close"], spot_price),
                        "close": spot_price
                    }
                    formatted_data.append(synthetic)
                    synthetic_candle_added = True
            except Exception:
                pass  # Spot fetch failed — fall back to historical candles only

        trade_log = process_smc_strategy(formatted_data, request)
        
        # Save to dedicated LIVE CSV (Journaling fix)
        save_trades_to_csv(trade_log, request.symbol, "smc_live_signals.csv")

        # Only consider today's trades
        today_str = now.strftime("%Y-%m-%d")
        if trade_log:
            logger.info(f"📊 Strategy result: {len(trade_log)} total signals found in history.")
        
        todays = [t for t in trade_log if str(t.get('entry_time', '')).startswith(today_str)]
        if trade_log and not todays:
             logger.info(f"ℹ️ No signals found for TODAY ({today_str}) yet.")
        elif todays:
             logger.info(f"✅ Found {len(todays)} signals for today.")

        if not todays:
            return {"success": True, "has_signal": False, "signal": None,
                    "debug": f"No trades today ({today_str}). Total log={len(trade_log)}. "
                             f"Spot={spot_price}, synthetic={'yes' if synthetic_candle_added else 'no'}"}

        # ── Prioritization Logic ───────────────────────────────────────────
        # 1. First, check if any HELD trade has EXITED. If so, we must handle the exit.
        held_entry_times = list(request.metadata.keys()) if (request.metadata and isinstance(request.metadata, dict)) else []
        if held_entry_times:
            exited_held = [t for t in todays if t.get('entry_time') in held_entry_times and t.get('outcome') in ('WIN', 'LOSS', 'WIN_AVG', 'LOSS_AVG')]
            if exited_held:
                # Return the latest exit for held trades to trigger auto-exit selling
                exited_held.sort(key=lambda x: str(x.get('exit_time', '') or x.get('entry_time', '')), reverse=True)
                return {"success": True, "has_signal": True, "signal": exited_held[0],
                        "is_auto_exit": True,
                        "all_today": len(todays),
                        "debug": f"Held trade exited: {exited_held[0].get('outcome')}"}
        
        # 1.5: Detect resolved signals not in metadata (fast trades or engine-restart exits)
        new_resolved = [t for t in todays if t.get('entry_time') not in held_entry_times and t.get('outcome') in ('WIN', 'LOSS', 'WIN_AVG', 'LOSS_AVG')]
        if new_resolved:
            resolution_mins = int(request.resolution) if request.resolution else 5
            max_allowed_exit_age_secs = 30 * 60  # 30-minute recovery window

            def get_exit_ts(sig):
                try:
                    return datetime.strptime(str(sig.get('exit_time', '')), "%Y-%m-%d %H:%M:%S").timestamp()
                except:
                    return 0

            fresh_resolved = [t for t in new_resolved if (time.time() - get_exit_ts(t)) < max_allowed_exit_age_secs]
            stale_resolved = [t for t in new_resolved if (time.time() - get_exit_ts(t)) >= max_allowed_exit_age_secs]

            for stale in stale_resolved:
                logger.info(
                    f"\u23ed\ufe0f FAST TRADE skipped ({stale.get('outcome')} @ {stale.get('entry_time')}): "
                    f"Exit was {int(time.time() - get_exit_ts(stale))}s ago (max {int(max_allowed_exit_age_secs)}s). "
                    f"Trade fully resolved \u2014 no order placed to avoid stale same-candle entry+exit."
                )

            if fresh_resolved:
                fast_trade = fresh_resolved[-1].copy()
                orig_outcome = fast_trade['outcome']
                exit_age_s   = int(time.time() - get_exit_ts(fast_trade))

                # \u2500\u2500 KEY FIX: No metadata = engine restart while trade was open. \u2500\u2500
                # This resolved signal is the EXIT for an already-open position,
                # NOT a brand-new BUY+SELL cycle.  Return it as a plain auto-exit so the
                # engine places only the SELL.  When metadata IS present, PATH A above
                # already handles the exit; we only reach here when that path didn't fire.
                if not held_entry_times:
                    logger.info(
                        f"\u26a1 Resolved trade ({orig_outcome} @ {fast_trade.get('entry_time')}) with no metadata "
                        f"\u2014 treating as AUTO-EXIT (not fast trade). Exit age: {exit_age_s}s."
                    )
                    return {"success": True, "has_signal": True, "signal": fast_trade,
                            "is_auto_exit": True,
                            "is_fast_trade": False,
                            "all_today": len(todays),
                            "debug": f"No-metadata auto-exit ({orig_outcome}, age: {exit_age_s}s)"}

                # Metadata IS present but this entry_time isn\u2019t in it \u2192 genuine fast trade
                # (new signal that entered and resolved between pulses). Place BUY+SELL atomically.
                fast_trade['fast_trade_outcome'] = orig_outcome  # engine reads this
                fast_trade['outcome'] = 'ACTIVE'                 # engine uses ACTIVE for entry path
                logger.info(
                    f"\u26a1 FAST TRADE detected ({orig_outcome} @ {fast_trade.get('entry_time')}). "
                    f"Exit was {exit_age_s}s ago. Sending to engine for atomic BUY+SELL execution..."
                )
                return {"success": True, "has_signal": True, "signal": fast_trade,
                        "is_auto_exit": False,
                        "is_fast_trade": True,
                        "all_today": len(todays),
                        "debug": f"Fast Trade atomic execution (Original: {orig_outcome}, age: {exit_age_s}s)"}
        
        # 2. If no held exits, Proceed to find the latest ACTIVE signal.
        # This allows NEW signals to be returned to the engine even if a trade is already open.
        # The engine will decide whether to ignore it (halt_on_open) or display it.
        # ───────────────────────────────────────────────────────────────────

        # Return the latest ACTIVE or ACTIVE_AVG signal (open position)
        active = [t for t in todays if t.get('outcome') in ('ACTIVE', 'ACTIVE_AVG')]
        if todays and not active:
            logger.info(f"ℹ️ {len(todays)} signals for today are already CLOSED or EXPIRED.")

        # ── Filter by Session Start (Age Check) ──
        # If terminal just started, don't return ACTIVE signals that appeared long BEFORE start.
        if request.session_start_ts:
            buffer_sec = (request.signal_buffer_mins or 2) * 60
            valid_start_ts = request.session_start_ts - buffer_sec
            
            def get_sig_ts(sig):
                try:
                    dt_str = str(sig.get('entry_time', '')).replace('-', '/')
                    return datetime.strptime(dt_str, "%Y/%m/%d %H:%M:%S").timestamp()
                except: return 0
            
            orig_len = len(active)
            active = [t for t in active if get_sig_ts(t) >= valid_start_ts]
            if len(active) < orig_len:
                logger.info(f"⚠️ Filtered out {orig_len - len(active)} signals that occurred before session start/buffer.")
            if len(active) < orig_len:
                print(f"DEBUG: Filtered {orig_len - len(active)} old signals (Session Start: {request.session_start_ts})")

        if active:
            # Prefer ACTIVE_AVG over plain ACTIVE — the averaging signal must be acted on first
            avg_signals = [t for t in active if t.get('outcome') == 'ACTIVE_AVG']
            best_signal = avg_signals[-1] if avg_signals else active[-1]
            return {"success": True, "has_signal": True, "signal": best_signal,
                    "is_auto_exit": False,
                    "all_today": len(todays),
                    "debug": f"ACTIVE found (outcome={best_signal.get('outcome')}). Spot={spot_price}, synthetic={'yes' if synthetic_candle_added else 'no'}"}

        # No ACTIVE trade — check for a FRESH exit (WIN/LOSS within last 2 candles).
        # This is returned ONLY for auto-exit order placement, not for banner display.
        # The frontend detects `is_auto_exit: true` and silently places a SELL order
        # without updating the signal banner or triggering sounds/notifications.
        exits = [t for t in todays if t.get('outcome') in ('WIN', 'LOSS', 'WIN_AVG', 'LOSS_AVG')]
        if exits:
            exits.sort(key=lambda x: str(x.get('exit_time', '')), reverse=True)
            latest_exit = exits[0]
            exit_time_str = latest_exit.get('exit_time', '')
            try:
                exit_dt = datetime.strptime(str(exit_time_str), "%Y-%m-%d %H:%M:%S")
            except Exception:
                exit_dt = datetime.now()
            # Only return fresh exits — stale exits already handled by metadata path (Path A).
            # BUGFIX-5: Widen to 15x resolution (e.g. 75 min for a 5-min chart) to ensure
            # exits are not permanently missed during slow/delayed pulses or brief server restarts.
            freshness_secs = int(request.resolution) * 60 * 15
            age_secs = (datetime.now() - exit_dt).total_seconds()
            if age_secs <= freshness_secs:
                return {"success": True, "has_signal": True, "signal": latest_exit,
                        "is_auto_exit": True,
                        "all_today": len(todays),
                        "debug": f"Exit signal (auto-exit only). Age={int(age_secs)}s, "
                                 f"Spot={spot_price}, synthetic={'yes' if synthetic_candle_added else 'no'}"}

        # No open position and no fresh exit — nothing to do
        return {"success": True, "has_signal": False, "signal": None,
                "all_today": len(todays),
                "debug": f"Trades today={len(todays)}, all closed (no ACTIVE). "
                         f"Spot={spot_price}, synthetic={'yes' if synthetic_candle_added else 'no'}"}


    except ValueError as e:
        return {"success": False, "has_signal": False, "signal": None,
                "message": f"Auth error: {str(e)}"}
    except Exception as e:
        import traceback
        return {"success": False, "has_signal": False, "signal": None,
                "message": str(e), "trace": str(traceback.format_exc())}


@app.get("/api/fyers/live-positions")
def get_live_positions():
    """
    Returns real-time open positions and today's order book directly from Fyers API.
    This is the source of truth for what is ACTUALLY trading — no simulation.
    """
    try:
        fyers = fyers_config.get_fyers_session()

        # Real open positions
        pos_res = fyers.positions()
        positions = pos_res.get('netPositions', [])

        # Today's orders
        ord_res = fyers.orderbook()
        orders = ord_res.get('orderBook', [])

        return {
            "success": True,
            "positions": positions,
            "orders": orders
        }
    except ValueError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except Exception as e:
        return {"success": False, "positions": [], "orders": [], "message": str(e)}


class DailyLimitAlertRequest(BaseModel):
    reason: str                  # "DAILY_LOSS"
    daily_realized_pnl: float    # e.g. -2400.00
    daily_loss_limit: float      # e.g. 3000.00
    trades_executed: int
    max_trades: int
    timestamp: Optional[str] = None


@app.post("/api/alerts/daily-limit")
def send_daily_limit_alert(req: DailyLimitAlertRequest):
    """
    Sends an email to the configured receiver notifying them that the
    daily loss limit or trade limit has been reached and trading is halted.
    """
    try:
        sender_email, sender_password, receiver_email = fyers_config.get_email_config()

        if not sender_email or not sender_password or not receiver_email:
            return {"success": False, "message": "Email credentials not configured."}

        from email.mime.text import MIMEText
        from email.mime.multipart import MIMEMultipart
        import smtplib

        msg = MIMEMultipart("alternative")
        msg["From"] = f"Algo Trading 🤖 <{sender_email}>"
        msg["To"] = receiver_email

        ts = req.timestamp or datetime.now().strftime("%d %b %Y, %I:%M:%S %p")
        pnl_str = f"₹{abs(req.daily_realized_pnl):,.2f}"
        limit_str = f"₹{req.daily_loss_limit:,.2f}"
        pct_used = round((abs(req.daily_realized_pnl) / req.daily_loss_limit) * 100, 1) if req.daily_loss_limit else 0

        if req.reason == "DAILY_LOSS":
            subject = f"🚨 Daily Loss Limit Reached — Trading Halted | {ts}"
            headline = "Daily Loss Limit Hit"
            detail_line = f"Realized P&L of <b style='color:#ef4444'>{pnl_str}</b> has reached your daily limit of <b>{limit_str}</b>."
        else:
            subject = f"� Max Trade Limit Reached — Trading Halted | {ts}"
            headline = "Max Trade Limit Reached"
            detail_line = f"You have completed <b>{req.trades_executed}</b> of <b>{req.max_trades}</b> allowed trades for today."

        html_body = f"""
        <html><body style="font-family:Arial,sans-serif;background:#0f172a;color:#e2e8f0;padding:30px;">
          <div style="max-width:560px;margin:0 auto;background:#1e293b;border-radius:12px;
                      border:1px solid #ef4444;padding:28px;">

            <div style="font-size:28px;margin-bottom:4px;">🚨</div>
            <h2 style="margin:0 0 6px;color:#f87171;font-size:20px;">{headline}</h2>
            <p style="margin:0 0 20px;color:#94a3b8;font-size:13px;">{ts}</p>

            <div style="background:#0f172a;border-radius:8px;padding:16px;margin-bottom:20px;">
              <p style="margin:0 0 8px;font-size:14px;">{detail_line}</p>
              <p style="margin:0;font-size:13px;color:#94a3b8;">
                Trades today: <b style="color:#e2e8f0">{req.trades_executed} / {req.max_trades}</b>
                &nbsp;|&nbsp; Daily limit used: <b style="color:#ef4444">{pct_used}%</b>
              </p>
            </div>

            <div style="background:#1a1a2e;border:1px solid #334155;border-radius:8px;padding:14px;
                        margin-bottom:20px;">
              <table width="100%" style="font-size:13px;border-collapse:collapse;">
                <tr>
                  <td style="padding:6px 0;color:#64748b;">Realized P&L today</td>
                  <td style="text-align:right;color:#ef4444;font-weight:bold;">{pnl_str} loss</td>
                </tr>
                <tr>
                  <td style="padding:6px 0;color:#64748b;">Daily loss limit</td>
                  <td style="text-align:right;color:#e2e8f0;font-weight:bold;">{limit_str}</td>
                </tr>
                <tr>
                  <td style="padding:6px 0;color:#64748b;">Status</td>
                  <td style="text-align:right;">
                    <span style="background:#7f1d1d;color:#fca5a5;padding:2px 8px;
                                 border-radius:4px;font-size:12px;">HALTED</span>
                  </td>
                </tr>
              </table>
            </div>

            <div style="background:#1c1917;border-left:3px solid #f59e0b;padding:12px 14px;
                        border-radius:4px;margin-bottom:20px;">
              <p style="margin:0;font-size:13px;color:#fde68a;">
                ⚠️ All new entries are <b>blocked</b> for the rest of the trading day.
                You can resume by clicking <b>Reset Daily Guard</b> on the terminal.
              </p>
            </div>

            <p style="margin:0;font-size:11px;color:#475569;text-align:center;">
              This is an automated alert from your SMC Live Terminal &nbsp;|&nbsp; {ts}
            </p>
          </div>
        </body></html>
        """

        plain_body = (
            f"{headline}\n\n"
            f"{detail_line}\n"
            f"Trades today: {req.trades_executed}/{req.max_trades}\n"
            f"Realized P&L: -{pnl_str}\n"
            f"Daily limit: {limit_str} ({pct_used}% used)\n\n"
            f"All new entries are BLOCKED for today.\n"
            f"Reset via 'Reset Daily Guard' on the terminal.\n\n"
            f"Time: {ts}"
        )

        msg["Subject"] = subject
        msg.attach(MIMEText(plain_body, "plain"))
        msg.attach(MIMEText(html_body, "html"))

        server = smtplib.SMTP("smtp.gmail.com", 587)
        server.starttls()
        server.login(sender_email, sender_password)
        server.sendmail(sender_email, receiver_email, msg.as_string())
        server.quit()

        print(f"✅ Daily limit alert email sent to {receiver_email} — {req.reason}")
        return {"success": True, "message": f"Alert email sent to {receiver_email}"}

    except Exception as e:
        print(f"❌ Failed to send daily limit alert email: {str(e)}")
        return {"success": False, "message": str(e)}


def process_smc_strategy(data: List[Dict[str, Any]], request: SmcBacktestRequest):
    """
    Core SMC strategy logic shared between backtest and live signals
    """

    # 0. Time setup
    def parse_time(ts):
        try:
            h, m = map(int, ts.split(':'))
            return h * 60 + m
        except: return 570 # 9:30
    m_open = parse_time(request.start_time)
    m_close = parse_time(request.end_time)

    # 1. Identify Order Blocks
    order_blocks = []
    for i in range(1, len(data) - 4):
        c = data[i]
        is_strong, ob_type = False, ""
        for j in range(1, 4):
            next_c = data[i+j]
            body = abs(next_c['close'] - next_c['open'])
            prev_range = abs(data[i+j-1]['high'] - data[i+j-1]['low'])
            if next_c['close'] > next_c['open'] and body > prev_range * 1.2:
                is_strong, ob_type = True, 'bullish'
                break
            if next_c['close'] < next_c['open'] and body > prev_range * 1.2:
                is_strong, ob_type = True, 'bearish'
                break
        if is_strong:
            order_blocks.append({"time": c['time'], "high": c['high'], "low": c['low'], "type": ob_type})

    # 2. Simulation
    trade_log = []
    i = 20
    halt_when_open = getattr(request, 'halt_scanning_when_open', True)

    while i < len(data):
        current = data[i]
        next_c = data[i+1] if i+1 < len(data) else current
        dt = datetime.fromtimestamp(current['time'])
        time_min = dt.hour * 60 + dt.minute
        
        if time_min < m_open or time_min > m_close:
            i += 1
            continue

        trade_triggered = False
        for ob in order_blocks:
            if ob['time'] >= current['time'] or (current['time'] - ob['time']) > 50 * (int(request.resolution) * 60): continue
            
            outcome, end_idx, profit_pts = None, i, 0
            if ob['type'] == 'bullish':
                if current['low'] <= ob['high'] and current['high'] >= ob['low']:
                    # If this is a synthetic/live candle, use open to prevent entry-price flickering
                    entry_base = current['close']
                    entry_time_str = datetime.fromtimestamp(current['time']).strftime("%Y-%m-%d %H:%M:%S")
                    if request.metadata and entry_time_str in request.metadata:
                        m = request.metadata[entry_time_str]
                        entry1 = m.get('spot_entry', entry_base)
                        target1 = m.get('target', entry1 + request.target)
                        sl1 = m.get('sl', entry1 - request.stop_loss)
                    else:
                        entry1, sl1, target1 = entry_base, entry_base - request.stop_loss, entry_base + request.target
                    avg_entry = entry1 - request.avg_trigger
                    final_target, final_sl = target1, sl1
                    has_averaged = False
                    actual_avg_price = None
                    average_time_val = None
                    found_outcome = False
                    for k in range(i, len(data)):  # start FROM entry bar — allow same-candle exit
                        f = data[k]
                        if not has_averaged:
                            # EXIT checks take priority over averaging — a candle that hits
                            # target AND avg_trigger simultaneously is a WIN, not an average.
                            if f['high'] >= target1: outcome, profit_pts, end_idx, found_outcome = "WIN", (target1 - entry1), k, True; break
                            if f['low'] <= sl1: outcome, profit_pts, end_idx, found_outcome = "LOSS", (sl1 - entry1), k, True; break
                            if request.enable_averaging and f['low'] <= avg_entry:
                                has_averaged = True
                                actual_avg_price = avg_entry
                                c_sl = avg_entry - request.avg_sl       # avg SL = avg entry - avg_sl param (matches backtest)
                                c_target = entry1                        # target reverts to original entry price (matches backtest)
                                final_sl = c_sl                          # update SL for display; keep final_target as original for display
                                average_time_val = datetime.fromtimestamp(f['time']).strftime("%Y-%m-%d %H:%M:%S")
                                # MUST check for exit immediately after averaging to support same-candle resolution
                        
                        if has_averaged: # Check outcome even if we JUST averaged in same bar
                            if f['high'] >= c_target: 
                                outcome, end_idx, found_outcome = "WIN_AVG", k, True
                                profit_pts = (c_target - entry1) + (c_target - actual_avg_price)
                                break
                            if f['low'] <= c_sl: 
                                outcome, end_idx, found_outcome = "LOSS_AVG", k, True
                                profit_pts = (c_sl - entry1) + (c_sl - actual_avg_price)
                                break
                    
                    if not found_outcome:
                        outcome, end_idx = ("ACTIVE_AVG" if has_averaged else "ACTIVE"), len(data) - 1
                        profit_pts = (data[end_idx]['close'] - entry1) + (data[end_idx]['close'] - (actual_avg_price if actual_avg_price else 0)) if actual_avg_price else (data[end_idx]['close'] - entry1)
                    
                    trade_triggered = True
                    # Record will happen below
            
            elif ob['type'] == 'bearish':
                if current['high'] >= ob['low'] and current['low'] <= ob['high']:
                    # If this is a synthetic/live candle, use open to prevent entry-price flickering
                    entry_base = current['close']
                    entry_time_str = datetime.fromtimestamp(current['time']).strftime("%Y-%m-%d %H:%M:%S")
                    if request.metadata and entry_time_str in request.metadata:
                        m = request.metadata[entry_time_str]
                        entry1 = m.get('spot_entry', entry_base)
                        target1 = m.get('target', entry1 - request.target)
                        sl1 = m.get('sl', entry1 + request.stop_loss)
                    else:
                        entry1, sl1, target1 = entry_base, entry_base + request.stop_loss, entry_base - request.target
                    avg_entry = entry1 + request.avg_trigger
                    final_target, final_sl = target1, sl1
                    has_averaged = False
                    actual_avg_price = None
                    average_time_val = None
                    found_outcome = False
                    for k in range(i, len(data)):  # start FROM entry bar — allow same-candle exit
                        f = data[k]
                        if not has_averaged:
                            # EXIT checks take priority over averaging — a candle that hits
                            # target AND avg_trigger simultaneously is a WIN, not an average.
                            if f['low'] <= target1: outcome, profit_pts, end_idx, found_outcome = "WIN", (entry1 - target1), k, True; break
                            if f['high'] >= sl1: outcome, profit_pts, end_idx, found_outcome = "LOSS", (entry1 - sl1), k, True; break
                            if request.enable_averaging and f['high'] >= avg_entry:
                                has_averaged = True
                                actual_avg_price = avg_entry
                                c_sl = avg_entry + request.avg_sl       # avg SL = avg entry + avg_sl param (matches backtest)
                                c_target = entry1                        # target reverts to original entry price (matches backtest)
                                final_sl = c_sl                          # update SL for display; keep final_target as original for display
                                average_time_val = datetime.fromtimestamp(f['time']).strftime("%Y-%m-%d %H:%M:%S")
                                # MUST check for exit immediately after averaging to support same-candle resolution
                        
                        if has_averaged: # Check outcome even if we JUST averaged in same bar
                            if f['low'] <= c_target: 
                                outcome, end_idx, found_outcome = "WIN_AVG", k, True
                                profit_pts = (entry1 - c_target) + (actual_avg_price - c_target)
                                break
                            if f['high'] >= c_sl: 
                                outcome, end_idx, found_outcome = "LOSS_AVG", k, True
                                profit_pts = (entry1 - c_sl) + (actual_avg_price - c_sl)
                                break
 
                    if not found_outcome:
                        outcome, end_idx = ("ACTIVE_AVG" if has_averaged else "ACTIVE"), len(data) - 1
                        profit_pts = (entry1 - data[end_idx]['close']) + ((actual_avg_price - data[end_idx]['close']) if actual_avg_price else 0) if actual_avg_price else (entry1 - data[end_idx]['close'])
                    
                    trade_triggered = True
                    # Record will happen below
            
            if outcome:
                # Calculate strike for logging (Using offset if provided)
                strike_step = 50 if "NIFTY50" in request.symbol else (100 if "BANKNIFTY" in request.symbol else 100)
                atm_strike = round(entry1 / strike_step) * strike_step
                # Use offset if provided. ITM means -ve offset for Bullish, +ve for Bearish
                offset_val = getattr(request, 'strike_offset', 100)
                final_strike = atm_strike + (offset_val if ob['type'] == 'bearish' else -offset_val)
                
                # Capture actual metadata if provided by frontend
                actual_opt_entry = None
                actual_opt_exit = None
                actual_opt_symbol = None
                entry_time_str = datetime.fromtimestamp(current['time']).strftime("%Y-%m-%d %H:%M:%S")
                
                if request.metadata and entry_time_str in request.metadata:
                    m = request.metadata[entry_time_str]
                    actual_opt_entry = m.get('entry')
                    actual_opt_symbol = m.get('symbol')
                    if outcome != "ACTIVE":
                        actual_opt_exit = m.get('exitPrice') or m.get('current')
 
                # Fallback helper: Use spot/200 as a standard ATM premium estimate for NIFTY
                # For example, Nifty 25000 / 200 = 125, which is more realistic for current volatility
                estimate_divisor = 200 if "NIFTY50" in request.symbol else 150
                estimate_opt_price = round(entry1 / estimate_divisor, 1) 
                opt_price = actual_opt_entry if actual_opt_entry else (request.option_price if request.option_price > 0 else estimate_opt_price)
                
                option_avg_entry = None
                if actual_avg_price:
                    price_diff = actual_avg_price - entry1
                    option_avg_entry = round(opt_price + (price_diff * request.delta), 2)
 
                # Final Option Exit Price (Enforce metadata usage for accuracy)
                actual_opt_exit_val = actual_opt_exit if actual_opt_exit else (round(opt_price + (profit_pts / (2 if "AVG" in outcome else 1) * request.delta), 2) if outcome != "ACTIVE" and outcome != "ACTIVE_AVG" else None)
                
                # Calculate Option Points (Total for both legs if averaged)
                if outcome != "ACTIVE" and outcome != "ACTIVE_AVG":
                    if "AVG" in outcome and actual_avg_price:
                        # Leg 1: Exit - Entry1, Leg 2: Exit - EntryAvg
                        ea = option_avg_entry if option_avg_entry else round(opt_price + ((actual_avg_price - entry1) * request.delta if ob['type'] == 'bullish' else (entry1 - actual_avg_price) * request.delta), 2)
                        points = round((actual_opt_exit_val - opt_price) + (actual_opt_exit_val - ea), 2)
                    else:
                        points = round(actual_opt_exit_val - opt_price, 2)
                else:
                    # Running PnL (Estimated)
                    current_spot = data[-1]['close']
                    spot_move = (current_spot - entry1) if ob['type'] == 'bullish' else (entry1 - current_spot)
                    if outcome == "ACTIVE_AVG":
                        avg_spot_move = (current_spot - actual_avg_price) if ob['type'] == 'bullish' else (actual_avg_price - current_spot)
                        points = round((spot_move * request.delta) + (avg_spot_move * request.delta), 2)
                    else:
                        points = round(spot_move * request.delta, 2)
 
                trade_data = {
                    "entry_time": entry_time_str,
                    "exit_time": datetime.fromtimestamp(data[end_idx]['time']).strftime("%Y-%m-%d %H:%M:%S") if outcome != "ACTIVE" and outcome != "ACTIVE_AVG" else "Running",
                    "type": ob['type'],
                    "quantity": request.quantity * (2 if "AVG" in outcome else 1),
                    "entry": round(entry1, 2),
                    "exit_price": round(data[end_idx]['close'], 2) if outcome != "ACTIVE" and outcome != "ACTIVE_AVG" else round(data[-1]['close'], 2),
                    "exit": round(data[end_idx]['close'], 2) if outcome != "ACTIVE" and outcome != "ACTIVE_AVG" else round(data[-1]['close'], 2),
                    "strike_price": final_strike,
                    "option_symbol": actual_opt_symbol,
                    "option_entry": opt_price,
                    "option_avg_entry": option_avg_entry if option_avg_entry else (round(opt_price + ((actual_avg_price - entry1) * request.delta if ob['type'] == 'bullish' else (entry1 - actual_avg_price) * request.delta), 2) if actual_avg_price else None),
                    "option_exit": actual_opt_exit_val,
                    "avg_price": round(actual_avg_price, 2) if actual_avg_price else None,
                    "target": round(final_target, 2),
                    "sl": round(final_sl, 2),
                    "outcome": outcome,
                    "points": points,
                    "average_time": average_time_val
                }
                
                # Update strike_price if we have the real symbol
                if actual_opt_symbol:
                    # Extract strike from symbol like NSE:NIFTY2422222000CE
                    import re
                    match = re.search(r'(\d{5})(CE|PE)$', actual_opt_symbol)
                    if match:
                        trade_data["strike_price"] = float(match.group(1))
                
                # Alert Logic: Determine which timestamp to check for freshness
                # For Entry, use entry_time. For Average, use average_time. For Exit, use exit_time.
                check_time_str = entry_time_str
                if outcome in ["WIN", "LOSS", "WIN_AVG", "LOSS_AVG"]:
                    check_time_str = trade_data["exit_time"]
                elif outcome == "ACTIVE_AVG" and trade_data.get("average_time"):
                    check_time_str = trade_data["average_time"]
                
                try:
                    check_dt = datetime.strptime(check_time_str, "%Y-%m-%d %H:%M:%S")
                except:
                    try:
                        check_dt = datetime.strptime(check_time_str, "%Y-%m-%d %H:%M")
                    except:
                        check_dt = datetime.now()
 
                current_dt = datetime.now()
                # Use 10 min window for all alerts to be safe with server clock
                is_fresh = abs((current_dt - check_dt).total_seconds()) < 600 
 
                # Alert logic removed from strategy loop; handled by LiveTradingEngine or specific endpoints
                trade_log.append(trade_data)
                
                # Always jump index to end of trade to avoid overlapping signals
                i = end_idx + 1
                if halt_when_open:
                    break
        if not trade_triggered:
            i += 1
            
    return trade_log

@app.post("/api/fyers/smc-backtest")
def run_smc_backtest(request: SmcBacktestRequest):
    """
    Run a stateful SMC backtest mirroring live terminal behavior
    """
    try:
        fyers = fyers_config.get_fyers_session()
        
        # 1. Fetch History
        history_data = {
            "symbol": request.symbol,
            "resolution": request.resolution,
            "date_format": 1,
            "range_from": request.date_from,
            "range_to": request.date_to,
            "cont_flag": 1
        }
        
        response = fyers.history(data=history_data)
        if response.get('s') != 'ok':
            # Try unix if string fails
            d_from = int(datetime.strptime(request.date_from, "%Y-%m-%d").timestamp())
            d_to = int(datetime.strptime(request.date_to, "%Y-%m-%d").timestamp())
            history_data.update({"date_format": 0, "range_from": str(d_from), "range_to": str(d_to)})
            response = fyers.history(data=history_data)
            if response.get('s') != 'ok':
                raise HTTPException(status_code=400, detail=f"Fyers error: {response.get('message')}")

        candles = response.get('candles', [])
        formatted_data = [{"time": c[0], "open": c[1], "high": c[2], "low": c[3], "close": c[4]} for c in candles]

        if not formatted_data:
            return {"success": True, "message": "No data found for the given range", "results": None}

        # 2. Run Backtest Engine
        engine = BacktestTradingEngine(request.dict())
        results = engine.run(formatted_data)

        # Save to CSV (optional)
        # save_trades_to_csv(results['trade_log'], request.symbol)
        
        return {
            "success": True,
            "results": results
        }
    except Exception as e:
        import traceback
        print(traceback.format_exc())
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/fyers/smc-live-signals")
def get_smc_live_signals(request: SmcBacktestRequest):
    """
    Dedicated endpoint for generating live signals using the same strategy logic as backtesting.
    """
    try:
        fyers = fyers_config.get_fyers_session()
        
        # 1. Fetch History
        history_data = {
            "symbol": request.symbol,
            "resolution": request.resolution,
            "date_format": 1,
            "range_from": request.date_from,
            "range_to": request.date_to,
            "cont_flag": 1
        }
        
        response = fyers.history(data=history_data)
        if response.get('s') != 'ok':
            # Try unix if string fails
            try:
                d_from = int(datetime.strptime(request.date_from, "%Y-%m-%d").timestamp())
                d_to = int(datetime.strptime(request.date_to, "%Y-%m-%d").timestamp())
                history_data.update({"date_format": 0, "range_from": str(d_from), "range_to": str(d_to)})
                response = fyers.history(data=history_data)
            except:
                pass
            
            if response.get('s') != 'ok':
                raise HTTPException(status_code=400, detail=f"Fyers error: {response.get('message')}")

        candles = response.get('candles', [])
        formatted_data = []
        for c in candles:
            formatted_data.append({"time": c[0], "open": c[1], "high": c[2], "low": c[3], "close": c[4]})

        if not formatted_data:
            return {"success": True, "signals": []}

        # 2. Strategy Logic (Shared with Backtest)
        trade_log = process_smc_strategy(formatted_data, request)
        
        # Save to dedicated LIVE CSV
        save_trades_to_csv(trade_log, request.symbol, "smc_live_signals.csv")

        # FILTER: Only return TODAY'S signals to the frontend as requested
        today_str = datetime.now().strftime("%Y-%m-%d")
        todays_signals = [t for t in trade_log if t.get('entry_time', '').startswith(today_str)]

        return {
            "success": True,
            "results": {
                "trade_log": todays_signals
            }
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

def get_optimal_strike(fyers, symbol: str, side: str, expiry_ts: Optional[int] = None,
                       target_strike: Optional[float] = None,
                       strike_offset: Optional[int] = None):
    """
    Identify the optimal option strike for order placement.

    Strike selection priority:
      1. If target_strike is given → exact match (used for averaging into same leg)
      2. If strike_offset is given → calculate strike relative to spot/ATM
      3. Delta-based: find the option whose |delta| is closest to 0.65 (fallback)

    Returns: (option_symbol, ltp, error_message)
    """
    TARGET_DELTA  = 0.65
    try:
        # 1. Get real-time spot price
        quotes_res = fyers.quotes({"symbols": symbol})
        if 'd' not in quotes_res or not quotes_res['d']:
            return None, None, "Failed to fetch quote for symbol"
        ltp = quotes_res['d'][0]['v']['lp']

        # 2. Determine expiry timestamp
        if expiry_ts is None:
            init_chain = fyers.optionchain({"symbol": symbol, "strikecount": 1})
            if 'data' not in init_chain or 'expiryData' not in init_chain['data']:
                return None, ltp, "Failed to fetch expiry data"
            expiry_data = init_chain['data']['expiryData']
            if not expiry_data:
                return None, ltp, "No expiries found"
            expiry_ts = expiry_data[0]['expiry']

        # 3. Fetch option chain
        chain_params = {"symbol": symbol, "strikecount": 20, "timestamp": expiry_ts}
        chain_res = fyers.optionchain(chain_params)
        if 'data' not in chain_res or 'optionsChain' not in chain_res['data']:
            return None, ltp, "No option chain data found"

        options = chain_res['data']['optionsChain']
        option_type = "CE" if side.upper() == "BULLISH" else "PE"
        valid_options = [o for o in options if o.get('symbol', '').endswith(option_type)]
        if not valid_options:
            return None, ltp, f"No {option_type} options found in chain"

        # Filter by strikes divisible by 100 for better liquidity
        round100 = [o for o in valid_options if int(o['strike_price']) % 100 == 0]
        if round100:
            valid_options = round100

        selected = None
        note = ""

        # Priority 1: Exact target strike match
        if target_strike is not None:
            valid_options.sort(key=lambda o: abs(o['strike_price'] - target_strike))
            selected = valid_options[0]
            note = f"target_strike={target_strike}"

        # Priority 2: Strike Offset from Spot (ITM/OTM)
        elif strike_offset is not None:
            # Bullish CE: ITM is below spot. Bearish PE: ITM is above spot.
            # target = spot - offset (BULLISH) or spot + offset (BEARISH)
            calc_target = ltp + (strike_offset if side.upper() == "BEARISH" else -strike_offset)
            valid_options.sort(key=lambda o: abs(o['strike_price'] - calc_target))
            selected = valid_options[0]
            note = f"offset={strike_offset} (target ~{int(calc_target)})"

        # Priority 3: Delta-based fallback
        else:
            options_with_delta = [o for o in valid_options if o.get('delta') is not None]
            if options_with_delta:
                options_with_delta.sort(key=lambda o: abs(abs(o['delta']) - TARGET_DELTA))
                selected = options_with_delta[0]
                note = f"delta={abs(selected['delta']):.3f}"
            else:
                # Priority 4: ATM fallback
                valid_options.sort(key=lambda o: abs(o['strike_price'] - ltp))
                selected = valid_options[0]
                note = "ATM fallback"

        opt_ltp = _fetch_opt_ltp(fyers, selected['symbol'])
        print(f"[Strike] Spot={ltp} | {side} {option_type} | {note} | "
              f"Selected: {selected['symbol']} strike={selected['strike_price']} ltp={opt_ltp}")

        return selected['symbol'], opt_ltp, None

    except Exception as e:
        return None, None, str(e)


def _fetch_opt_ltp(fyers, opt_symbol: str) -> float:
    """Fetch last-traded price for a single option symbol."""
    try:
        res = fyers.quotes({"symbols": opt_symbol})
        if 'd' in res and res['d']:
            return float(res['d'][0]['v']['lp'])
    except Exception:
        pass
    return 0.0


@app.post("/api/fyers/identify-strike")
def identify_strike(request: IdentifyStrikeRequest):
    """
    Identify the strike price with 0.60-0.70 delta
    For now, uses a heuristic: 100-150 points ITM for Nifty
    """
    try:
        fyers = fyers_config.get_fyers_session()
        opt_sym, ltp, err = get_optimal_strike(fyers, request.symbol, request.side, strike_offset=request.strike_offset)
        
        if not opt_sym:
             return {
                "success": False,
                "message": f"Could not identify strike: {err}",
            }
            
        return {
            "success": True,
            "symbol": opt_sym,
            "ltp": ltp
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class TestOrderRequest(BaseModel):
    symbol: str = "NSE:NIFTY50-INDEX"
    side: str = "BULLISH"
    qty: int = 1
    order_type: str = "LIMIT" # LIMIT or MARKET
    product_type: str = "INTRADAY" # INTRADAY, CNC, MARGIN
    expiry_ts: Optional[int] = None # Optional timestamp for specific expiry
    target_option_symbol: Optional[str] = None # Force specific symbol for averaging
    strike_offset: int = 100 # New: Offset relative to ATM (signed)
    side_action: int = 1 # 1 for Buy, -1 for Sell


@app.get("/api/fyers/expiries")
def get_option_expiries(symbol: str = "NSE:NIFTY50-INDEX"):
    """
    Fetch available option expiries for a symbol
    """
    try:
        fyers = fyers_config.get_fyers_session()
        # Fetch chain with default params to get expiries
        chain_res = fyers.optionchain({"symbol": symbol, "strikecount": 1})
        
        data = chain_res.get('data', {})
        
        expiries = []
        if 'expiryData' in data:
            # extract unique expiry timestamps
            expiries = [e['expiry'] for e in data['expiryData']]
            expiries = sorted(list(set(expiries)))
            
        return {
            "success": True,
            "expiries": expiries
        }
    except Exception as e:
        return {"success": False, "message": str(e)}

@app.post("/api/fyers/test/place-order")
def place_test_order(request: TestOrderRequest):
    """
    Places a TEST Limit Order with correct Strategy Logic (Strike Selection)
    Safeguard: Places Limit Order at 50% of LTP to prevent execution.
    """
    try:
        fyers = fyers_config.get_fyers_session()
        
        # 1. Identify Correct Strike
        # Pass expiry_ts if provided
        opt_symbol, ltp, err = get_optimal_strike(
            fyers, request.symbol, request.side, 
            request.expiry_ts, 
            strike_offset=getattr(request, 'strike_offset', 100)
        )
        
        if not opt_symbol:
             return {
                "success": False,
                "message": f"Failed to identify strategy strike price: {err}"
            }
            
        # 2. Determine Price & Type
        if ltp is None: ltp = 0
        
        # Fyers Order Type Map: 1 => Limit, 2 => Market
        fyers_order_type = 2 if request.order_type == "MARKET" else 1
        
        limit_price = 0
        if fyers_order_type == 1:
            # Safe Limit Price if LIMIT
            limit_price = round(ltp * 0.5, 1) # 50% of current price
            if limit_price < 0.1: limit_price = 0.1
            
        # 3. Place Order
        data = {
            "symbol": opt_symbol,
            "qty": request.qty,
            "type": fyers_order_type,
            "side": 1, # Buy
            "productType": request.product_type,
            "limitPrice": limit_price,
            "stopPrice": 0,
            "validity": "DAY",
            "disclosedQty": 0,
            "offlineOrder": False,
        }
        
        response = fyers.place_order(data=data)
        
        if response.get('s') != 'ok':
             return {
                "success": False,
                "message": f"Fyers Order Failed: {response.get('message')}",
                "response": response
            }
            
        return {
            "success": True,
            "message": "Strategy Test Order Placed Successfully",
            "order_id": response.get('id'),
            "details": f"Placed {'LIMIT' if fyers_order_type == 1 else 'MARKET'} Buy for {opt_symbol} at {limit_price if fyers_order_type == 1 else 'MARKET'}"
        }
        
    except Exception as e:
        return {
            "success": False, 
            "message": f"Server Error: {str(e)}"
        }

@app.post("/api/fyers/place-order")
def place_real_order(request: TestOrderRequest):
    """
    Places a REAL Live Order (Limit or Market)
    """
    try:
        fyers = fyers_config.get_fyers_session()
        
        # 1. Identify Correct Strike
        # Handle empty string expiry from frontend
        expiry = request.expiry_ts
        if isinstance(expiry, str) and not expiry.strip():
            expiry = None
        elif isinstance(expiry, str):
            try:
                expiry = int(expiry)
            except:
                expiry = None
                
        # Pass expiry_ts if provided
        if request.target_option_symbol:
            opt_symbol = request.target_option_symbol
            # Fetch LTP just for confirmation
            opt_quote = fyers.quotes({"symbols": opt_symbol})
            ltp = 0
            if 'd' in opt_quote and opt_quote['d']:
                ltp = opt_quote['d'][0]['v']['lp']
            err = None
        else:
            opt_symbol, ltp, err = get_optimal_strike(
                fyers, request.symbol, request.side, expiry,
                strike_offset=request.strike_offset
            )
        
        if not opt_symbol:
             return {
                "success": False,
                "message": f"Failed to identify strategy strike price: {err}"
            }
            
        # 2. Determine Price & Type
        if ltp is None: ltp = 0
        
        # Fyers Order Type Map: 1 => Limit, 2 => Market
        fyers_order_type = 2 if request.order_type == "MARKET" else 1
        
        limit_price = 0
        if fyers_order_type == 1:
            # For Real Limit Order, we might want to place it slightly above LTP for buy to ensure fill, 
            # or exactly at LTP. For now, let's use LTP.
            limit_price = round(ltp, 1) 
            if limit_price < 0.1: limit_price = 0.1
            
        # 3. Place Order
        data = {
            "symbol": opt_symbol,
            "qty": request.qty,
            "type": fyers_order_type,
            "side": request.side_action, # 1=Buy, -1=Sell
            "productType": request.product_type,
            "limitPrice": limit_price,
            "stopPrice": 0,
            "validity": "DAY",
            "disclosedQty": 0,
            "offlineOrder": False,
        }
        
        print(f"DEBUG: Placing {'BUY' if request.side_action == 1 else 'SELL'} Order Payload to Fyers: {data}")
        response = fyers.place_order(data=data)
        
        if response.get('s') != 'ok':
             logger.error(f"❌ Fyers Order Failed Payload: {data}")
             logger.error(f"❌ Fyers Order Failed Response: {response}")
             return {
                "success": False,
                "message": f"Fyers Order Failed: {response.get('message')}. Full response: {response}",
                "response": response
            }
            
        return {
            "success": True,
            "message": "Live Order Placed Successfully",
            "order_id": response.get('id'),
            "details": f"Placed {'LIMIT' if fyers_order_type == 1 else 'MARKET'} Buy for {opt_symbol} at {limit_price if fyers_order_type == 1 else 'MARKET'}"
        }
        
    except Exception as e:
        return {
            "success": False, 
            "message": f"Server Error: {str(e)}"
        }

# ── Trade Journal ───────────────────────────────────────────────────────────

class JournalTradeRequest(BaseModel):
    entry_time: str
    exit_time: Optional[str] = None
    strategy: Optional[str] = "SMC Live"
    setup: Optional[str] = None          # e.g. "Bullish Order Block"
    type: Optional[str] = None           # 'bullish' | 'bearish'
    trade_symbol: Optional[str] = None   # underlying index symbol
    spot_entry: Optional[float] = None
    spot_target: Optional[float] = None
    spot_sl: Optional[float] = None
    spot_exit: Optional[float] = None
    option_symbol: Optional[str] = None  # actual option contract symbol
    option_entry: Optional[float] = None
    option_exit: Optional[float] = None
    quantity: Optional[int] = None
    gross_pnl: Optional[float] = None    # override; calculated if omitted
    option_points: Optional[float] = None
    outcome: Optional[str] = None        # WIN | LOSS | WIN_AVG | LOSS_AVG | MANUAL
    notes: Optional[str] = ""


@app.post("/api/journal/live-trade")
def journal_live_trade(req: JournalTradeRequest):
    """
    Write one completed live trade to the daily Excel journal.
    Called by the frontend immediately after a position is fully closed.
    File: backend/journals/live_journal_YYYY-MM-DD.xlsx
    """
    try:
        ok = trade_journal.append_trade(req.model_dump())
        if ok:
            return {"success": True, "message": "Trade journalled successfully."}
        else:
            return {"success": False, "message": "Journal write failed — check server logs."}
    except Exception as e:
        print(f"❌ Journal endpoint error: {e}")
        return {"success": False, "message": str(e)}


@app.get("/api/journal/list")
def list_journals():
    """
    List all available trade journal files (by date).
    """
    import glob
    files = sorted(glob.glob(os.path.join(trade_journal.JOURNAL_DIR, "live_journal_*.xlsx")), reverse=True)
    results = []
    for f in files:
        fname = os.path.basename(f)
        date  = fname.replace("live_journal_", "").replace(".xlsx", "")
        results.append({"date": date, "filename": fname, "size_kb": round(os.path.getsize(f) / 1024, 1)})
    return {"success": True, "journals": results}


@app.get("/api/test-email")
def test_email():
    """
    Sends a test email using the configured credentials and returns full diagnostic info.
    """
    import smtplib
    sender, password, receiver = fyers_config.get_email_config()

    result = {
        "sender": sender,
        "receiver": receiver,
        "password_set": bool(password and password not in ("your-app-password", "")),
    }

    if not result["password_set"] or not sender or "your-" in sender:
        result["success"] = False
        result["message"] = "Email credentials are not configured in fyers_credentials.json"
        return result

    try:
        import email.mime.text as _mt
        import email.mime.multipart as _mm
        msg = _mm.MIMEMultipart()
        msg["From"] = sender
        msg["To"] = receiver
        msg["Subject"] = "✅ Algo Trading — Email Test"
        msg.attach(_mt.MIMEText(
            f"Email test successful!\n\nSender: {sender}\nReceiver: {receiver}\nTime: {datetime.now()}", "plain"
        ))
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=10) as server:
            server.starttls()
            server.login(str(sender), str(password))
            server.sendmail(sender, receiver, msg.as_string())
        result["success"] = True
        result["message"] = f"Test email sent successfully to {receiver}"
    except smtplib.SMTPAuthenticationError as e:
        result["success"] = False
        result["message"] = f"Authentication failed — wrong email/password or App Password not set. Detail: {e}"
    except smtplib.SMTPException as e:
        result["success"] = False
        result["message"] = f"SMTP error: {e}"
    except Exception as e:
        result["success"] = False
        result["message"] = f"Unexpected error: {e}"

    return result

# --- LIVE TRADING ENGINE INTEGRATION ---
import live_trading_engine

class EngineAppContext:
    def check_live_signal_internal(self, req_data: dict, preloaded_candles=None):
        if isinstance(req_data, dict):
            req = SmcBacktestRequest(**req_data)
        else:
            req = req_data
        return check_live_signal(req, preloaded_candles=preloaded_candles)
        
    def place_order_internal(self, payload: dict):
        class _Req: pass
        req = _Req()
        for k, v in payload.items(): setattr(req, k, v)
        try:
            return place_real_order(req)
        except Exception as e:
            return {"success": False, "message": str(e)}
            
    def journal_trade_internal(self, payload: dict):
        try:
            # Use the actual Pydantic model so that model_dump() is available
            req = JournalTradeRequest(**payload)
            return journal_live_trade(req)
        except Exception as e:
            logger.error(f"❌ Failed to internal-journal trade: {e}")
            return {"success": False, "message": str(e)}
        
    def send_daily_limit_alert_internal(self, reason, pnl, limit):
        req = DailyLimitAlertRequest(
            reason=reason, daily_realized_pnl=pnl, daily_loss_limit=limit, trades_executed=0, max_trades=0
        )
        return send_daily_limit_alert(req)

    def send_signal_alert_internal(self, signal_data: dict, alert_type: str):
        """Dispatched from engine to avoid strategy-loop duplicate alerts"""
        email_utils.send_signal_email(signal_data, alert_type)
        whatsapp_utils.send_whatsapp_alert(signal_data, alert_type)

engine_context = EngineAppContext()
live_engine = live_trading_engine.get_engine(app_context=engine_context)

class StartLiveTradingRequest(BaseModel):
    params: dict
    
class ForceExitRequest(BaseModel):
    symbol: str
    qty: int
    is_buy: bool
    avg_price: float
    ltp: float

@app.post("/api/live-trading/start")
def start_live_session(req: StartLiveTradingRequest):
    success = live_engine.start_session(req.params)
    return {"success": success, "message": live_engine.status_message}

@app.post("/api/live-trading/stop")
def stop_live_session():
    live_engine.stop_session("Manually stopped by user")
    return {"success": True}

@app.get("/api/live-trading/status")
def get_live_status():
    return {"success": True, "status": live_engine.get_status()}

@app.post("/api/live-trading/pulse")
def pulse_live_terminal():
    """
    Called by UI every 5 seconds.
    Triggers one cycle of market polling, risk evaluation, and strategy scanning.
    """
    return live_engine.pulse()

@app.post("/api/live-trading/force-exit")
def force_exit_live_position(req: ForceExitRequest):
    try:
        live_engine.force_exit_position(req.symbol, req.qty, req.is_buy, req.avg_price, req.ltp)
        return {"success": True}
    except Exception as e:
        return {"success": False, "message": str(e)}

@app.post("/api/live-trading/reset-daily-guard")
def reset_live_daily_guard():
    live_engine.reset_daily_guard()
    return {"success": True}

class UpdateConfigRequest(BaseModel):
    params: dict

@app.patch("/api/live-trading/update-config")
def update_live_config(req: UpdateConfigRequest):
    """
    Merge updated params into the running engine without stopping it.
    All risk, strategy, and scanning settings take effect on the next tick.
    Symbol and resolution changes are silently ignored while live (they
    require a candle history reload which can only happen on session start).
    """
    IMMUTABLE_WHILE_LIVE = {"symbol", "resolution"}  # require restart to take effect safely
    safe_params = {k: v for k, v in req.params.items() if k not in IMMUTABLE_WHILE_LIVE}

    if not safe_params:
        return {"success": True, "message": "No mutable params provided"}

    # Merge into current params dict
    live_engine.params.update(safe_params)

    # Re-apply all engine-level config knobs immediately
    live_engine.halt_scanning_when_open = bool(live_engine.params.get('halt_scanning_when_open', True))
    live_engine.max_loss_points        = int(live_engine.params.get('max_loss_points', 30))
    live_engine.max_trade_limit        = int(live_engine.params.get('max_trade_limit', 2))
    live_engine.enable_per_trade_max_loss = bool(live_engine.params.get('enable_per_trade_max_loss', True))
    live_engine.enable_daily_max_loss     = bool(live_engine.params.get('enable_daily_max_loss', True))

    # Recalculate derived daily loss cap
    qty = live_engine.params.get('quantity', 65)
    live_engine.max_daily_loss_amount = (qty * live_engine.max_loss_points) * live_engine.max_trade_limit

    live_engine.log(f"🔧 Config updated live — HaltOnOpen:{live_engine.halt_scanning_when_open} | "
                    f"MaxLoss:{live_engine.max_loss_points}pts | MaxTrades:{live_engine.max_trade_limit} | "
                    f"PerTradeGuard:{live_engine.enable_per_trade_max_loss} | DailyGuard:{live_engine.enable_daily_max_loss}")

    return {"success": True, "applied": list(safe_params.keys())}

@app.get("/api/live-trading/spot/{symbol}")
def get_live_spot_price(symbol: str):
    try:
        fyers = fyers_config.get_fyers_session()
        if not fyers:
            return {"success": False, "message": "Fyers not logged in"}
        res = fyers.quotes({"symbols": symbol})
        if isinstance(res, dict) and 'd' in res and res['d']:
            lp = float(res['d'][0]['v']['lp'])
            return {"success": True, "lp": lp}
        return {"success": False, "message": "Symbol not found or Fyers error"}
    except Exception as e:
        return {"success": False, "message": str(e)}

@app.get("/api/live-trading/orders")
def get_live_orders():
    try:
        fyers = fyers_config.get_fyers_session()
        if not fyers:
            return {"success": False, "message": "Fyers not logged in"}
        res = fyers.orderbook()
        if res.get('s') == 'ok':
            orders = res.get('orderBook', [])
            orders.sort(key=lambda x: x.get('orderDateTime', ''), reverse=True)
            return {"success": True, "orders": orders}
        return {"success": False, "message": f"Fyers error: {res.get('message')}"}
    except Exception as e:
        return {"success": False, "message": str(e)}


@app.get("/api/live-trading/scanner-status")
def get_scanner_status():
    """
    Returns the current scanning status of the live engine.
    Used by frontend to show a 'Scanning...' indicator.
    """
    return {
        "success": True, 
        "is_scanning": getattr(live_engine, "is_scanning", False),
        "timestamp": datetime.now()
    }


# ─── WebSocket: Real-Time Status Push (DISABLED) ───────────────────────────────
# WebSocket has been disabled in favor of UI-driven pulse polling for better stability.
# The endpoints /api/live-trading/pulse and /api/live-trading/status handle updates now.


from ema_backtest_engine import EmaRetracementEngine

@app.post("/api/backtest/ema-retracement")
def run_ema_backtest(request: SmcBacktestRequest):
    try:
        from datetime import timedelta
        fyers = fyers_config.get_fyers_session()
        
        # Optimized Warmup Period based on resolution
        res_map = {"1": 5, "5": 5, "15": 15, "30": 30, "60": 30, "D": 365, "W": 730, "M": 1825}
        warmup_days = res_map.get(request.resolution, 30)
        
        date_from_dt = datetime.strptime(request.date_from, "%Y-%m-%d")
        warmup_from_dt = date_from_dt - timedelta(days=warmup_days)
        
        # Always use date_format 0 (Unix) for internal processing
        d_from = str(int(warmup_from_dt.timestamp()))
        d_to = str(int(datetime.strptime(request.date_to, "%Y-%m-%d").timestamp()))
        
        data = {
            "symbol": request.symbol,
            "resolution": request.resolution,
            "date_format": 0,
            "range_from": d_from,
            "range_to": d_to,
            "cont_flag": 1 if request.resolution not in ["D", "W", "M"] else 0
        }
        
        print(f"Fetching History: {request.symbol} {request.resolution} from {warmup_from_dt.strftime('%Y-%m-%d')} to {request.date_to}")
        res = fyers.history(data=data)
        
        if res.get('s') != 'ok':
            # Fallback for indices/continuous data flag
            data.update({"cont_flag": 0})
            res = fyers.history(data=data)
            
        if res.get('s') != 'ok':
            logger.error(f"Fyers History Error: {res}")
            return {"success": False, "message": f"Fyers error: {res.get('message', 'Failed to fetch history')}"}
            
        candles = res.get('candles', [])
        if not candles:
             return {"success": False, "message": f"No data found for {request.symbol} in range."}
             
        # Robust parsing of candle data
        formatted = []
        for c in candles:
            try:
                # Handle both string (date_format 1) and int (date_format 0) timestamps
                t = int(c[0]) if isinstance(c[0], (int, float)) else int(datetime.strptime(c[0], "%Y-%m-%d %H:%M:%S").timestamp()) 
                formatted.append({
                    "time": t,
                    "open": float(c[1]),
                    "high": float(c[2]),
                    "low": float(c[3]),
                    "close": float(c[4])
                })
            except: continue
        
        print(f"Parsed {len(formatted)} candles. Running Engine...")
        engine = EmaRetracementEngine({
            "symbol": request.symbol,
            "target": float(request.target),
            "stop_loss": float(request.stop_loss),
            "avg_trigger": float(request.avg_trigger),
            "quantity": int(request.quantity),
            "filter_date": request.date_from 
        })
        
        results = engine.run(formatted)
        
        if "error" in results:
             return {"success": False, "message": results["error"]}
             
        # Diagnostic logging
        trade_count = results.get('performance', {}).get('total_trades', 0)
        print(f"Backtest Finished: {trade_count} trades found for {request.symbol}")
        
        return {
            "success": True, 
            "results": results
        }
    except Exception as e:
        import traceback
        logger.error(f"EMA Backtest Error: {str(e)}\n{traceback.format_exc()}")
        return {"success": False, "message": str(e), "trace": traceback.format_exc()}

if __name__ == "__main__":
    # Development only — use gunicorn.conf.py for production
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
        reload_excludes=["*.log", "*.csv", "fyers_token.txt", "logs/*"],
        ws_per_message_deflate=False,
        ws_ping_interval=None
    )
