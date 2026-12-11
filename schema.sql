-- 고등학교 스포츠리그 DB 구조 (SQLite)
-- 순위·성적·득실차는 저장하지 않고 경기 결과에서 매번 계산합니다.

DROP TABLE IF EXISTS card;
DROP TABLE IF EXISTS goal;
DROP TABLE IF EXISTS game;
DROP TABLE IF EXISTS match;
DROP TABLE IF EXISTS player;
DROP TABLE IF EXISTS participant;
DROP TABLE IF EXISTS event;
DROP TABLE IF EXISTS setting;

CREATE TABLE setting (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

-- 종목(카테고리): 배드민턴 남자 단식 / 여자 단식 / 풋살
CREATE TABLE event (
  id              INTEGER PRIMARY KEY,
  sport           TEXT NOT NULL CHECK (sport IN ('badminton', 'futsal')),
  name            TEXT NOT NULL,
  short_name      TEXT NOT NULL,
  sort_order      INTEGER NOT NULL DEFAULT 0,
  format          TEXT NOT NULL DEFAULT 'knockout'
                  CHECK (format IN ('knockout', 'league')),  -- 토너먼트 / 리그전
  legs            INTEGER NOT NULL DEFAULT 1,   -- 리그전: 각 팀과 몇 번씩 만나는지
  third_place     INTEGER NOT NULL DEFAULT 0,   -- 3·4위전 여부
  -- 배드민턴 경기 규칙 (풋살은 사용 안 함)
  points_per_game INTEGER NOT NULL DEFAULT 21,  -- 한 게임 목표 점수
  max_points      INTEGER NOT NULL DEFAULT 30,  -- 듀스 최대 점수
  games_to_win    INTEGER NOT NULL DEFAULT 2    -- 2 = 3게임 2선승
);

-- 참가자: 배드민턴은 선수 1명, 풋살은 팀 1개
CREATE TABLE participant (
  id          INTEGER PRIMARY KEY,
  event_id    INTEGER NOT NULL REFERENCES event(id) ON DELETE CASCADE,
  name        TEXT NOT NULL,
  affiliation TEXT NOT NULL DEFAULT '',  -- 학반 등 (예: 2학년 3반)
  seed        INTEGER                    -- 시드 번호 (없으면 추첨)
);

-- 풋살 팀 선수 명단
CREATE TABLE player (
  id             INTEGER PRIMARY KEY,
  participant_id INTEGER NOT NULL REFERENCES participant(id) ON DELETE CASCADE,
  name           TEXT NOT NULL,
  number         INTEGER
);

-- 경기. 토너먼트는 round 1이 첫 라운드이고 가장 큰 round가 결승.
-- 리그전은 round가 '몇 라운드(경기일차)'를 뜻함.
CREATE TABLE match (
  id             INTEGER PRIMARY KEY,
  event_id       INTEGER NOT NULL REFERENCES event(id) ON DELETE CASCADE,
  round          INTEGER NOT NULL,
  position       INTEGER NOT NULL,          -- 라운드 안에서의 순서 (0부터)
  is_third_place INTEGER NOT NULL DEFAULT 0,
  p1_id          INTEGER REFERENCES participant(id) ON DELETE SET NULL,
  p2_id          INTEGER REFERENCES participant(id) ON DELETE SET NULL,
  scheduled_at   TEXT,                       -- 'YYYY-MM-DDTHH:MM'
  venue          TEXT NOT NULL DEFAULT '',
  status         TEXT NOT NULL DEFAULT 'scheduled'
                 CHECK (status IN ('scheduled', 'completed', 'bye')),
  winner_id      INTEGER REFERENCES participant(id) ON DELETE SET NULL,
  walkover       INTEGER NOT NULL DEFAULT 0, -- 기권승
  score1         INTEGER,                    -- 풋살: 정규+연장 득점
  score2         INTEGER,
  extra_time     INTEGER NOT NULL DEFAULT 0,
  pk1            INTEGER,                    -- 풋살: 승부차기
  pk2            INTEGER,
  note           TEXT NOT NULL DEFAULT '',
  UNIQUE (event_id, round, position, is_third_place)
);

-- 배드민턴 게임별 점수
CREATE TABLE game (
  id       INTEGER PRIMARY KEY,
  match_id INTEGER NOT NULL REFERENCES match(id) ON DELETE CASCADE,
  game_no  INTEGER NOT NULL,
  score1   INTEGER NOT NULL,
  score2   INTEGER NOT NULL,
  UNIQUE (match_id, game_no)
);

-- 풋살 득점 기록
CREATE TABLE goal (
  id             INTEGER PRIMARY KEY,
  match_id       INTEGER NOT NULL REFERENCES match(id) ON DELETE CASCADE,
  participant_id INTEGER NOT NULL REFERENCES participant(id) ON DELETE CASCADE, -- 득점이 인정된 팀
  scorer_id      INTEGER REFERENCES player(id) ON DELETE SET NULL,
  assist_id      INTEGER REFERENCES player(id) ON DELETE SET NULL,
  minute         INTEGER,
  own_goal       INTEGER NOT NULL DEFAULT 0
);

-- 풋살 경고·퇴장
CREATE TABLE card (
  id             INTEGER PRIMARY KEY,
  match_id       INTEGER NOT NULL REFERENCES match(id) ON DELETE CASCADE,
  participant_id INTEGER NOT NULL REFERENCES participant(id) ON DELETE CASCADE,
  player_id      INTEGER REFERENCES player(id) ON DELETE SET NULL,
  color          TEXT NOT NULL CHECK (color IN ('yellow', 'red')),
  minute         INTEGER
);

CREATE INDEX idx_match_event ON match(event_id);
CREATE INDEX idx_match_time ON match(scheduled_at);
CREATE INDEX idx_participant_event ON participant(event_id);

INSERT INTO setting (key, value) VALUES
  ('league_name', 'OO고등학교 스포츠리그'),
  ('season', '2026');

INSERT INTO event (id, sport, name, short_name, sort_order) VALUES
  (1, 'badminton', '배드민턴 남자 단식', '남자 단식', 1),
  (2, 'badminton', '배드민턴 여자 단식', '여자 단식', 2),
  (3, 'futsal',    '풋살',               '풋살',      3);
