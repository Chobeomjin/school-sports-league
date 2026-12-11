"""실행: .venv\\Scripts\\python.exe -m unittest discover tests"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ['DATABASE'] = os.path.join(tempfile.mkdtemp(), 'test.db')
os.environ.setdefault('SECRET_KEY', 'test')

import league  # noqa: E402
from app import app  # noqa: E402
from db import get_db, init_db  # noqa: E402
from league import LeagueError  # noqa: E402


class RuleTests(unittest.TestCase):
    def test_badminton_game_scores(self):
        ok = [(21, 0), (21, 19), (22, 20), (29, 27), (30, 28), (30, 29), (19, 21)]
        bad = [(21, 20), (20, 18), (25, 20), (31, 29), (30, 27), (21, 21), (-1, 21)]
        for a, b in ok:
            self.assertIsNone(league.validate_badminton_game(a, b), (a, b))
        for a, b in bad:
            self.assertIsNotNone(league.validate_badminton_game(a, b), (a, b))

    def test_badminton_match(self):
        self.assertEqual(league.decide_badminton([(21, 10), (21, 15)]), 1)
        self.assertEqual(league.decide_badminton([(21, 10), (15, 21), (19, 21)]), 2)
        with self.assertRaises(LeagueError):
            league.decide_badminton([(21, 10)])                      # 승부 미결정
        with self.assertRaises(LeagueError):
            league.decide_badminton([(21, 10), (21, 15), (21, 3)])   # 불필요한 3게임
        self.assertEqual(league.decide_badminton([(25, 20)], points=25, cap=25, to_win=1), 1)

    def test_futsal(self):
        self.assertEqual(league.decide_futsal(3, 1, None, None), 1)
        self.assertEqual(league.decide_futsal(2, 2, 3, 4), 2)
        with self.assertRaises(LeagueError):
            league.decide_futsal(2, 2, None, None)
        with self.assertRaises(LeagueError):
            league.decide_futsal(3, 1, 4, 3)

    def test_seed_order(self):
        self.assertEqual(league.seed_order(8), [1, 8, 4, 5, 2, 7, 3, 6])


class TournamentTests(unittest.TestCase):
    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        init_db()
        self.db = get_db()

    def tearDown(self):
        self.ctx.pop()

    def _matches(self, event_id, rnd, third=0):
        return self.db.execute('SELECT * FROM match WHERE event_id = ? AND round = ? AND is_third_place = ? '
                               'ORDER BY position', (event_id, rnd, third)).fetchall()

    def test_twelve_players_get_four_byes(self):
        league.add_participants(self.db, 1, '\n'.join(f'선수{i}' for i in range(1, 13)))
        for seed, pid in enumerate(range(1, 5), 1):
            league.update_participant(self.db, pid, f'선수{pid}', '', seed)
        league.generate_bracket(self.db, 1)
        r1 = self._matches(1, 1)
        self.assertEqual(len(r1), 8)
        byes = [m for m in r1 if m['status'] == 'bye']
        self.assertEqual(sorted(m['winner_id'] for m in byes), [1, 2, 3, 4])   # 시드 1~4가 부전승
        r2 = self._matches(1, 2)
        placed = {m['p1_id'] for m in r2} | {m['p2_id'] for m in r2}
        self.assertTrue({1, 2, 3, 4} <= placed)
        self.assertEqual(league.round_name(4, 1), '16강')

    def test_winner_advances_and_locks(self):
        league.add_participants(self.db, 3, '\n'.join(f'팀{i}' for i in range(1, 9)))
        league.generate_bracket(self.db, 3, third_place=True)
        qf = self._matches(3, 1)
        for m in qf:
            league.save_futsal_result(self.db, m['id'], 2, 1)
        sf = self._matches(3, 2)
        self.assertEqual(sf[0]['p1_id'], qf[0]['p1_id'])
        self.assertEqual(sf[0]['p2_id'], qf[1]['p1_id'])
        league.save_futsal_result(self.db, sf[0]['id'], 1, 1, pk1=3, pk2=5)
        third = self._matches(3, 3, third=1)[0]
        final = self._matches(3, 3)[0]
        self.assertEqual(final['p1_id'], sf[0]['p2_id'])
        self.assertEqual(third['p1_id'], sf[0]['p1_id'])
        # 다음 경기가 끝났으면 앞 경기 승자를 바꿀 수 없음
        with self.assertRaises(LeagueError):
            league.save_futsal_result(self.db, qf[0]['id'], 0, 1)
        # 같은 승자로 점수만 고치는 건 가능
        league.save_futsal_result(self.db, qf[0]['id'], 3, 1)
        # 초기화하면 다음 경기 칸이 비워짐
        league.reset_result(self.db, sf[0]['id'])
        final = self._matches(3, 3)[0]
        self.assertIsNone(final['p1_id'])

    def test_standings(self):
        league.add_participants(self.db, 3, '\n'.join(f'팀{i}' for i in range(1, 5)))
        league.generate_bracket(self.db, 3, randomize=False)
        sf = self._matches(3, 1)
        league.save_futsal_result(self.db, sf[0]['id'], 3, 0)
        league.save_futsal_result(self.db, sf[1]['id'], 1, 1, pk1=4, pk2=2)
        final = self._matches(3, 2)[0]
        league.save_futsal_result(self.db, final['id'], 2, 1)
        rows = league.standings(self.db, 3)
        self.assertEqual([r['label'] for r in rows], ['우승', '준우승', '공동 3위', '공동 3위'])
        champ = rows[0]
        self.assertEqual((champ['w'], champ['f'], champ['a'], champ['diff']), (2, 5, 1, 4))
        pk_winner = rows[1]
        self.assertEqual((pk_winner['w'], pk_winner['d'], pk_winner['l']), (0, 1, 1))


class LeagueFormatTests(unittest.TestCase):
    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        init_db()
        self.db = get_db()

    def tearDown(self):
        self.ctx.pop()

    def _setup(self, n, legs=1):
        league.add_participants(self.db, 3, '\n'.join(f'팀{i}' for i in range(1, n + 1)))
        league.set_format(self.db, 3, 'league')
        return league.generate_league(self.db, 3, legs=legs, randomize=False)

    def _pairs(self):
        rows = self.db.execute('SELECT round, p1_id, p2_id FROM match WHERE event_id = 3').fetchall()
        return rows

    def test_four_teams_round_robin(self):
        self.assertEqual(self._setup(4), (3, 6))
        rows = self._pairs()
        self.assertEqual(len({frozenset((r['p1_id'], r['p2_id'])) for r in rows}), 6)  # 모든 조합 1번씩
        for rnd in (1, 2, 3):  # 라운드마다 모든 팀이 정확히 한 경기
            teams = [t for r in rows if r['round'] == rnd for t in (r['p1_id'], r['p2_id'])]
            self.assertEqual(sorted(teams), [1, 2, 3, 4])

    def test_odd_teams_and_double(self):
        self.assertEqual(self._setup(5), (5, 10))
        league.delete_bracket(self.db, 3)
        self.assertEqual(league.generate_league(self.db, 3, legs=2, randomize=False), (10, 20))

    def test_format_locked_after_schedule(self):
        self._setup(4)
        with self.assertRaises(LeagueError):
            league.set_format(self.db, 3, 'knockout')
        with self.assertRaises(LeagueError):
            league.generate_bracket(self.db, 3)

    def test_draw_and_table(self):
        self._setup(4)
        ms = {frozenset((r['p1_id'], r['p2_id'])): r['id']
              for r in self.db.execute('SELECT id, p1_id, p2_id FROM match WHERE event_id = 3')}

        def play(a, b, sa, sb):
            mid = ms[frozenset((a, b))]
            m = self.db.execute('SELECT p1_id FROM match WHERE id = ?', (mid,)).fetchone()
            s1, s2 = (sa, sb) if m['p1_id'] == a else (sb, sa)
            league.save_futsal_result(self.db, mid, s1, s2)

        with self.assertRaises(LeagueError):  # 리그전에 승부차기는 없음
            league.save_futsal_result(self.db, ms[frozenset((1, 2))], 1, 1, pk1=3, pk2=2)
        play(1, 2, 1, 1)   # 무승부
        play(3, 4, 2, 0)
        play(1, 3, 3, 0)
        play(2, 4, 2, 1)
        play(1, 4, 0, 1)
        play(2, 3, 1, 0)
        # 팀1: 무·승·패 4점 득4 실2 / 팀2: 무·승·승 7점 / 팀3: 승·패·패 3점 / 팀4: 패·패·승 3점
        table = league.standings(self.db, 3)
        self.assertEqual([r['p']['name'] for r in table][:2], ['팀2', '팀1'])
        self.assertEqual((table[0]['pts'], table[0]['w'], table[0]['d']), (7, 2, 1))
        self.assertEqual(table[0]['label'], '우승')
        # 팀3(득2 실4, -2)과 팀4(득2 실4, -2): 승점·득실·다득점 같음 → 승자승(팀3이 2:0 승)
        self.assertEqual([r['p']['name'] for r in table][2:], ['팀3', '팀4'])
        self.assertEqual([r['rank'] for r in table], [1, 2, 3, 4])
        self.assertEqual(league.event_status(self.db, league.get_event(self.db, 3))['champion']['name'], '팀2')


if __name__ == '__main__':
    unittest.main()
