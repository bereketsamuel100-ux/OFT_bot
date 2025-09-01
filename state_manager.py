import json
from config import STATE_FILE_PATH
from telegram_handler import send_telegram_message
import logging
import os

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')

class StateManager:
    """Handles saving and loading the bot's state to a JSON file."""

    def __init__(self):
        self.state_file = STATE_FILE_PATH
        logging.info(f"[StateManager] Initialized with state file path: {self.state_file}")

    def save_state(self, position_manager):
        """Saves the current state of the PositionManager."""
        try:
            state_data = {
                'active_positions': position_manager.get_all_positions_data()
            }
            # Ensure the directory exists
            os.makedirs(self.state_file.parent, exist_ok=True)
            with open(self.state_file, 'w') as f:
                json.dump(state_data, f, indent=4)
            logging.info(f"[StateManager] Successfully saved state to {self.state_file}")
        except PermissionError as e:
            logging.error(f"[StateManager] Permission denied when saving state to {self.state_file}: {e}")
            send_telegram_message(f"🚨 CRITICAL\nCould not save bot state: Permission denied - `{e}`")
        except Exception as e:
            logging.error(f"[StateManager] Could not save state to {self.state_file}: {e}")
            send_telegram_message(f"🚨 CRITICAL\nCould not save bot state: `{e}`")

    def load_state(self):
        """Loads state from the file if it exists."""
        try:
            if not self.state_file.exists():
                logging.info("[StateManager] No state file found. Creating empty state file.")
                # Create an empty state file
                self.save_state(type('MockPositionManager', (), {'get_all_positions_data': lambda s: {}})())
                return None
            
            with open(self.state_file, 'r') as f:
                state_data = json.load(f)
                logging.info(f"[StateManager] Successfully loaded state from {self.state_file}")
                return state_data
        except json.JSONDecodeError as e:
            logging.error(f"[StateManager] Could not decode state file (it may be corrupted): {e}")
            return None
        except Exception as e:
            logging.error(f"[StateManager] Could not load state from {self.state_file}: {e}")
            return None