import logging
import os
from logging.handlers import TimedRotatingFileHandler
from datetime import datetime

# Path to the logs directory
LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
if not os.path.exists(LOG_DIR):
    os.makedirs(LOG_DIR)

# Custom Handler for In-Memory Logging (UI)
class UIHandler(logging.Handler):
    def __init__(self, engine=None):
        super().__init__()
        self.engine = engine  # LiveTradingEngine instance

    def emit(self, record):
        if self.engine:
            log_entry = self.format(record)
            # Add to memory buffer for frontend consumption
            with self.engine._state_lock:
                self.engine.process_logs.insert(0, log_entry)
                if len(self.engine.process_logs) > 100:
                    self.engine.process_logs.pop()

def setup_logger(name="AlgoTrade", engine=None):
    """
    Sets up a logger that writes to console, rotate files, and UI memory buffer.
    """
    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)
    
    # Avoid duplicate handlers if setup is called multiple times
    if logger.handlers:
        return logger

    # Log format: [Time] [Level] [Module] Message
    formatter = logging.Formatter(
        '[%(asctime)s] [%(levelname)s] [%(name)s] %(message)s',
        datefmt='%I:%M:%S %p'
    )

    # 1. Console Handler (for terminal)
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    # 2. File Handler (for persistence - rotates daily at midnight)
    file_name = os.path.join(LOG_DIR, "algo_trade.log")
    file_handler = TimedRotatingFileHandler(
        file_name, when="midnight", interval=1, backupCount=30, encoding="utf-8"
    )
    file_handler.suffix = "%Y-%m-%d"
    
    # Custom namer to keep .log extension for rotated files (Windows friendly)
    # Reshapes 'algo_trade.log.2026-03-03' -> 'algo_trade_2026-03-03.log'
    def log_namer(default_name):
        base_path, date_part = default_name.rsplit('.', 1)
        return f"{base_path.replace('.log', '')}_{date_part}.log"
    
    file_handler.namer = log_namer
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    # 3. UI Handler (for frontend WebSocket updates)
    if engine:
        ui_handler = UIHandler(engine)
        ui_handler.setFormatter(formatter)
        logger.addHandler(ui_handler)

    return logger

# Singleton logger instance
logger = setup_logger()

def set_ui_engine(engine):
    """
    Registers the LiveTradingEngine instance with the global logger's UI bridge.
    This ensures that logs from all modules (using get_logger) appear in the frontend.
    """
    # Use the singleton 'logger' defined above (the AlgoTrade root logger)
    for h in logger.handlers:
        if isinstance(h, UIHandler):
            h.engine = engine
            return

    # If no UIHandler exists on root, add one
    formatter = logging.Formatter(
        '[%(asctime)s] [%(levelname)s] [%(name)s] %(message)s',
        datefmt='%I:%M:%S %p'
    )
    ui_handler = UIHandler(engine)
    ui_handler.setFormatter(formatter)
    logger.addHandler(ui_handler)

def get_logger(module_name):
    """Simple wrapper to get a named child logger"""
    return logger.getChild(module_name)
