from datetime import date, timedelta
from apscheduler.schedulers.background import BackgroundScheduler
import database as db
import portfolio_service as ps
from email_service import send_price_alert_email, send_weekly_report_email

scheduler = BackgroundScheduler()


def check_price_alerts():
    alerts = db.get_active_alerts()
    if not alerts:
        return

    prices = {}
    for alert in alerts:
        ticker = alert['ticker']
        if ticker not in prices:
            try:
                prices[ticker] = ps.fetch_current_price(ticker)
            except Exception:
                prices[ticker] = None

        price = prices[ticker]
        if price is None:
            continue

        triggered = (
            (alert['condition'] == 'below' and price <= alert['target_price']) or
            (alert['condition'] == 'above' and price >= alert['target_price'])
        )

        if triggered:
            user = db.get_user_by_id(alert['user_id'])
            if user:
                try:
                    send_price_alert_email(user, alert, price)
                except Exception as e:
                    print(f'Alert email failed for {user["email"]}: {e}')
            db.mark_alert_triggered(alert['id'])


def send_weekly_reports():
    today = date.today()
    if today.weekday() != 0:
        return

    if db.was_report_sent_today(today.isoformat()):
        return

    leaderboard = ps.get_leaderboard()
    total_users = len(leaderboard)
    rank_map = {entry['user_id']: entry['rank'] for entry in leaderboard}

    last_monday = today - timedelta(days=7)
    previous_ranks = db.get_snapshots_for_date(last_monday.isoformat())

    for entry in leaderboard:
        user = db.get_user_by_id(entry['user_id'])
        if not user:
            continue

        portfolio = ps.get_user_portfolio(entry['user_id'])
        if not portfolio:
            continue

        rank = entry['rank']
        prev_rank = previous_ranks.get(entry['user_id'])
        rank_change = (prev_rank - rank) if prev_rank else None

        try:
            send_weekly_report_email(user, portfolio, rank, total_users, rank_change)
        except Exception as e:
            print(f'Weekly report failed for {user["email"]}: {e}')

        db.save_portfolio_snapshot(entry['user_id'], portfolio['total_worth'], rank, today.isoformat())

    db.mark_report_sent(today.isoformat())


def start_scheduler():
    if scheduler.running:
        return scheduler

    scheduler.add_job(check_price_alerts, 'interval', minutes=15, id='price_alerts')
    scheduler.add_job(send_weekly_reports, 'cron', day_of_week='mon', hour=8, minute=0, id='weekly_reports')
    scheduler.start()
    return scheduler
