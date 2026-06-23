from datetime import date

TRENDING = {'AAPL', 'TSLA', 'NVDA', 'MSFT', 'GOOGL'}

CHALLENGES = [
    {
        'type': 'buy_sector',
        'sector': 'Technology',
        'title': 'Tech investor',
        'description': 'Buy a stock in the Technology sector today.',
    },
    {
        'type': 'buy_sector',
        'sector': 'Consumer Cyclical',
        'title': 'Consumer pick',
        'description': 'Buy a stock in the Consumer Cyclical sector today.',
    },
    {
        'type': 'buy_shares',
        'min_shares': 3,
        'title': 'Bulk buyer',
        'description': 'Buy at least 3 shares of any stock in one trade.',
    },
    {
        'type': 'any_trade',
        'title': 'Market day',
        'description': 'Complete any buy or sell trade today.',
    },
    {
        'type': 'buy_trending',
        'title': 'Trend follower',
        'description': 'Buy a trending stock: AAPL, TSLA, NVDA, MSFT, or GOOGL.',
    },
    {
        'type': 'sell',
        'title': 'Take profit',
        'description': 'Sell at least 1 share of a stock you own.',
    },
    {
        'type': 'buy_sector',
        'sector': 'Healthcare',
        'title': 'Health check',
        'description': 'Buy a stock in the Healthcare sector today.',
    },
]


def get_today_challenge():
    today = date.today()
    challenge = CHALLENGES[today.toordinal() % len(CHALLENGES)]
    return {
        'date': today.isoformat(),
        **challenge,
    }


def trade_meets_challenge(challenge, trade_type, ticker, shares, sector):
    ctype = challenge['type']

    if ctype == 'any_trade':
        return True

    if ctype == 'sell':
        return trade_type == 'sell'

    if trade_type != 'buy':
        return False

    if ctype == 'buy_shares':
        return shares >= challenge.get('min_shares', 1)

    if ctype == 'buy_trending':
        return ticker.upper() in TRENDING

    if ctype == 'buy_sector':
        target = challenge.get('sector', '')
        if not sector or not target:
            return False
        return target.lower() in sector.lower()

    return False
