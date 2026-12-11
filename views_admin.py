"""관리자 화면: 로그인, 참가자 등록, 대진표 생성, 일정·결과 입력."""
import secrets
from functools import wraps

from flask import (Blueprint, abort, current_app, flash, redirect, render_template,
                   request, session, url_for)

import league
from db import get_db
from league import LeagueError, to_int

bp = Blueprint('admin', __name__, url_prefix='/admin')


@bp.before_request
def require_login():
    if request.endpoint != 'admin.login' and not session.get('admin'):
        return redirect(url_for('admin.login', next=request.path))


def handle_errors(view):
    """LeagueError가 나면 DB 변경을 되돌리고 메시지를 띄운 뒤 이전 화면으로."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        try:
            return view(*args, **kwargs)
        except LeagueError as e:
            get_db().rollback()
            flash(str(e), 'error')
            back = request.form.get('back') or request.referrer or url_for('admin.dashboard')
            return redirect(back)
    return wrapper


def _safe_next(target):
    return target if target and target.startswith('/admin') and not target.startswith('//') else None


# ───────────────────────── 로그인 ─────────────────────────

@bp.route('/login', methods=['GET', 'POST'])
def login():
    configured = bool(current_app.config['ADMIN_PASSWORD'])
    if request.method == 'POST' and configured:
        password = request.form.get('password', '')
        if secrets.compare_digest(password.encode(), current_app.config['ADMIN_PASSWORD'].encode()):
            session.clear()
            session['admin'] = True
            return redirect(_safe_next(request.form.get('next')) or url_for('admin.dashboard'))
        flash('비밀번호가 맞지 않습니다.', 'error')
    return render_template('admin/login.html', configured=configured, next=request.args.get('next', ''))


@bp.route('/logout', methods=['POST'])
def logout():
    session.clear()
    flash('로그아웃했습니다.', 'ok')
    return redirect(url_for('public.index'))


# ───────────────────────── 대시보드 ─────────────────────────

@bp.route('/')
def dashboard():
    db = get_db()
    events = []
    for ev in league.list_events(db):
        r = db.execute('''SELECT
              (SELECT COUNT(*) FROM participant WHERE event_id = :e) AS parts,
              (SELECT COUNT(*) FROM match WHERE event_id = :e AND status != 'bye') AS total,
              (SELECT COUNT(*) FROM match WHERE event_id = :e AND status = 'completed') AS done,
              (SELECT COUNT(*) FROM match WHERE event_id = :e AND status = 'scheduled'
                 AND p1_id IS NOT NULL AND p2_id IS NOT NULL AND scheduled_at IS NULL) AS unscheduled
            ''', {'e': ev['id']}).fetchone()
        events.append({'ev': ev, **dict(r), 'status': league.event_status(db, ev)})
    pending = league.load_matches(
        db, "status = 'scheduled' AND p1_id IS NOT NULL AND p2_id IS NOT NULL")
    from datetime import datetime
    now = datetime.now().strftime('%Y-%m-%dT%H:%M')
    return render_template('admin/dashboard.html', events=events, pending=pending, now=now)


@bp.route('/settings', methods=['POST'])
def settings():
    name = request.form.get('league_name', '').strip()
    season = request.form.get('season', '').strip()
    if not name:
        flash('리그 이름을 입력하세요.', 'error')
    else:
        league.save_settings(get_db(), {'league_name': name, 'season': season})
        flash('리그 정보를 저장했습니다.', 'ok')
    return redirect(url_for('admin.dashboard'))


# ───────────────────────── 종목 관리 ─────────────────────────

def _event_or_404(event_id):
    ev = league.get_event(get_db(), event_id)
    if ev is None:
        abort(404)
    return ev


@bp.route('/event/<int:event_id>')
def event(event_id):
    db = get_db()
    ev = _event_or_404(event_id)
    parts = db.execute('''SELECT p.*, (SELECT COUNT(*) FROM player WHERE participant_id = p.id) AS players
                          FROM participant p WHERE event_id = ?
                          ORDER BY seed IS NULL, seed, id''', (event_id,)).fetchall()
    matches = [m for m in league.load_matches(db, 'event_id = ?', (event_id,),
                                              order='round, is_third_place, position')
               if m['status'] != 'bye']
    n = len(parts)
    size = league.next_pow2(n) if n >= 2 else 0
    league_rounds = (n - 1 if n % 2 == 0 else n) if n >= 2 else 0
    return render_template('admin/event.html', ev=ev, parts=parts, matches=matches,
                           has_bracket=league._bracket_exists(db, event_id),
                           size=size, byes=size - n if size else 0,
                           league_mode=league.is_league(ev), league_rounds=league_rounds,
                           league_games=n * (n - 1) // 2,
                           rule_text=league.badminton_rule_text(ev))


@bp.route('/event/<int:event_id>/settings', methods=['POST'])
@handle_errors
def event_settings(event_id):
    _event_or_404(event_id)
    f = request.form
    league.update_event(get_db(), event_id, f.get('name', '').strip(), f.get('short_name', '').strip(),
                        to_int(f.get('points_per_game'), '게임 점수'),
                        to_int(f.get('max_points'), '최대 점수'),
                        to_int(f.get('games_to_win'), '승리 게임 수'))
    flash('종목 설정을 저장했습니다.', 'ok')
    return redirect(url_for('admin.event', event_id=event_id))


@bp.route('/event/<int:event_id>/participants', methods=['POST'])
@handle_errors
def add_participants(event_id):
    _event_or_404(event_id)
    n = league.add_participants(get_db(), event_id, request.form.get('names'))
    flash(f'{n}개를 추가했습니다.', 'ok')
    return redirect(url_for('admin.event', event_id=event_id))


@bp.route('/participant/<int:pid>/update', methods=['POST'])
@handle_errors
def update_participant(pid):
    f = request.form
    event_id = league.update_participant(get_db(), pid, f.get('name', '').strip(),
                                         f.get('affiliation', '').strip(), to_int(f.get('seed'), '시드'))
    flash('저장했습니다.', 'ok')
    return redirect(url_for('admin.event', event_id=event_id))


@bp.route('/participant/<int:pid>/delete', methods=['POST'])
@handle_errors
def delete_participant(pid):
    event_id = league.delete_participant(get_db(), pid)
    flash('삭제했습니다.', 'ok')
    return redirect(url_for('admin.event', event_id=event_id))


@bp.route('/event/<int:event_id>/format', methods=['POST'])
@handle_errors
def event_format(event_id):
    _event_or_404(event_id)
    fmt = request.form.get('format')
    league.set_format(get_db(), event_id, fmt)
    flash(f'경기 방식을 {league.FORMAT_NAMES[fmt]}(으)로 정했습니다.', 'ok')
    return redirect(url_for('admin.event', event_id=event_id) + '#format')


@bp.route('/event/<int:event_id>/bracket', methods=['POST'])
@handle_errors
def generate_bracket(event_id):
    ev = _event_or_404(event_id)
    if league.is_league(ev):
        rounds, count = league.generate_league(get_db(), event_id, legs=to_int(request.form.get('legs')) or 1,
                                               randomize=bool(request.form.get('randomize')))
        flash(f'리그 일정을 만들었습니다. ({rounds}라운드, 총 {count}경기) 이제 경기별 일시와 장소를 입력하세요.', 'ok')
        return redirect(url_for('admin.event', event_id=event_id) + '#schedule')
    size, n = league.generate_bracket(get_db(), event_id,
                                      randomize=bool(request.form.get('randomize')),
                                      third_place=bool(request.form.get('third_place')))
    msg = f'대진표를 만들었습니다. ({n}명 → {size}강'
    msg += f', 부전승 {size - n}개)' if size > n else ')'
    flash(msg, 'ok')
    return redirect(url_for('admin.event', event_id=event_id))


@bp.route('/event/<int:event_id>/bracket/delete', methods=['POST'])
@handle_errors
def delete_bracket(event_id):
    _event_or_404(event_id)
    league.delete_bracket(get_db(), event_id)
    flash('대진표(일정)를 삭제했습니다.', 'ok')
    return redirect(url_for('admin.event', event_id=event_id))


@bp.route('/event/<int:event_id>/schedule', methods=['POST'])
@handle_errors
def save_schedule(event_id):
    db = get_db()
    _event_or_404(event_id)
    ids = [r['id'] for r in db.execute('SELECT id FROM match WHERE event_id = ?', (event_id,))]
    for mid in ids:
        if f'when_{mid}' in request.form:
            league.set_schedule(db, mid, request.form.get(f'when_{mid}'), request.form.get(f'venue_{mid}'))
    db.commit()
    flash('일정을 저장했습니다.', 'ok')
    return redirect(url_for('admin.event', event_id=event_id) + '#schedule')


# ───────────────────────── 풋살 선수 명단 ─────────────────────────

def _team_or_404(team_id):
    db = get_db()
    team = db.execute('SELECT * FROM participant WHERE id = ?', (team_id,)).fetchone()
    if team is None:
        abort(404)
    return team


@bp.route('/team/<int:team_id>')
def team(team_id):
    team = _team_or_404(team_id)
    ev = league.get_event(get_db(), team['event_id'])
    return render_template('admin/team.html', team=team, ev=ev, players=league.list_players(get_db(), team_id))


@bp.route('/team/<int:team_id>/players', methods=['POST'])
@handle_errors
def add_players(team_id):
    _team_or_404(team_id)
    n = league.add_players(get_db(), team_id, request.form.get('players'))
    flash(f'선수 {n}명을 추가했습니다.', 'ok')
    return redirect(url_for('admin.team', team_id=team_id))


@bp.route('/player/<int:player_id>/delete', methods=['POST'])
def delete_player(player_id):
    db = get_db()
    p = db.execute('SELECT * FROM player WHERE id = ?', (player_id,)).fetchone()
    if p is None:
        abort(404)
    db.execute('DELETE FROM player WHERE id = ?', (player_id,))
    db.commit()
    flash('선수를 삭제했습니다. (이 선수의 득점 기록은 득점자 미상으로 남습니다)', 'ok')
    return redirect(url_for('admin.team', team_id=p['participant_id']))


# ───────────────────────── 경기 결과 입력 ─────────────────────────

def _match_or_404(match_id):
    m = league.get_match(get_db(), match_id)
    if m is None or m['status'] == 'bye':
        abort(404)
    return m


@bp.route('/match/<int:match_id>')
def match(match_id):
    db = get_db()
    m = _match_or_404(match_id)
    ev = league.get_event(db, m['event_id'])
    ctx = {'m': m, 'ev': ev}
    if m['sport'] == 'badminton':
        ctx['max_games'] = ev['games_to_win'] * 2 - 1
        ctx['rule_text'] = league.badminton_rule_text(ev)
    else:
        goals, cards = league.match_events(db, match_id)
        ctx.update(goals=goals, cards=cards,
                   players1=league.list_players(db, m['p1_id']) if m['p1_id'] else [],
                   players2=league.list_players(db, m['p2_id']) if m['p2_id'] else [])
        if m['status'] == 'completed' and not m['walkover']:
            c1 = sum(1 for g in goals if g['participant_id'] == m['p1_id'])
            c2 = sum(1 for g in goals if g['participant_id'] == m['p2_id'])
            if goals and (c1, c2) != (m['score1'], m['score2']):
                ctx['goal_warning'] = (f'득점 기록({c1}:{c2})이 경기 결과({m["score1"]}:{m["score2"]})와 '
                                       '맞지 않습니다.')
    return render_template('admin/match.html', **ctx)


@bp.route('/match/<int:match_id>/schedule', methods=['POST'])
@handle_errors
def match_schedule(match_id):
    _match_or_404(match_id)
    db = get_db()
    league.set_schedule(db, match_id, request.form.get('when'), request.form.get('venue'))
    db.commit()
    flash('일정을 저장했습니다.', 'ok')
    return redirect(url_for('admin.match', match_id=match_id))


@bp.route('/match/<int:match_id>/result', methods=['POST'])
@handle_errors
def match_result(match_id):
    db = get_db()
    m = _match_or_404(match_id)
    f = request.form
    walkover = to_int(f.get('walkover')) or None
    note = f.get('note', '').strip()
    if m['sport'] == 'badminton':
        ev = league.get_event(db, m['event_id'])
        games = []
        for i in range(1, ev['games_to_win'] * 2):
            a, b = to_int(f.get(f'g{i}_1'), f'{i}게임 점수'), to_int(f.get(f'g{i}_2'), f'{i}게임 점수')
            if a is None and b is None:
                continue
            if a is None or b is None:
                raise LeagueError(f'{i}게임 점수를 양쪽 모두 입력하세요.')
            games.append((a, b))
        league.save_badminton_result(db, match_id, games, walkover, note)
    else:
        league.save_futsal_result(db, match_id, to_int(f.get('score1'), '득점'), to_int(f.get('score2'), '득점'),
                                  bool(f.get('extra_time')), to_int(f.get('pk1'), '승부차기'),
                                  to_int(f.get('pk2'), '승부차기'), walkover, note)
    ev = league.get_event(db, m['event_id'])
    flash('결과를 저장했습니다. ' + ('순위표에 반영되었습니다.' if league.is_league(ev)
                                   else '대진표에 승자가 반영되었습니다.'), 'ok')
    return redirect(url_for('admin.match', match_id=match_id))


@bp.route('/match/<int:match_id>/reset', methods=['POST'])
@handle_errors
def match_reset(match_id):
    _match_or_404(match_id)
    league.reset_result(get_db(), match_id)
    flash('결과를 초기화했습니다.', 'ok')
    return redirect(url_for('admin.match', match_id=match_id))


@bp.route('/match/<int:match_id>/goal', methods=['POST'])
@handle_errors
def add_goal(match_id):
    _match_or_404(match_id)
    f = request.form
    league.add_goal(get_db(), match_id, to_int(f.get('team')), to_int(f.get('scorer')),
                    to_int(f.get('assist')), to_int(f.get('minute'), '시간'), bool(f.get('own_goal')))
    flash('득점을 기록했습니다.', 'ok')
    return redirect(url_for('admin.match', match_id=match_id) + '#events')


@bp.route('/match/<int:match_id>/card', methods=['POST'])
@handle_errors
def add_card(match_id):
    _match_or_404(match_id)
    f = request.form
    league.add_card(get_db(), match_id, to_int(f.get('player')), f.get('color'), to_int(f.get('minute'), '시간'))
    flash('카드를 기록했습니다.', 'ok')
    return redirect(url_for('admin.match', match_id=match_id) + '#events')


@bp.route('/<kind>/<int:item_id>/delete-event', methods=['POST'])
def delete_match_event(kind, item_id):
    if kind not in ('goal', 'card'):
        abort(404)
    db = get_db()
    row = db.execute(f'SELECT match_id FROM {kind} WHERE id = ?', (item_id,)).fetchone()
    if row is None:
        abort(404)
    db.execute(f'DELETE FROM {kind} WHERE id = ?', (item_id,))
    db.commit()
    flash('삭제했습니다.', 'ok')
    return redirect(url_for('admin.match', match_id=row['match_id']) + '#events')
