import os
from dotenv import load_dotenv
from pathlib import Path

script_dir = Path(__file__).resolve().parent
dotenv_path = script_dir / '.env'
load_dotenv(dotenv_path=dotenv_path, override=True)

# --- Binance API Credentials ---
API_KEY = os.getenv("BINANCE_API_KEY")
API_SECRET = os.getenv("BINANCE_API_SECRET")

# Debug: Print API key and secret (first 4 and last 4 chars for security)
print(f"[Config] API_KEY: {API_KEY[:4]}...{API_KEY[-4:] if API_KEY else 'None'}")
print(f"[Config] API_SECRET: {API_SECRET[:4]}...{API_SECRET[-4:] if API_SECRET else 'None'}")

# --- Telegram Notifications ---
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

# --- Trading Mode & Persistence ---
PAPER_TRADING_ENABLED = os.getenv("PAPER_TRADING_ENABLED", 'True').lower() == 'true'
STATE_FILE_PATH = script_dir / 'bot_state.json'

# --- Risk Management ---
RISK_PER_TRADE_PERCENT = float(os.getenv("RISK_PER_TRADE_PERCENT", "20.0")) 
TAKE_PROFIT_PERCENT = float(os.getenv("TAKE_PROFIT_PERCENT", "40"))
STOP_LOSS_PERCENT = float(os.getenv("STOP_LOSS_PERCENT", "20"))
MAX_POSITION_TIME_SEC = int(os.getenv("MAX_POSITION_TIME_SEC", "3600"))

# --- API Interaction ---
API_MAX_RETRIES = int(os.getenv("API_MAX_RETRIES", "3"))
API_RETRY_DELAY_SEC = int(os.getenv("API_RETRY_DELAY_SEC", "5"))

# --- Market Scanning ---
SCAN_PRICE_CHANGE_PERCENT = float(os.getenv("SCAN_PRICE_CHANGE_PERCENT", "4"))
SCAN_VOLUME_THRESHOLD_USD = int(os.getenv("SCAN_VOLUME_THRESHOLD_USD", "5000000"))
MAX_CONCURRENT_ANALYSIS = int(os.getenv("MAX_CONCURRENT_ANALYSIS", "50"))
TEST_SYMBOL = os.getenv("TEST_SYMBOL", "BTCUSDT")

# --- Orderflow & Signal Generation ---
WS_DEPTH_LEVELS = int(os.getenv("WS_DEPTH_LEVELS", "20"))
SIGNAL_TIMEFRAME_SEC = int(os.getenv("SIGNAL_TIMEFRAME_SEC", "300"))
WALL_THRESHOLD_USD = int(os.getenv("WALL_THRESHOLD_USD", "500000"))
SPOOF_SIZE_THRESHOLD_USD = int(os.getenv("SPOOF_SIZE_THRESHOLD_USD", "250000"))
SPOOF_LIFESPAN_MS = int(os.getenv("SPOOF_LIFESPAN_MS", "5000"))
ABSORPTION_TRADE_COUNT = int(os.getenv("ABSORPTION_TRADE_COUNT", "60"))
ABSORPTION_PRICE_MOVE_PERCENT = float(os.getenv("ABSORPTION_PRICE_MOVE_PERCENT", "0.05"))

# --- STRATEGY PARAMETERS ---
STRAT_ENTRY_CONFIDENCE = int(os.getenv("STRAT_ENTRY_CONFIDENCE", "2"))
STRAT_LONG_AGGRESSION_RATIO = float(os.getenv("STRAT_LONG_AGGRESSION_RATIO", "1.15"))
STRAT_SHORT_AGGRESSION_RATIO = float(os.getenv("STRAT_SHORT_AGGRESSION_RATIO", "0.85"))
STRAT_LONG_IMBALANCE_RATIO = float(os.getenv("STRAT_LONG_IMBALANCE_RATIO", "1.3"))
STRAT_SHORT_IMBALANCE_RATIO = float(os.getenv("STRAT_SHORT_IMBALANCE_RATIO", "0.75"))

# --- Base URL for Binance API ---
BASE_URL = os.getenv("BASE_URL", 'https://fapi.binance.com' if PAPER_TRADING_ENABLED else 'https://fapi.binance.com')

# Error Check
if not API_KEY or not API_SECRET:
    raise ValueError("API_KEY or API_SECRET is missing in .env file")