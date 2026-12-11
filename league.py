"""대회 운영 로직: 대진표 생성, 결과 검증·저장, 기록 집계.

화면(Flask 라우트)과 분리해 두었기 때문에 나중에 DB나 화면을 바꿔도
이 파일의 규칙은 그대로 쓸 수 있습니다.
"""
import random
import re
from collections import defaultdict


class LeagueError(Exception):
    """관리자에게 그대로 보여줄 수 있는 입력 오류."""


SPORT_NAMES = {'badminton': '배드민턴', 'futsal': '풋살'}
SPORT_ICONS = {'badminton': '🏸', 'futsal': '⚽'}
FORMAT_NAMES = {'knockout': '토너먼트', 'league': '리그전'}


def is_league(ev):
    return ev['format'] == 'league'


# ───────────────────────── 공통 도우미 ─────────────────────────

def to_int(value, label='값'):
    value = (value or '').strip()
    if value == '':
        return None
    try:
        return int(value)
    except ValueError:
        raise LeagueError(f'{label}에는 숫자를 입력하세요. (입력값: {value})')


def next_pow2(n):
    size = 1
    while size < n:
        size *= 2
    return size


def seed_order(size):
    """표준 시드 배치. 8강이면 [1, 8, 4, 5, 2, 7, 3, 6].
    1번과 2번 시드는 결승에서만 만나고, 상위 시드가 부전승을 받습니다."""
    order = [1]
    while len(order) < size:
        n = len(order) * 2
        order = [x for s in order for x in (s, n + 1 - s)]
    return order


def round_name(total_rounds, rnd):
    matches = 2 ** (total_rounds - rnd)
    if matches == 1:
        return '결승'
    if matches == 2:
        return '준결승'
    return f'{matches * 2}강'


def stage_name(total_rounds, rnd):
    matches = 2 ** (total_rounds - rnd)
    return '결승' if matches == 1 else f'{matches * 2}강'


def total_rounds(db, event_id):
    row = db.execute(
        'SELECT MAX(round) FROM match WHERE event_id = ? AND is_third_place = 0',
        (event_id,)).fetchone()
    return row[0] or 0


# ───────────────────────── 설정 / 종목 ─────────────────────────

def get_settings(db):
    return {r['key']: r['value'] for r in db.execute('SELECT key, value FROM setting')}


def save_settings(db, values):
    for key, value in values.items():
        db.execute('INSERT OR REPLACE INTO setting (key, value) VALUES (?, ?)', (key, value))
    db.commit()


def list_events(db):
    return db.execute('SELECT * FROM event ORDER BY sort_order, id').fetchall()


def get_event(db, event_id):
    return db.execute('SELECT * FROM event WHERE id = ?', (event_id,)).fetchone()


def update_event(db, event_id, name, short_name, points=None, max_points=None, games_to_win=None):
    if not name or not short_name:
        raise LeagueError('종목 이름과 짧은 이름을 모두 입력하세요.')
    ev = get_event(db, event_id)
    if ev['sport'] == 'badminton':
        if points is None or max_points is None or games_to_win is None:
            raise LeagueError('경기 규칙을 모두 입력하세요.')
        if not 5 <= points <= 30:
            raise LeagueError('게임 점수는 5~30점 사이로 정하세요.')
        if max_points < points:
            raise LeagueError('최대 점수는 게임 점수보다 작을 수 없습니다.')
        if games_to_win not in (1, 2, 3):
            raise LeagueError('승리 게임 수가 올바르지 않습니다.')
        if games_to_win != ev['games_to_win'] and db.execute(
                "SELECT 1 FROM match WHERE event_id = ? AND status = 'completed' AND walkover = 0 LIMIT 1",
                (event_id,)).fetchone():
            raise LeagueError('이미 결과가 입력된 경기가 있어 게임 수를 바꿀 수 없습니다.')
    else:
        points, max_points, games_to_win = ev['points_per_game'], ev['max_points'], ev['games_to_win']
    db.execute('''UPDATE event SET name = ?, short_name = ?, points_per_game = ?, max_points = ?,
                  games_to_win = ? WHERE id = ?''',
               (name, short_name, points, max_points, games_to_win, event_id))
    db.commit()


def badminton_rule_text(ev):
    games = {1: '단판', 2: '3게임 2선승', 3: '5게임 3선승'}[ev['games_to_win']]
    p, cap = ev['points_per_game'], ev['max_points']
    if cap > p:
        return f'{games} · {p}점 랠리포인트 · {p - 1}:{p - 1} 이후 2점 차 · 최대 {cap}점'
    return f'{games} · {p}점 랠리포인트 · 듀스 없음'


# ───────────────────────── 참가자 / 선수 ─────────────────────────

def _bracket_exists(db, event_id):
    return db.execute('SELECT 1 FROM match WHERE event_id = ? LIMIT 1', (event_id,)).fetchone() is not None


def add_participants(db, event_id, text):
    """한 줄에 한 명(팀). '이름, 학반' 또는 '이름' 형식."""
    if _bracket_exists(db, event_id):
        raise LeagueError('대진표가 이미 만들어져 있습니다. 참가자를 추가하려면 대진표를 먼저 삭제하세요.')
    added = 0
    for line in (text or '').splitlines():
        line = line.strip()
        if not line:
            continue
        name, _, aff = line.partition(',')
        name = name.strip()
        if not name:
            continue
        db.execute('INSERT INTO participant (event_id, name, affiliation) VALUES (?, ?, ?)',
                   (event_id, name, aff.strip()))
        added += 1
    if not added:
        raise LeagueError('추가할 이름을 입력하세요.')
    db.commit()
    return added


def update_participant(db, pid, name, affiliation, seed):
    p = db.execute('SELECT * FROM participant WHERE id = ?', (pid,)).fetchone()
    if p is None:
        raise LeagueError('참가자를 찾을 수 없습니다.')
    if not name:
        raise LeagueError('이름을 입력하세요.')
    if seed != p['seed'] and _bracket_exists(db, p['event_id']):
        raise LeagueError('대진표가 만들어진 뒤에는 시드를 바꿀 수 없습니다.')
    if seed is not None:
        n = db.execute('SELECT COUNT(*) FROM participant WHERE event_id = ?', (p['event_id'],)).fetchone()[0]
        if not 1 <= seed <= n:
            raise LeagueError(f'시드는 1~{n} 사이로 입력하세요.')
        if db.execute('SELECT 1 FROM participant WHERE event_id = ? AND seed = ? AND id != ?',
                      (p['event_id'], seed, pid)).fetchone():
            raise LeagueError(f'{seed}번 시드는 이미 다른 참가자에게 있습니다.')
    db.execute('UPDATE participant SET name = ?, affiliation = ?, seed = ? WHERE id = ?',
               (name, affiliation, seed, pid))
    db.commit()
    return p['event_id']


def delete_participant(db, pid):
    p = db.execute('SELECT * FROM participant WHERE id = ?', (pid,)).fetchone()
    if p is None:
        raise LeagueError('참가자를 찾을 수 없습니다.')
    if _bracket_exists(db, p['event_id']):
        raise LeagueError('대진표가 만들어진 뒤에는 참가자를 삭제할 수 없습니다. 대진표를 먼저 삭제하세요.')
    db.execute('DELETE FROM participant WHERE id = ?', (pid,))
    db.commit()
    return p['event_id']


def add_players(db, team_id, text):
    """한 줄에 한 명. '7 홍길동' 또는 '홍길동'."""
    added = 0
    for line in (text or '').splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.match(r'^(\d{1,3})[\s.,번]+(.+)$', line)
        number, name = (int(m.group(1)), m.group(2).strip()) if m else (None, line)
        db.execute('INSERT INTO player (participant_id, name, number) VALUES (?, ?, ?)',
                   (team_id, name, number))
        added += 1
    if not added:
        raise LeagueError('추가할 선수 이름을 입력하세요.')
    db.commit()
    return added


def list_players(db, team_id):
    return db.execute('SELECT * FROM player WHERE participant_id = ? ORDER BY number IS NULL, number, id',
                      (team_id,)).fetchall()


# ───────────────────────── 경기 방식 ─────────────────────────

def set_format(db, event_id, fmt):
    if fmt not in FORMAT_NAMES:
        raise LeagueError('경기 방식을 선택하세요.')
    if _bracket_exists(db, event_id):
        raise LeagueError('이미 대진표(일정)가 만들어져 있습니다. 방식을 바꾸려면 먼저 삭제하세요.')
    db.execute('UPDATE event SET format = ? WHERE id = ?', (fmt, event_id))
    db.commit()


def round_robin(ids):
    """리그전 일정(서클 방식). 라운드마다 모든 팀이 한 경기씩 하고, 홀수면 한 팀씩 쉽니다."""
    teams = list(ids)
    if len(teams) % 2:
        teams.append(None)  # 쉬는 팀
    n = len(teams)
    rounds = []
    for r in range(n - 1):
        pairs = []
        for i in range(n // 2):
            a, b = teams[i], teams[n - 1 - i]
            if a is None or b is None:
                continue
            pairs.append((b, a) if i == 0 and r % 2 else (a, b))
        rounds.append(pairs)
        teams = [teams[0], teams[-1]] + teams[1:-1]
    return rounds


def generate_league(db, event_id, legs=1, randomize=True):
    ev = get_event(db, event_id)
    if not is_league(ev):
        raise LeagueError('리그전 방식에서만 리그 일정을 만들 수 있습니다.')
    if legs not in (1, 2):
        raise LeagueError('맞대결 횟수를 선택하세요.')
    if db.execute("SELECT 1 FROM match WHERE event_id = ? AND status = 'completed' LIMIT 1",
                  (event_id,)).fetchone():
        raise LeagueError('결과가 입력된 경기가 있어 일정을 다시 만들 수 없습니다.')
    ids = [r['id'] for r in db.execute('SELECT id FROM participant WHERE event_id = ? ORDER BY id', (event_id,))]
    if len(ids) < 2:
        raise LeagueError('참가자가 2명(팀) 이상이어야 일정을 만들 수 있습니다.')
    if randomize:
        random.shuffle(ids)
    rounds = round_robin(ids)
    if legs == 2:
        rounds += [[(b, a) for a, b in pairs] for pairs in rounds]
    db.execute('DELETE FROM match WHERE event_id = ?', (event_id,))
    count = 0
    for rnd, pairs in enumerate(rounds, 1):
        for pos, (a, b) in enumerate(pairs):
            db.execute('INSERT INTO match (event_id, round, position, p1_id, p2_id) VALUES (?, ?, ?, ?, ?)',
                       (event_id, rnd, pos, a, b))
            count += 1
    db.execute('UPDATE event SET legs = ?, third_place = 0 WHERE id = ?', (legs, event_id))
    db.commit()
    return len(rounds), count


# ───────────────────────── 대진표 ─────────────────────────

def generate_bracket(db, event_id, randomize=True, third_place=False):
    if is_league(get_event(db, event_id)):
        raise LeagueError('리그전 방식에서는 대진표 대신 리그 일정을 만듭니다.')
    if db.execute("SELECT 1 FROM match WHERE event_id = ? AND status = 'completed' LIMIT 1",
                  (event_id,)).fetchone():
        raise LeagueError('결과가 입력된 경기가 있어 대진표를 다시 만들 수 없습니다.')
    parts = db.execute('SELECT * FROM participant WHERE event_id = ? ORDER BY id', (event_id,)).fetchall()
    n = len(parts)
    if n < 2:
        raise LeagueError('참가자가 2명(팀) 이상이어야 대진표를 만들 수 있습니다.')

    seeded = {p['seed']: p['id'] for p in parts if p['seed']}
    unseeded = [p['id'] for p in parts if not p['seed']]
    if randomize:
        random.shuffle(unseeded)
    free_seeds = [s for s in range(1, n + 1) if s not in seeded]
    by_seed = dict(seeded)
    by_seed.update(zip(free_seeds, unseeded))

    size = next_pow2(n)
    rounds = size.bit_length() - 1
    order = seed_order(size)

    db.execute('DELETE FROM match WHERE event_id = ?', (event_id,))
    for rnd in range(1, rounds + 1):
        for pos in range(size // 2 ** rnd):
            db.execute('INSERT INTO match (event_id, round, position) VALUES (?, ?, ?)',
                       (event_id, rnd, pos))
    has_third = bool(third_place and rounds >= 2)
    if has_third:
        db.execute('INSERT INTO match (event_id, round, position, is_third_place) VALUES (?, ?, 0, 1)',
                   (event_id, rounds))
    db.execute('UPDATE event SET third_place = ? WHERE id = ?', (1 if has_third else 0, event_id))

    for pos in range(size // 2):
        a, b = by_seed.get(order[2 * pos]), by_seed.get(order[2 * pos + 1])
        m = db.execute('SELECT * FROM match WHERE event_id = ? AND round = 1 AND position = ? AND is_third_place = 0',
                       (event_id, pos)).fetchone()
        db.execute('UPDATE match SET p1_id = ?, p2_id = ? WHERE id = ?', (a, b, m['id']))
        if a is None or b is None:  # 부전승
            winner = a or b
            db.execute("UPDATE match SET status = 'bye', winner_id = ? WHERE id = ?", (winner, m['id']))
            m = db.execute('SELECT * FROM match WHERE id = ?', (m['id'],)).fetchone()
            _set_downstream(db, m, winner)
    db.commit()
    return size, n


def delete_bracket(db, event_id):
    if db.execute("SELECT 1 FROM match WHERE event_id = ? AND status = 'completed' LIMIT 1",
                  (event_id,)).fetchone():
        raise LeagueError('결과가 입력된 경기가 있어 삭제할 수 없습니다. 결과를 먼저 초기화하세요.')
    db.execute('DELETE FROM match WHERE event_id = ?', (event_id,))
    db.execute('UPDATE event SET third_place = 0 WHERE id = ?', (event_id,))
    db.commit()


def _downstream(db, m):
    """이 경기의 승자(또는 패자)가 들어갈 다음 경기들: [(경기, 칸, 'winner'|'loser')]"""
    if m['is_third_place']:
        return []
    if is_league(get_event(db, m['event_id'])):
        return []  # 리그전은 다음 경기로 올라가는 구조가 없음
    out = []
    total = total_rounds(db, m['event_id'])
    col = 'p1_id' if m['position'] % 2 == 0 else 'p2_id'
    if m['round'] < total:
        nxt = db.execute('''SELECT * FROM match WHERE event_id = ? AND round = ? AND position = ?
                            AND is_third_place = 0''',
                         (m['event_id'], m['round'] + 1, m['position'] // 2)).fetchone()
        out.append((nxt, col, 'winner'))
    if m['round'] == total - 1:
        third = db.execute('SELECT * FROM match WHERE event_id = ? AND is_third_place = 1',
                           (m['event_id'],)).fetchone()
        if third:
            out.append((third, col, 'loser'))
    return out


def _set_downstream(db, m, winner_id):
    loser_id = None
    if winner_id is not None:
        loser_id = m['p2_id'] if winner_id == m['p1_id'] else m['p1_id']
    for nxt, col, role in _downstream(db, m):
        db.execute(f'UPDATE match SET {col} = ? WHERE id = ?',
                   (winner_id if role == 'winner' else loser_id, nxt['id']))


def _check_downstream(db, m, new_winner):
    if m['status'] == 'completed' and new_winner == m['winner_id']:
        return
    for nxt, _, _ in _downstream(db, m):
        if nxt['status'] == 'completed':
            raise LeagueError('다음 경기 결과가 이미 입력되어 있어 이 경기의 승자를 바꿀 수 없습니다. '
                              '다음 경기 결과를 먼저 초기화하세요.')


# ───────────────────────── 경기 조회 ─────────────────────────

DEFAULT_ORDER = 'scheduled_at IS NULL, scheduled_at, event_id, round, is_third_place, position'


def load_matches(db, where='1 = 1', params=(), order=DEFAULT_ORDER, limit=None):
    sql = f'SELECT * FROM match WHERE {where} ORDER BY {order}'
    if limit:
        sql += f' LIMIT {int(limit)}'
    rows = db.execute(sql, params).fetchall()
    if not rows:
        return []
    events = {r['id']: dict(r) for r in db.execute('SELECT * FROM event')}
    parts = {r['id']: dict(r) for r in db.execute('SELECT * FROM participant')}
    totals = {r[0]: r[1] for r in db.execute(
        'SELECT event_id, MAX(round) FROM match WHERE is_third_place = 0 GROUP BY event_id')}
    ids = [r['id'] for r in rows]
    games = defaultdict(list)
    marks = ','.join('?' * len(ids))
    for g in db.execute(f'SELECT * FROM game WHERE match_id IN ({marks}) ORDER BY game_no', ids):
        games[g['match_id']].append(dict(g))

    out = []
    for r in rows:
        m = dict(r)
        m['event'] = events[r['event_id']]
        m['sport'] = m['event']['sport']
        m['p1'] = parts.get(r['p1_id'])
        m['p2'] = parts.get(r['p2_id'])
        total = totals.get(r['event_id'], 0)
        m['total_rounds'] = total
        if m['event']['format'] == 'league':
            m['round_label'] = f"{r['round']}라운드"
        elif r['is_third_place']:
            m['round_label'] = '3·4위전'
        else:
            m['round_label'] = round_name(total, r['round'])
        m['games'] = games.get(r['id'], [])
        m['g1'] = sum(1 for g in m['games'] if g['score1'] > g['score2'])
        m['g2'] = len(m['games']) - m['g1']
        m['ready'] = r['p1_id'] is not None and r['p2_id'] is not None and r['status'] != 'bye'
        if r['winner_id'] is not None and r['winner_id'] == r['p1_id']:
            m['winner_side'] = 1
        elif r['winner_id'] is not None and r['winner_id'] == r['p2_id']:
            m['winner_side'] = 2
        else:
            m['winner_side'] = 0
        out.append(m)
    return out


def get_match(db, match_id):
    ms = load_matches(db, 'id = ?', (match_id,))
    return ms[0] if ms else None


def bracket(db, event_id):
    """대진표 화면용: (라운드 목록, 3·4위전, 우승자)"""
    ms = load_matches(db, 'event_id = ?', (event_id,), order='round, position')
    rounds, third = defaultdict(list), None
    for m in ms:
        if m['is_third_place']:
            third = m
        else:
            rounds[m['round']].append(m)
    if not rounds:
        return [], None, None
    total = max(rounds)
    final = rounds[total][0]
    champion = None
    if final['status'] == 'completed':
        champion = final['p1'] if final['winner_side'] == 1 else final['p2']
    return ([{'name': round_name(total, r), 'matches': rounds[r]} for r in sorted(rounds)],
            third, champion)


def event_status(db, ev):
    if is_league(ev):
        if not _bracket_exists(db, ev['id']):
            return {'text': '리그 일정 준비 중', 'champion': None}
        pending = db.execute("SELECT MIN(round) FROM match WHERE event_id = ? AND status = 'scheduled'",
                             (ev['id'],)).fetchone()[0]
        if pending:
            return {'text': f'{pending}라운드 진행 중', 'champion': None}
        table = league_table(db, ev)
        champion = table[0]['p'] if table and table[0]['label'] == '우승' else None
        return {'text': '리그 종료', 'champion': champion}
    total = total_rounds(db, ev['id'])
    if not total:
        return {'text': '대진표 준비 중', 'champion': None}
    _, _, champion = bracket(db, ev['id'])
    if champion:
        return {'text': '대회 종료', 'champion': champion}
    pending = db.execute('''SELECT MIN(round) FROM match WHERE event_id = ? AND status = 'scheduled'
                            AND is_third_place = 0''', (ev['id'],)).fetchone()[0]
    return {'text': f'{round_name(total, pending)} 진행 중' if pending else '진행 중', 'champion': None}


# ───────────────────────── 결과 입력 규칙 ─────────────────────────

def validate_badminton_game(a, b, points=21, cap=30):
    """한 게임 점수가 규칙상 가능한지 확인. 문제가 있으면 오류 문장, 없으면 None."""
    if a < 0 or b < 0:
        return '점수는 0 이상이어야 합니다.'
    w, l = max(a, b), min(a, b)
    if w == l:
        return '게임은 동점으로 끝날 수 없습니다.'
    if w > cap:
        return f'한 게임은 최대 {cap}점까지입니다.'
    if w < points:
        return f'이긴 쪽 점수가 {points}점이 되어야 게임이 끝납니다.'
    if w == points and l <= points - 2:
        return None
    if w > points and l == w - 2:
        return None
    if w == cap and l == cap - 1:
        return None
    if w == points:
        return f'{points - 1}:{points - 1} 이후에는 2점 차가 나야 게임이 끝납니다.'
    return f'{w}:{l}은 나올 수 없는 점수입니다. 듀스에서는 2점 차가 나는 순간 게임이 끝납니다.'


def decide_badminton(games, points=21, cap=30, to_win=2):
    """게임 점수 목록 [(선수1, 선수2), ...] → 승자 쪽 (1 또는 2)."""
    w1 = w2 = 0
    for i, (a, b) in enumerate(games, 1):
        if to_win in (w1, w2):
            raise LeagueError(f'{i}게임: 이미 승부가 결정된 뒤의 게임입니다.')
        err = validate_badminton_game(a, b, points, cap)
        if err:
            raise LeagueError(f'{i}게임: {err}')
        if a > b:
            w1 += 1
        else:
            w2 += 1
    if to_win not in (w1, w2):
        raise LeagueError(f'아직 승부가 나지 않았습니다. {to_win}게임을 먼저 이긴 쪽이 있어야 합니다.')
    return 1 if w1 == to_win else 2


def decide_futsal(s1, s2, pk1, pk2, allow_draw=False):
    """승자 쪽 (1 또는 2). 리그전(allow_draw)에서 비기면 0."""
    if s1 is None or s2 is None:
        raise LeagueError('양 팀 득점을 모두 입력하세요.')
    if s1 < 0 or s2 < 0:
        raise LeagueError('득점은 0 이상이어야 합니다.')
    if s1 == s2 and allow_draw:
        if pk1 is not None or pk2 is not None:
            raise LeagueError('리그전은 승부차기 없이 무승부로 기록합니다. 승부차기 칸을 비워 두세요.')
        return 0
    if s1 == s2:
        if pk1 is None or pk2 is None:
            raise LeagueError('토너먼트는 무승부가 없습니다. 동점이면 승부차기 점수를 입력하세요.')
        if pk1 < 0 or pk2 < 0 or pk1 == pk2:
            raise LeagueError('승부차기 점수는 0 이상이고 서로 달라야 합니다.')
        return 1 if pk1 > pk2 else 2
    if pk1 is not None or pk2 is not None:
        raise LeagueError('승부가 난 경기에는 승부차기 점수를 비워 두세요.')
    return 1 if s1 > s2 else 2


def _playable(db, match_id):
    m = db.execute('SELECT * FROM match WHERE id = ?', (match_id,)).fetchone()
    if m is None:
        raise LeagueError('경기를 찾을 수 없습니다.')
    if m['status'] == 'bye':
        raise LeagueError('부전승 경기에는 결과를 입력할 수 없습니다.')
    if m['p1_id'] is None or m['p2_id'] is None:
        raise LeagueError('양쪽 참가자가 모두 정해진 뒤에 결과를 입력할 수 있습니다.')
    return m


def _finish(db, m, winner_id, walkover, note, score1=None, score2=None, extra_time=0, pk1=None, pk2=None):
    _check_downstream(db, m, winner_id)
    db.execute('''UPDATE match SET status = 'completed', winner_id = ?, walkover = ?, note = ?,
                  score1 = ?, score2 = ?, extra_time = ?, pk1 = ?, pk2 = ? WHERE id = ?''',
               (winner_id, 1 if walkover else 0, note, score1, score2, 1 if extra_time else 0,
                pk1, pk2, m['id']))
    _set_downstream(db, m, winner_id)


def save_badminton_result(db, match_id, games, walkover_side=None, note=''):
    m = _playable(db, match_id)
    ev = get_event(db, m['event_id'])
    if walkover_side in (1, 2):
        games, side = [], walkover_side
    else:
        side = decide_badminton(games, ev['points_per_game'], ev['max_points'], ev['games_to_win'])
    winner = m['p1_id'] if side == 1 else m['p2_id']
    _finish(db, m, winner, walkover_side in (1, 2), note)
    db.execute('DELETE FROM game WHERE match_id = ?', (match_id,))
    for i, (a, b) in enumerate(games, 1):
        db.execute('INSERT INTO game (match_id, game_no, score1, score2) VALUES (?, ?, ?, ?)',
                   (match_id, i, a, b))
    db.commit()


def save_futsal_result(db, match_id, s1, s2, extra_time=False, pk1=None, pk2=None,
                       walkover_side=None, note=''):
    m = _playable(db, match_id)
    league_mode = is_league(get_event(db, m['event_id']))
    if walkover_side in (1, 2):
        side, s1, s2, extra_time, pk1, pk2 = walkover_side, None, None, False, None, None
    else:
        side = decide_futsal(s1, s2, pk1, pk2, allow_draw=league_mode)
    if league_mode:
        extra_time = False
    winner = {1: m['p1_id'], 2: m['p2_id']}.get(side)  # 무승부면 None
    _finish(db, m, winner, walkover_side in (1, 2), note, s1, s2, extra_time, pk1, pk2)
    db.commit()


def reset_result(db, match_id):
    m = db.execute('SELECT * FROM match WHERE id = ?', (match_id,)).fetchone()
    if m is None or m['status'] != 'completed':
        raise LeagueError('초기화할 결과가 없습니다.')
    for nxt, _, _ in _downstream(db, m):
        if nxt['status'] == 'completed':
            raise LeagueError('다음 경기 결과가 이미 입력되어 있습니다. 다음 경기 결과를 먼저 초기화하세요.')
    for table in ('game', 'goal', 'card'):
        db.execute(f'DELETE FROM {table} WHERE match_id = ?', (match_id,))
    db.execute('''UPDATE match SET status = 'scheduled', winner_id = NULL, walkover = 0, note = '',
                  score1 = NULL, score2 = NULL, extra_time = 0, pk1 = NULL, pk2 = NULL WHERE id = ?''',
               (match_id,))
    _set_downstream(db, m, None)
    db.commit()


def set_schedule(db, match_id, when, venue):
    when = (when or '').strip() or None
    if when and not re.match(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$', when):
        raise LeagueError('날짜와 시간 형식이 올바르지 않습니다.')
    db.execute('UPDATE match SET scheduled_at = ?, venue = ? WHERE id = ?',
               (when, (venue or '').strip(), match_id))


# ───────────────────────── 풋살 득점·카드 ─────────────────────────

def _player(db, player_id):
    p = db.execute('SELECT * FROM player WHERE id = ?', (player_id,)).fetchone()
    if p is None:
        raise LeagueError('선수를 찾을 수 없습니다.')
    return p


def add_goal(db, match_id, team_id, scorer_id=None, assist_id=None, minute=None, own_goal=False):
    m = _playable(db, match_id)
    if team_id not in (m['p1_id'], m['p2_id']):
        raise LeagueError('득점 팀을 선택하세요.')
    other = m['p2_id'] if team_id == m['p1_id'] else m['p1_id']
    if scorer_id:
        scorer = _player(db, scorer_id)
        if own_goal and scorer['participant_id'] != other:
            raise LeagueError('자책골은 상대 팀 선수를 득점자로 선택하세요.')
        if not own_goal and scorer['participant_id'] != team_id:
            raise LeagueError('득점자는 득점 팀 소속이어야 합니다.')
    if assist_id:
        if own_goal:
            raise LeagueError('자책골에는 도움을 기록하지 않습니다.')
        if assist_id == scorer_id:
            raise LeagueError('득점자와 도움 선수가 같습니다.')
        if _player(db, assist_id)['participant_id'] != team_id:
            raise LeagueError('도움 선수는 득점 팀 소속이어야 합니다.')
    if minute is not None and not 0 <= minute <= 60:
        raise LeagueError('시간(분)은 0~60 사이로 입력하세요.')
    db.execute('''INSERT INTO goal (match_id, participant_id, scorer_id, assist_id, minute, own_goal)
                  VALUES (?, ?, ?, ?, ?, ?)''',
               (match_id, team_id, scorer_id, assist_id, minute, 1 if own_goal else 0))
    db.commit()


def add_card(db, match_id, player_id, color, minute=None):
    m = _playable(db, match_id)
    if color not in ('yellow', 'red'):
        raise LeagueError('카드 종류를 선택하세요.')
    if not player_id:
        raise LeagueError('선수를 선택하세요.')
    p = _player(db, player_id)
    if p['participant_id'] not in (m['p1_id'], m['p2_id']):
        raise LeagueError('이 경기에 출전한 팀의 선수가 아닙니다.')
    if minute is not None and not 0 <= minute <= 60:
        raise LeagueError('시간(분)은 0~60 사이로 입력하세요.')
    db.execute('INSERT INTO card (match_id, participant_id, player_id, color, minute) VALUES (?, ?, ?, ?, ?)',
               (match_id, p['participant_id'], player_id, color, minute))
    db.commit()


def match_events(db, match_id):
    goals = db.execute('''
        SELECT g.*, s.name AS scorer_name, s.number AS scorer_number, a.name AS assist_name
        FROM goal g LEFT JOIN player s ON s.id = g.scorer_id LEFT JOIN player a ON a.id = g.assist_id
        WHERE g.match_id = ? ORDER BY g.minute IS NULL, g.minute, g.id''', (match_id,)).fetchall()
    cards = db.execute('''
        SELECT c.*, p.name AS player_name, p.number AS player_number
        FROM card c LEFT JOIN player p ON p.id = c.player_id
        WHERE c.match_id = ? ORDER BY c.minute IS NULL, c.minute, c.id''', (match_id,)).fetchall()
    return goals, cards


# ───────────────────────── 기록 집계 ─────────────────────────

def standings(db, event_id):
    """참가자별 성적. 토너먼트라 승점 대신 '도달 라운드'로 순서를 매기고,
    같은 단계에서는 득실차(풋살: 골, 배드민턴: 게임)로 정렬합니다.
    리그전이면 league_table()의 순위표를 돌려줍니다."""
    ev = get_event(db, event_id)
    if is_league(ev):
        return league_table(db, ev)
    futsal = ev['sport'] == 'futsal'
    total = total_rounds(db, event_id)
    rows = {}
    for p in db.execute('SELECT * FROM participant WHERE event_id = ? ORDER BY id', (event_id,)):
        rows[p['id']] = {'p': dict(p), 'played': 0, 'w': 0, 'd': 0, 'l': 0, 'f': 0, 'a': 0,
                         'gw': 0, 'gl': 0, 'best_round': 0, 'elim_round': None, 'place': None}
    has_third = False
    for m in load_matches(db, 'event_id = ?', (event_id,), order='round, position'):
        if m['is_third_place']:
            has_third = True
        else:
            for pid in (m['p1_id'], m['p2_id']):
                if pid in rows:
                    rows[pid]['best_round'] = max(rows[pid]['best_round'], m['round'])
        if m['status'] != 'completed':
            continue
        a, b = rows.get(m['p1_id']), rows.get(m['p2_id'])
        if a is None or b is None:
            continue
        a['played'] += 1
        b['played'] += 1
        winner, loser = (a, b) if m['winner_side'] == 1 else (b, a)
        if futsal and not m['walkover'] and m['score1'] == m['score2']:
            a['d'] += 1  # 승부차기는 공식 기록상 무승부
            b['d'] += 1
        else:
            winner['w'] += 1
            loser['l'] += 1
        if not m['walkover']:
            if futsal:
                a['f'] += m['score1']; a['a'] += m['score2']
                b['f'] += m['score2']; b['a'] += m['score1']
            else:
                a['gw'] += m['g1']; a['gl'] += m['g2']
                b['gw'] += m['g2']; b['gl'] += m['g1']
                for g in m['games']:
                    a['f'] += g['score1']; a['a'] += g['score2']
                    b['f'] += g['score2']; b['a'] += g['score1']
        if m['is_third_place']:
            winner['place'], loser['place'] = 3, 4
        else:
            loser['elim_round'] = m['round']
            if m['round'] == total:
                winner['place'], loser['place'] = 1, 2

    result = []
    for r in rows.values():
        r['diff'] = r['f'] - r['a']
        r['gdiff'] = r['gw'] - r['gl']
        if r['place'] == 1:
            r['label'] = '우승'
        elif r['place'] == 2:
            r['label'] = '준우승'
        elif r['place'] in (3, 4):
            r['label'] = f"{r['place']}위"
        elif r['elim_round'] is not None:
            if r['elim_round'] == total - 1 and not has_third:
                r['label'] = '공동 3위'
            else:
                r['label'] = stage_name(total, r['elim_round'])
        elif r['best_round']:
            r['label'] = f"{stage_name(total, r['best_round'])} 진출"
        else:
            r['label'] = '-'
        r['alive'] = r['elim_round'] is None and r['best_round'] > 0
        result.append(r)

    def key(r):
        return (r['place'] or 50, -r['best_round'], 0 if r['alive'] else 1,
                -(r['diff'] if futsal else r['gdiff']), -r['diff'], r['p']['name'])

    result.sort(key=key)
    return result


LEAGUE_RULE_TEXT = {
    'futsal': '승점(승 3 · 무 1 · 패 0) → 득실차 → 다득점 → 승자승 순',
    'badminton': '승수 → 게임 득실 → 점수 득실 → 승자승 순',
}


def league_table(db, ev):
    """리그전 순위표. 풋살은 승점, 배드민턴은 승수로 순위를 매깁니다.
    앞 기준이 모두 같은 팀끼리는 그 팀들 사이의 맞대결 성적(승자승)으로 가립니다."""
    futsal = ev['sport'] == 'futsal'
    rows = {}
    for p in db.execute('SELECT * FROM participant WHERE event_id = ? ORDER BY id', (ev['id'],)):
        rows[p['id']] = {'p': dict(p), 'played': 0, 'w': 0, 'd': 0, 'l': 0, 'pts': 0, 'f': 0, 'a': 0,
                         'gw': 0, 'gl': 0, 'h2h': defaultdict(int), 'form': []}
    matches = load_matches(db, 'event_id = ?', (ev['id'],), order='round, position')
    done = 0
    for m in matches:
        if m['status'] != 'completed':
            continue
        done += 1
        a, b = rows.get(m['p1_id']), rows.get(m['p2_id'])
        if a is None or b is None:
            continue
        a['played'] += 1
        b['played'] += 1
        if m['winner_side'] == 0:  # 무승부 (풋살 리그전만)
            a['d'] += 1; b['d'] += 1
            a['pts'] += 1; b['pts'] += 1
            a['h2h'][m['p2_id']] += 1; b['h2h'][m['p1_id']] += 1
            a['form'].append('D'); b['form'].append('D')
        else:
            win, lose = (a, b) if m['winner_side'] == 1 else (b, a)
            win_id, lose_id = (m['p1_id'], m['p2_id']) if m['winner_side'] == 1 else (m['p2_id'], m['p1_id'])
            win['w'] += 1; lose['l'] += 1
            win['pts'] += 3 if futsal else 1
            win['h2h'][lose_id] += 3 if futsal else 1
            win['form'].append('W'); lose['form'].append('L')
        if not m['walkover']:
            if futsal:
                a['f'] += m['score1']; a['a'] += m['score2']
                b['f'] += m['score2']; b['a'] += m['score1']
            else:
                a['gw'] += m['g1']; a['gl'] += m['g2']
                b['gw'] += m['g2']; b['gl'] += m['g1']
                for g in m['games']:
                    a['f'] += g['score1']; a['a'] += g['score2']
                    b['f'] += g['score2']; b['a'] += g['score1']

    for r in rows.values():
        r['diff'] = r['f'] - r['a']
        r['gdiff'] = r['gw'] - r['gl']
        r['form'] = r['form'][-5:]

    def main_key(r):
        if futsal:
            return (-r['pts'], -r['diff'], -r['f'])
        return (-r['w'], -r['gdiff'], -r['diff'])

    ordered = sorted(rows.values(), key=lambda r: (main_key(r), r['p']['name']))
    result, i = [], 0
    while i < len(ordered):  # 앞 기준이 같은 묶음은 승자승으로 다시 정렬
        group = [r for r in ordered[i:] if main_key(r) == main_key(ordered[i])]
        ids = [r['p']['id'] for r in group]
        for r in group:
            r['h2h_pts'] = sum(r['h2h'][o] for o in ids if o != r['p']['id'])
        group.sort(key=lambda r: (-r['h2h_pts'], r['p']['name']))
        result.extend(group)
        i += len(group)

    complete = bool(matches) and done == len(matches)
    for idx, r in enumerate(result):
        prev = result[idx - 1] if idx else None
        same = prev and main_key(prev) == main_key(r) and prev['h2h_pts'] == r['h2h_pts']
        r['rank'] = prev['rank'] if same else idx + 1
    firsts = sum(1 for r in result if r['rank'] == 1)
    for r in result:
        r['label'] = ''
        if complete and r['rank'] == 1:
            r['label'] = '우승' if firsts == 1 else '공동 1위'
        r['alive'] = True
        r['place'] = r['rank'] if complete else None
        del r['h2h']
    return result


def league_progress(db, event_id):
    row = db.execute("SELECT COUNT(*), SUM(status = 'completed') FROM match WHERE event_id = ?",
                     (event_id,)).fetchone()
    return {'total': row[0], 'done': row[1] or 0}


def league_grid(db, ev, order):
    """맞대결 표: cells[(행 팀, 열 팀)] = [{'text', 'res', 'id'}, ...] (행 팀 기준 결과)"""
    cells = defaultdict(list)
    for m in load_matches(db, 'event_id = ?', (ev['id'],), order='round, position'):
        for me, other, side in ((m['p1_id'], m['p2_id'], 1), (m['p2_id'], m['p1_id'], 2)):
            if m['status'] != 'completed':
                cell = {'text': '예정', 'res': '', 'id': m['id'], 'when': m['scheduled_at']}
            else:
                res = 'D' if m['winner_side'] == 0 else ('W' if m['winner_side'] == side else 'L')
                if m['walkover']:
                    text = '기권승' if res == 'W' else '기권패'
                elif ev['sport'] == 'futsal':
                    s = (m['score1'], m['score2']) if side == 1 else (m['score2'], m['score1'])
                    text = f'{s[0]}:{s[1]}'
                else:
                    s = (m['g1'], m['g2']) if side == 1 else (m['g2'], m['g1'])
                    text = f'{s[0]}:{s[1]}'
                cell = {'text': text, 'res': res, 'id': m['id']}
            cells[(me, other)].append(cell)
    return cells


def scorers(db, event_id):
    """풋살 개인 기록: 득점·도움·카드 (결과가 입력된 경기만)."""
    stats = {}

    def row(r):
        return stats.setdefault(r['id'], {'name': r['name'], 'number': r['number'], 'team': r['team'],
                                          'goals': 0, 'assists': 0, 'yellow': 0, 'red': 0})

    base = '''FROM {t} x JOIN player pl ON pl.id = x.{col} JOIN participant pa ON pa.id = pl.participant_id
              JOIN match m ON m.id = x.match_id WHERE m.event_id = ? AND m.status = 'completed' {extra}'''
    for r in db.execute('SELECT pl.id, pl.name, pl.number, pa.name AS team, COUNT(*) AS n '
                        + base.format(t='goal', col='scorer_id', extra='AND x.own_goal = 0')
                        + ' GROUP BY pl.id', (event_id,)):
        row(r)['goals'] = r['n']
    for r in db.execute('SELECT pl.id, pl.name, pl.number, pa.name AS team, COUNT(*) AS n '
                        + base.format(t='goal', col='assist_id', extra='')
                        + ' GROUP BY pl.id', (event_id,)):
        row(r)['assists'] = r['n']
    for r in db.execute('SELECT pl.id, pl.name, pl.number, pa.name AS team, '
                        "SUM(x.color = 'yellow') AS y, SUM(x.color = 'red') AS rd "
                        + base.format(t='card', col='player_id', extra='')
                        + ' GROUP BY pl.id', (event_id,)):
        s = row(r)
        s['yellow'], s['red'] = r['y'], r['rd']

    points = sorted((s for s in stats.values() if s['goals'] or s['assists']),
                    key=lambda s: (-s['goals'], -s['assists'], s['name']))
    cards = sorted((s for s in stats.values() if s['yellow'] or s['red']),
                   key=lambda s: (-s['red'], -s['yellow'], s['name']))
    return points, cards
