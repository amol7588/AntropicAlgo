# Fyers API Integration Guide

## Overview
This backend now includes Fyers API v3 integration for fetching real-time and historical market data.

## Setup Instructions

### 1. Install Dependencies
```bash
pip install -r requirements.txt
```

### 2. Get Fyers API Credentials
1. Register at [Fyers](https://myapi.fyers.in/)
2. Create an API app to get your Client ID and Secret Key
3. **IMPORTANT - Configure Redirect URL:**
   - In your Fyers App settings, you MUST add the redirect URL
   - For local development, use: `http://127.0.0.1:8000/fyers/callback`
   - **Note:** Fyers requires `127.0.0.1` (NOT `localhost`)
   - For production, use: `https://yourdomain.com/fyers/callback`
4. Generate an access token

### 3. Configure Credentials
Update `fyers_config.py` or set environment variables:

```bash
# Windows PowerShell
$env:FYERS_CLIENT_ID="YOUR_CLIENT_ID_HERE"
$env:FYERS_SECRET_KEY="YOUR_SECRET_KEY_HERE"
$env:FYERS_ACCESS_TOKEN="YOUR_ACCESS_TOKEN_HERE"
```

Or directly edit `fyers_config.py`:
```python
FYERS_CLIENT_ID = "YOUR_CLIENT_ID"
FYERS_SECRET_KEY = "YOUR_SECRET_KEY"
FYERS_ACCESS_TOKEN = "YOUR_ACCESS_TOKEN"
```

## API Endpoints

### Authentication

#### POST `/api/fyers/auth`
Authenticate with Fyers API using an access token.

**Request:**
```json
{
  "access_token": "your_access_token_here"
}
```

**Response:**
```json
{
  "success": true,
  "message": "Fyers API authenticated successfully"
}
```

#### GET `/api/fyers/status`
Check authentication status.

**Response:**
```json
{
  "authenticated": true,
  "client_id": "YOUR_CLIENT_ID"
}
```

### Market Data

#### POST `/api/fyers/quotes`
Get real-time quotes for multiple symbols.

**Request:**
```json
{
  "symbols": ["NSE:SBIN-EQ", "NSE:RELIANCE-EQ", "NSE:NIFTY50-INDEX"]
}
```

**Response:**
```json
{
  "success": true,
  "data": [
    {
      "symbol": "NSE:SBIN-EQ",
      "ltp": 550.25,
      "open": 548.00,
      "high": 552.00,
      "low": 547.50,
      "close": 549.00,
      "volume": 1500000
    }
  ]
}
```

#### POST `/api/fyers/history`
Get historical candle data.

**Request:**
```json
{
  "symbol": "NSE:SBIN-EQ",
  "resolution": "D",
  "date_format": "1",
  "range_from": "1640995200",
  "range_to": "1672531199",
  "cont_flag": "1"
}
```

**Resolution Options:**
- Intraday: `"1"`, `"5"`, `"15"`, `"30"`, `"60"` (minutes)
- Daily and above: `"D"` (day), `"W"` (week), `"M"` (month)

**Response:**
```json
{
  "success": true,
  "symbol": "NSE:SBIN-EQ",
  "resolution": "D",
  "candles": [
    {
      "timestamp": 1640995200,
      "open": 545.0,
      "high": 550.0,
      "low": 543.0,
      "close": 548.0,
      "volume": 2000000
    }
  ],
  "count": 100
}
```

#### GET `/api/fyers/market-depth/{symbol}`
Get market depth (order book) for a symbol.

**Example:** `/api/fyers/market-depth/NSE:SBIN-EQ`

**Response:**
```json
{
  "success": true,
  "data": {
    "bids": [...],
    "asks": [...],
    "totalbuyqty": 500000,
    "totalsellqty": 450000
  }
}
```

## Symbol Format
Fyers uses the following symbol format:
- Equities: `NSE:SYMBOL-EQ` (e.g., `NSE:SBIN-EQ`, `NSE:RELIANCE-EQ`)
- Futures: `NSE:SYMBOL24JANFUT` (e.g., `NSE:NIFTY24JANFUT`)
- Options: `NSE:SYMBOL24JAN18000CE` (e.g., `NSE:NIFTY24JAN18000CE`)
- Indices: `NSE:NIFTY50-INDEX`, `NSE:BANKNIFTY-INDEX`

## Testing the API

1. Start the backend server:
```bash
python main.py
```

2. Visit the interactive API docs:
   - Swagger UI: http://localhost:8000/docs
   - ReDoc: http://localhost:8000/redoc

3. First, authenticate with your Fyers access token via `/api/fyers/auth`
4. Then use the market data endpoints

## Example Usage with Python

```python
import requests

# 1. Authenticate
auth_response = requests.post('http://localhost:8000/api/fyers/auth', json={
    'access_token': 'your_access_token_here'
})

# 2. Get real-time quotes
quotes_response = requests.post('http://localhost:8000/api/fyers/quotes', json={
    'symbols': ['NSE:SBIN-EQ', 'NSE:RELIANCE-EQ']
})
print(quotes_response.json())

# 3. Get historical data
import time
history_response = requests.post('http://localhost:8000/api/fyers/history', json={
    'symbol': 'NSE:SBIN-EQ',
    'resolution': 'D',
    'date_format': '1',
    'range_from': str(int(time.time()) - 30*24*60*60),  # Last 30 days
    'range_to': str(int(time.time())),
    'cont_flag': '1'
})
print(history_response.json())
```

## Notes
- The Fyers API has rate limits. Check their documentation for details.
- Access tokens expire periodically. You'll need to regenerate and re-authenticate.
- Market data is available only during market hours (9:15 AM - 3:30 PM IST for NSE).
- Historical data availability depends on your Fyers subscription plan.

## Error Handling
All endpoints return appropriate HTTP status codes:
- `200`: Success
- `400`: Bad request or Fyers API error
- `401`: Not authenticated
- `500`: Server error
