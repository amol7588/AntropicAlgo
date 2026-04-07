import time
import json
import logging
from fyers_apiv3.FyersWebsocket import data_ws

logger = logging.getLogger("WebSocketEngine")
logger.setLevel(logging.INFO)

class FyersWSEngine:
    def __init__(self, access_token: str, symbols: list, on_tick_callback=None, on_error_callback=None, on_close_callback=None):
        """
        Manages the Fyers Data WebSocket connection.
        
        :param access_token: Fyers API access token
        :param symbols: List of symbols to subscribe to (e.g., ["NSE:NIFTY50-INDEX"])
        :param on_tick_callback: Function called when a tick message is received: func(symbol, ltp, timestamp)
        """
        self.access_token = access_token
        self.symbols = symbols
        self.on_tick_callback = on_tick_callback
        self.on_error_callback = on_error_callback
        self.on_close_callback = on_close_callback
        self.ws = None
        self.is_connected = False

    def connect(self):
        """Initializes and connects the WebSocket."""
        logger.info(f"Connecting to Fyers WebSocket for symbols: {self.symbols}")
        
        self.ws = data_ws.FyersDataSocket(
            access_token=self.access_token,
            log_path="", 
            litemode=True, # Litemode is faster, only gives LTP and basic info
            write_to_file=False,
            reconnect=True,
            on_connect=self._on_open,
            on_close=self._on_close,
            on_error=self._on_error,
            on_message=self._on_message
        )
        self.ws.connect()

    def disconnect(self):
        """Disconnects the WebSocket."""
        if self.ws and self.is_connected:
            self.ws.unsubscribe(symbols=self.symbols)
            self.ws.keep_running = False
            self.is_connected = False
            logger.info("Fyers WebSocket disconnected purposefully.")

    def _on_open(self):
        """Called when WebSocket connection opens."""
        logger.info("Fyers WebSocket connected. Subscribing to symbols...")
        # Litemode gives basic symbol update which is smaller and faster
        self.ws.subscribe(symbols=self.symbols, data_type="SymbolUpdate")
        self.is_connected = True

    def _on_message(self, message):
        """
        Called when a message (tick) is received.
        Example Lite Mode payload: 
        {'type': 'sf', 'symbol': 'NSE:NIFTY50-INDEX', 'ltp': 25540.25}
        """
        if isinstance(message, dict) and 'symbol' in message and 'ltp' in message:
            symbol = message.get('symbol')
            ltp = float(message.get('ltp'))
            timestamp = message.get('exch_feed_time') or int(time.time())
            
            if self.on_tick_callback:
                self.on_tick_callback(symbol, ltp, timestamp)

    def _on_error(self, message):
        """Called upon WebSocket error."""
        logger.error(f"Fyers WebSocket Error: {message}")
        if self.on_error_callback:
            self.on_error_callback(message)

    def _on_close(self, message):
        """Called when WebSocket connection is closed."""
        logger.warning(f"Fyers WebSocket Closed: {message}")
        self.is_connected = False
        if self.on_close_callback:
            self.on_close_callback(message)
