#!/usr/bin/env python3
"""元气打卡 —— 完整版：三习惯 + 健康分 + 连续天数 + 周报 + 用户账户 + PWA + 提醒。"""
import os
import sys
import sqlite3
import datetime
import hashlib
import secrets
from pathlib import Path
from functools import wraps

IS_FROZEN = getattr(sys, "frozen", False)

if IS_FROZEN:
    # 打包后：模板/静态资源在 PyInstaller 解压目录，数据库写入用户可写目录
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    DATA_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "元气打卡"
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    DB_PATH = DATA_DIR / "app.db"
    _template_dir = str(BUNDLE_DIR / "templates")
    _static_dir = str(BUNDLE_DIR / "static")
else:
    BUNDLE_DIR = Path(__file__).parent
    DB_PATH = BUNDLE_DIR / "app.db"
    _template_dir = "templates"
    _static_dir = "static"
    sys.path.insert(0, str(Path(__file__).parent.parent / "vendor"))

from flask import Flask, request, redirect, url_for, render_template, session, flash  # noqa: E402
import ai_report  # noqa: E402

app = Flask(__name__, template_folder=_template_dir, static_folder=_static_dir)
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-key-change-me")

# 版本号（语义化版本 v主.次.修订）
APP_VERSION = "1.2.0"
app.jinja_env.globals["APP_VERSION"] = APP_VERSION

DEFAULT_WATER_GOAL = 8
BREAKFAST_SCORE = 40
WATER_SCORE = 30
SNACK_SCORE = 30
# 杯子类型 → 每天目标杯数（按每日推荐约 2000ml 换算）
CUP_TO_GOAL = {"mug": 8, "thermos": 6, "bottle": 4}


# --------------------------------------------------------------------------
# 数据库
# --------------------------------------------------------------------------

def get_db():
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    return db


def init_db():
    db = get_db()
    db.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE,
            password_hash TEXT,
            created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS profile (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            identity TEXT,
            breakfast_habit TEXT,
            schedule TEXT,
            health TEXT,
            water_goal INTEGER DEFAULT 8,
            created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS checkins (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            date TEXT,
            meal_type TEXT,
            detail TEXT,
            created_at TEXT
        );
    """)
    # 兼容旧表：补 user_id / water_goal 列
    for tbl in ("profile", "checkins"):
        cols = [r[1] for r in db.execute(f"PRAGMA table_info({tbl})")]
        if "user_id" not in cols:
            db.execute(f"ALTER TABLE {tbl} ADD COLUMN user_id INTEGER")
    cols = [r[1] for r in db.execute("PRAGMA table_info(profile)")]
    if "water_goal" not in cols:
        db.execute("ALTER TABLE profile ADD COLUMN water_goal INTEGER DEFAULT 8")
    db.commit()
    db.close()


# --------------------------------------------------------------------------
# 用户账户
# --------------------------------------------------------------------------

def hash_password(pw, salt=None):
    """每个用户随机盐 + sha256，存储格式为 salt:digest。"""
    if salt is None:
        salt = secrets.token_hex(16)
    digest = hashlib.sha256((salt + pw).encode()).hexdigest()
    return f"{salt}:{digest}"


def verify_password(pw, stored):
    salt = stored.partition(":")[0]
    return hash_password(pw, salt) == stored


def current_user_id():
    return session.get("user_id")


def find_user(username):
    db = get_db()
    row = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    db.close()
    return row


def create_user(username, pw):
    db = get_db()
    db.execute(
        "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
        (username, hash_password(pw), datetime.datetime.now().isoformat()),
    )
    db.commit()
    db.close()


def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return wrapper


# --------------------------------------------------------------------------
# 画像
# --------------------------------------------------------------------------

def get_profile(uid):
    db = get_db()
    row = db.execute(
        "SELECT * FROM profile WHERE user_id=? ORDER BY id DESC LIMIT 1", (uid,),
    ).fetchone()
    db.close()
    return row


def save_profile(uid, identity, breakfast_habit, schedule, health, water_goal):
    db = get_db()
    existing = db.execute(
        "SELECT id FROM profile WHERE user_id=? ORDER BY id DESC LIMIT 1", (uid,),
    ).fetchone()
    if existing:
        db.execute(
            "UPDATE profile SET identity=?, breakfast_habit=?, schedule=?, health=?, "
            "water_goal=?, created_at=? WHERE user_id=?",
            (identity, breakfast_habit, schedule, health, water_goal,
             datetime.datetime.now().isoformat(), uid),
        )
    else:
        db.execute(
            "INSERT INTO profile (user_id, identity, breakfast_habit, schedule, health, water_goal, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (uid, identity, breakfast_habit, schedule, health, water_goal,
             datetime.datetime.now().isoformat()),
        )
    db.commit()
    db.close()


# --------------------------------------------------------------------------
# 打卡
# --------------------------------------------------------------------------

def get_checkin(uid, date, meal_type):
    db = get_db()
    row = db.execute(
        "SELECT * FROM checkins WHERE user_id=? AND date=? AND meal_type=? ORDER BY id DESC LIMIT 1",
        (uid, date, meal_type),
    ).fetchone()
    db.close()
    return row


def count_checkin(uid, date, meal_type):
    db = get_db()
    n = db.execute(
        "SELECT COUNT(*) FROM checkins WHERE user_id=? AND date=? AND meal_type=?",
        (uid, date, meal_type),
    ).fetchone()[0]
    db.close()
    return n


def save_checkin(uid, date, meal_type, detail):
    db = get_db()
    db.execute(
        "INSERT INTO checkins (user_id, date, meal_type, detail, created_at) VALUES (?, ?, ?, ?, ?)",
        (uid, date, meal_type, detail, datetime.datetime.now().isoformat()),
    )
    db.commit()
    db.close()


# --------------------------------------------------------------------------
# 早餐库（自研规则引擎，AI 后续接入）
# --------------------------------------------------------------------------

BREAKFAST_DB = [
    {"name": "包子/馄饨", "emoji": "🥟", "reason": "碳水+蛋白，扛饿", "tags": ["正常"]},
    {"name": "面包/烘焙", "emoji": "🍞", "reason": "碳水为主，快捷", "tags": ["正常", "控糖控脂"]},
    {"name": "粥/稀饭", "emoji": "🥣", "reason": "清淡好消化", "tags": ["胃敏感", "腹泻"]},
    {"name": "蛋/奶/豆浆", "emoji": "🥚", "reason": "优质蛋白", "tags": ["控糖控脂", "正常"]},
    {"name": "水果/燕麦", "emoji": "🍎", "reason": "膳食纤维，助消化", "tags": ["便秘", "控糖控脂"]},
    {"name": "油条/煎饼", "emoji": "🥞", "reason": "碳水+脂肪，偶尔吃", "tags": ["正常"]},
    {"name": "面条/粉", "emoji": "🍜", "reason": "碳水，热乎", "tags": ["正常", "胃敏感"]},
]


def recommend_breakfast(health_tags):
    """返回全部早餐类别，适合画像的排前面并标记 recommended（供多选）。"""
    health_tags = set(health_tags or [])
    matched = [b for b in BREAKFAST_DB if set(b["tags"]) & health_tags]
    rest = [b for b in BREAKFAST_DB if b not in matched]
    result = []
    for b in matched:
        result.append({**b, "recommended": True})
    for b in rest:
        result.append({**b, "recommended": False})
    return result


# --------------------------------------------------------------------------
# 健康分 / 连续天数 / 提醒 / 周报
# --------------------------------------------------------------------------

def day_score_simple(breakfast, water, snack, goal):
    score = 0
    if breakfast and breakfast["detail"] != "今天不吃了":
        score += BREAKFAST_SCORE
    if water >= goal:
        score += WATER_SCORE
    # 夜宵：只有明确记录「克制成功」才加分，未记录不加分（未记录 ≠ 成功）
    if snack and snack["detail"] == "克制成功":
        score += SNACK_SCORE
    return score


def day_score(uid, db, date, goal):
    breakfast = db.execute(
        "SELECT * FROM checkins WHERE user_id=? AND date=? AND meal_type='breakfast' ORDER BY id DESC LIMIT 1",
        (uid, date),
    ).fetchone()
    water = db.execute(
        "SELECT COUNT(*) FROM checkins WHERE user_id=? AND date=? AND meal_type='water'",
        (uid, date),
    ).fetchone()[0]
    snack = db.execute(
        "SELECT * FROM checkins WHERE user_id=? AND date=? AND meal_type='snack' ORDER BY id DESC LIMIT 1",
        (uid, date),
    ).fetchone()
    return day_score_simple(breakfast, water, snack, goal)


def calc_streak(uid):
    db = get_db()
    profile = get_profile(uid)
    goal = profile["water_goal"] if profile else DEFAULT_WATER_GOAL
    streak = 0
    today = datetime.date.today()
    # 今天已满格从今天数；今天未满格（还没打完卡）从昨天数，避免早上打开显示「连续 0 天」
    start = 0 if day_score(uid, db, today.isoformat(), goal) >= 100 else 1
    for i in range(start, 365):
        d = (today - datetime.timedelta(days=i)).isoformat()
        if day_score(uid, db, d, goal) >= 100:
            streak += 1
        else:
            break
    db.close()
    return streak


def today_summary(uid):
    today = datetime.date.today().isoformat()
    profile = get_profile(uid)
    goal = profile["water_goal"] if profile else DEFAULT_WATER_GOAL
    db = get_db()
    breakfast = db.execute(
        "SELECT * FROM checkins WHERE user_id=? AND date=? AND meal_type='breakfast' ORDER BY id DESC LIMIT 1",
        (uid, today),
    ).fetchone()
    water = db.execute(
        "SELECT COUNT(*) FROM checkins WHERE user_id=? AND date=? AND meal_type='water'",
        (uid, today),
    ).fetchone()[0]
    snack = db.execute(
        "SELECT * FROM checkins WHERE user_id=? AND date=? AND meal_type='snack' ORDER BY id DESC LIMIT 1",
        (uid, today),
    ).fetchone()
    db.close()
    score = day_score_simple(breakfast, water, snack, goal)
    return {
        "breakfast": breakfast,
        "water": water,
        "water_goal": goal,
        "water_done": water >= goal,
        "snack": snack,
        "score": score,
        "streak": calc_streak(uid),
    }


def reminders(profile, hour=None):
    schedule = profile["schedule"] if profile else "normal"
    # 早起 6-8 / 轻松 8-10 / 晚起 10-12
    breakfast_hours = {"early": (6, 9), "normal": (8, 11), "late": (10, 13)}
    bh = breakfast_hours.get(schedule, (8, 11))
    if hour is None:
        hour = datetime.datetime.now().hour
    out = []
    if bh[0] <= hour < bh[1]:
        out.append("🥣 现在是早餐时间，记得吃早餐")
    if 22 <= hour or hour < 1:
        out.append("🌙 夜深了，今晚别吃夜宵啦")
    return out


def weekly_report(uid):
    db = get_db()
    today = datetime.date.today()
    profile = get_profile(uid)
    goal = profile["water_goal"] if profile else DEFAULT_WATER_GOAL
    breakfast_days = water_days = snack_count = total_score = 0
    for i in range(7):
        d = (today - datetime.timedelta(days=i)).isoformat()
        breakfast = db.execute(
            "SELECT * FROM checkins WHERE user_id=? AND date=? AND meal_type='breakfast' ORDER BY id DESC LIMIT 1",
            (uid, d),
        ).fetchone()
        water = db.execute(
            "SELECT COUNT(*) FROM checkins WHERE user_id=? AND date=? AND meal_type='water'",
            (uid, d),
        ).fetchone()[0]
        snack = db.execute(
            "SELECT * FROM checkins WHERE user_id=? AND date=? AND meal_type='snack' ORDER BY id DESC LIMIT 1",
            (uid, d),
        ).fetchone()
        if breakfast and breakfast["detail"] != "今天不吃了":
            breakfast_days += 1
        if water >= goal:
            water_days += 1
        if snack and snack["detail"] != "克制成功":
            snack_count += 1
        total_score += day_score_simple(breakfast, water, snack, goal)
    db.close()
    return {
        "breakfast_days": breakfast_days,
        "water_days": water_days,
        "snack_count": snack_count,
        "avg_score": total_score // 7,
        "streak": calc_streak(uid),
    }


# --------------------------------------------------------------------------
# 路由
# --------------------------------------------------------------------------

@app.route("/register", methods=["GET", "POST"])
def register():
    error = None
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        pw = request.form.get("password", "")
        if not username or not pw:
            error = "用户名和密码不能为空"
        elif find_user(username):
            error = "用户名已存在，换一个吧"
        else:
            create_user(username, pw)
            session["user_id"] = find_user(username)["id"]
            return redirect(url_for("onboarding"))
    return render_template("register.html", error=error)


@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        pw = request.form.get("password", "")
        user = find_user(username)
        if user and verify_password(pw, user["password_hash"]):
            session["user_id"] = user["id"]
            return redirect(url_for("index"))
        error = "用户名或密码错误"
    return render_template("login.html", error=error)


@app.route("/logout")
def logout():
    session.pop("user_id", None)
    return redirect(url_for("login"))


@app.route("/")
@login_required
def index():
    uid = current_user_id()
    profile = get_profile(uid)
    if not profile:
        return redirect(url_for("onboarding"))
    summary = today_summary(uid)
    health_tags = (profile["health"] or "").split(",")
    recommended = recommend_breakfast(health_tags)
    remind = reminders(profile)
    db = get_db()
    user = db.execute("SELECT username FROM users WHERE id=?", (uid,)).fetchone()
    db.close()
    return render_template("index.html", profile=profile, summary=summary,
                           recommended=recommended, remind=remind,
                           username=user["username"] if user else "")


@app.route("/onboarding", methods=["GET", "POST"])
@login_required
def onboarding():
    if request.method == "POST":
        health = ",".join(request.form.getlist("health"))
        cup_type = request.form.get("cup_type", "thermos")
        water_goal = CUP_TO_GOAL.get(cup_type, DEFAULT_WATER_GOAL)
        save_profile(
            current_user_id(),
            request.form.get("identity", ""),
            request.form.get("breakfast_habit", ""),
            request.form.get("schedule", ""),
            health,
            water_goal,
        )
        return redirect(url_for("index"))
    return render_template("onboarding.html")


@app.route("/breakfast", methods=["POST"])
@login_required
def breakfast():
    choices = request.form.getlist("choice")
    action = request.form.get("action", "eat")
    today = datetime.date.today().isoformat()
    if action == "skip":
        detail = "今天不吃了"
    else:
        detail = "、".join(choices) if choices else "已吃早餐"
    save_checkin(current_user_id(), today, "breakfast", detail)
    flash("🥣 早餐已记录，健康分 +40！" if action != "skip" else "没关系，明天继续 💪")
    return redirect(url_for("index"))


@app.route("/breakfast_undo", methods=["POST"])
@login_required
def breakfast_undo():
    """撤销今天的早餐记录，重新选择。"""
    db = get_db()
    today = datetime.date.today().isoformat()
    db.execute(
        "DELETE FROM checkins WHERE user_id=? AND date=? AND meal_type='breakfast'",
        (current_user_id(), today),
    )
    db.commit()
    db.close()
    return redirect(url_for("index"))


@app.route("/water", methods=["POST"])
@login_required
def water():
    uid = current_user_id()
    today = datetime.date.today().isoformat()
    save_checkin(uid, today, "water", "一杯水")
    water_count = count_checkin(uid, today, "water")
    profile = get_profile(uid)
    goal = profile["water_goal"] if profile else DEFAULT_WATER_GOAL
    if water_count >= goal:
        flash(f"💧 已达标！今日喝水 {water_count}/{goal} 杯 🎉")
    else:
        flash(f"💧 喝了一杯，今日 {water_count}/{goal}")
    return redirect(url_for("index"))


@app.route("/water_undo", methods=["POST"])
@login_required
def water_undo():
    """误点纠正：删除今天最近一条喝水记录。"""
    db = get_db()
    today = datetime.date.today().isoformat()
    row = db.execute(
        "SELECT id FROM checkins WHERE user_id=? AND date=? AND meal_type='water' "
        "ORDER BY id DESC LIMIT 1", (current_user_id(), today),
    ).fetchone()
    if row:
        db.execute("DELETE FROM checkins WHERE id=?", (row["id"],))
        db.commit()
    db.close()
    return redirect(url_for("index"))


@app.route("/snack", methods=["POST"])
@login_required
def snack():
    detail = request.form.get("detail", "吃了夜宵")
    save_checkin(current_user_id(), datetime.date.today().isoformat(), "snack", detail)
    flash("🌙 已记录夜宵，早点休息哦")
    return redirect(url_for("index"))


@app.route("/snack_skip", methods=["POST"])
@login_required
def snack_skip():
    """明确记录「今晚没吃夜宵」，克制成功 +30。"""
    save_checkin(current_user_id(), datetime.date.today().isoformat(), "snack", "克制成功")
    flash("🌙 克制成功！继续保持")
    return redirect(url_for("index"))


@app.route("/snack_undo", methods=["POST"])
@login_required
def snack_undo():
    """误点纠正：删除今天的夜宵记录，回到默认克制成功。"""
    db = get_db()
    today = datetime.date.today().isoformat()
    db.execute(
        "DELETE FROM checkins WHERE user_id=? AND date=? AND meal_type='snack'",
        (current_user_id(), today),
    )
    db.commit()
    db.close()
    return redirect(url_for("index"))


@app.route("/report")
@login_required
def report():
    profile = get_profile(current_user_id())
    if not profile:
        return redirect(url_for("onboarding"))
    data = weekly_report(current_user_id())
    ai_text = ai_report.analyze_weekly(data, profile, current_user_id())
    return render_template("report.html", data=data, ai_text=ai_text)


@app.route("/manifest.json")
def manifest():
    return app.send_static_file("manifest.json")


@app.route("/sw.js")
def service_worker():
    resp = app.send_static_file("sw.js")
    resp.headers["Content-Type"] = "application/javascript"
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.route("/reset")
@login_required
def reset():
    db = get_db()
    db.execute("DELETE FROM profile WHERE user_id=?", (current_user_id(),))
    db.execute("DELETE FROM checkins WHERE user_id=?", (current_user_id(),))
    db.commit()
    db.close()
    return redirect(url_for("index"))


init_db()

if __name__ == "__main__":
    if IS_FROZEN:
        import threading
        import webbrowser
        threading.Timer(1.5, lambda: webbrowser.open("http://127.0.0.1:5001")).start()
    app.run(host="0.0.0.0", port=5001, debug=False)
