"""Web page to add stock price alerts and see which ones have fired.

Reads the latest prices from Redis (written by price-feed) and keeps alerts in Postgres.
"""
import os
import socket
from decimal import Decimal, InvalidOperation

import psycopg
import redis
from flask import Flask, abort, redirect, render_template_string, request
from psycopg.rows import dict_row
from redis.backoff import NoBackoff
from redis.retry import Retry

REDIS_HOST = os.getenv("REDIS_HOST", "redis")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
POSTGRES_HOST = os.getenv("POSTGRES_HOST", "postgres")
POSTGRES_DB = os.getenv("POSTGRES_DB", "alerts")
POSTGRES_USER = os.getenv("POSTGRES_USER", "alerts")
POSTGRES_PASSWORD = os.getenv("POSTGRES_PASSWORD", "")
# Must be the same list that price-feed uses.
SYMBOLS = [
    s.strip().upper()
    for s in os.getenv("SYMBOLS", "RELIANCE.NS,TCS.NS,INFY.NS,HDFCBANK.NS").split(",")
    if s.strip()
]

app = Flask(__name__)
cache = redis.Redis(
    host=REDIS_HOST, port=REDIS_PORT, decode_responses=True,
    socket_connect_timeout=2, socket_timeout=2,
    retry=Retry(NoBackoff(), 0),  # fail fast, the page works without prices
)

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="60">
<title>Stock price alerts</title>
<style>
  body { font: 16px/1.5 system-ui, sans-serif; max-width: 760px; margin: 2rem auto; padding: 0 1rem; color: #1c2530; }
  table { width: 100%; border-collapse: collapse; }
  th, td { text-align: left; padding: .5rem; border-bottom: 1px solid #d9dee4; }
  form.add { display: flex; flex-wrap: wrap; gap: .75rem; align-items: end; }
  label { display: grid; font-size: .875rem; }
  input, select, button { font: inherit; padding: .35rem .5rem; }
  .fired { color: #0a6b3d; font-weight: 600; }
  footer { margin-top: 2rem; font-size: .875rem; color: #5a6672; }
</style>
</head>
<body>
<h1>Stock price alerts</h1>

<h2>Latest prices</h2>
<table>
  <tr><th>Stock</th><th>Price</th><th>Previous close</th></tr>
  {% for symbol, p in prices.items() %}
  <tr><td>{{ symbol }}</td>
    {% if p %}<td>{{ "%.2f"|format(p.price|float) }}</td><td>{{ "%.2f"|format(p.prev_close|float) }}</td>
    {% else %}<td colspan="2">No price yet</td>{% endif %}</tr>
  {% endfor %}
</table>

<h2>Add an alert</h2>
<form class="add" method="post" action="/alerts">
  <label>Stock <select name="symbol">{% for s in prices %}<option>{{ s }}</option>{% endfor %}</select></label>
  <label>When price is <select name="direction"><option>above</option><option>below</option></select></label>
  <label>Target <input name="target" type="number" min="0.01" max="9999999" step="0.01" required></label>
  <button>Add alert</button>
</form>

<h2>Alerts</h2>
<table>
  <tr><th>Stock</th><th>Condition</th><th>Status</th><th></th></tr>
  {% for a in alerts %}
  <tr><td>{{ a.symbol }}</td><td>{{ a.direction }} {{ a.target }}</td>
    <td>{% if a.fired_at %}<span class="fired">Fired at {{ a.fired_price }}</span>, {{ a.fired_at.strftime("%d %b %H:%M UTC") }}{% else %}Waiting{% endif %}</td>
    <td><form method="post" action="/alerts/{{ a.id }}/delete"><button>Delete</button></form></td></tr>
  {% else %}
  <tr><td colspan="4">No alerts yet.</td></tr>
  {% endfor %}
</table>

<footer>Served by {{ hostname }}</footer>
</body>
</html>"""


def connect():
    """Open a Postgres connection and make sure the table exists."""
    conn = psycopg.connect(
        host=POSTGRES_HOST,
        dbname=POSTGRES_DB,
        user=POSTGRES_USER,
        password=POSTGRES_PASSWORD,
        connect_timeout=3,
        row_factory=dict_row,
        options="-c timezone=UTC",
    )
    if conn.execute("SELECT to_regclass('alerts') AS t").fetchone()["t"] is None:
        # The lock stops two web copies from creating the table at the same moment.
        conn.execute("SELECT pg_advisory_xact_lock(1)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS alerts (
                id          SERIAL PRIMARY KEY,
                symbol      TEXT NOT NULL,
                direction   TEXT NOT NULL CHECK (direction IN ('above', 'below')),
                target      NUMERIC(12, 2) NOT NULL,
                created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
                fired_at    TIMESTAMPTZ,
                fired_price NUMERIC(12, 2)
            )
            """
        )
    conn.commit()
    return conn


@app.errorhandler(psycopg.OperationalError)
def database_down(e):
    app.logger.error("Postgres not available: %s", e)
    return "Database not available, try again soon.\n", 503


@app.get("/")
def index():
    try:
        # One round trip for all stocks.
        pipe = cache.pipeline(transaction=False)
        for s in SYMBOLS:
            pipe.hgetall(f"price:{s}")
        prices = dict(zip(SYMBOLS, pipe.execute()))
    except redis.RedisError as e:
        # The page still works without prices.
        app.logger.error("Redis not available: %s", e)
        prices = {s: {} for s in SYMBOLS}
    with connect() as conn:
        alerts = conn.execute("SELECT * FROM alerts ORDER BY id DESC").fetchall()
    return render_template_string(
        PAGE, prices=prices, alerts=alerts, hostname=socket.gethostname()
    )


@app.post("/alerts")
def add_alert():
    symbol = request.form.get("symbol", "")
    direction = request.form.get("direction", "")
    try:
        target = Decimal(request.form.get("target", ""))
    except InvalidOperation:
        abort(400, "Target must be a number.")
    if symbol not in SYMBOLS or direction not in ("above", "below"):
        abort(400, "Unknown stock or condition.")
    if not target.is_finite() or not Decimal("0.01") <= target <= 9999999:
        abort(400, "Target is out of range.")
    with connect() as conn:
        conn.execute(
            "INSERT INTO alerts (symbol, direction, target) VALUES (%s, %s, %s)",
            (symbol, direction, target),
        )
    return redirect("/", 303)


@app.post("/alerts/<int:alert_id>/delete")
def delete_alert(alert_id):
    with connect() as conn:
        conn.execute("DELETE FROM alerts WHERE id = %s", (alert_id,))
    return redirect("/", 303)


@app.get("/healthz")
def healthz():
    """Is this process alive? Does not check other services."""
    return "ok\n"


@app.get("/readyz")
def readyz():
    """Can this copy serve users? Needs Postgres."""
    connect().close()
    return "ready\n"
