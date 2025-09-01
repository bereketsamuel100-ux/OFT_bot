import asyncio
import json
import websockets
import logging
from config import STRAT_LONG_IMBALANCE_RATIO

class MarketQualifier:
    """
    Tier 2: Now manages a POOL of individual WebSocket connections, one for each
    symbol. This is more robust against URL length limits.
    """
    def __init__(self, on_qualified_callback):
        self.on_qualified_callback = on_qualified_callback
        # The key is the symbol, the value is the asyncio.Task for its connection
        self.connection_pool = {}
        logging.info("[Qualifier] Connection Pool initialized.")

    def get_watched_count(self) -> int:
        """Returns the number of symbols currently being watched."""
        return len(self.connection_pool)

    async def add_symbol(self, symbol: str):
        """Adds a symbol to the watch pool if it's not already there."""
        if symbol in self.connection_pool:
            return
        
        logging.info(f"[Qualifier] Adding {symbol.upper()} to the watch pool.")
        task = asyncio.create_task(self._listen_single_symbol(symbol))
        self.connection_pool[symbol] = task

    async def remove_symbol(self, symbol: str):
        """Removes a symbol from the watch pool and cancels its task."""
        if symbol in self.connection_pool:
            logging.info(f"[Qualifier] Removing {symbol.upper()} from the watch pool.")
            task = self.connection_pool.pop(symbol)
            task.cancel()
            try:
                await task # Wait for the cancellation to complete
            except asyncio.CancelledError:
                pass # Expected
    
    async def _listen_single_symbol(self, symbol: str):
        """The main, resilient connection loop for one symbol."""
        url = f"wss://fstream.binance.com/ws/{symbol.lower()}@depth5@100ms"
        
        while symbol in self.connection_pool: # Loop as long as we're supposed to be watching
            try:
                async with websockets.connect(url) as ws:
                    #logging.info(f"[Qualifier] Connection established for {symbol.upper()}.")
                    async for msg in ws:
                        data = json.loads(msg)
                        self._process_depth_update(data)
            except asyncio.CancelledError:
                break # Exit the loop if the manager tells us to stop watching.
            except Exception as e:
                #logging.warning(f"[Qualifier] Error for {symbol.upper()}: {e}. Reconnecting...")
                await asyncio.sleep(15) # Wait before retrying
        #logging.info(f"[Qualifier] Stopped listening to {symbol.upper()}.")


    def _process_depth_update(self, data):
        """Processes the depth update and fires the callback if qualified."""
        try:
            symbol = data['s']
            bids_vol = sum(float(x[1]) for x in data['b'])
            asks_vol = sum(float(x[1]) for x in data['a'])
            
            if asks_vol > 0 and (bids_vol / asks_vol) > STRAT_LONG_IMBALANCE_RATIO:
                logging.info(f"[Qualifier] Interest in {symbol.upper()} is QUALIFIED! High buy pressure detected.")
                # We need to run this as a task so we don't block this listener.
                asyncio.create_task(self.on_qualified_callback(symbol))
        except (KeyError, ValueError, TypeError) as e:
            logging.warning(f"[Qualifier] Could not process depth update for {data.get('s', 'UNKNOWN')}: {e}. Data: {data}")