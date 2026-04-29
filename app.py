from flask import Flask, render_template, request, jsonify, session, redirect
from werkzeug.security import generate_password_hash, check_password_hash
import os, time, json, psycopg2
from psycopg2.extras import RealDictCursor
from datetime import timedelta
from functools import wraps

app = Flask(__name__)
app.secret_key = 'zuzu_neon_secret_2026'
app.permanent_session_lifetime = timedelta(days=7)

# Берем ссылку на базу из переменных окружения Render
DATABASE_URL = os.environ.get('DATABASE_URL')

SKIN_MULTIPLIERS = {"🐱": 1, "🐶": 2, "🦩": 5, "🐸": 12, "🦖": 30, "🐰": 75, "🐒": 150}
ADMIN_PASSWORD = '1234' #

def get_db_connection():
    # Подключение к PostgreSQL с использованием RealDictCursor, 
    # чтобы строки из базы работали как словари (как было в SQLite)
    conn = psycopg2.connect(DATABASE_URL, sslmode='require', cursor_factory=RealDictCursor)
    return conn

def init_db():
    conn = get_db_connection()
    with conn.cursor() as cur:
        # В PostgreSQL вместо AUTOINCREMENT используется SERIAL
        cur.execute('''CREATE TABLE IF NOT EXISTS users (
            id SERIAL PRIMARY KEY,
            username TEXT UNIQUE,
            password TEXT,
            coins DOUBLE PRECISION DEFAULT 1000,
            hunger DOUBLE PRECISION DEFAULT 100,
            energy DOUBLE PRECISION DEFAULT 100,
            buildings INTEGER DEFAULT 1,
            skin TEXT DEFAULT '🐱',
            inventory TEXT DEFAULT '{"energy_drink": 2, "burger": 2}',
            unlocked_skins TEXT DEFAULT '["🐱"]',
            last_passive_collect DOUBLE PRECISION
        )''')
        conn.commit()
    conn.close()

# Запускаем создание таблицы при старте
init_db()

def uid_required(f):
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
    return render_template('admin.html')

# ── Auth ──────────────────────────────────────────────────────────────────────

@app.route('/api/register', methods=['POST'])
def register():
    data = request.json
    if not data or not data.get('username') or not data.get('password'):
        return jsonify({"status": "error", "message": "Заполните все поля"}), 400
    
    h_pass = generate_password_hash(data['password'])
    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            # Используем %s вместо ? для PostgreSQL
            cur.execute(
                'INSERT INTO users (username, password, last_passive_collect) VALUES (%s, %s, %s)',
                (data['username'].strip(), h_pass, time.time())
            )
            conn.commit()
        conn.close()
        return jsonify({"status": "ok"})
    except Exception:
        return jsonify({"status": "error", "message": "Логин занят"}), 400

@app.route('/api/login', methods=['POST'])
def login():
    data = request.json
    if not data:
        return jsonify({"status": "error", "message": "Нет данных"}), 400
    
    conn = get_db_connection()
    with conn.cursor() as cur:
        cur.execute('SELECT * FROM users WHERE username = %s', (data.get('username', ''),))
        user = cur.fetchone()
    conn.close()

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
    
    conn = get_db_connection()
    with conn.cursor() as cur:
        cur.execute('SELECT * FROM users WHERE id = %s', (uid,))
        row = cur.fetchone()
        
        if not row:
            conn.close()
            session.clear()
            return jsonify({"error": "user not found"}), 404

        user = dict(row)
        # В PostgreSQL JSON часто хранится как строка, если мы не используем тип JSONB
        user['inventory'] = json.loads(user['inventory']) if isinstance(user['inventory'], str) else user['inventory']
        user['unlocked_skins'] = json.loads(user['unlocked_skins']) if isinstance(user['unlocked_skins'], str) else user['unlocked_skins']

        mult = SKIN_MULTIPLIERS.get(user['skin'], 1)
        last = user['last_passive_collect'] or now
        passed = now - last
        mins = int(passed // 60)
        income_per_min = user['buildings'] * 100 * mult

        if mins > 0:
            offline_money = mins * income_per_min
            user['coins'] += offline_money
            cur.execute(
                'UPDATE users SET coins = %s, last_passive_collect = %s WHERE id = %s',
                (user['coins'], now, uid)
            )
            conn.commit()
        elif last == now:
            cur.execute(
                'UPDATE users SET last_passive_collect = %s WHERE id = %s',
                (now, uid)
            )
            conn.commit()

        user['income_per_min'] = income_per_min
    conn.close()
    return jsonify(user)

@app.route('/api/save', methods=['POST'])
@uid_required
def save():
    d = request.json
    if not d:
        return jsonify({"error": "no data"}), 400
    
    conn = get_db_connection()
    with conn.cursor() as cur:
        cur.execute(
            '''UPDATE users SET coins=%s, hunger=%s, energy=%s, buildings=%s, skin=%s,
               inventory=%s, unlocked_skins=%s, last_passive_collect=%s WHERE id=%s''',
            (
                d['coins'], d['hunger'], d['energy'], d['buildings'], d['skin'],
                json.dumps(d['inventory']), json.dumps(d['unlocked_skins']),
                time.time(), session['user_id']
            )
        )
        conn.commit()
    conn.close()
    return jsonify({"status": "ok"})

# ── Leaderboard ───────────────────────────────────────────────────────────────

@app.route('/api/leaderboard')
def leaderboard():
    conn = get_db_connection()
    with conn.cursor() as cur:
        cur.execute('SELECT username, skin, coins FROM users ORDER BY coins DESC LIMIT 20')
        rows = cur.fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])

# ── Admin ─────────────────────────────────────────────────────────────────────

@app.route('/api/admin/master', methods=['POST'])
def admin_master():
    data = request.json
    if not data or data.get('password') != ADMIN_PASSWORD:
        return jsonify({"status": "error", "message": "Неверный пароль"}), 403

    uid = session.get('user_id')
    target_username = data.get('username')

    conn = get_db_connection()
    with conn.cursor() as cur:
        if target_username:
            cur.execute('SELECT id FROM users WHERE username = %s', (target_username,))
            row = cur.fetchone()
            if row:
                uid = row['id']

        if not uid:
            conn.close()
            return jsonify({"status": "error", "message": "Пользователь не найден"}), 404

        action = data.get('action')
        if action == 'set_coins':
            cur.execute('UPDATE users SET coins = %s WHERE id = %s', (float(data['value']), uid))
        elif action == 'unlock_all':
            all_s = json.dumps(list(SKIN_MULTIPLIERS.keys()))
            cur.execute('UPDATE users SET unlocked_skins = %s WHERE id = %s', (all_s, uid))
        elif action == 'set_stats':
            cur.execute('UPDATE users SET energy=100, hunger=100 WHERE id = %s', (uid,))
        elif action == 'set_buildings':
            cur.execute('UPDATE users SET buildings = %s WHERE id = %s', (int(data['value']), uid))
        else:
            conn.close()
            return jsonify({"status": "error", "message": "Неизвестная команда"}), 400

        conn.commit()
    conn.close()
    return jsonify({"status": "ok"})

@app.route('/api/admin/users')
def admin_users():
    if request.args.get('password') != ADMIN_PASSWORD:
        return jsonify({"error": "denied"}), 403
    
    conn = get_db_connection()
    with conn.cursor() as cur:
        cur.execute(
            'SELECT id, username, skin, coins, buildings, energy, hunger FROM users ORDER BY coins DESC'
        )
        rows = cur.fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])

if __name__ == '__main__':
    # На Render порт берется из переменной окружения
    port = int(os.environ.get("PORT", 5000))
    app.run(host='0.0.0.0', port=port)
