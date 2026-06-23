import os
import random
import string

import psycopg2
import psycopg2.extras
from psycopg2 import errors as pg_errors
from werkzeug.security import generate_password_hash, check_password_hash

DATABASE_URL = os.environ.get('DATABASE_URL')

if not DATABASE_URL:
    raise RuntimeError(
        'DATABASE_URL environment variable is not set. '
        'Copy the connection string from your Neon project and set it as an env var.'
    )


def get_db():
    """Return a new connection. Rows are returned as dict-like RealDictRow objects,
    so existing code like row['username'] keeps working unchanged."""
    conn = psycopg2.connect(DATABASE_URL, cursor_factory=psycopg2.extras.RealDictCursor)
    return conn


def init_db():
    conn = get_db()
    cur = conn.cursor()

    cur.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id SERIAL PRIMARY KEY,
            username TEXT UNIQUE NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            virtual_cash REAL NOT NULL DEFAULT 5000.0,
            friend_code TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    cur.execute('''
        CREATE TABLE IF NOT EXISTS holdings (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            ticker TEXT NOT NULL,
            shares INTEGER NOT NULL,
            avg_cost REAL NOT NULL,
            name TEXT,
            sector TEXT,
            UNIQUE(user_id, ticker)
        )
    ''')

    cur.execute('''
        CREATE TABLE IF NOT EXISTS trades (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            ticker TEXT NOT NULL,
            trade_type TEXT NOT NULL CHECK (trade_type IN ('buy', 'sell')),
            shares INTEGER NOT NULL,
            price REAL NOT NULL,
            total REAL NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    cur.execute('''
        CREATE TABLE IF NOT EXISTS price_alerts (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            ticker TEXT NOT NULL,
            condition TEXT NOT NULL CHECK (condition IN ('below', 'above')),
            target_price REAL NOT NULL,
            triggered INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    cur.execute('''
        CREATE TABLE IF NOT EXISTS portfolio_snapshots (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            total_worth REAL NOT NULL,
            rank INTEGER NOT NULL,
            snapshot_date DATE NOT NULL,
            UNIQUE(user_id, snapshot_date)
        )
    ''')

    cur.execute('''
        CREATE TABLE IF NOT EXISTS challenge_completions (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            challenge_date DATE NOT NULL,
            completed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, challenge_date)
        )
    ''')

    cur.execute('''
        CREATE TABLE IF NOT EXISTS report_log (
            id SERIAL PRIMARY KEY,
            report_date DATE UNIQUE NOT NULL
        )
    ''')

    cur.execute('''
        CREATE TABLE IF NOT EXISTS friends (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            friend_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            UNIQUE(user_id, friend_id)
        )
    ''')

    # Backfill friend codes for any users that don't have one yet
    cur.execute("SELECT id FROM users WHERE friend_code IS NULL OR friend_code = ''")
    users_without_code = cur.fetchall()
    for u in users_without_code:
        code = ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))
        cur.execute('UPDATE users SET friend_code = %s WHERE id = %s', (code, u['id']))

    conn.commit()
    cur.close()
    conn.close()


def create_user(username, email, password):
    conn = get_db()
    cur = conn.cursor()
    try:
        cur.execute(
            'INSERT INTO users (username, email, password_hash) VALUES (%s, %s, %s)',
            (username, email, generate_password_hash(password))
        )
        conn.commit()
        return True, None
    except pg_errors.UniqueViolation as e:
        conn.rollback()
        # Use the actual constraint name Postgres reports rather than
        # guessing from the exception's text — more reliable than matching
        # substrings in the error message.
        constraint = getattr(e.diag, 'constraint_name', '') or ''
        if 'username' in constraint:
            return False, 'Username already taken.'
        if 'email' in constraint:
            return False, 'Email already registered.'
        return False, 'Account could not be created.'
    finally:
        cur.close()
        conn.close()


def get_user_by_username(username):
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT * FROM users WHERE username = %s', (username,))
    user = cur.fetchone()
    cur.close()
    conn.close()
    return user


def get_user_by_id(user_id):
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT * FROM users WHERE id = %s', (user_id,))
    user = cur.fetchone()
    cur.close()
    conn.close()
    return user


def verify_user(username, password):
    user = get_user_by_username(username)
    if user and check_password_hash(user['password_hash'], password):
        return user
    return None


def get_holding(user_id, ticker):
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        'SELECT * FROM holdings WHERE user_id = %s AND ticker = %s',
        (user_id, ticker.upper())
    )
    holding = cur.fetchone()
    cur.close()
    conn.close()
    return holding


def get_holdings(user_id):
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        'SELECT * FROM holdings WHERE user_id = %s AND shares > 0 ORDER BY ticker',
        (user_id,)
    )
    holdings = cur.fetchall()
    cur.close()
    conn.close()
    return holdings


def get_trades(user_id, limit=20):
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        'SELECT * FROM trades WHERE user_id = %s ORDER BY created_at DESC LIMIT %s',
        (user_id, limit)
    )
    trades = cur.fetchall()
    cur.close()
    conn.close()
    return trades


def get_all_users():
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT * FROM users ORDER BY username')
    users = cur.fetchall()
    cur.close()
    conn.close()
    return users


def get_world_leaderboard():
    """Return all users with their holdings — used by the leaderboard to batch-compute portfolio values."""
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT id, username, virtual_cash FROM users ORDER BY username')
    users = cur.fetchall()
    cur.execute('SELECT user_id, ticker, shares, avg_cost FROM holdings WHERE shares > 0')
    holdings = cur.fetchall()
    cur.close()
    conn.close()
    return {
        'users': [dict(u) for u in users],
        'holdings': [dict(h) for h in holdings],
    }


def get_user_friend_code(user_id):
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT friend_code FROM users WHERE id = %s', (user_id,))
    user = cur.fetchone()
    code = user['friend_code'] if user else None
    if not code:
        code = ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))
        cur.execute('UPDATE users SET friend_code = %s WHERE id = %s', (code, user_id))
        conn.commit()
    cur.close()
    conn.close()
    return code


def get_user_by_friend_code(code):
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT * FROM users WHERE friend_code = %s', (code.upper(),))
    user = cur.fetchone()
    cur.close()
    conn.close()
    return user


def add_friend(user_id, friend_id):
    conn = get_db()
    cur = conn.cursor()
    try:
        cur.execute(
            'INSERT INTO friends (user_id, friend_id) VALUES (%s, %s) ON CONFLICT DO NOTHING',
            (user_id, friend_id)
        )
        cur.execute(
            'INSERT INTO friends (user_id, friend_id) VALUES (%s, %s) ON CONFLICT DO NOTHING',
            (friend_id, user_id)
        )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        return False
    finally:
        cur.close()
        conn.close()


def get_friends(user_id):
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        '''SELECT u.id, u.username, u.virtual_cash FROM users u
           JOIN friends f ON f.friend_id = u.id
           WHERE f.user_id = %s''',
        (user_id,)
    )
    friends = cur.fetchall()
    cur.close()
    conn.close()
    return friends


def execute_trade(user_id, ticker, trade_type, shares, price, name=None, sector=None):
    ticker = ticker.upper()
    total = round(shares * price, 2)

    if shares < 1:
        return False, 'You must trade at least 1 share.', None

    conn = get_db()
    cur = conn.cursor()
    try:
        # Lock the user's row (and holding row, if any) for the duration of this
        # transaction so two concurrent trades from the same user can't race.
        cur.execute('SELECT virtual_cash FROM users WHERE id = %s FOR UPDATE', (user_id,))
        user = cur.fetchone()
        if not user:
            conn.rollback()
            return False, 'User not found.', None

        cur.execute(
            'SELECT * FROM holdings WHERE user_id = %s AND ticker = %s FOR UPDATE',
            (user_id, ticker)
        )
        holding = cur.fetchone()

        if trade_type == 'buy':
            if user['virtual_cash'] < total:
                conn.rollback()
                return False, 'Not enough virtual cash.', None

            cur.execute(
                'UPDATE users SET virtual_cash = virtual_cash - %s WHERE id = %s',
                (total, user_id)
            )

            if holding:
                new_shares = holding['shares'] + shares
                new_avg = round(
                    (holding['shares'] * holding['avg_cost'] + total) / new_shares, 2
                )
                cur.execute(
                    'UPDATE holdings SET shares = %s, avg_cost = %s, name = %s, sector = %s WHERE id = %s',
                    (new_shares, new_avg, name or holding['name'], sector or holding['sector'], holding['id'])
                )
            else:
                cur.execute(
                    'INSERT INTO holdings (user_id, ticker, shares, avg_cost, name, sector) VALUES (%s, %s, %s, %s, %s, %s)',
                    (user_id, ticker, shares, price, name or ticker, sector)
                )

        elif trade_type == 'sell':
            if not holding or holding['shares'] < shares:
                owned = holding['shares'] if holding else 0
                conn.rollback()
                return False, f'You only own {owned} share{"s" if owned != 1 else ""}.', None

            cur.execute(
                'UPDATE users SET virtual_cash = virtual_cash + %s WHERE id = %s',
                (total, user_id)
            )

            new_shares = holding['shares'] - shares
            if new_shares == 0:
                cur.execute('DELETE FROM holdings WHERE id = %s', (holding['id'],))
            else:
                cur.execute(
                    'UPDATE holdings SET shares = %s WHERE id = %s',
                    (new_shares, holding['id'])
                )
        else:
            conn.rollback()
            return False, 'Invalid trade type.', None

        cur.execute(
            '''INSERT INTO trades (user_id, ticker, trade_type, shares, price, total)
               VALUES (%s, %s, %s, %s, %s, %s)''',
            (user_id, ticker, trade_type, shares, price, total)
        )
        conn.commit()

        cur.execute('SELECT virtual_cash FROM users WHERE id = %s', (user_id,))
        updated_user = cur.fetchone()
        cur.execute(
            'SELECT shares FROM holdings WHERE user_id = %s AND ticker = %s',
            (user_id, ticker)
        )
        updated_holding = cur.fetchone()

        return True, None, {
            'virtual_cash': round(updated_user['virtual_cash'], 2),
            'shares_owned': updated_holding['shares'] if updated_holding else 0,
            'total': total
        }
    except Exception:
        conn.rollback()
        return False, 'Trade could not be completed.', None
    finally:
        cur.close()
        conn.close()


# --- Price alerts ---

def create_alert(user_id, ticker, condition, target_price):
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        '''INSERT INTO price_alerts (user_id, ticker, condition, target_price)
           VALUES (%s, %s, %s, %s) RETURNING id''',
        (user_id, ticker.upper(), condition, round(float(target_price), 2))
    )
    alert_id = cur.fetchone()['id']
    conn.commit()
    cur.close()
    conn.close()
    return alert_id


def get_user_alerts(user_id, active_only=True):
    conn = get_db()
    cur = conn.cursor()
    if active_only:
        cur.execute(
            'SELECT * FROM price_alerts WHERE user_id = %s AND triggered = 0 ORDER BY created_at DESC',
            (user_id,)
        )
    else:
        cur.execute(
            'SELECT * FROM price_alerts WHERE user_id = %s ORDER BY created_at DESC',
            (user_id,)
        )
    alerts = cur.fetchall()
    cur.close()
    conn.close()
    return alerts


def get_active_alerts():
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT * FROM price_alerts WHERE triggered = 0')
    alerts = cur.fetchall()
    cur.close()
    conn.close()
    return alerts


def delete_alert(user_id, alert_id):
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        'DELETE FROM price_alerts WHERE id = %s AND user_id = %s',
        (alert_id, user_id)
    )
    conn.commit()
    cur.close()
    conn.close()


def mark_alert_triggered(alert_id):
    conn = get_db()
    cur = conn.cursor()
    cur.execute('UPDATE price_alerts SET triggered = 1 WHERE id = %s', (alert_id,))
    conn.commit()
    cur.close()
    conn.close()


# --- Portfolio snapshots ---

def save_portfolio_snapshot(user_id, total_worth, rank, snapshot_date):
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        '''INSERT INTO portfolio_snapshots (user_id, total_worth, rank, snapshot_date)
           VALUES (%s, %s, %s, %s)
           ON CONFLICT (user_id, snapshot_date)
           DO UPDATE SET total_worth = EXCLUDED.total_worth, rank = EXCLUDED.rank''',
        (user_id, total_worth, rank, snapshot_date)
    )
    conn.commit()
    cur.close()
    conn.close()


def get_snapshots_for_date(snapshot_date):
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        'SELECT user_id, rank FROM portfolio_snapshots WHERE snapshot_date = %s',
        (snapshot_date,)
    )
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return {row['user_id']: row['rank'] for row in rows}


def get_user_latest_snapshot(user_id):
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        'SELECT * FROM portfolio_snapshots WHERE user_id = %s ORDER BY snapshot_date DESC LIMIT 1',
        (user_id,)
    )
    row = cur.fetchone()
    cur.close()
    conn.close()
    return row


# --- Weekly report log ---

def was_report_sent_today(report_date):
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT 1 FROM report_log WHERE report_date = %s', (report_date,))
    row = cur.fetchone()
    cur.close()
    conn.close()
    return row is not None


def mark_report_sent(report_date):
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        'INSERT INTO report_log (report_date) VALUES (%s) ON CONFLICT DO NOTHING',
        (report_date,)
    )
    conn.commit()
    cur.close()
    conn.close()


# --- Daily challenges ---

def is_challenge_completed(user_id, challenge_date):
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        'SELECT 1 FROM challenge_completions WHERE user_id = %s AND challenge_date = %s',
        (user_id, challenge_date)
    )
    row = cur.fetchone()
    cur.close()
    conn.close()
    return row is not None


def complete_challenge(user_id, challenge_date):
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        '''INSERT INTO challenge_completions (user_id, challenge_date)
           VALUES (%s, %s) ON CONFLICT DO NOTHING''',
        (user_id, challenge_date)
    )
    conn.commit()
    cur.close()
    conn.close()