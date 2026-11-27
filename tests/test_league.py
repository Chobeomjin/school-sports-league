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


if __name__ == '__main__':
    unittest.main()
