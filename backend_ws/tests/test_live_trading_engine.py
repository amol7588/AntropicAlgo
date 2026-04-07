import unittest
from unittest.mock import MagicMock, patch
import sys
import os

# Use production config for testing environment validation (Execution remains mocked)
os.environ["APP_ENV"] = "production"

# Ensure backend_ws is in the path BEFORE importing local modules
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Prevent real API calls during import of fyers_config
with patch('fyers_apiv3.fyersModel.FyersModel.get_profile', return_value={'s': 'ok'}):
    import fyers_config

from datetime import datetime
import time
from live_trading_engine import LiveTradingEngine

class TestLiveTradingEngine(unittest.TestCase):
    def setUp(self):
        self.mock_app_context = MagicMock()
        self.mock_app_context.check_live_signal_internal.return_value = {"success": True, "has_signal": False}
        self.mock_app_context.place_order_internal.return_value = {"success": True, "order_id": "12345", "details": "Filled"}
        
        self.engine = LiveTradingEngine(app_context=self.mock_app_context)
        self.engine.params = {
            "symbol": "NSE:NIFTY50-INDEX",
            "quantity": 50,
            "resolution": "5",
            "max_loss_points": 30,
            "max_trade_limit": 2,
            "signal_buffer_mins": 10
        }
        self.engine.is_live = True

    def test_initialization(self):
        self.assertTrue(self.engine.is_live)
        self.assertEqual(self.engine.max_loss_points, 30)

    @patch('fyers_config.get_fyers_session')
    def test_pulse_basics(self, mock_fyers):
        # Mock Fyers API responses
        mock_fyers_instance = MagicMock()
        mock_fyers_instance.quotes.return_value = {"s": "ok", "d": [{"v": {"lp": 22000.0}}]}
        mock_fyers_instance.positions.return_value = {"s": "ok", "netPositions": []}
        mock_fyers.return_value = mock_fyers_instance
        
        res = self.engine.pulse()
        self.assertTrue(res["success"])
        self.assertEqual(self.engine.live_spot_price, 22000.0)

    def test_handle_signal_stale(self):
        # Signal is older than 1 hour, buffer is 10 mins
        signal = {
            "entry_time": "2026-04-06 11:00:00",
            "type": "bullish",
            "entry": 22000.0,
            "outcome": "ACTIVE"
        }
        
        # Mock current time to 12:15 PM
        current_time_mock = datetime(2026, 4, 6, 12, 15, 0).timestamp()
        with patch('time.time', return_value=current_time_mock):
            self.engine._handle_signal(signal)
            
        # Should NOT place order
        self.assertFalse(self.mock_app_context.place_order_internal.called)

    def test_handle_signal_fresh_entry(self):
        # Fresh signal (5 mins old)
        signal = {
            "entry_time": "2026-04-06 12:10:00",
            "type": "bullish",
            "entry": 22000.0,
            "target": 22020.0,
            "sl": 21980.0,
            "outcome": "ACTIVE"
        }
        
        # Mock current time to 12:15 PM
        current_time_mock = datetime(2026, 4, 6, 12, 15, 0).timestamp()
        with patch('time.time', return_value=current_time_mock):
            self.engine._handle_signal(signal)
            
        # Should place order
        self.assertTrue(self.mock_app_context.place_order_internal.called)
        call_args = self.mock_app_context.place_order_internal.call_args[0][0]
        self.assertEqual(call_args["side_action"], 1)

    def test_max_loss_trigger(self):
        # Arrange: Active trade with 35 points loss (limit 30)
        self.engine.current_signal = {
            "type": "bullish",
            "entry_time": "2026-04-06 12:00:00",
            "outcome": "ACTIVE",
            "option_symbol": "NIFTY22000CE"
        }
        self.engine.live_positions = [{
            "symbol": "NIFTY22000CE",
            "qty": 50,
            "netQty": 50,
            "avg_price": 100,
            "ltp": 65
        }]
        
        self.engine.enable_per_trade_max_loss = True
        self.engine.max_loss_points = 30
        
        # Act
        self.engine._evaluate_risk_limits()
        
        # Assert: Should close position
        self.assertTrue(self.mock_app_context.place_order_internal.called)
        call_args = self.mock_app_context.place_order_internal.call_args[0][0]
        self.assertEqual(call_args["side_action"], -1) # Sell to close
        self.assertTrue(self.engine.max_loss_triggered)

    def test_min_hold_time_guard(self):
        # Arrange: Trade entered 10 seconds ago, min hold is 30
        self.engine._last_entry_placed_time = time.time() - 10
        self.engine.params["min_hold_secs"] = 30
        
        signal = {
            "entry_time": "2026-04-06 12:00:00",
            "type": "bullish",
            "outcome": "WIN",
            "points": 20
        }
        # We have an active position
        self.engine.live_positions = [{"symbol": "NIFTY22000CE", "qty": 50, "netQty": 50}]
        
        # Act: Attempt to handle the exit signal
        self.engine._handle_signal(signal, is_auto_exit=True)
        
        # Assert: Should NOT place SELL order yet
        self.assertFalse(self.mock_app_context.place_order_internal.called)

    def test_handle_averaging_signal_success(self):
        # 1. Arrange: Already have an active position in NIFTY22000CE
        self.engine.live_positions = [{
            "symbol": "NSE:NIFTY2640722000CE",
            "qty": 50,
            "netQty": 50,
            "avg_price": 100,
            "ltp": 80 # Down 20 points, triggering average
        }]
        
        # 2. Input: Receive an ACTIVE_AVG signal for the SAME trade
        avg_signal = {
            "entry_time": "2026-04-06 12:00:00", # Original entry time
            "average_time": "2026-04-06 12:15:00", # Time of average trigger
            "type": "bullish",
            "entry": 22000.0,
            "option_symbol": "NSE:NIFTY2640722000CE",
            "outcome": "ACTIVE_AVG"
        }
        
        # 3. Act: Handle the signal
        self.engine._handle_signal(avg_signal)
        
        # 4. Assert: 
        # - Should place a BUY order (side_action=1)
        # - Must use the SAME option symbol (target_option_symbol)
        self.assertTrue(self.mock_app_context.place_order_internal.called)
        call_payload = self.mock_app_context.place_order_internal.call_args[0][0]
        
        self.assertEqual(call_payload["side_action"], 1)
        self.assertEqual(call_payload["target_option_symbol"], "NSE:NIFTY2640722000CE")
        self.assertIn("Average Signal", self.engine.status_message)

    def test_daily_max_loss_limit_triggered(self):
        # 1. Arrange: Define caps (50 qty * 30 pts * 2 trades = 3000 limit)
        self.engine.max_daily_loss_amount = 3000
        self.engine.enable_daily_max_loss = True
        
        # Simulate high negative P&L from broker
        self.engine.daily_realized_pnl = -3500 
        
        # 2. Act: Trigger risk evaluation
        self.engine._evaluate_risk_limits()
        
        # 3. Assert: 
        # - Session should be halted
        # - daily_loss_triggered must be True
        # - engine.is_live should become False (via stop_session)
        self.assertTrue(self.engine.daily_loss_triggered)
        self.assertTrue(self.engine.is_daily_halted)
        self.assertFalse(self.engine.is_live)
        self.assertIn("Daily Realized Loss", self.engine.status_message)

    @patch('fyers_config.get_fyers_session')
    def test_auto_stop_on_session_end(self, mock_fyers):
        # 1. Arrange: Mock the strategy response to return 'should_stop'
        self.mock_app_context.check_live_signal_internal.return_value = {
            "success": True, 
            "should_stop": True, 
            "message": "Market timing over (14:30 reached)."
        }
        
        # 2. Act: Run the signal check
        # Directly call _run_signal_check to bypass executor/pulse threading for the test
        self.engine._run_signal_check()
        
        # 3. Assert: Engine should have stopped
        self.assertFalse(self.engine.is_live)
        self.assertEqual(self.engine.status_message, "Market timing over (14:30 reached).")

    def test_handle_loss_avg_exit_full_quantity(self):
        # 1. Arrange: Have an AVERAGED position (double quantity: 100)
        self.engine.live_positions = [{
            "symbol": "NSE:NIFTY2640722000CE",
            "qty": 100, 
            "netQty": 100,
            "avg_price": 90, # Blended average price
            "ltp": 60
        }]
        
        # 2. Input: Receive a LOSS_AVG signal from the strategy (SL Trigger)
        sl_avg_signal = {
            "entry_time": "2026-04-06 12:00:00",
            "type": "bullish",
            "option_symbol": "NSE:NIFTY2640722000CE",
            "outcome": "LOSS_AVG", # Signal for Average Stop Loss Hit
            "points": -30.0
        }
        
        # 3. Act: Handle the SL trigger
        # Mock last entry placed time to bypass min hold guard
        self.engine._last_entry_placed_time = time.time() - 60
        self.engine._handle_signal(sl_avg_signal, is_auto_exit=True)
        
        # 4. Assert: 
        # - Must close the FULL 100 qty, not just the initial 50.
        self.assertTrue(self.mock_app_context.place_order_internal.called)
        call_payload = self.mock_app_context.place_order_internal.call_args[0][0]
        
        self.assertEqual(call_payload["qty"], 100) 
        self.assertEqual(call_payload["side_action"], -1) # Sell
        self.assertEqual(call_payload["target_option_symbol"], "NSE:NIFTY2640722000CE")

    def test_fast_trade_intercept(self):
        # Scenario: Strategy says it's a new 'ACTIVE' fast-trade, 
        # but the engine already has an open position from it (after restart).
        # Should re-route as an AUTO-EXIT (WIN).
        self.engine.live_positions = [{"symbol": "NIFTY22000CE", "qty": 50, "netQty": 50}]
        
        signal = {
            "entry_time": "2026-04-06 12:00:00",
            "type": "bullish",
            "outcome": "ACTIVE", # Strategy thinks it is a new entry
            "fast_trade_outcome": "WIN" # But it already finished
        }
        self.mock_app_context.check_live_signal_internal.return_value = {
            "success": True, 
            "has_signal": True,
            "is_fast_trade": True,
            "signal": signal
        }
        
        # Act
        self.engine.log = MagicMock()
        self.engine._run_signal_check()
        
        # Assert: Signal's outcome should have been flipped to WIN
        self.assertEqual(signal['outcome'], "WIN")
        # And place_order_internal should be called for the SELL side (-1)
        self.assertTrue(self.mock_app_context.place_order_internal.called)
        call_payload = self.mock_app_context.place_order_internal.call_args[0][0]
        self.assertEqual(call_payload["side_action"], -1)

    def test_ignored_signal_skipped(self):
        # Scenario: Signal was marked as IGNORED (Expired) during trade.
        entry_ts = "2026-04-06 12:00:00"
        self.engine.ignored_signals.add(entry_ts)
        
        signal = {"entry_time": entry_ts, "outcome": "ACTIVE", "type": "bullish"}
        
        # Act
        self.engine._handle_signal(signal)
        
        # Assert: Should be marked EXPIRED and no order placed
        self.assertEqual(signal['outcome'], "EXPIRED")
        self.assertFalse(self.mock_app_context.place_order_internal.called)

    def test_trade_duration_alert(self):
        # Scenario: Trade open for 20 mins. Verify internal alert is called.
        self.engine.current_signal = {
            "entry_time": "2026-04-06 11:40:00", # 20 mins before 12:00
            "type": "bullish"
        }
        self.engine.live_positions = [{"symbol": "NIFTY22000CE", "qty": 50, "netQty": 50}]
        
        # Mock current time to 12:00:00
        with patch('datetime.datetime') as mock_dt:
            mock_dt.now.return_value = datetime(2026, 4, 6, 12, 0, 0)
            mock_dt.strptime.side_effect = datetime.strptime # Keep strptime working
            
            # Act
            self.engine._check_trade_duration()
            
        # Assert: Alert internal should have been called
        self.assertTrue(self.mock_app_context.send_duration_alert_internal.called)

    def test_force_exit_manual(self):
        # Scenario: Manual exit triggered from Dashboard
        symbol = "NIFTY22000CE"
        qty = 50
        avg = 100
        ltp = 110
        
        # Act
        self.engine.force_exit_position(symbol, qty, True, avg, ltp)
        
        # Assert: Order placed and journal internal called
        self.assertTrue(self.mock_app_context.place_order_internal.called)
        call_payload = self.mock_app_context.place_order_internal.call_args[0][0]
        self.assertEqual(call_payload["side_action"], -1)
        self.assertEqual(call_payload["qty"], 50)

    def test_pulse_safety_net(self):
        # Scenario: Pulse detects a resolved card (WIN) but pos count is 0. Clear UI.
        self.engine.current_signal = {"outcome": "WIN", "type": "bullish"}
        self.engine.live_positions = [] # Broker says all closed
        
        # Act: Simulate a pulse
        with patch('fyers_config.get_fyers_session'):
            self.engine.pulse()
            
        # Assert: current_signal should have been cleared
        self.assertIsNone(self.engine.current_signal)

if __name__ == '__main__':
    unittest.main()
