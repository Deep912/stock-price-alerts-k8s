"""Fetches stock prices from Yahoo Finance, stores the latest ones in Redis,
and marks any matching alerts in Postgres as fired.

Each stock is saved as a Redis hash, for example:
    price:RELIANCE.NS -> price, prev_close, market_time, fetched_at
"""
import os
import signal
import sys
import time

import psycopg
import redis
import yfinance as yf

REDIS_HOST = os.getenv("REDIS_HOST", "redis")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
POSTGRES_HOST = os.getenv("POSTGRES_HOST", "postgres")
POSTGRES_DB = os.getenv("POSTGRES_DB", "alerts")
POSTGRES_USER = os.getenv("POSTGRES_USER", "alerts")
POSTGRES_PASSWORD = os.getenv("POSTGRES_PASSWORD", "")
POLL_SECONDS = int(os.getenv("POLL_SECONDS", "60"))
SYMBOLS = [
    s.strip().upper()
    for s in os.getenv("SYMBOLS", "RELIANCE.NS,TCS.NS,INFY.NS,HDFCBANK.NS").split(",")
    if s.strip()
]


def log(message):
    print(message, flush=True)


def fetch_price(symbol):
    ticker = yf.Ticker(symbol)
    ticker.history(period="1d", interval="1d")
    # regularMarketPrice matches the official close. The last 1-minute candle does not.
    meta = ticker.history_metadata
    return {
        "price": float(meta["regularMarketPrice"]),
        "prev_close": float(meta["chartPreviousClose"]),
        "market_time": str(meta["regularMarketTime"]),
        "fetched_at": int(time.time()),
    }


def check_alerts(prices):
    """Mark alerts as fired when the price has reached their target."""
    with psycopg.connect(
        host=POSTGRES_HOST,
        dbname=POSTGRES_DB,
        user=POSTGRES_USER,
        password=POSTGRES_PASSWORD,
        connect_timeout=5,
    ) as conn:
        for symbol, price in prices.items():
            fired = conn.execute(
                """
                UPDATE alerts
                SET fired_at = now(), fired_price = %(price)s
                WHERE symbol = %(symbol)s
                  AND fired_at IS NULL
                  AND ((direction = 'above' AND %(price)s >= target)
                    OR (direction = 'below' AND %(price)s <= target))
                RETURNING direction, target
                """,
                {"symbol": symbol, "price": price},
            ).fetchall()
            for direction, target in fired:
                log(f"[ALERT] {symbol} is {price:.2f}, {direction} {target}")


def update_all(db):
    prices = {}
    for symbol in SYMBOLS:
        try:
            data = fetch_price(symbol)
        except Exception as e:
            # One bad symbol or a Yahoo error must not stop the others.
            log(f"[ERROR] {symbol}: could not get price ({type(e).__name__}: {e})")
            continue
        db.hset(f"price:{symbol}", mapping=data)
        prices[symbol] = data["price"]
        log(f"[OK] {symbol} {data['price']:.2f} (market time {data['market_time']})")
    return prices


def main():
    # Exit straight away when Docker or Kubernetes asks the container to stop.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))

    log(f"[START] {len(SYMBOLS)} symbols, every {POLL_SECONDS}s, redis {REDIS_HOST}:{REDIS_PORT}")
    db = redis.Redis(host=REDIS_HOST, port=REDIS_PORT, decode_responses=True)
    while True:
        try:
            prices = update_all(db)
        except redis.RedisError as e:
            log(f"[WAIT] Redis not available, retrying in 5s ({e})")
            time.sleep(5)
            continue
        try:
            check_alerts(prices)
        except psycopg.Error as e:
            # Prices still reach Redis when Postgres is down. Alerts are checked next round.
            log(f"[WAIT] Could not check alerts ({type(e).__name__}: {e})")
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
