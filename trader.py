import asyncio
import math
import time
import logging
from binance.um_futures import UMFutures
from binance.error import ClientError
from telegram_handler import send_telegram_message
from config import (
    API_KEY, API_SECRET, PAPER_TRADING_ENABLED, API_MAX_RETRIES, API_RETRY_DELAY_SEC, BASE_URL
)

client = None

def initialize_trader():
    """
    Initializes the Binance client, syncs server time, and validates API keys.
    """
    global client
    logging.info("[Trader] Initializing...")
    if not API_KEY or not API_SECRET:
        error_msg = "--- !!! CRITICAL ERROR !!! ---\nAPI_KEY or API_SECRET is missing."
        logging.critical(error_msg)
        send_telegram_message(error_msg)
        return False
    
    try:
        logging.info("[Trader] Performing server time synchronization...")
        temp_client = UMFutures(base_url=BASE_URL)
        server_time = temp_client.time()
        logging.info(f"[Trader] Binance server time received: {server_time['serverTime']}")
        
        client = UMFutures(key=API_KEY, secret=API_SECRET, base_url=BASE_URL)
        client.timestamp_offset = server_time['serverTime'] - int(time.time() * 1000)
        logging.info(f"[Trader] Client timestamp offset set to {client.timestamp_offset}ms.")
        
        logging.info("[Trader] Validating API keys and permissions...")
        account_data = client.account()
        logging.info(f"[Trader] API keys are valid. Account data: {account_data['totalWalletBalance']} USDT")
        return True

    except ClientError as e:
        error_msg = (
            f"--- !!! CRITICAL ERROR !!! ---\n"
            f"Failed to connect or authenticate with Binance.\n"
            f"Binance API Error (HTTP {e.status_code}): {e.error_message}\n"
            f"Error Code: {e.error_code}\n"
            f"\nACTION REQUIRED:\n"
            f"1. Ensure your API_KEY and API_SECRET are correct.\n"
            f"2. Ensure your API Key has 'Enable Futures' permission on Binance.\n"
            f"3. Check if your IP is whitelisted in Binance API settings."
        )
        logging.critical(error_msg)
        send_telegram_message(error_msg)
        return False
        
    except Exception as e:
        error_msg = f"--- !!! CRITICAL ERROR !!! ---\nAn unexpected error occurred during trader initialization: {e}"
        logging.critical(error_msg)
        send_telegram_message(error_msg)
        return False

async def _execute_with_retry(api_call, *args):
    for attempt in range(API_MAX_RETRIES):
        try:
            return await asyncio.to_thread(api_call, *args)
        except ClientError as e:
            if 400 <= e.status_code < 500:
                raise
            logging.warning(f"API Error ({e.status_code}): {e.error_message}. Retrying... ({attempt+1}/{API_MAX_RETRIES})")
        except Exception as e:
            logging.warning(f"Unexpected network error: {e}. Retrying... ({attempt+1}/{API_MAX_RETRIES})")
        
        await asyncio.sleep(API_RETRY_DELAY_SEC)
    
    raise Exception(f"API call failed after {API_MAX_RETRIES} attempts.")

def _get_account_balance_sync():
    if not client:
        logging.error("[Trader] Error: Binance client is not initialized.")
        if PAPER_TRADING_ENABLED:
            logging.info("[Trader] Paper trading mode: Returning mock USDT balance.")
            return {'asset': 'USDT', 'balance': '10000.0'}
        return None
        
    if PAPER_TRADING_ENABLED:
        logging.info("[Trader] Paper trading mode: Returning mock USDT balance.")
        return {'asset': 'USDT', 'balance': '10000.0'}

    try:
        account_data = client.account()
        assets = account_data.get('assets', [])
        usdt_asset = next((a for a in assets if a['asset'] == 'USDT'), None)
        
        if not usdt_asset:
            logging.error("[Trader] Error: USDT asset not found in account assets.")
            return None
            
        logging.info(f"[Trader] USDT asset found: {usdt_asset}")
        return {'asset': 'USDT', 'balance': usdt_asset['walletBalance']}
        
    except ClientError as e:
        logging.error(f"[Trader] Binance API error: HTTP {e.status_code} - {e.error_message}")
        return None
    except Exception as e:
        logging.error(f"[Trader] Unexpected error in _get_account_balance_sync: {e}")
        return None

async def get_account_balance():
    try:
        result = await _execute_with_retry(_get_account_balance_sync)
        if result is None:
            return None, "Failed to retrieve USDT balance. Check logs for details."
        return result, None
    except Exception as e:
        error_message = getattr(e, 'error_message', str(e))
        logging.error(f"[Trader] Error in get_account_balance: {error_message}")
        return None, f"Failed to retrieve balance: {error_message}"

def _get_open_positions_sync():
    if not client: return {}
    all_positions = client.get_position_risk()
    return {p['symbol']: {'side': 'LONG' if float(p['positionAmt']) > 0 else 'SHORT', 'amount': float(p['positionAmt']), 'entry_price': float(p['entryPrice']),'pnl':float(p['unRealizedProfit'])} for p in all_positions if float(p['positionAmt']) != 0}

async def get_all_open_positions():
    try: 
        return await _execute_with_retry(_get_open_positions_sync), None
    except Exception as e: 
        logging.error(f"Error fetching positions: {e}")
        return {}, getattr(e, 'error_message', str(e))

def _place_market_order_sync(symbol, side, quantity):
    if not client: return None, "Client not initialized."
    precision = 3 
    rounded_quantity = round(quantity, precision)

    if rounded_quantity <= 0: return None, "Calculated quantity is zero or less."

    if PAPER_TRADING_ENABLED:
        logging.info(f"\n--- [PAPER] MARKET {side} {rounded_quantity} {symbol} ---\n")
        latest_price = client.mark_price(symbol.upper())['markPrice']
        return {'symbol': symbol, 'side': side, 'origQty': rounded_quantity, 'avgPrice': latest_price}, None
    
    return client.new_order(symbol=symbol.upper(), side=side, type="MARKET", quantity=rounded_quantity), None

def _close_position_sync(symbol, amount, side):
    if not client: return None, "Client not initialized."
    close_side = "SELL" if side == "LONG" else "BUY"
    
    if PAPER_TRADING_ENABLED:
        logging.info(f"\n--- [PAPER] CLOSE {symbol} ---\n")
        return {'symbol': symbol, 'side': close_side, 'origQty': abs(amount)}, None

    return client.new_order(symbol=symbol.upper(), side=close_side, type="MARKET", quantity=abs(amount)), None

async def place_market_order(symbol, side, quantity):
    try:
        rsp, err = await _execute_with_retry(_place_market_order_sync, symbol, side, quantity)
        if err:
            send_telegram_message(f"⚠️ Order Warning ({symbol}): {err}")
            return None
        if rsp:
            msg = f"{'📄' if PAPER_TRADING_ENABLED else '✅'} Order Placed: {rsp['side']} {rsp['origQty']} {rsp['symbol']}"
            send_telegram_message(msg)
            return rsp
    except Exception as e:
        send_telegram_message(f"❌ Trade Err({symbol}): {getattr(e, 'error_message', 'An unknown error occurred')}")
        return None

async def close_market_position(symbol, amount, side, reason=""):
    try:
        rsp, err = await _execute_with_retry(_close_position_sync, symbol, amount, side)
        if err:
            send_telegram_message(f"⚠️ Close Warning ({symbol}): {err}")
            return
        if rsp:
            msg = f"🛑 Position Closed: `{rsp['symbol']}`. Reason: {reason}"
            send_telegram_message(msg)
    except Exception as e:
        send_telegram_message(f"❌ Close Err({symbol}): {getattr(e, 'error_message', 'An unknown error occurred')}")