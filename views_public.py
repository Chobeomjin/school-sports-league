"""누구나 보는 화면: 홈, 일정·결과, 종목(대진표·기록), 경기 상세."""
from collections import OrderedDict
from datetime import datetime

from flask import Blueprint, abort, render_template, request

import league
from db import get_db

bp = Blueprint('public', __name__)


@bp.route('/')
def index():
    db = get_db()
    now = datetime.now().strftime('%Y-%m-%dT%H:%M')
    events = []
    for ev in league.list_events(db):
        count = db.execute('SELECT COUNT(*) FROM participant WHERE event_id = ?', (ev['id'],)).fetchone()[0]
        events.append({'ev': ev, 'count': count, 'status': league.event_status(db, ev)})
    upcoming = league.load_matches(
        db, "status = 'scheduled' AND scheduled_at >= ?", (now,), limit=6)
    recent = league.load_matches(
        db, "status = 'completed'", order='scheduled_at IS NULL, scheduled_at DESC, id DESC', limit=6)
    return render_template('index.html', events=events, upcoming=upcoming, recent=recent)


@bp.route('/schedule')
def schedule():
    db = get_db()
    sport = request.args.get('sport', '')
    where, params = "m.status != 'bye'", []
    if sport in league.SPORT_NAMES:
        where += ' AND e.sport = ?'
        params.append(sport)
    ids = [r[0] for r in db.execute(
        f'SELECT m.id FROM match m JOIN event e ON e.id = m.event_id WHERE {where}', params)]
    matches = league.load_matches(db, f"id IN ({','.join('?' * len(ids))})", ids) if ids else []
    days = OrderedDict()
    for m in matches:
        days.setdefault((m['scheduled_at'] or '')[:10], []).append(m)
    today = datetime.now().strftime('%Y-%m-%d')
    return render_template('schedule.html', days=days, sport=sport, today=today)


@bp.route('/event/<int:event_id>')
def event(event_id):
    db = get_db()
    ev = league.get_event(db, event_id)
    if ev is None:
        abort(404)
    tab = request.args.get('tab', 'bracket')
    ctx = {'ev': ev, 'tab': tab, 'status': league.event_status(db, ev)}
    if tab == 'matches':
        ctx['matches'] = [m for m in league.load_matches(db, 'event_id = ?', (event_id,))
                          if m['status'] != 'bye']
    elif tab == 'stats':
        ctx['rows'] = league.standings(db, event_id)
        if ev['sport'] == 'futsal':
            ctx['points'], ctx['cards'] = league.scorers(db, event_id)
    else:
        ctx['tab'] = 'bracket'
        ctx['rounds'], ctx['third'], ctx['champion'] = league.bracket(db, event_id)
    if ev['sport'] == 'badminton':
        ctx['rule_text'] = league.badminton_rule_text(ev)
    return render_template('event.html', **ctx)


@bp.route('/match/<int:match_id>')
def match(match_id):
    db = get_db()
    m = league.get_match(db, match_id)
    if m is None or m['status'] == 'bye':
        abort(404)
    goals, cards = league.match_events(db, match_id) if m['sport'] == 'futsal' else ([], [])
    return render_template('match.html', m=m, goals=goals, cards=cards)
