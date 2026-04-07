# Trading Algorithm API

A FastAPI-based backend for algorithmic trading.

## Features

- RESTful API for managing trades
- Trading strategy management
- Market data integration (placeholder)
- Backtesting functionality (placeholder)
- CORS enabled for Angular frontend

## Installation

1. Create a virtual environment:
```bash
python -m venv venv
```

2. Activate the virtual environment:
```bash
# Windows
venv\Scripts\activate

# Linux/Mac
source venv/bin/activate
```

3. Install dependencies:
```bash
pip install -r requirements.txt
```

## Running the API

```bash
python main.py
```

The API will be available at `http://localhost:8000`

## API Documentation

Once running, visit:
- Swagger UI: `http://localhost:8000/docs`
- ReDoc: `http://localhost:8000/redoc`

## Endpoints

- `GET /` - API info
- `GET /api/trades` - Get all trades
- `POST /api/trades` - Create a new trade
- `GET /api/trades/{id}` - Get a specific trade
- `PUT /api/trades/{id}` - Update a trade
- `DELETE /api/trades/{id}` - Delete a trade
- `GET /api/strategies` - Get all strategies
- `POST /api/strategies` - Create a new strategy
- `GET /api/market-data/{symbol}` - Get market data
- `POST /api/backtest` - Run backtest

## Next Steps

1. Integrate with real market data providers (Alpha Vantage, Yahoo Finance, etc.)
2. Implement actual backtesting logic
3. Add database persistence (PostgreSQL, MongoDB, etc.)
4. Implement authentication and authorization
5. Add WebSocket support for real-time data
