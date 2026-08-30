from dotenv import load_dotenv
load_dotenv()  # Must be first — loads .env before any module reads env vars
import google.generativeai as genai
from flask import Flask, render_template, jsonify, request, session, redirect, url_for, flash
from functools import wraps
from datetime import date, timedelta
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_wtf.csrf import CSRFProtect
import google.generativeai as genai
import os
import re
import time
import database as db
import portfolio_service as ps
import challenges as ch
from scheduler import start_scheduler

app = Flask(__name__)

SECRET_KEY = os.environ.get('SECRET_KEY')
if not SECRET_KEY:
    raise RuntimeError('SECRET_KEY environment variable must be set.')
app.secret_key = SECRET_KEY

# Cookie security — SESSION_COOKIE_SECURE is only safe to force on once the
# site is served over HTTPS (Render gives you this automatically). Set
# FLASK_ENV=production in your Render env vars to enable it.
app.config.update(
    SESSION_COOKIE_SECURE=os.environ.get('FLASK_ENV') == 'production',
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
)

# Rate limiting — protects against brute-force login attempts, accidental
# request storms, and abuse of the AI/yfinance endpoints. "memory://" is
# fine for a single Render instance; switch to Redis if you scale out.
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=["200 per day", "50 per hour"],
    storage_uri="memory://",
)

# CSRF protection for the login/register forms. JSON API endpoints (called
# via fetch() from our own frontend, authenticated by the session cookie)
# are exempted below — they're protected instead by SESSION_COOKIE_SAMESITE
# ='Lax', which stops the cookie being sent on cross-site requests. This is
# simpler than wiring a CSRF token into every fetch() call, though if you
# want belt-and-braces protection later, the token can be sent as an
# 'X-CSRFToken' header from main.js instead.
csrf = CSRFProtect(app)


def csrf_exempt_api(app):
    """Mark all /api/* routes as CSRF-exempt once the app's routes are
    registered. Called at the bottom of this file, after every route has
    been defined."""
    for rule in app.url_map.iter_rules():
        if rule.endpoint != 'static' and rule.rule.startswith('/api/'):
            view_func = app.view_functions[rule.endpoint]
            csrf.exempt(view_func)

GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY') or os.environ.get('GOOGLE_API_KEY')
if GEMINI_API_KEY:
    genai.configure(api_key=GEMINI_API_KEY)

# Models to try in order — newer Flash models have active free-tier quota
GEMINI_MODELS = [
    'gemini-2.5-flash-lite',
    'gemini-2.5-flash',
    'gemini-1.5-flash',
]


def generate_ai_explanation(prompt):
    last_error = None
    for model_name in GEMINI_MODELS:
        try:
            model = genai.GenerativeModel(model_name)
            response = model.generate_content(prompt)
            return response.text, None
        except Exception as e:
            last_error = str(e)
            if '429' not in last_error and 'quota' not in last_error.lower():
                break
    return None, last_error


# --- Simple in-memory response cache ---
# Yahoo Finance will rate-limit (or temporarily block) requests from your
# server's IP if it's called too often — and since all your users share one
# server IP on Render, a rate-limit hit affects everyone at once, not just
# one user. Caching reduces how often we call Yahoo and speeds up repeated
# lookups. If a fresh fetch fails (rate limited, Yahoo slow/down) we fall
# back to serving the last good cached value instead of returning blank.
_cache = {}


def cached_call(key, ttl_seconds, fetch_fn):
    """Return a cached value for `key` if it's still fresh. Otherwise call
    fetch_fn() to get a new one. If fetch_fn() raises and we have an old
    (stale) cached value, serve that instead of failing outright."""
    now = time.time()
    entry = _cache.get(key)
    if entry and now - entry[1] < ttl_seconds:
        return entry[0]

    try:
        value = fetch_fn()
        _cache[key] = (value, now)
        return value
    except Exception as e:
        if entry:
            print(f'[cache] fetch failed for "{key}", serving stale data: {e}')
            return entry[0]
        raise


def cached_price(ticker):
    return cached_call(f'price:{ticker}', 30, lambda: ps.fetch_current_price(ticker))


db.init_db()

# Start background jobs (price alerts, weekly reports) once per process.
# The provided Procfile runs gunicorn with a single worker so this fires
# exactly once. If you scale to multiple workers later, move these jobs to
# a separate Render Cron Job instead of calling start_scheduler() here.
start_scheduler()


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login', next=request.path))
        return f(*args, **kwargs)
    return decorated


def get_current_user():
    if 'user_id' not in session:
        return None
    return db.get_user_by_id(session['user_id'])


@app.context_processor
def inject_user():
    user = get_current_user()
    return {
        'current_user': user,
        'virtual_cash': user['virtual_cash'] if user else 0
    }


@app.route('/login', methods=['GET', 'POST'])
@limiter.limit("10 per minute")
def login():
    if session.get('user_id'):
        return redirect(url_for('home'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')

        if not username or not password:
            flash('Please enter your username and password.', 'error')
            return render_template('login.html')

        user = db.verify_user(username, password)
        if user:
            session['user_id'] = user['id']
            session['username'] = user['username']
            next_page = request.args.get('next') or url_for('home')
            return redirect(next_page)

        flash('Invalid username or password.', 'error')

    return render_template('login.html')


@app.route('/register', methods=['GET', 'POST'])
@limiter.limit("10 per minute")
def register():
    if session.get('user_id'):
        return redirect(url_for('home'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        confirm = request.form.get('confirm_password', '')

        if not username or not email or not password:
            flash('All fields are required.', 'error')
            return render_template('register.html')

        if not re.match(r'^[A-Za-z0-9_]{3,20}$', username):
            flash('Username must be 3-20 characters: letters, numbers, underscores only.', 'error')
            return render_template('register.html')

        if len(password) < 6:
            flash('Password must be at least 6 characters.', 'error')
            return render_template('register.html')

        if password != confirm:
            flash('Passwords do not match.', 'error')
            return render_template('register.html')

        success, error = db.create_user(username, email, password)
        if success:
            flash('Account created! Log in to start trading.', 'success')
            return redirect(url_for('login'))

        flash(error, 'error')

    return render_template('register.html')


@app.route('/logout')
def logout():
    session.clear()
    flash('You have been logged out.', 'success')
    return redirect(url_for('login'))


@app.route('/')
@login_required
def home():
    return render_template('dashboard.html')


@app.route('/stock/<ticker>')
@login_required
def stock_page(ticker):
    return render_template('stock.html', ticker=ticker.upper())

@app.route('/portfolio')
@login_required
def portfolio_page():
    return render_template('portfolio.html')

@app.route('/leaderboard')
@login_required
def leaderboard_page():
    return render_template('leaderboard.html', user_id=session['user_id'])


@app.route('/api/stock/<ticker>')
@login_required
@limiter.limit("30 per minute")
def get_stock(ticker):
    def fetch_stock_data():
        import yfinance as yf
        stock = yf.Ticker(ticker)
        info = stock.info
        hist = stock.history(period='1mo')

        history = []
        for date, row in hist.iterrows():
            history.append({
                'date': date.strftime('%b %d'),
                'price': round(row['Close'], 2)
            })

        price = info.get('currentPrice') or info.get('regularMarketPrice') or (hist['Close'].iloc[-1] if not hist.empty else None)
        prev_close = info.get('previousClose') or info.get('regularMarketPreviousClose')

        change = 0
        change_pct = 0
        if price and prev_close:
            change = round(price - prev_close, 2)
            change_pct = round((change / prev_close) * 100, 2)

        return {
            'success': True,
            'ticker': ticker.upper(),
            'name': info.get('longName', ticker.upper()),
            'price': round(float(price), 2) if price else None,
            'change': change,
            'change_pct': change_pct,
            'market_cap': info.get('marketCap'),
            'volume': info.get('regularMarketVolume'),
            'sector': info.get('sector', 'N/A'),
            'description': info.get('longBusinessSummary', '')[:300] + '...' if info.get('longBusinessSummary') else '',
            'history': history
        }

    # Same ticker requested by many users in a short window (e.g. a trending
    # stock everyone's clicking into) — caching avoids hammering Yahoo with
    # duplicate requests, and falls back to the last good data if a fresh
    # fetch fails (rate-limited, Yahoo briefly down, etc.) instead of
    # showing a blank/broken stock page.
    try:
        data = cached_call(f'stock:{ticker.upper()}', 30, fetch_stock_data)
        return jsonify(data)
    except Exception as e:
        print(f'[get_stock] failed to fetch {ticker}: {e}')
        return jsonify({'success': False, 'error': str(e)})


@app.route('/api/search')
@login_required
@limiter.limit("30 per minute")
def search():
    query = request.args.get('q', '').strip()
    if not query:
        return jsonify([
            {'ticker': 'AAPL', 'name': 'Apple'},
            {'ticker': 'TSLA', 'name': 'Tesla'},
            {'ticker': 'NVDA', 'name': 'NVIDIA'},
            {'ticker': 'MSFT', 'name': 'Microsoft'},
            {'ticker': 'GOOGL', 'name': 'Alphabet'},
            {'ticker': 'AMZN', 'name': 'Amazon'},
        ])
    try:
        import yfinance as yf
        results = yf.Search(query, max_results=6).quotes
        return jsonify([{
            'ticker': r.get('symbol', ''),
            'name': r.get('longname') or r.get('shortname', r.get('symbol', ''))
        } for r in results if r.get('symbol') and r.get('quoteType') == 'EQUITY'][:6])
    except Exception as e:
        print(f'[search] yfinance search failed for query "{query}": {e}')
        return jsonify([])


@app.route('/api/trending')
@login_required
@limiter.limit("30 per minute")
def trending():
    def fetch_trending():
        import yfinance as yf
        tickers = ['AAPL', 'TSLA', 'NVDA', 'MSFT', 'GOOGL']
        stocks = []
        for t in tickers:
            try:
                stock = yf.Ticker(t)
                info = stock.info
                price = info.get('currentPrice') or info.get('regularMarketPrice', 0)
                prev = info.get('previousClose') or info.get('regularMarketPreviousClose', 1)
                change_pct = round(((price - prev) / prev) * 100, 2) if prev else 0
                stocks.append({
                    'ticker': t,
                    'name': info.get('shortName', t),
                    'price': round(float(price), 2),
                    'change_pct': change_pct
                })
            except Exception as e:
                print(f'[trending] failed to fetch {t}: {e}')
        if not stocks:
            # Nothing succeeded this round — raise so cached_call() can fall
            # back to the last good result instead of caching an empty list.
            raise RuntimeError('all trending tickers failed to fetch')
        return stocks

    # Same 5 tickers for every user, so one shared cache entry covers
    # everyone. 60s TTL keeps it fresh-ish while cutting Yahoo calls way
    # down — without this, every page load triggers 5 live fetches per
    # user, which is exactly what gets your server's IP rate-limited.
    try:
        stocks = cached_call('trending', 60, fetch_trending)
    except Exception as e:
        print(f'[trending] no cached data available either: {e}')
        stocks = []

    return jsonify(stocks)


def fetch_current_price(ticker):
    return ps.fetch_current_price(ticker)


@app.route('/api/portfolio')
@login_required
def portfolio():
    data = ps.get_user_portfolio(session['user_id'])
    if not data:
        return jsonify({'error': 'User not found'}), 404
    return jsonify({
        'holdings': data['holdings'],
        'virtual_cash': data['virtual_cash'],
        'portfolio_value': data['portfolio_value'],
        'total_worth': data['total_worth'],
        'total_gain': data['total_gain'],
        'total_gain_pct': data['total_gain_pct'],
    })


@app.route('/api/holding/<ticker>')
@login_required
def holding(ticker):
    h = db.get_holding(session['user_id'], ticker.upper())
    if not h:
        return jsonify({'shares': 0})
    return jsonify({
        'shares': h['shares'],
        'avg_cost': h['avg_cost']
    })


@app.route('/api/trade', methods=['POST'])
@login_required
@limiter.limit("30 per minute")
def trade():
    data = request.get_json() or {}
    ticker = (data.get('ticker') or '').upper().strip()
    trade_type = data.get('type', '').lower()
    name = data.get('name', ticker)

    try:
        shares = int(data.get('shares') or 0)
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Invalid number of shares.'}), 400

    if not ticker or trade_type not in ('buy', 'sell'):
        return jsonify({'success': False, 'error': 'Invalid trade request.'}), 400

    if shares < 1 or shares > 100000:
        return jsonify({'success': False, 'error': 'Enter a valid number of shares.'}), 400

    # SECURITY: never trust a price submitted by the client — always fetch
    # it server-side. Anyone can call this API directly (bypassing the UI)
    # and submit any price they want, so the client's 'price' field is
    # intentionally ignored here.
    try:
        price = fetch_current_price(ticker)
    except Exception as e:
        print(f'[trade] price fetch failed for {ticker}: {e}')
        price = None

    if not price:
        return jsonify({'success': False, 'error': 'Could not fetch stock price.'}), 400

    price = round(float(price), 2)
    sector = ps.fetch_stock_sector(ticker) if trade_type == 'buy' else None
    success, error, result = db.execute_trade(
        session['user_id'], ticker, trade_type, shares, price, name, sector
    )

    if not success:
        return jsonify({'success': False, 'error': error}), 400

    response = {
        'success': True,
        'type': trade_type,
        'ticker': ticker,
        'shares': shares,
        'price': price,
        **result
    }

    challenge = ch.get_today_challenge()
    if not db.is_challenge_completed(session['user_id'], challenge['date']):
        if ch.trade_meets_challenge(challenge, trade_type, ticker, shares, sector):
            db.complete_challenge(session['user_id'], challenge['date'])
            response['challenge_completed'] = True
            response['challenge_title'] = challenge['title']

    return jsonify(response)


@app.route('/api/trades')
@login_required
def trades():
    records = db.get_trades(session['user_id'])
    return jsonify([{
        'ticker': t['ticker'],
        'type': t['trade_type'],
        'shares': t['shares'],
        'price': t['price'],
        'total': t['total'],
        'created_at': t['created_at']
    } for t in records])


@app.route('/api/challenge')
@login_required
def daily_challenge():
    challenge = ch.get_today_challenge()
    completed = db.is_challenge_completed(session['user_id'], challenge['date'])
    return jsonify({**challenge, 'completed': completed})


@app.route('/api/alerts', methods=['GET'])
@login_required
def list_alerts():
    alerts = db.get_user_alerts(session['user_id'])
    return jsonify([{
        'id': a['id'],
        'ticker': a['ticker'],
        'condition': a['condition'],
        'target_price': a['target_price'],
        'created_at': a['created_at'],
    } for a in alerts])


@app.route('/api/alerts', methods=['POST'])
@login_required
def create_alert():
    data = request.get_json() or {}
    ticker = (data.get('ticker') or '').upper().strip()
    condition = data.get('condition', '').lower()
    target_price = data.get('target_price')

    if not ticker or condition not in ('below', 'above'):
        return jsonify({'success': False, 'error': 'Invalid alert.'}), 400

    try:
        target_price = round(float(target_price), 2)
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Enter a valid target price.'}), 400

    if target_price <= 0:
        return jsonify({'success': False, 'error': 'Target price must be greater than 0.'}), 400

    alert_id = db.create_alert(session['user_id'], ticker, condition, target_price)
    return jsonify({'success': True, 'id': alert_id})


@app.route('/api/alerts/<int:alert_id>', methods=['DELETE'])
@login_required
def remove_alert(alert_id):
    db.delete_alert(session['user_id'], alert_id)
    return jsonify({'success': True})


@app.route('/api/my/code')
@login_required
def my_friend_code():
    code = db.get_user_friend_code(session['user_id'])
    return jsonify({'code': code})


@app.route('/api/friends/add', methods=['POST'])
@login_required
def add_friend():
    data = request.get_json() or {}
    code = (data.get('code') or '').strip().upper()
    if not code:
        return jsonify({'success': False, 'error': 'No code provided.'})
    target = db.get_user_by_friend_code(code)
    if not target:
        return jsonify({'success': False, 'error': 'No user found with that code.'})
    if target['id'] == session['user_id']:
        return jsonify({'success': False, 'error': "That's your own code!"})
    db.add_friend(session['user_id'], target['id'])
    return jsonify({'success': True, 'username': target['username']})


@app.route('/api/leaderboard/world')
@login_required
def leaderboard_world():
    ranked = ps.get_leaderboard()
    user_id = session['user_id']
    user_rank = next((e for e in ranked if e['user_id'] == user_id), None)

    last_monday = date.today() - timedelta(days=date.today().weekday() + 7)
    prev_ranks = db.get_snapshots_for_date(last_monday.isoformat())
    current_rank = user_rank['rank'] if user_rank else None
    prev_rank = prev_ranks.get(user_id)
    rank_change = (prev_rank - current_rank) if prev_rank and current_rank else None

    return jsonify({
        'leaderboard': ranked,
        'your_rank': current_rank,
        'rank_change': rank_change,
    })


@app.route('/api/leaderboard/friends')
@login_required
def leaderboard_friends():
    user_id = session['user_id']
    friends = db.get_friends(user_id)
    # Include yourself in the friends leaderboard
    me = db.get_user_by_id(user_id)
    all_users = [me] + list(friends)

    unique_tickers = set()
    holdings_map = {}
    for u in all_users:
        h = db.get_holdings(u['id'])
        holdings_map[u['id']] = h
        for holding in h:
            unique_tickers.add(holding['ticker'])

    prices = {}
    for ticker in unique_tickers:
        try:
            prices[ticker] = ps.fetch_current_price(ticker)
        except Exception as e:
            print(f'[leaderboard_friends] price fetch failed for {ticker}: {e}')
            prices[ticker] = None

    ranked = []
    for u in all_users:
        virtual_cash = float(u['virtual_cash'])
        portfolio_value = sum(
            h['shares'] * prices[h['ticker']]
            for h in holdings_map[u['id']]
            if prices.get(h['ticker'])
        )
        total_worth = round(virtual_cash + portfolio_value, 2)
        total_gain_pct = round(((total_worth - 5000) / 5000) * 100, 2)
        ranked.append({
            'user_id': u['id'],
            'username': u['username'],
            'total_worth': total_worth,
            'total_gain_pct': total_gain_pct,
        })

    ranked.sort(key=lambda x: x['total_worth'], reverse=True)
    for i, entry in enumerate(ranked, start=1):
        entry['rank'] = i

    return jsonify(ranked)


# Keep old route as alias so nothing breaks if it's referenced elsewhere
@app.route('/api/leaderboard')
@login_required
def leaderboard():
    return leaderboard_world()


@app.route('/api/ai/explain/<ticker>')
@login_required
@limiter.limit("10 per hour")
def ai_explain(ticker):
    if not GEMINI_API_KEY:
        return jsonify({
            'success': False,
            'error': 'Gemini API key not set. Add GEMINI_API_KEY to a .env file in the project folder.'
        }), 503

    try:
        import yfinance as yf
        stock = yf.Ticker(ticker)
        info = stock.info
        price = info.get('currentPrice') or info.get('regularMarketPrice', 'N/A')
        prev = info.get('previousClose') or info.get('regularMarketPreviousClose', 1)
        name = info.get('longName', ticker)
        change_pct = round(((price - prev) / prev) * 100, 2) if prev and price != 'N/A' else 'N/A'

        prompt = f"""You are a friendly financial tutor for teenagers aged 13-16.
{name} ({ticker}) has moved {change_pct}% today. Price: £{price}.
In 3 short sentences: what the company does, a likely reason for today's move, one tip for beginner investors.
No jargon without explaining it."""

        explanation, error = generate_ai_explanation(prompt)
        if explanation:
            return jsonify({'success': True, 'explanation': explanation})

        if error and ('limit: 0' in error or 'API_KEY_INVALID' in error):
            return jsonify({
                'success': False,
                'error': (
                    'Your Gemini API key has no free quota. '
                    'Open https://aistudio.google.com/apikey, create a new key, '
                    'and make sure billing is enabled on the project (you won\'t be charged within free limits).'
                )
            }), 503

        if error and ('429' in error or 'quota' in error.lower()):
            return jsonify({
                'success': False,
                'error': 'Rate limit reached — wait a minute and try again.'
            }), 429

        return jsonify({
            'success': False,
            'error': f'Could not load explanation: {error or "Unknown error"}'
        }), 500
    except Exception as e:
        error = str(e)
        if 'API_KEY_INVALID' in error or 'expired' in error.lower():
            return jsonify({
                'success': False,
                'error': 'Your Gemini API key is invalid or expired. Get a new one at https://aistudio.google.com/apikey'
            }), 503
        return jsonify({'success': False, 'error': f'Could not load explanation: {error}'}), 500


@app.route('/healthz')
def healthz():
    """Cheap endpoint for Render's health checks — no auth, no DB hit."""
    return {'status': 'ok'}, 200


# Exempt JSON API routes from CSRF — must run after all routes above are
# registered. See csrf_exempt_api() definition near the top of this file.
csrf_exempt_api(app)


if __name__ == '__main__':
    # start_scheduler() already ran at module import time above, so it's not
    # repeated here. debug mode is off unless you explicitly opt in locally
    # with FLASK_DEBUG=1 — never leave this on in production.
    app.run(debug=os.environ.get('FLASK_DEBUG') == '1', port=5002)
