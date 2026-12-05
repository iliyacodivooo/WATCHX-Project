"""
Logging module for Anti-Cheating Application.
Provides centralized logging configuration and utilities.
"""

import logging
import time
from config import LOG_LEVEL, LOG_FILE

# Configure logging
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL.upper()),
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler(LOG_FILE),
        logging.StreamHandler()
    ]
)

logger = logging.getLogger('AntiCheatingApp')

def log_event(event_text):
    """Log an event with timestamp."""
    timestamp = time.strftime("%H:%M:%S")
    logger.info(f"[{timestamp}] {event_text}")

def log_error(error_msg):
    """Log an error."""
    logger.error(error_msg)

def log_warning(warning_msg):
    """Log a warning."""
    logger.warning(warning_msg)