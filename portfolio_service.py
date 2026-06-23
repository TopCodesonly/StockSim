import yfinance as yf
import database as db


STARTING_CASH = 5000.0


def fetch_current_price(ticker):
    stock = yf.Ticker(ticker)
    info = stock.info
    hist = stock.history(period='1d')
    price = info.get('currentPrice') or info.get('regularMarketPrice')
    if not price and not hist.empty:
        price = hist['Close'].iloc[-1]
    return round(float(price), 2) if price else None


def fetch_stock_sector(ticker):
    try:
        return yf.Ticker(ticker).info.get('sector')
    except Exception:
        return None


def get_user_portfolio(user_id):
    user = db.get_user_by_id(user_id)
    if not user:
        return None

    holdings = db.get_holdings(user_id)
    items = []
    total_value = 0.0

    for h in holdings:
        try:
            price = fetch_current_price(h['ticker'])
            if price is None:
                continue
            value = round(h['shares'] * price, 2)
            cost = round(h['shares'] * h['avg_cost'], 2)
            gain = round(value - cost, 2)
            gain_pct = round((gain / cost) * 100, 2) if cost else 0
            total_value += value
            items.append({
                'ticker': h['ticker'],
                'name': h['name'] or h['ticker'],
                'shares': h['shares'],
                'avg_cost': h['avg_cost'],
                'price': price,
                'value': value,
                'gain': gain,
                'gain_pct': gain_pct,
            })
        except Exception:
            pass

    virtual_cash = round(user['virtual_cash'], 2)
    portfolio_value = round(total_value, 2)
    total_worth = round(virtual_cash + total_value, 2)
    total_gain = round(total_worth - STARTING_CASH, 2)
    total_gain_pct = round((total_gain / STARTING_CASH) * 100, 2)

    return {
        'user_id': user_id,
        'username': user['username'],
        'email': user['email'],
        'holdings': items,
        'virtual_cash': virtual_cash,
        'portfolio_value': portfolio_value,
        'total_worth': total_worth,
        'total_gain': total_gain,
        'total_gain_pct': total_gain_pct,
    }


def get_leaderboard():
    users = db.get_all_users()
    if not users:
        return []

    # Collect all holdings per user and unique tickers in one pass
    all_holdings = {}
    unique_tickers = set()
    for user in users:
        holdings = db.get_holdings(user['id'])
        all_holdings[user['id']] = holdings
        for h in holdings:
            unique_tickers.add(h['ticker'])

    # Fetch each unique ticker price once instead of once per user per holding
    prices = {}
    for ticker in unique_tickers:
        try:
            prices[ticker] = fetch_current_price(ticker)
        except Exception:
            prices[ticker] = None

    ranked = []
    for user in users:
        virtual_cash = float(user['virtual_cash'])
        portfolio_value = 0.0
        for h in all_holdings.get(user['id'], []):
            price = prices.get(h['ticker'])
            if price:
                portfolio_value += h['shares'] * price
        total_worth = round(virtual_cash + portfolio_value, 2)
        total_gain_pct = round(((total_worth - STARTING_CASH) / STARTING_CASH) * 100, 2)
        ranked.append({
            'user_id': user['id'],
            'username': user['username'],
            'total_worth': total_worth,
            'total_gain_pct': total_gain_pct,
        })

    ranked.sort(key=lambda x: x['total_worth'], reverse=True)
    for i, entry in enumerate(ranked, start=1):
        entry['rank'] = i

    return ranked