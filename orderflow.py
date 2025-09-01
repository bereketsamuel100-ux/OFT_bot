import asyncio
import json
import time
from collections import deque
import websockets
import logging
from config import (
    WS_DEPTH_LEVELS, SIGNAL_TIMEFRAME_SEC, SPOOF_SIZE_THRESHOLD_USD, 
    SPOOF_LIFESPAN_MS, WALL_THRESHOLD_USD, ABSORPTION_TRADE_COUNT,
    ABSORPTION_PRICE_MOVE_PERCENT
)

class OrderFlow:
    def __init__(self, symbol: str):
        self.symbol = symbol.lower()
        self.levels = WS_DEPTH_LEVELS
        self.bids, self.asks = {}, {}
        self.last_trade_price = None
        self.trades = deque(maxlen=200) # Increased size for absorption analysis
        self.cvd = 0
        
        # --- NEW: State for advanced features ---
        self.watched_orders = {} # {price: {size_usd: X, timestamp: Y}}
        self.spoof_detected = False
        self.spoof_cooldown_until = 0

    def _process_depth_update(self, data):
        """Processes depth data and manages watched orders for spoofing."""
        self.bids = {float(p): float(q) for p, q in data['b']}
        self.asks = {float(p): float(q) for p, q in data['a']}
        
        now_ms = time.time() * 1000
        current_book = {**self.bids, **self.asks}

        # Check for new large orders
        for price, quantity in current_book.items():
            price_usd = price * quantity
            if price_usd > SPOOF_SIZE_THRESHOLD_USD and price not in self.watched_orders:
                self.watched_orders[price] = {'size_usd': price_usd, 'timestamp': now_ms}

        # Check existing watched orders
        for price, order_data in list(self.watched_orders.items()):
            # If order is gone...
            if price not in current_book:
                lifespan = now_ms - order_data['timestamp']
                # ...and it disappeared quickly, it was likely a spoof.
                if lifespan < SPOOF_LIFESPAN_MS:
                    logging.info(f"--- SPOOF DETECTED on {self.symbol.upper()} at {price} ---")
                    self.spoof_detected = True
                    self.spoof_cooldown_until = time.time() + 30 # 30s cooldown
                del self.watched_orders[price]

    def _get_signals(self):
        if not self.bids or not self.asks or not self.last_trade_price: return None
        now = time.time()
        
        # Reset spoof flag after cooldown
        if self.spoof_detected and now > self.spoof_cooldown_until:
            self.spoof_detected = False

        # --- Wall Detection ---
        bid_wall = max(((p, q*p) for p, q in self.bids.items()), key=lambda x: x[1], default=(None, 0))
        ask_wall = max(((p, q*p) for p, q in self.asks.items()), key=lambda x: x[1], default=(None, 0))
        
        bid_wall_level = bid_wall[0] if bid_wall[1] > WALL_THRESHOLD_USD else None
        ask_wall_level = ask_wall[0] if ask_wall[1] > WALL_THRESHOLD_USD else None

        # --- Recent Trade Analysis (Aggression & Absorption) ---
        recent_trades = [t for t in self.trades if now - t['timestamp'] < SIGNAL_TIMEFRAME_SEC]
        if not recent_trades: return None

        buys = sum(t['quantity'] for t in recent_trades if t['delta'] > 0)
        sells = sum(t['quantity'] for t in recent_trades if t['delta'] < 0)
        
        # --- Absorption Detection ---
        absorption_signal = None
        # Check for ask absorption (strong bids absorbing market buys)
        if ask_wall_level:
            trades_into_wall = [t for t in recent_trades if t['delta'] > 0 and t['price'] >= ask_wall_level * (1-ABSORPTION_PRICE_MOVE_PERCENT)]
            if len(trades_into_wall) > ABSORPTION_TRADE_COUNT:
                absorption_signal = 'ask_absorption' # This is a bearish signal
        # Check for bid absorption (strong asks absorbing market sells)
        if bid_wall_level:
            trades_into_wall = [t for t in recent_trades if t['delta'] < 0 and t['price'] <= bid_wall_level * (1+ABSORPTION_PRICE_MOVE_PERCENT)]
            if len(trades_into_wall) > ABSORPTION_TRADE_COUNT:
                absorption_signal = 'bid_absorption' # This is a bullish signal
        
        return {
            "symbol": self.symbol, "timestamp": now, "last_price": self.last_trade_price, 
            "cvd": self.cvd, "imbalance": sum(self.bids.values()) / (sum(self.asks.values()) or 1),
            "aggression_ratio": buys / (sells or 1),
            "bid_wall": bid_wall_level, "ask_wall": ask_wall_level,
            "absorption": absorption_signal, "spoof_detected": self.spoof_detected
        }

    async def _listen_streams(self, bot_instance):
        depth_url = f"wss://fstream.binance.com/ws/{self.symbol}@depth{self.levels}@100ms"
        trade_url = f"wss://fstream.binance.com/ws/{self.symbol}@aggTrade"
        
        async with websockets.connect(depth_url) as d_ws, websockets.connect(trade_url) as t_ws:
            logging.info(f"Connected to {self.symbol.upper()} streams.")
            
            async def depth_handler():
                async for msg in d_ws:
                    data = json.loads(msg)
                    if 'data' in data: self._process_depth_update(data['data'])

            async def trade_handler():
                async for msg in t_ws:
                    data = json.loads(msg)
                    if 'data' in data:
                        trade = data['data']
                        price, quantity = float(trade['p']), float(trade['q'])
                        delta = -quantity if trade['m'] else quantity
                        self.last_trade_price = price
                        self.cvd += delta
                        self.trades.append({"price": price, "quantity": quantity, "delta": delta, "timestamp": time.time()})

            d_task = asyncio.create_task(depth_handler())
            t_task = asyncio.create_task(trade_handler())
            
            while bot_instance.is_active:
                signals = self._get_signals()
                if signals: await bot_instance.on_signal(signals)
                await asyncio.sleep(1) # Main signal processing loop

            d_task.cancel(); t_task.cancel()
            await asyncio.gather(d_task, t_task, return_exceptions=True)

    async def listen(self, bot_instance):
        while bot_instance.is_active:
            try: await self._listen_streams(bot_instance)
            except asyncio.CancelledError: break
            except Exception as e:
                logging.error(f"Error with {self.symbol.upper()} streams: {e}. Reconnecting in 10s...")
                await asyncio.sleep(10)
        logging.info(f"Stopped listening for {self.symbol.upper()}.")

    async def get_snapshot_signals(self, duration_sec=5):
        """Connects temporarily to get a snapshot of signals for on-demand analysis."""
        depth_url = f"wss://fstream.binance.com/ws/{self.symbol}@depth{self.levels}@100ms"
        trade_url = f"wss://fstream.binance.com/ws/{self.symbol}@aggTrade"
        
        d_task, t_task = None, None
        
        try:
            async with websockets.connect(depth_url) as d_ws, websockets.connect(trade_url) as t_ws:
                logging.info(f"[Snapshot] Connected to {self.symbol.upper()} streams for {duration_sec}s.")
                
                async def depth_handler():
                    async for msg in d_ws:
                        data = json.loads(msg)
                        if 'data' in data: self._process_depth_update(data['data'])
                
                async def trade_handler():
                    async for msg in t_ws:
                        data = json.loads(msg)
                        if 'data' in data:
                            trade = data['data']
                            price, quantity = float(trade['p']), float(trade['q'])
                            delta = -quantity if trade['m'] else quantity
                            self.last_trade_price = price
                            self.cvd += delta
                            self.trades.append({"price": price, "quantity": quantity, "delta": delta, "timestamp": time.time()})

                d_task = asyncio.create_task(depth_handler())
                t_task = asyncio.create_task(trade_handler())
                
                await asyncio.sleep(duration_sec)

        except Exception as e:
            logging.error(f"[Snapshot] Failed to get signal snapshot for {self.symbol.upper()}: {e}")
            return None
        finally:
            if d_task: d_task.cancel()
            if t_task: t_task.cancel()
            if d_task or t_task:
                await asyncio.gather(d_task, t_task, return_exceptions=True)
            logging.info(f"[Snapshot] Disconnected from {self.symbol.upper()} streams.")

        return self._get_signals()  