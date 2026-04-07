import unittest
from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient
import sys
import os
import time
from datetime import datetime, time as dt_time

# Ensure backend_ws is in the path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Use production config for testing environment validation (Mocks remain active)
os.environ["APP_ENV"] = "production"
os.environ["ALLOWED_ORIGINS"] = "*"

# Prevent real API calls/sessions during import
with patch('fyers_apiv3.fyersModel.FyersModel.get_profile', return_value={'s': 'ok'}):
    from main import app, live_engine_v2

class TestIntegrationAlgoTrade(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        
        # 0. Reset Global Singleton State for Isolation
        live_engine_v2.is_live = False
        live_engine_v2.is_daily_halted = False
        live_engine_v2.is_day_done = False
        live_engine_v2.daily_realized_pnl = 0.0
        live_engine_v2.max_loss_triggered = False
        live_engine_v2.daily_loss_triggered = False
        live_engine_v2.current_signal = None
        live_engine_v2.live_positions = []
        live_engine_v2._last_signal_check_ts = 0.0
        live_engine_v2._last_scanned_candle_time = 0.0
        
        # 1. Mock Fyers Session
        self.mock_fyers = MagicMock()
        self.mock_fyers.quotes.return_value = {"s": "ok", "d": [{"v": {"lp": 22000.0}}]}
        self.mock_fyers.history.return_value = {"s": "ok", "candles": [[int(time.time()), 21900, 22100, 21800, 22000, 1000]]}
        self.mock_fyers.positions.return_value = {"s": "ok", "netPositions": []}
        self.mock_fyers.place_order.return_value = {"s": "ok", "id": "ORDER123"}
        
        # 2. Patch the session provider
        self.fyers_patcher = patch('fyers_config.get_fyers_session', return_value=self.mock_fyers)
        self.fyers_patcher.start()

        # 3. Make the Engine Executor SYNCHRONOUS for testing to avoid race conditions
        self.original_executor = live_engine_v2.executor
        self.mock_executor = MagicMock()
        # Immediately execute any function submitted to the executor
        self.mock_executor.submit.side_effect = lambda func, *args, **kwargs: func(*args, **kwargs)
        live_engine_v2.executor = self.mock_executor

    def tearDown(self):
        self.fyers_patcher.stop()
        live_engine_v2.stop_session("Cleanup test")
        # Restore the original executor
        live_engine_v2.executor = self.original_executor

    def test_end_to_end_signal_to_order(self):
        """
        Integration: Start -> Pulse -> Signal Detect -> Order Placement
        """
        # Start Session
        params = {
            "symbol": "NSE:NIFTY50-INDEX", "quantity": 50, "resolution": "5",
            "max_loss_points": 30, "max_trade_limit": 2, "signal_buffer_mins": 10
        }
        self.client.post("/api/live-trading-v2/start", json={"params": params})
        
        # Prepare a mock BUY signal
        mock_signal = {
            "entry_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "type": "bullish", "entry": 22000.0, "target": 22050.0, "sl": 21950.0, "outcome": "ACTIVE",
            "option_symbol": "NSE:NIFTY2640722000CE" # Bypass strike selection for test stability
        }
        
        # Patch BOTH main and engine_v2 datetime to bypass market-close 14:30 logic
        with patch('main.check_live_signal', return_value={"success": True, "has_signal": True, "signal": mock_signal}), \
             patch('main.datetime') as mock_dt_main, \
             patch('live_trading_engine_v2.datetime') as mock_dt_engine:
            
            # Simulate 11:00 AM (Well within trading hours)
            sim_now = datetime(2026, 4, 6, 11, 0, 0)
            mock_dt_main.now.return_value = sim_now
            mock_dt_main.strptime = datetime.strptime
            mock_dt_engine.now.return_value = sim_now
            mock_dt_engine.strptime = datetime.strptime
            
            # Trigger Pulse with mocked time to bypass throttler
            with patch('time.time', return_value=live_engine_v2._last_signal_check_ts + 60):
                response = self.client.post("/api/live-trading-v2/pulse")
                self.assertEqual(response.status_code, 200)

        # Assert: The mock broker should have received exactly one order
        self.assertTrue(self.mock_fyers.place_order.called)
        payload = self.mock_fyers.place_order.call_args[1].get('data', {})
        self.assertEqual(payload.get('qty'), 50)
        self.assertEqual(payload.get('side'), 1) # 1 = Buy in Fyers API

    def test_risk_limit_shutdown_integration(self):
        """
        Integration: Daily Loss Limit hit -> Automatic Shutdown
        """
        self.client.post("/api/live-trading-v2/start", json={"params": {"quantity": 50, "max_loss_points": 30}})
        
        # Mock broker to report a realized loss
        self.mock_fyers.positions.return_value = {
            "s": "ok", 
            "netPositions": [{"symbol": "NSE:RELIANCE-EQ", "realized_profit": -1500, "qty": 0}]
        }
        live_engine_v2.max_daily_loss_amount = 1000
        live_engine_v2.enable_daily_max_loss = True
        
        # Pulse should trigger the _evaluate_risk_limits check (Mocked to 11 AM)
        with patch('main.datetime') as mock_dt_main, \
             patch('live_trading_engine_v2.datetime') as mock_dt_engine:
            
            sim_now = datetime(2026, 4, 6, 11, 0, 0)
            mock_dt_main.now.return_value = sim_now
            mock_dt_main.strptime = datetime.strptime
            mock_dt_engine.now.return_value = sim_now
            mock_dt_engine.strptime = datetime.strptime
            
            # Use pulse API
            self.client.post("/api/live-trading-v2/pulse")
        
        # The engine must stop itself
        self.assertFalse(live_engine_v2.is_live)
        self.assertTrue(live_engine_v2.is_daily_halted)
        self.assertIn("Daily Realized Loss Limit", live_engine_v2.status_message)

if __name__ == "__main__":
    unittest.main()
