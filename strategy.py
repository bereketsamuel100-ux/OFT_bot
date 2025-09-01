from config import (
    STRAT_LONG_IMBALANCE_RATIO, STRAT_SHORT_IMBALANCE_RATIO,
    STRAT_LONG_AGGRESSION_RATIO, STRAT_SHORT_AGGRESSION_RATIO,
    STRAT_ENTRY_CONFIDENCE
)
import logging

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')

# Store the last price when CVD was checked to detect divergence
last_cvd_check = {} # Symbol -> {'price': 0, 'cvd': 0}

def evaluate_signals(signal, current_side):
    """
    Evaluates a combination of order flow signals to make a trading decision.
    Returns: action, reason, long_confidence, short_confidence
    """
    symbol = signal['symbol']
    price = signal['last_price']
    cvd = signal['cvd']
    action, reason = None, "No signal."

    if symbol not in last_cvd_check:
        last_cvd_check[symbol] = {'price': price, 'cvd': cvd}

    # --- 1. Check for Divergences (Price vs. CVD) ---
    cvd_change = cvd - last_cvd_check[symbol]['cvd']
    price_change = price - last_cvd_check[symbol]['price']

    bullish_divergence = price_change < 0 and cvd_change > 0
    bearish_divergence = price_change > 0 and cvd_change < 0

    # Update for next check (only on meaningful change)
    if abs(price_change) > price * 0.001:
        last_cvd_check[symbol]['price'] = price
        last_cvd_check[symbol]['cvd'] = cvd

    # --- 2. Define Entry Conditions ---
    long_confidence = 0
    if signal['aggression_ratio'] > STRAT_LONG_AGGRESSION_RATIO: long_confidence += 1
    if signal['imbalance'] > STRAT_LONG_IMBALANCE_RATIO: long_confidence += 1
    if signal['bid_wall'] is not None: long_confidence += 1
    if cvd_change > 0 and not bearish_divergence: long_confidence += 1
    if signal['absorption'] == 'bid_absorption': long_confidence += 2
    if bullish_divergence: long_confidence += 2

    short_confidence = 0
    if signal['aggression_ratio'] < STRAT_SHORT_AGGRESSION_RATIO: short_confidence += 1
    if signal['imbalance'] < STRAT_SHORT_IMBALANCE_RATIO: short_confidence += 1
    if signal['ask_wall'] is not None: short_confidence += 1
    if cvd_change < 0 and not bullish_divergence: short_confidence += 1
    if signal['absorption'] == 'ask_absorption': short_confidence += 2
    if bearish_divergence: short_confidence += 2

    # --- 3. Check for Exit Conditions ---
    if current_side == 'long':
        if bearish_divergence or signal['absorption'] == 'ask_absorption':
            action, reason = 'close', "Exit Long: Bearish divergence or ask-side absorption."
            return action, reason, long_confidence, short_confidence
    if current_side == 'short':
        if bullish_divergence or signal['absorption'] == 'bid_absorption':
            action, reason = 'close', "Exit Short: Bullish divergence or bid-side absorption."
            return action, reason, long_confidence, short_confidence

    # --- 4. Make Final Decision ---
    if signal['spoof_detected']:
        reason = "Paused: Spoofing activity detected."
        return None, reason, long_confidence, short_confidence

    if not current_side and long_confidence >= STRAT_ENTRY_CONFIDENCE:
        action, reason = 'long', f"Enter Long (Conf: {long_confidence})"

    elif not current_side and short_confidence >= STRAT_ENTRY_CONFIDENCE:
        action, reason = 'short', f"Enter Short (Conf: {short_confidence})"

    return action, reason, long_confidence, short_confidence