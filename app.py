from flask import Flask, render_template, request, jsonify, session, redirect
from werkzeug.security import generate_password_hash, check_password_hash
import sqlite3, time, json
from datetime import timedelta

app = Flask(__name__)
app.secret_key = 'zuzu_neon_secret_2026'
app.permanent_session_lifetime = timedelta(days=7)

DB_NAME = 'game.db'
SKIN_MULTIPLIERS = {"🐱": 1, "🐶": 2, "🦩": 5, "🐸": 12, "🦖": 30, "🐰": 75, "🐒": 150}
ADMIN_PASSWORD = '1234'


def get_db():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE,
            password TEXT,
            coins REAL DEFAULT 1000,
            hunger REAL DEFAULT 100,
            energy REAL DEFAULT 100,
            buildings INTEGER DEFAULT 1,
            skin TEXT DEFAULT "🐱",
            inventory TEXT DEFAULT '{"energy_drink": 2, "burger": 2}',
            unlocked_skins TEXT DEFAULT '["🐱"]',
            last_passive_collect REAL
        )''')
        conn.commit()


init_db()


def uid_required(f):
    """Decorator: returns 403 if not logged in."""
    from functools import wraps
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            return jsonify({"error": "unauth"}), 403
        return f(*args, **kwargs)
    return decorated


@app.route('/')
def index():
    if 'user_id' not in session:
        return render_template('login.html')
    return render_template('index.html')


@app.route('/admin')
def admin_page():
    # Admin page is public by design (protected by password at API level)
    return render_template('admin.html')


# ── Auth ──────────────────────────────────────────────────────────────────────

@app.route('/api/register', methods=['POST'])
def register():
    data = request.json
    if not data or not data.get('username') or not data.get('password'):
        return jsonify({"status": "error", "message": "Заполните все поля"}), 400
    h_pass = generate_password_hash(data['password'])
    try:
        with get_db() as conn:
            conn.execute(
                'INSERT INTO users (username, password, last_passive_collect) VALUES (?, ?, ?)',
                (data['username'].strip(), h_pass, time.time())
            )
            conn.commit()
        return jsonify({"status": "ok"})
    except Exception:
        return jsonify({"status": "error", "message": "Логин занят"}), 400


@app.route('/api/login', methods=['POST'])
def login():
    data = request.json
    if not data:
        return jsonify({"status": "error", "message": "Нет данных"}), 400
    with get_db() as conn:
        user = conn.execute(
            'SELECT * FROM users WHERE username = ?', (data.get('username', ''),)
        ).fetchone()
        if user and check_password_hash(user['password'], data.get('password', '')):
            session.permanent = True
            session['user_id'] = user['id']
            return jsonify({"status": "ok"})
    return jsonify({"status": "error", "message": "Неверный логин или пароль"}), 401


@app.route('/api/logout')
def logout():
    session.clear()
    return redirect('/')


# ── Game data ─────────────────────────────────────────────────────────────────

@app.route('/api/get')
@uid_required
def get_data():
    uid = session['user_id']
    now = time.time()
    with get_db() as conn:
        row = conn.execute('SELECT * FROM users WHERE id = ?', (uid,)).fetchone()
        if not row:
            session.clear()
            return jsonify({"error": "user not found"}), 404

        user = dict(row)
        user['inventory'] = json.loads(user['inventory'])
        user['unlocked_skins'] = json.loads(user['unlocked_skins'])

        mult = SKIN_MULTIPLIERS.get(user['skin'], 1)

        # Guard against NULL last_passive_collect (old rows or edge cases)
        last = user['last_passive_collect'] or now
        passed = now - last
        mins = int(passed // 60)

        income_per_min = user['buildings'] * 100 * mult

        if mins > 0:
            offline_money = mins * income_per_min
            user['coins'] += offline_money
            conn.execute(
                'UPDATE users SET coins = ?, last_passive_collect = ? WHERE id = ?',
                (user['coins'], now, uid)
            )
            conn.commit()
        elif last == now:
            # First call — just set the timer
            conn.execute(
                'UPDATE users SET last_passive_collect = ? WHERE id = ?',
                (now, uid)
            )
            conn.commit()

        user['income_per_min'] = income_per_min
        return jsonify(user)


@app.route('/api/save', methods=['POST'])
@uid_required
def save():
    d = request.json
    if not d:
        return jsonify({"error": "no data"}), 400
    with get_db() as conn:
        conn.execute(
            '''UPDATE users SET coins=?, hunger=?, energy=?, buildings=?, skin=?,
               inventory=?, unlocked_skins=?, last_passive_collect=? WHERE id=?''',
            (
                d['coins'], d['hunger'], d['energy'], d['buildings'], d['skin'],
                json.dumps(d['inventory']), json.dumps(d['unlocked_skins']),
                time.time(), session['user_id']
            )
        )
        conn.commit()
    return jsonify({"status": "ok"})


# ── Leaderboard ───────────────────────────────────────────────────────────────

@app.route('/api/leaderboard')
def leaderboard():
    """Top 20 players by coins."""
    with get_db() as conn:
        rows = conn.execute(
            'SELECT username, skin, coins FROM users ORDER BY coins DESC LIMIT 20'
        ).fetchall()
    return jsonify([dict(r) for r in rows])


# ── Admin ─────────────────────────────────────────────────────────────────────

@app.route('/api/admin/master', methods=['POST'])
def admin_master():
    data = request.json
    if not data or data.get('password') != ADMIN_PASSWORD:
        return jsonify({"status": "error", "message": "Неверный пароль"}), 403

    uid = session.get('user_id')
    target_username = data.get('username')

    with get_db() as conn:
        # Allow targeting a specific user by username from the admin panel
        if target_username:
            row = conn.execute(
                'SELECT id FROM users WHERE username = ?', (target_username,)
            ).fetchone()
            if row:
                uid = row['id']

        if not uid:
            return jsonify({"status": "error", "message": "Пользователь не найден"}), 404

        action = data.get('action')
        if action == 'set_coins':
            conn.execute('UPDATE users SET coins = ? WHERE id = ?', (float(data['value']), uid))
        elif action == 'unlock_all':
            all_s = json.dumps(list(SKIN_MULTIPLIERS.keys()))
            conn.execute('UPDATE users SET unlocked_skins = ? WHERE id = ?', (all_s, uid))
        elif action == 'set_stats':
            conn.execute('UPDATE users SET energy=100, hunger=100 WHERE id = ?', (uid,))
        elif action == 'set_buildings':
            conn.execute('UPDATE users SET buildings = ? WHERE id = ?', (int(data['value']), uid))
        else:
            return jsonify({"status": "error", "message": "Неизвестная команда"}), 400

        conn.commit()
    return jsonify({"status": "ok"})


@app.route('/api/admin/users')
def admin_users():
    """List all users (password-gated via query param for simplicity)."""
    if request.args.get('password') != ADMIN_PASSWORD:
        return jsonify({"error": "denied"}), 403
    with get_db() as conn:
        rows = conn.execute(
            'SELECT id, username, skin, coins, buildings, energy, hunger FROM users ORDER BY coins DESC'
        ).fetchall()
    return jsonify([dict(r) for r in rows])


if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000)
