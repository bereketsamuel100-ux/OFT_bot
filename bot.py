import asyncio
import signal
import sys
import time
import os
import logging
from scanner import MarketScanner
from qualifier import MarketQualifier
from orderflow import OrderFlow
from trader import (
    initialize_trader, place_market_order, close_market_position,
    get_all_open_positions, get_account_balance
)
from strategy import evaluate_signals
from telegram_handler import (
    start_telegram_listener, send_telegram_message, register_manager_reference,
    send_startup_message
)
from state_manager import StateManager
from config import (
    MAX_CONCURRENT_ANALYSIS, MAX_POSITION_TIME_SEC, PAPER_TRADING_ENABLED,
    TAKE_PROFIT_PERCENT, STOP_LOSS_PERCENT, RISK_PER_TRADE_PERCENT,
    STRAT_ENTRY_CONFIDENCE
)

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')

command_queue = asyncio.Queue()
_bot_manager_lock = asyncio.Lock()

class PositionManager:
    """Centralized hub for managing SIMULATED trades."""
    def __init__(self, state_manager):
        self._positions = {}
        self._lock = asyncio.Lock()
        self.state_manager = state_manager
        self.is_running = True
        logging.info("[PositionManager] Initialized")

    def load_persisted_state(self):
        loaded_data = self.state_manager.load_state()
        if loaded_data and 'active_positions' in loaded_data:
            self._positions = loaded_data.get('active_positions', {})
            count = len(self._positions)
            if count > 0:
                logging.info(f"[PositionManager] Loaded {count} persisted simulated position(s).")

    def get_all_positions_data(self):
        return self._positions

    async def add_position(self, symbol, side, entry_price, quantity):
        async with self._lock:
            self._positions[symbol] = {'side': side, 'entry_price': entry_price, 'entry_time': time.time(), 'quantity': quantity}
            logging.info(f"[PositionManager] Added position: {symbol} ({side}, {quantity} @ {entry_price})")
            self.state_manager.save_state(self)

    async def remove_position(self, symbol):
        async with self._lock:
            if symbol in self._positions:
                del self._positions[symbol]
                logging.info(f"[PositionManager] Removed position: {symbol}")
                self.state_manager.save_state(self)

    async def get_position(self, symbol):
        async with self._lock:
            return self._positions.get(symbol)

    async def get_simulated_positions_report(self):
        async with self._lock:
            if not self._positions:
                return "📈 No simulated positions are active."
            report = "📈 **Simulated Positions (Paper Mode)**\n"
            for s, p in self._positions.items():
                report += f"`{s}` ({p['side']}) | Entry: `{p['entry_price']}`\n"
            return report

    async def monitor_trades(self):
        while self.is_running:
            try:
                await asyncio.sleep(15)
                async with self._lock:
                    for symbol in list(self._positions.keys()):
                        position = self._positions[symbol]
                        if (time.time() - position['entry_time']) > MAX_POSITION_TIME_SEC:
                            logging.info(f"[PositionManager] Position for {symbol} timed out.")
                            await self.remove_position(symbol)
            except asyncio.CancelledError:
                self.is_running = False
                break
    
    def stop_monitoring(self):
        self.is_running = False

class BotInstance:
    def __init__(self, symbol, on_completion_callback, position_manager):
        self.symbol = symbol.lower()
        self.on_completion = on_completion_callback
        self.position_manager = position_manager
        self.order_flow = OrderFlow(self.symbol)
        self.is_active = True
        logging.info(f"[BotInstance] Starting analysis for {self.symbol.upper()}")

    async def on_signal(self, signals):
        if not self.is_active:
            return
        price = signals.get('last_price')
        if not price:
            logging.warning(f"[BotInstance] No last_price in signals for {self.symbol.upper()}")
            return

        active_position = await self.position_manager.get_position(self.symbol.upper())

        if active_position:
            pnl_percent = 0
            if active_position['side'] == 'LONG':
                pnl_percent = ((price - active_position['entry_price']) / active_position['entry_price']) * 100
            else:
                pnl_percent = ((active_position['entry_price'] - price) / active_position['entry_price']) * 100
            
            # PNL logging is very frequent, let's reduce its visibility
            # logging.info(f"[BotInstance] {self.symbol.upper()} PNL: {pnl_percent:.2f}%")
            if pnl_percent >= TAKE_PROFIT_PERCENT:
                await close_market_position(self.symbol.upper(), active_position['quantity'], active_position['side'], f"Take Profit ({pnl_percent:.2f}%)")
                await self.position_manager.remove_position(self.symbol.upper())
                await self.shutdown()
                return
            if pnl_percent <= -STOP_LOSS_PERCENT:
                await close_market_position(self.symbol.upper(), active_position['quantity'], active_position['side'], f"Stop Loss ({pnl_percent:.2f}%)")
                await self.position_manager.remove_position(self.symbol.upper())
                await self.shutdown()
                return
        
        action, reason, long_conf, short_conf = evaluate_signals(signals, active_position['side'] if active_position else None)
        
        # More detailed logging to see why trades aren't happening
        if action or (long_conf > 0 or short_conf > 0):
             logging.info(f"[{self.symbol.upper()}] Eval: Act='{action}', Reason='{reason}'. Conf: [L:{long_conf}, S:{short_conf}] vs Entry >={STRAT_ENTRY_CONFIDENCE}")

        if action in ['long', 'short'] and not active_position:
            balance_info, error = await get_account_balance()
            if error or not balance_info:
                msg = f"⚠️ Could not place trade for {self.symbol.upper()}. Balance check failed: `{error}`"
                logging.error(msg)
                send_telegram_message(msg)
                return
            
            balance = float(balance_info['balance'])
            risk_amount_usd = balance * (RISK_PER_TRADE_PERCENT / 100)
            sl_price = price * (1 - (STOP_LOSS_PERCENT / 100)) if action == 'long' else price * (1 + (STOP_LOSS_PERCENT / 100))
            price_diff = abs(price - sl_price)

            if price_diff <= 1e-9: # Avoid division by zero
                logging.warning(f"[BotInstance] Stop loss is too close to current price for {self.symbol.upper()}. Aborting.")
                return

            quantity = risk_amount_usd / price_diff
            
            if quantity <= 0:
                logging.warning(f"[BotInstance] Calculated trade quantity is zero or less for {self.symbol.upper()}. Aborting.")
                return

            logging.info(f"[BotInstance] Placing {action.upper()} order for {self.symbol.upper()}: Quantity={quantity}, Price={price}")
            order_response = await place_market_order(self.symbol.upper(), action.upper(), quantity)
            if order_response:
                entry_price = float(order_response.get('avgPrice', price))
                executed_quantity = float(order_response.get('origQty', quantity))
                await self.position_manager.add_position(self.symbol.upper(), action.upper(), entry_price, executed_quantity)

        elif action == 'close' and active_position:
            logging.info(f"[BotInstance] Closing position for {self.symbol.upper()}: Reason={reason}")
            await close_market_position(self.symbol.upper(), active_position['quantity'], active_position['side'], f"Strategy Exit: {reason}")
            await self.position_manager.remove_position(self.symbol.upper())
            await self.shutdown()

    async def shutdown(self):
        if not self.is_active:
            return
        self.is_active = False
        logging.info(f"[BotInstance] Shutting down analysis for {self.symbol.upper()}")
        await self.on_completion(self.symbol)

    async def run(self):
        await self.order_flow.listen(self)

class MarketManager:
    def __init__(self):
        self.analysts = {}
        self.state_manager = StateManager()
        self.position_manager = PositionManager(self.state_manager)
        self.qualifier = MarketQualifier(self.on_qualifier_interest)
        self.scanner = MarketScanner(self.qualifier.add_symbol)
        self.is_running = True
        self.scanner.task, self.pos_manager_task, self.command_queue_task = None, None, None
        logging.info("[MarketManager] Initialized")

    async def startup_sync(self):
        self.position_manager.load_persisted_state()
    
    async def get_live_positions_report(self):
        if PAPER_TRADING_ENABLED:
            return await self.position_manager.get_simulated_positions_report()
        else:
            positions, error = await get_all_open_positions()
            if error:
                logging.error(f"[MarketManager] Could not retrieve live positions: {error}")
                return f"❌ Could not retrieve live positions. Error: `{error}`"
            if not positions:
                return "📈 No open positions on the exchange."
            report = "📈 **Live Positions (from Exchange)**\n"
            for s, p in positions.items():
                pnl = p.get('pnl', 0.0)
                report += f"`{s}` ({p['side']}) PNL: `{pnl:.2f}`\n"
            return report

    async def get_account_balance_report(self):
        mode = "Paper Trading" if PAPER_TRADING_ENABLED else "!!! LIVE TRADING !!!"
        
        logging.info("[MarketManager] Preparing account balance report...")
        balance_data, error = await get_account_balance()
        logging.info(f"[MarketManager] Result from get_account_balance: data={balance_data}, error='{error}'")

        if error:
            logging.error(f"[MarketManager] Error retrieving balance: {error}")
            return f"💰 **Account Balance**\nMode: `{mode}`\n❌ *Could not retrieve balance.*\nError: `{error}`"

        if balance_data and 'balance' in balance_data:
            logging.info("[MarketManager] Success: Formatting balance report.")
            return f"💰 **Account Balance**\nMode: `{mode}`\nAsset: `{balance_data['asset']}`\nTotal Balance: `{float(balance_data['balance']):.2f}`"
        
        logging.error("[MarketManager] Fallback: Unknown error in balance retrieval.")
        return f"❌ Could not retrieve account balance (Unknown Error).\nMode: `{mode}`"

    async def on_qualifier_interest(self, symbol):
        async with _bot_manager_lock:
            simulated_pos = await self.position_manager.get_position(symbol.upper())
            if symbol in self.analysts:
                # This is normal, no need to log as a warning
                return
            if simulated_pos:
                logging.info(f"[MarketManager] Skipping {symbol.upper()}: Existing position")
                return
            if len(self.analysts) >= MAX_CONCURRENT_ANALYSIS:
                logging.warning(f"[MarketManager] Skipping {symbol.upper()}: Max analysts reached ({len(self.analysts)}/{MAX_CONCURRENT_ANALYSIS})")
                return
            logging.info(f"[MarketManager] Starting analysis for {symbol.upper()}. Active analysts: {len(self.analysts)+1}/{MAX_CONCURRENT_ANALYSIS}")
            await self.qualifier.remove_symbol(symbol)
            self.analysts[symbol] = asyncio.create_task(BotInstance(symbol, self.on_analyst_completion, self.position_manager).run())

    async def on_analyst_completion(self, symbol):
        async with _bot_manager_lock:
            if symbol in self.analysts:
                logging.info(f"[MarketManager] Analysis completed for {symbol.upper()}. Removing analyst.")
                task = self.analysts.pop(symbol, None)
                if task: task.cancel()
                self.scanner.remove_symbol(symbol.upper())
    
    async def process_command_queue(self):
        while self.is_running:
            try:
                cmd, dat = await asyncio.wait_for(command_queue.get(), 1.0)
                if cmd == "inject_test_signal":
                    logging.info(f"[MarketManager] Processing test signal for {dat}")
                    await self.on_qualifier_interest(dat)
                command_queue.task_done()
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                break

    async def run(self):
        self.scanner.task = asyncio.create_task(self.scanner.run())
        self.pos_manager_task = asyncio.create_task(self.position_manager.monitor_trades())
        self.command_queue_task = asyncio.create_task(self.process_command_queue())
        await asyncio.gather(self.scanner.task, self.pos_manager_task, self.command_queue_task)

    async def shutdown(self):
        if not self.is_running:
            return
        logging.info("[MarketManager] Starting graceful shutdown...")
        self.is_running = False
        self.position_manager.stop_monitoring()
        tasks_to_cancel = list(self.analysts.values())
        if self.scanner and self.scanner.task:
            tasks_to_cancel.append(self.scanner.task)
        if self.pos_manager_task:
            tasks_to_cancel.append(self.pos_manager_task)
        if self.command_queue_task:
            tasks_to_cancel.append(self.command_queue_task)
        for task in self.qualifier.connection_pool.values():
            task.cancel()
        for task in tasks_to_cancel:
            task.cancel()
        await asyncio.sleep(1)
        logging.info("[MarketManager] All tasks have been notified to shut down.")
    
    async def get_on_demand_signal_report(self, symbol):
        """Creates a temporary OrderFlow instance to get a live signal report."""
        order_flow_analyzer = OrderFlow(symbol)
        signals = await order_flow_analyzer.get_snapshot_signals(duration_sec=7)

        if not signals:
            return f"🔬 Could not gather signals for `{symbol}`. The market may be quiet or the symbol invalid."

        action, reason, long_conf, short_conf = evaluate_signals(signals, None)

        report = (
            f"**On-Demand Signal Report for `{symbol}`**\n\n"
            f"**Decision:** `{action or 'None'}`\n"
            f"**Reason:** `{reason}`\n"
            f"**Confidence:** Long: `{long_conf}` | Short: `{short_conf}` (Threshold: `{STRAT_ENTRY_CONFIDENCE}`)\n\n"
            f"--- **Signal Details** ---\n"
            f"**Last Price:** `{signals['last_price']:.2f}`\n"
            f"**CVD:** `{signals['cvd']:.2f}`\n"
            f"**Imbalance Ratio:** `{signals['imbalance']:.2f}`\n"
            f"**Aggression Ratio:** `{signals['aggression_ratio']:.2f}`\n"
            f"**Bid Wall:** `{signals['bid_wall'] or 'None'}`\n"
            f"**Ask Wall:** `{signals['ask_wall'] or 'None'}`\n"
            f"**Absorption:** `{signals['absorption'] or 'None'}`\n"
            f"**Spoofing:** `{signals['spoof_detected']}`\n"
        )
        return report

    async def get_status(self, is_async=False):
        q = self.qualifier.get_watched_count()
        a = len(self.analysts)
        return f"**Scanner:**Active\n**Qualifier:**`{q}`\n**Analysts:**`{a}/{MAX_CONCURRENT_ANALYSIS}`"

async def app_main(manager):
    loop = asyncio.get_running_loop()
    register_manager_reference(manager, command_queue, loop)
    await asyncio.sleep(1)
    send_startup_message()
    await manager.startup_sync()
    await manager.run()

if __name__ == "__main__":
    if not initialize_trader():
        logging.error("[Main] Bot exiting due to failed trader initialization.")
        sys.exit(1)

    start_telegram_listener()
    logging.info(f"[Main] Launching Bot in {'PAPER TRADING' if PAPER_TRADING_ENABLED else '!!! LIVE TRADING !!!'} Mode")
    
    manager = MarketManager()
    loop = asyncio.get_event_loop()

    try:
        if os.name != 'nt':
            logging.info("[Main] Non-Windows OS detected. Installing signal handlers.")
            for sig in (signal.SIGINT, signal.SIGTERM):
                loop.add_signal_handler(sig, lambda: asyncio.create_task(manager.shutdown()))
        
        loop.run_until_complete(app_main(manager))

    except KeyboardInterrupt:
        logging.info("[Main] Shutdown initiated by user (Ctrl+C).")
        if manager.is_running:
            loop.run_until_complete(manager.shutdown())
            
    except Exception as e:
        logging.critical(f"[Main] CRITICAL UNHANDLED ERROR: {e}")
        import traceback
        traceback.print_exc()
        send_telegram_message(f"🚨 *CRITICAL CRASH*\n`{type(e).__name__}: {e}`")
        
    finally:
        logging.info("[Main] Cleaning up remaining tasks...")
        tasks = [t for t in asyncio.all_tasks(loop=loop) if t is not asyncio.current_task(loop)]
        for task in tasks:
            task.cancel()
        async def final_gather():
            await asyncio.gather(*tasks, return_exceptions=True)
        loop.run_until_complete(final_gather())
        loop.close()
        logging.info("[Main] Bot has shut down.")
        send_telegram_message("🛑 **Bot has stopped.**")