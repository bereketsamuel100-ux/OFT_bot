import requests
import logging

from config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID

_has_warned = False

def send_telegram_message(message: str):
    """
    Sends a message to a predefined Telegram chat.
    If the bot token or chat ID is not configured, it prints a one-time warning
    to the console and then silently fails on subsequent calls.
    """
    global _has_warned

    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        if not _has_warned:
            logging.info("Telegram notifications are disabled. To enable, set both TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in your .env file.")
            _has_warned = True
        return

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        'chat_id': TELEGRAM_CHAT_ID,
        'text': message,
        'parse_mode': 'Markdown'
    }
    
    try:
        response = requests.post(url, json=payload, timeout=10)
        response.raise_for_status()

    except requests.exceptions.HTTPError as e:
        logging.error(f"Failed to send Telegram message due to an HTTP error: {e.response.status_code} - {e.response.text}")
        logging.error("Please check your TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID.")
        
    except requests.exceptions.RequestException as e:
        logging.error(f"Failed to send Telegram message due to a network error: {e}")
        
    except Exception as e:
        logging.error(f"An unexpected error occurred in send_telegram_message: {e}")