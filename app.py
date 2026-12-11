"""고등학교 스포츠리그 웹사이트.

실행:      python app.py
빈 DB:     python app.py init   (모든 데이터 삭제 후 기본 종목 3개만 남김)
예시 데이터: python app.py demo   (모든 데이터 삭제 후 예시 선수·팀·결과 생성)
"""
import os
import secrets
import sys
from datetime import datetime

from dotenv import load_dotenv
from flask import Flask, abort, request, session

import db as dbmod
import league

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, '.env'))

WEEKDAYS = '월화수목금토일'


def _parse(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, '%Y-%m-%dT%H:%M')
    except ValueError:
        return None


def create_app():
    app = Flask(__name__)
    secret = os.environ.get('SECRET_KEY')
    if not secret:
        print('※ .env에 SECRET_KEY가 없어 임시 키를 씁니다. 서버를 다시 켜면 관리자 로그인이 풀립니다.')
        secret = secrets.token_hex(32)
    app.config.update(
        SECRET_KEY=secret,
        DATABASE=os.environ.get('DATABASE') or os.path.join(BASE_DIR, 'instance', 'league.db'),
        ADMIN_PASSWORD=os.environ.get('ADMIN_PASSWORD', ''),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE='Lax',
    )
    os.makedirs(os.path.dirname(app.config['DATABASE']), exist_ok=True)
    dbmod.init_app(app)

    from views_admin import bp as admin_bp
    from views_public import bp as public_bp
    app.register_blueprint(public_bp)
    app.register_blueprint(admin_bp)

    # ── CSRF 방어: 모든 POST 폼에 숨은 토큰을 넣고 확인 ──
    def csrf_token():
        if '_csrf' not in session:
            session['_csrf'] = secrets.token_hex(16)
        return session['_csrf']

    @app.before_request
    def csrf_protect():
        if request.method == 'POST':
            token = session.get('_csrf', '')
            if not token or not secrets.compare_digest(token, request.form.get('_csrf', '')):
                abort(400, '보안 토큰이 맞지 않습니다. 페이지를 새로고침한 뒤 다시 시도하세요.')

    # 디자인 파일이 바뀌면 주소 끝 숫자가 바뀌어, 브라우저가 예전 파일을 쓰지 않고 새로 받습니다.
    asset_version = int(os.path.getmtime(os.path.join(BASE_DIR, 'static', 'style.css')))

    @app.context_processor
    def inject_globals():
        db = dbmod.get_db()
        return {
            'settings': league.get_settings(db),
            'nav_events': league.list_events(db),
            'csrf_token': csrf_token,
            'SPORT_NAMES': league.SPORT_NAMES,
            'SPORT_ICONS': league.SPORT_ICONS,
            'is_admin': session.get('admin', False),
            'asset_version': asset_version,
        }

    @app.errorhandler(404)
    def not_found(e):
        from flask import render_template
        return render_template('error.html', title='페이지를 찾을 수 없습니다',
                               message='주소가 바뀌었거나 삭제된 페이지입니다.'), 404

    @app.errorhandler(400)
    def bad_request(e):
        from flask import render_template
        return render_template('error.html', title='요청을 처리할 수 없습니다',
                               message=getattr(e, 'description', '')), 400

    # ── 날짜 표시 필터 ──
    @app.template_filter('kdate')
    def kdate(value):
        d = _parse(value)
        return f'{d.month}월 {d.day}일 ({WEEKDAYS[d.weekday()]})' if d else ''

    @app.template_filter('ktime')
    def ktime(value):
        d = _parse(value)
        return d.strftime('%H:%M') if d else ''

    @app.template_filter('kmd')
    def kmd(value):
        d = _parse(value)
        return f'{d.month}.{d.day}({WEEKDAYS[d.weekday()]})' if d else ''

    @app.template_filter('kshort')
    def kshort(value):
        d = _parse(value)
        return f'{d.month}.{d.day}({WEEKDAYS[d.weekday()]}) {d:%H:%M}' if d else '일정 미정'

    return app


app = create_app()

if __name__ == '__main__':
    command = sys.argv[1] if len(sys.argv) > 1 else 'run'
    with app.app_context():
        exists = os.path.exists(app.config['DATABASE'])
        if command == 'init':
            dbmod.init_db()
            print('빈 DB를 만들었습니다. (기본 종목 3개)')
            sys.exit(0)
        if command == 'demo':
            import demo
            dbmod.init_db()
            demo.load_demo(dbmod.get_db())
            print('예시 데이터를 넣었습니다.')
            sys.exit(0)
        if not exists:
            dbmod.init_db()
            print('DB가 없어 새로 만들었습니다.')
    if not app.config['ADMIN_PASSWORD']:
        print('※ .env에 ADMIN_PASSWORD가 없어 관리자 로그인을 할 수 없습니다.')
    app.run(host='127.0.0.1', port=int(os.environ.get('PORT', 5000)),
            debug=os.environ.get('FLASK_DEBUG') == '1')
