import asyncio
import json
import websockets
import logging
from config import SCAN_PRICE_CHANGE_PERCENT, SCAN_VOLUME_THRESHOLD_USD

class MarketScanner:
    """Watches all tickers using the correct data format for the Futures API."""
    def __init__(self, on_interest_callback):
        self.stream_url = "wss://fstream.binance.com/ws/!miniTicker@arr"
        self.on_interest_callback = on_interest_callback
        self.active_analysis = set()
        self.latest_ticker_data = []
        self.is_connected = False

    async def run(self):
        logging.info("[Scanner] Starting...")
        while True:
            try:
                async with websockets.connect(self.stream_url) as ws:
                    self.is_connected = True
                    logging.info("\n[Scanner] WebSocket connection ESTABLISHED.")
                    async for msg in ws:
                        self.latest_ticker_data = json.loads(msg)
                        self._process_tickers(self.latest_ticker_data)
                        print(".", end="", flush=True)
            except Exception as e:
                self.is_connected = False
                self.latest_ticker_data = []
                logging.error(f"\n[Scanner] Disconnected ({e}). Reconnecting in 15 seconds...")
                await asyncio.sleep(15)

    def remove_symbol(self, symbol: str):
        self.active_analysis.discard(symbol)

    def get_scanner_state(self):
        return {"is_connected": self.is_connected, "latest_data": self.latest_ticker_data}

    def _process_tickers(self, tickers):
        for ticker in tickers:
            try:
                symbol = ticker['s']
                if not symbol.endswith('USDT') or symbol in self.active_analysis:
                    continue

                open_price = float(ticker['o'])
                close_price = float(ticker['c'])
                volume_usd_24h = float(ticker['q']) # 'q' is Quote Asset Volume (already in USDT)

                if open_price == 0: continue # Avoid division by zero
                price_change_24h = ((close_price - open_price) / open_price) * 100
                
                is_volatile = abs(price_change_24h) >= SCAN_PRICE_CHANGE_PERCENT
                has_high_volume = volume_usd_24h >= SCAN_VOLUME_THRESHOLD_USD

                if is_volatile and has_high_volume:
                    logging.info(f"\n--- Interest Found: {symbol} | Change: {price_change_24h:.2f}% | Vol: ${volume_usd_24h:,.0f} ---")
                    self.active_analysis.add(symbol)
                    asyncio.create_task(self.on_interest_callback(symbol))

            except (KeyError, ValueError, TypeError) as e:
                logging.warning(f"[Scanner] Skipping malformed ticker: {e}. Data: {ticker}")
                continue