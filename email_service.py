import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText


def _smtp_configured():
    return bool(os.environ.get('SMTP_HOST') and os.environ.get('SMTP_USER'))


def send_email(to, subject, html_body):
    if not _smtp_configured():
        print(f'\n--- EMAIL (SMTP not configured) ---\nTo: {to}\nSubject: {subject}\n{html_body}\n---\n')
        return True

    msg = MIMEMultipart('alternative')
    msg['Subject'] = subject
    msg['From'] = os.environ.get('SMTP_FROM', os.environ['SMTP_USER'])
    msg['To'] = to
    msg.attach(MIMEText(html_body, 'html'))

    host = os.environ['SMTP_HOST']
    port = int(os.environ.get('SMTP_PORT', 587))
    user = os.environ['SMTP_USER']
    password = os.environ.get('SMTP_PASSWORD', '')

    with smtplib.SMTP(host, port) as server:
        server.starttls()
        if password:
            server.login(user, password)
        server.sendmail(msg['From'], [to], msg.as_string())

    return True


def send_price_alert_email(user, alert, current_price):
    condition = 'dropped below' if alert['condition'] == 'below' else 'risen above'
    subject = f'StockSim alert: {alert["ticker"]} {condition} £{alert["target_price"]:.2f}'
    html = f'''
    <div style="font-family:sans-serif;max-width:480px;margin:0 auto;">
        <h2 style="color:#7c6ffc;">StockSim Price Alert</h2>
        <p>Hi {user["username"]},</p>
        <p><strong>{alert["ticker"]}</strong> has {condition} your target of
        <strong>£{alert["target_price"]:.2f}</strong>.</p>
        <p>Current price: <strong>£{current_price:.2f}</strong></p>
        <p style="color:#888;font-size:13px;">This alert has been marked as triggered.</p>
    </div>
    '''
    return send_email(user['email'], subject, html)


def send_weekly_report_email(user, portfolio, rank, total_users, rank_change):
    if rank_change is None:
        rank_line = f'You are ranked <strong>#{rank}</strong> of {total_users} traders.'
    elif rank_change > 0:
        rank_line = f'You moved up <strong>{rank_change}</strong> place(s) to <strong>#{rank}</strong> of {total_users}.'
    elif rank_change < 0:
        rank_line = f'You moved down <strong>{abs(rank_change)}</strong> place(s) to <strong>#{rank}</strong> of {total_users}.'
    else:
        rank_line = f'You held steady at <strong>#{rank}</strong> of {total_users} traders.'

    gain_color = '#22c55e' if portfolio['total_gain'] >= 0 else '#ef4444'
    sign = '+' if portfolio['total_gain'] >= 0 else ''

    rows = ''
    for h in portfolio['holdings']:
        pl_color = '#22c55e' if h['gain'] >= 0 else '#ef4444'
        pl_sign = '+' if h['gain'] >= 0 else ''
        rows += f'''
        <tr>
            <td style="padding:8px;border-bottom:1px solid #eee;">{h["ticker"]}</td>
            <td style="padding:8px;border-bottom:1px solid #eee;">{h["shares"]}</td>
            <td style="padding:8px;border-bottom:1px solid #eee;">£{h["value"]:.2f}</td>
            <td style="padding:8px;border-bottom:1px solid #eee;color:{pl_color};">{pl_sign}£{h["gain"]:.2f}</td>
        </tr>'''

    holdings_block = rows or '<tr><td colspan="4" style="padding:8px;color:#888;">No holdings yet</td></tr>'

    subject = f'StockSim weekly report — {sign}{portfolio["total_gain_pct"]:.1f}% overall'
    html = f'''
    <div style="font-family:sans-serif;max-width:560px;margin:0 auto;">
        <h2 style="color:#7c6ffc;">Your Weekly Portfolio Report</h2>
        <p>Hi {user["username"]}, here's how you did this week:</p>
        <div style="background:#f5f5f8;border-radius:8px;padding:16px;margin:16px 0;">
            <p style="margin:0 0 8px;">Total worth: <strong>£{portfolio["total_worth"]:.2f}</strong></p>
            <p style="margin:0 0 8px;color:{gain_color};">Overall P/L: <strong>{sign}£{portfolio["total_gain"]:.2f} ({sign}{portfolio["total_gain_pct"]:.1f}%)</strong></p>
            <p style="margin:0;">Cash: £{portfolio["virtual_cash"]:.2f} · Holdings: £{portfolio["portfolio_value"]:.2f}</p>
        </div>
        <p>{rank_line}</p>
        <table style="width:100%;border-collapse:collapse;font-size:14px;margin-top:16px;">
            <thead>
                <tr style="background:#f0f0f5;">
                    <th style="padding:8px;text-align:left;">Stock</th>
                    <th style="padding:8px;text-align:left;">Shares</th>
                    <th style="padding:8px;text-align:left;">Value</th>
                    <th style="padding:8px;text-align:left;">P/L</th>
                </tr>
            </thead>
            <tbody>{holdings_block}</tbody>
        </table>
        <p style="color:#888;font-size:13px;margin-top:24px;">Keep learning — log in to StockSim to trade more.</p>
    </div>
    '''
    return send_email(user['email'], subject, html)
