import asyncio
import threading
import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
from config import TELEGRAM_BOT_TOKEN, TEST_SYMBOL
from utils import get_server_ip
from telebot.apihelper import ApiTelegramException
import logging

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')

_manager_ref, _command_queue, _main_loop = None, None, None
bot = None

try:
    if TELEGRAM_BOT_TOKEN:
        bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN)
        logging.info("[Telegram] Bot initialized successfully")
except Exception as e:
    logging.error(f"[Telegram] Could not initialize TeleBot: {e}")

def register_manager_reference(manager, command_queue, loop):
    """Stores the main event loop and manager references."""
    global _manager_ref, _command_queue, _main_loop
    _manager_ref, _command_queue, _main_loop = manager, command_queue, loop
    logging.info("[Telegram] Manager reference registered")

def _create_main_menu_markup():
    markup = InlineKeyboardMarkup(row_width=2)
    markup.add(
        InlineKeyboardButton("📊 Status", callback_data="/status"),
        InlineKeyboardButton("📈 Positions", callback_data="/positions"),
        InlineKeyboardButton("💰 Balance", callback_data="/balance"),
        InlineKeyboardButton("🔬 Test Signal", callback_data="/testsignal"),
        InlineKeyboardButton("🌐 Server IP", callback_data="/ip"),
        InlineKeyboardButton("🔑 Chat ID", callback_data="/chatid"),
        InlineKeyboardButton("📡 Signal", callback_data="/signal_menu")
    )
    return markup

if bot:
    @bot.message_handler(commands=['start', 'help'])
    def handle_start_help(message):
        help_text = "👋 **OFT Bot**\nSelect an action from the menu below or type a command."
        bot.send_message(message.chat.id, help_text, parse_mode='Markdown', reply_markup=_create_main_menu_markup())

    @bot.message_handler(commands=['ip'])
    def handle_ip_command(message):
        """Handles the /ip command to show the server's public IP."""
        bot.reply_to(message, "Fetching server IP address...")
        ip_address = get_server_ip()
        bot.reply_to(message, f"🌐 Server IP Address: `{ip_address}`", parse_mode='Markdown')

    @bot.message_handler(commands=['chatid'])
    def handle_chatid_command(message):
        """Handles the /chatid command to show the user their chat ID."""
        chat_id = message.chat.id
        bot.reply_to(message, f"🔑 Your Chat ID is: `{chat_id}`\n\nAdd this to your `.env` file as `TELEGRAM_CHAT_ID` to receive notifications.", parse_mode='Markdown')

    @bot.message_handler(commands=['signal'])
    def handle_signal_command(message):
        """Handles the /signal command for on-demand analysis."""
        if not all([_manager_ref, _main_loop]):
            bot.reply_to(message, "❌ Bot is not fully initialized.")
            return
        try:
            symbol = message.text.split()[1].upper()
            bot.reply_to(message, f"🔬 Requesting on-demand analysis for `{symbol}`...")
            future = asyncio.run_coroutine_threadsafe(_manager_ref.get_on_demand_signal_report(symbol), _main_loop)
            response = future.result(timeout=20)
            bot.send_message(message.chat.id, response, parse_mode='Markdown')
        except IndexError:
            bot.reply_to(message, "⚠️ Usage: `/signal SYMBOL` (e.g., `/signal BTCUSDT`)")
        except Exception as e:
            bot.reply_to(message, f"❌ Error during analysis: {e}")

    @bot.callback_query_handler(func=lambda call: True)
    def handle_callback_query(call):
        try:
            bot.answer_callback_query(call.id)
        except ApiTelegramException as e:
            if "query is too old" in str(e) or "query ID is invalid" in str(e):
                logging.info(f"[Telegram] Skipping callback query {call.id}: {e}")
                bot.send_message(call.message.chat.id, "⚠️ Callback query timed out. Please try again.", parse_mode='Markdown')
            else:
                logging.error(f"[Telegram] Error answering callback query {call.id}: {e}")
                raise

        if not all([_manager_ref, _command_queue, _main_loop]):
            bot.send_message(call.message.chat.id, "❌ Bot is not fully initialized.")
            return

        if call.data == "/testsignal":
            _command_queue.put_nowait(("inject_test_signal", TEST_SYMBOL))
            bot.send_message(call.message.chat.id, f"🔬 Queued test signal for `{TEST_SYMBOL}`.", parse_mode='Markdown')
            return

        if call.data == "/signal_menu":
            markup = InlineKeyboardMarkup(row_width=2)
            markup.add(
                InlineKeyboardButton(f"Analyze {TEST_SYMBOL}", callback_data=f"/signal_{TEST_SYMBOL}"),
                InlineKeyboardButton("Enter Custom Symbol", callback_data="/signal_custom")
            )
            bot.send_message(call.message.chat.id, "📡 Select a symbol for analysis or enter a custom one:", parse_mode='Markdown', reply_markup=markup)
            return

        if call.data.startswith("/signal_"):
            symbol = call.data.replace("/signal_", "")
            if symbol == "custom":
                bot.send_message(call.message.chat.id, "📡 Please enter the symbol (e.g., BTCUSDT):", parse_mode='Markdown')
                bot.register_next_step_handler(call.message, handle_custom_signal)
            else:
                bot.send_message(call.message.chat.id, f"🔬 Requesting on-demand analysis for `{symbol}`...")
                future = asyncio.run_coroutine_threadsafe(_manager_ref.get_on_demand_signal_report(symbol), _main_loop)
                try:
                    response = future.result(timeout=20)
                    bot.send_message(call.message.chat.id, response, parse_mode='Markdown')
                except Exception as e:
                    bot.send_message(call.message.chat.id, f"❌ Error during analysis: {e}", parse_mode='Markdown')
            return

        coro = None
        if call.data == "/status":
            coro = _manager_ref.get_status(is_async=True)
        elif call.data == "/positions":
            coro = _manager_ref.get_live_positions_report()
        elif call.data == "/balance":
            coro = _manager_ref.get_account_balance_report()
        elif call.data == "/ip":
            ip_address = get_server_ip()
            bot.send_message(call.message.chat.id, f"🌐 Server IP Address: `{ip_address}`", parse_mode='Markdown')
            return
        elif call.data == "/chatid":
            chat_id = call.message.chat.id
            bot.send_message(call.message.chat.id, f"🔑 Your Chat ID is: `{chat_id}`\n\nAdd this to your `.env` file as `TELEGRAM_CHAT_ID` to receive notifications.", parse_mode='Markdown')
            return

        if coro:
            try:
                if not _main_loop.is_closed() and _main_loop.is_running():
                    future = asyncio.run_coroutine_threadsafe(coro, _main_loop)
                    bot.send_message(call.message.chat.id, future.result(timeout=10), parse_mode='Markdown')
                else:
                    bot.send_message(call.message.chat.id, "❌ Error: Main application loop is not running.", parse_mode='Markdown')
            except Exception as e:
                error_type = type(e).__name__
                bot.send_message(call.message.chat.id, f"❌ Error getting report:\n`{error_type}: {e}`", parse_mode='Markdown')

def handle_custom_signal(message):
    """Handles custom symbol input for /signal command."""
    symbol = message.text.strip().upper()
    if not symbol:
        bot.send_message(message.chat.id, "⚠️ Please enter a valid symbol (e.g., BTCUSDT).", parse_mode='Markdown')
        return
    bot.send_message(message.chat.id, f"🔬 Requesting on-demand analysis for `{symbol}`...", parse_mode='Markdown')
    future = asyncio.run_coroutine_threadsafe(_manager_ref.get_on_demand_signal_report(symbol), _main_loop)
    try:
        response = future.result(timeout=20)
        bot.send_message(message.chat.id, response, parse_mode='Markdown')
    except Exception as e:
        bot.send_message(message.chat.id, f"❌ Error during analysis: {e}", parse_mode='Markdown')

def send_startup_message(cid=None):
    """Sends a welcome message with a list of commands when the bot starts."""
    from config import TELEGRAM_CHAT_ID
    target_id = cid or TELEGRAM_CHAT_ID
    if bot and target_id:
        startup_text = (
            "✅ **Bot is ONLINE**\n\n"
            "Select an action from the menu below or type a command:\n"
            "📊 *Status* - Shows scanner, qualifier, and analyst counts.\n"
            "📈 *Positions* - Lists currently managed positions.\n"
            "💰 *Balance* - Shows your USDT futures wallet balance.\n"
            "🔬 *Test Signal* - Starts analysis on the default test symbol.\n"
            "🌐 *Server IP* - Displays the server's public IP address.\n"
            "🔑 *Chat ID* - Shows your current chat ID.\n"
            "📡 *Signal* - Requests analysis for a specific symbol."
        )
        try:
            bot.send_message(target_id, startup_text, parse_mode='Markdown', reply_markup=_create_main_menu_markup())
        except Exception as e:
            logging.warning(f"[Telegram] Could not send startup message to CHAT_ID '{target_id}'. Error: {e}")
            logging.info("[Telegram] If this is your first time running the bot, send the /chatid command to get your correct ID.")

def send_telegram_message(m, cid=None):
    from config import TELEGRAM_CHAT_ID
    target_id = cid or TELEGRAM_CHAT_ID
    if bot and target_id:
        try:
            bot.send_message(target_id, m, parse_mode='Markdown')
        except Exception as e:
            logging.warning(f"[Telegram] Failed to send message: {e}")

def start_telegram_listener():
    if bot:
        threading.Thread(target=lambda: bot.polling(none_stop=True), daemon=True).start()
        logging.info("[Telegram] Started polling thread")