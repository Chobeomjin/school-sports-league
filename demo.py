"""화면 확인용 예시 데이터. 실제 대회 전에는 `python app.py init`으로 지우세요."""
import random

import league

BOYS = ['김민준', '이서준', '박도윤', '최예준', '정시우', '강하준', '조주원', '윤지호',
        '장지후', '임준서', '한건우', '오현우']
GIRLS = ['김서연', '이서윤', '박지우', '최서현', '정하은', '강하윤', '조민서', '윤지유',
         '장윤서', '임채원', '한지민', '오수아']
TEAMS = ['1학년 1반', '1학년 4반', '2학년 2반', '2학년 5반', '2학년 7반', '3학년 1반', '3학년 3반', '3학년 6반']
SURNAMES = '김이박최정강조윤장임한오서신권황안송류홍'
GIVEN = ['민재', '현준', '태윤', '우진', '선우', '연우', '정우', '승현', '지환', '승우', '유찬', '시윤',
         '은찬', '준혁', '도현', '건희', '재원', '민성', '한결', '지훈', '성민', '동현', '태민', '규민']


def _game(rng, p1_wins):
    loser = rng.choice([rng.randint(9, 19)] * 6 + [20, 21])  # 가끔 듀스
    win = 21 if loser <= 19 else loser + 2
    return (win, loser) if p1_wins else (loser, win)


def _badminton_games(rng):
    first = rng.random() < 0.5
    if rng.random() < 0.55:  # 2:0
        return [_game(rng, first), _game(rng, first)]
    return [_game(rng, first), _game(rng, not first), _game(rng, first)]


def _set_times(db, event_id, plan):
    """plan: {(round, is_third): [(일시, 장소), ...]}"""
    for (rnd, third), slots in plan.items():
        rows = db.execute('''SELECT id FROM match WHERE event_id = ? AND round = ? AND is_third_place = ?
                             AND status != 'bye' ORDER BY position''', (event_id, rnd, third)).fetchall()
        for row, (when, venue) in zip(rows, slots):
            league.set_schedule(db, row['id'], when, venue)
    db.commit()


def _play_badminton(db, rng, event_id, rnd, count):
    rows = db.execute('''SELECT id FROM match WHERE event_id = ? AND round = ? AND status = 'scheduled'
                         ORDER BY scheduled_at, position LIMIT ?''', (event_id, rnd, count)).fetchall()
    for row in rows:
        league.save_badminton_result(db, row['id'], _badminton_games(rng))


def _play_futsal(db, rng, event_id, rnd, count, draw_first=False):
    rows = db.execute('''SELECT * FROM match WHERE event_id = ? AND round = ? AND status = 'scheduled'
                         ORDER BY scheduled_at, position LIMIT ?''', (event_id, rnd, count)).fetchall()
    for i, m in enumerate(rows):
        if draw_first and i == 0:
            s1 = s2 = 2
            league.save_futsal_result(db, m['id'], s1, s2, extra_time=True, pk1=4, pk2=3)
        else:
            s1, s2 = rng.randint(0, 5), rng.randint(0, 5)
            if s1 == s2:
                s1 += 1
            league.save_futsal_result(db, m['id'], s1, s2)
        for team, n in ((m['p1_id'], s1), (m['p2_id'], s2)):
            roster = [p['id'] for p in league.list_players(db, team)]
            for minute in sorted(rng.sample(range(1, 41), n)):
                scorer = rng.choice(roster)
                assist = rng.choice([p for p in roster if p != scorer]) if rng.random() < 0.6 else None
                league.add_goal(db, m['id'], team, scorer, assist, minute)
        if rng.random() < 0.7:
            team = rng.choice([m['p1_id'], m['p2_id']])
            league.add_card(db, m['id'], rng.choice(league.list_players(db, team))['id'],
                            'yellow', rng.randint(5, 38))


def load_demo(db):
    rng = random.Random(2026)
    random.seed(2026)

    for event_id, names in ((1, BOYS), (2, GIRLS)):
        league.add_participants(db, event_id, '\n'.join(
            f'{n}, {rng.randint(1, 3)}학년 {rng.randint(1, 8)}반' for n in names))
        ids = [r['id'] for r in db.execute('SELECT id FROM participant WHERE event_id = ? ORDER BY id',
                                           (event_id,))]
        for seed, pid in enumerate(ids[:4], 1):
            db.execute('UPDATE participant SET seed = ? WHERE id = ?', (seed, pid))
        db.commit()
        league.generate_bracket(db, event_id, randomize=True)

    league.add_participants(db, 3, '\n'.join(TEAMS))
    used = set()
    for team in db.execute('SELECT id FROM participant WHERE event_id = 3').fetchall():
        lines = []
        for number in rng.sample(range(1, 30), 8):
            while True:
                name = rng.choice(SURNAMES) + rng.choice(GIVEN)
                if name not in used:
                    used.add(name)
                    break
            lines.append(f'{number} {name}')
        league.add_players(db, team['id'], '\n'.join(lines))
    league.generate_bracket(db, 3, randomize=True, third_place=True)

    gym = ['체육관 A코트', '체육관 B코트']
    _set_times(db, 1, {
        (1, 0): [('2026-11-16T16:30', gym[0]), ('2026-11-16T16:30', gym[1]),
                 ('2026-11-16T17:10', gym[0]), ('2026-11-16T17:10', gym[1])],
        (2, 0): [('2026-11-23T16:30', gym[0]), ('2026-11-23T16:30', gym[1]),
                 ('2026-11-27T16:30', gym[0]), ('2026-11-27T16:30', gym[1])],
        (3, 0): [('2026-12-02T16:30', gym[0]), ('2026-12-02T16:30', gym[1])],
        (4, 0): [('2026-12-04T16:30', gym[0])],
    })
    _set_times(db, 2, {
        (1, 0): [('2026-11-17T16:30', gym[0]), ('2026-11-17T16:30', gym[1]),
                 ('2026-11-17T17:10', gym[0]), ('2026-11-17T17:10', gym[1])],
        (2, 0): [('2026-11-30T16:30', gym[0]), ('2026-11-30T16:30', gym[1]),
                 ('2026-11-30T17:10', gym[0]), ('2026-11-30T17:10', gym[1])],
        (3, 0): [('2026-12-02T17:10', gym[0]), ('2026-12-02T17:10', gym[1])],
        (4, 0): [('2026-12-04T17:10', gym[0])],
    })
    field = '운동장 풋살장'
    _set_times(db, 3, {
        (1, 0): [(f'2026-11-{d}T12:40', field) for d in (17, 18, 19, 20)],
        (2, 0): [('2026-11-24T12:40', field), ('2026-11-26T12:40', field)],
        (3, 1): [('2026-12-01T12:40', field)],
        (3, 0): [('2026-12-03T12:40', field)],
    })

    _play_badminton(db, rng, 1, 1, 4)
    _play_badminton(db, rng, 1, 2, 2)
    _play_badminton(db, rng, 2, 1, 4)
    _play_futsal(db, rng, 3, 1, 4, draw_first=True)
    _play_futsal(db, rng, 3, 2, 1)
