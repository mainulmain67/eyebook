from flask import Flask, request, redirect, url_for, session, render_template_string, jsonify, flash, send_from_directory
from werkzeug.security import generate_password_hash, check_password_hash
import sqlite3
import psycopg2
from psycopg2.extras import RealDictCursor
import secrets
import string
import os
import html
from functools import wraps
import cloudinary
import cloudinary.uploader

cloudinary.config(
    cloud_name=os.environ.get("CLOUDINARY_CLOUD_NAME"),
    api_key=os.environ.get("CLOUDINARY_API_KEY"),
    api_secret=os.environ.get("CLOUDINARY_API_SECRET"),
    secure=True
)

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-to-a-long-random-secret-before-public-hosting")
DB_NAME = "eyebook.db"
DATABASE_URL = os.environ.get("DATABASE_URL")
UPLOAD_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "eyebook_uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024
ALLOWED_EXTS = {"jpg", "jpeg", "png", "webp"}


class PGConnectionWrapper:
    def __init__(self, dsn):
        self.conn = psycopg2.connect(dsn, cursor_factory=RealDictCursor)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type:
            self.conn.rollback()
        else:
            self.conn.commit()
        self.conn.close()

    def execute(self, sql, params=()):
        pg_sql = sql.replace("?", "%s")
        pg_sql = pg_sql.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
        pg_sql = pg_sql.replace(
            "PRAGMA table_info(users)",
            "SELECT column_name AS name FROM information_schema.columns WHERE table_name='users'"
        )
        if "INSERT OR IGNORE INTO friendships" in pg_sql:
            pg_sql = pg_sql.replace("INSERT OR IGNORE INTO friendships", "INSERT INTO friendships")
            pg_sql += " ON CONFLICT DO NOTHING"
        cur = self.conn.cursor()
        cur.execute(pg_sql, params)
        return cur

    def commit(self):
        self.conn.commit()

    def close(self):
        self.conn.close()


def db():
    if DATABASE_URL:
        return PGConnectionWrapper(DATABASE_URL)
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn


def setup():
    with db() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            profile_pic TEXT
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            room_code TEXT NOT NULL,
            username TEXT NOT NULL,
            body TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS direct_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sender_id INTEGER NOT NULL,
            receiver_id INTEGER NOT NULL,
            body TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(sender_id) REFERENCES users(id),
            FOREIGN KEY(receiver_id) REFERENCES users(id)
        )""")
        cols = [r["name"] for r in con.execute("PRAGMA table_info(users)").fetchall()]
        if "profile_pic" not in cols:
            con.execute("ALTER TABLE users ADD COLUMN profile_pic TEXT")
        con.execute("""CREATE TABLE IF NOT EXISTS friend_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sender_id INTEGER NOT NULL,
            receiver_id INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(sender_id, receiver_id)
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS friendships (
            user1_id INTEGER NOT NULL,
            user2_id INTEGER NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(user1_id, user2_id)
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            caption TEXT DEFAULT '',
            image_file TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(user_id) REFERENCES users(id)
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS post_likes (
            post_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(post_id, user_id),
            FOREIGN KEY(post_id) REFERENCES posts(id),
            FOREIGN KEY(user_id) REFERENCES users(id)
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS post_comments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            post_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            body TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(post_id) REFERENCES posts(id),
            FOREIGN KEY(user_id) REFERENCES users(id)
        )""")
        con.execute("CREATE INDEX IF NOT EXISTS dm_pair_idx ON direct_messages(sender_id, receiver_id, id)")


def save_uploaded_image(file_obj):
    if not file_obj or not file_obj.filename:
        return None
    ext = file_obj.filename.rsplit(".", 1)[-1].lower() if "." in file_obj.filename else ""
    if ext not in ALLOWED_EXTS:
        return False
    res = cloudinary.uploader.upload(file_obj, folder="eyebook")
    return res["secure_url"]


PAGE = """
<!doctype html>
<html lang="bn">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Eyebook</title>
<style>
*{box-sizing:border-box} body{margin:0;background:#f1f4f9;color:#172033;font-family:Arial,sans-serif}
header{background:#182747;color:white;padding:18px 20px;font-size:25px;font-weight:bold}
header small{font-size:12px;color:#cbd5e1;font-weight:normal}
nav{background:white;padding:10px 14px;display:flex;gap:14px;overflow-x:auto;box-shadow:0 2px 8px #1720330d;white-space:nowrap}
nav a{text-decoration:none;font-weight:bold;color:#3157a4}
main{max-width:650px;margin:24px auto;padding:0 14px}
.card{background:white;padding:20px;border-radius:16px;box-shadow:0 5px 22px #17203312;margin-bottom:16px}
h2,h3{margin-top:0}
input,textarea,button{width:100%;padding:12px;margin:6px 0;border-radius:9px;font-size:15px;font-family:inherit}
input,textarea{border:1px solid #ccd3df}
textarea{min-height:74px;resize:vertical}
button{border:0;background:#3157a4;color:white;font-weight:bold;cursor:pointer}
button.secondary{background:#e7ecf5;color:#182747}
button.liked{background:#e0245e;color:white}
a{color:#3157a4}.muted{color:#667085;font-size:13px}.error{color:#b42318}
.person{display:block;padding:13px;margin:8px 0;background:#f2f5fb;border-radius:10px;text-decoration:none;color:#172033}
.avatar{width:40px;height:40px;border-radius:50%;object-fit:cover;vertical-align:middle;margin-right:9px;background:#dce4f2}
.person b{color:#24488f}
.post-header{display:flex;align-items:center;margin-bottom:10px}
.post-header .meta{display:flex;flex-direction:column}
.post-img{width:100%;max-height:420px;object-fit:cover;border-radius:12px;margin:10px 0;border:1px solid #e0e5ed}
.post-actions{display:flex;gap:8px;align-items:center;margin:8px 0}
.post-actions form{margin:0;flex:1}
.comments{background:#f7f9fc;border-radius:10px;padding:10px;margin-top:10px}
.comment{padding:6px 0;border-bottom:1px solid #e6ebf2;font-size:14px;overflow-wrap:anywhere}
.comment:last-child{border-bottom:0}
.comment-form{display:flex;gap:8px;margin-top:8px}
.comment-form input{flex:1;margin:0}
.comment-form button{width:auto;padding:0 16px;margin:0}
#chatbox{height:330px;overflow-y:auto;border:1px solid #e0e5ed;border-radius:10px;padding:10px;background:#fafbfe}
.msg{padding:8px 10px;margin:7px 0;background:#edf2fc;border-radius:10px;overflow-wrap:anywhere}
.msg.mine{background:#dce8ff;margin-left:35px}.msg.theirs{margin-right:35px}
.msg b{color:#24488f}.msg time{display:block;font-size:11px;color:#778;margin-top:4px}
#sendrow{display:flex;gap:8px}#sendrow input{flex:1}#sendrow button{width:95px}
</style>
</head>
<body>
<header>Eyebook <small>তোমার ব্যক্তিগত সোশ্যাল ও চ্যাট স্পেস</small></header>
{% if session.get("user_id") %}
<nav>
  <a href="/">Home</a>
  <a href="/feed">Feed</a>
  <a href="/inbox">Inbox</a>
  <a href="/people">Find People</a>
  <a href="/requests">Friend Requests</a>
  <a href="/profile">Profile</a>
</nav>
{% endif %}
<main>
{% with messages = get_flashed_messages() %}
{% if messages %}<div class="card error">{{ messages[0] }}</div>{% endif %}
{% endwith %}
{{ content|safe }}
</main>
</body></html>
"""

AUTH = """
<div class="card">
<h2>{{ heading }}</h2>
<form method="post">
<input name="username" placeholder="Username" minlength="3" maxlength="24" required>
<input name="password" type="password" placeholder="Password (কমপক্ষে ৬ অক্ষর)" minlength="6" required>
<button>{{ action }}</button>
</form>
<p class="muted">{{ other_text }} <a href="{{ other_url }}">{{ other_link }}</a></p>
</div>
"""


def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated_function


@app.route("/")
@login_required
def home():
    with db() as con:
        people = con.execute("""SELECT id, username FROM users
                                WHERE id != ? ORDER BY username LIMIT 8""",
                             (session["user_id"],)).fetchall()
    people_html = "".join(
        f'<a class="person" href="/dm/{html.escape(p["username"])}">👤 <b>{html.escape(p["username"])}</b> — Message</a>'
        for p in people
    ) or '<p class="muted">এখনো অন্য কোনো account নেই। বন্ধুকে account খুলতে বলো।</p>'
    content = f"""
    <div class="card">
      <h2>স্বাগতম, {html.escape(session['username'])}!</h2>
      <p><a href="/feed"><button>📰 News Feed-এ যাও (পোস্ট, লাইক ও কমেন্ট)</button></a></p>
      <hr>
      <h3>🔎 মানুষ খুঁজে মেসেজ করো</h3>
      <form method="get" action="/people">
        <input name="q" placeholder="Username দিয়ে খুঁজুন" maxlength="24" required>
        <button class="secondary">ব্যবহারকারী খুঁজুন</button>
      </form>
      <h3>সাম্প্রতিক ব্যবহারকারী</h3>{people_html}
      <hr>
      <h3>Room Code দিয়ে Group Chat</h3>
      <form method="post" action="/create-room"><button>নতুন রুম তৈরি করো</button></form>
      <form method="post" action="/join-room">
        <input name="room_code" placeholder="বন্ধুর দেওয়া Room Code" maxlength="12" required>
        <button class="secondary">কোড দিয়ে রুমে প্রবেশ</button>
      </form>
      <a href="/logout">লগ আউট</a>
    </div>"""
    return render_template_string(PAGE, content=content)


@app.route("/feed", methods=["GET", "POST"])
@login_required
def feed():
    me = session["user_id"]
    if request.method == "POST":
        caption = request.form.get("caption", "").strip()
        img_file = save_uploaded_image(request.files.get("photo"))
        if img_file is False:
            flash("শুধুমাত্র JPG, PNG অথবা WEBP ছবি পোস্ট করা যাবে।")
            return redirect(url_for("feed"))
        if not caption and not img_file:
            flash("পোস্ট করার জন্য কিছু লেখো অথবা একটি ছবি নির্বাচন করো।")
            return redirect(url_for("feed"))
        if len(caption) > 1000:
            flash("ক্যাপশন সর্বোচ্চ ১০০০ অক্ষরের হতে পারে।")
            return redirect(url_for("feed"))
        with db() as con:
            con.execute("INSERT INTO posts(user_id, caption, image_file) VALUES(?,?,?)",
                        (me, caption, img_file))
        return redirect(url_for("feed"))

    with db() as con:
        posts = con.execute("""
            SELECT p.id, p.user_id, p.caption, p.image_file, p.created_at,
                   u.username, u.profile_pic,
                   (SELECT COUNT(*) FROM post_likes pl WHERE pl.post_id = p.id) AS like_count,
                   (SELECT COUNT(*) FROM post_likes pl WHERE pl.post_id = p.id AND pl.user_id = ?) AS i_liked
            FROM posts p
            JOIN users u ON u.id = p.user_id
            ORDER BY p.id DESC
            LIMIT 50
        """, (me,)).fetchall()

        comments_by_post = {}
        if posts:
            all_comments = con.execute("""
                SELECT c.post_id, c.body, c.created_at, u.username
                FROM post_comments c
                JOIN users u ON u.id = c.user_id
                ORDER BY c.id ASC
            """).fetchall()
            for c in all_comments:
                comments_by_post.setdefault(c["post_id"], []).append(c)

    create_box = """
    <div class="card">
      <h2>নতুন পোস্ট তৈরি করো</h2>
      <form method="post" enctype="multipart/form-data">
        <textarea name="caption" maxlength="1000" placeholder="তোমার মনে কী চলছে?"></textarea>
        <p class="muted">ছবি যোগ করো (ঐচ্ছিক, সর্বোচ্চ ২ MB — JPG/PNG/WEBP)</p>
        <input type="file" name="photo" accept="image/*">
        <button>পোস্ট করো</button>
      </form>
    </div>
    """

    posts_html = ""
    for p in posts:
        pic_html = f'<img class="avatar" src="{html.escape(p["profile_pic"])}">' if p["profile_pic"] else '<span class="avatar" style="display:inline-flex;align-items:center;justify-content:center">👤</span>'
        caption_html = f'<p style="white-space:pre-wrap;overflow-wrap:anywhere">{html.escape(p["caption"])}</p>' if p["caption"] else ""
        img_html = f'<img class="post-img" src="{html.escape(p["image_file"])}">' if p["image_file"] else ""
        like_cls = "liked" if p["i_liked"] else "secondary"
        like_label = f'❤️ Liked ({p["like_count"]})' if p["i_liked"] else f'👍 Like ({p["like_count"]})'

        post_comments = comments_by_post.get(p["id"], [])
        comments_list = "".join(
            f'<div class="comment"><b>{html.escape(c["username"])}:</b> {html.escape(c["body"])}</div>'
            for c in post_comments
        ) or '<div class="muted">এখনো কোনো কমেন্ট নেই। প্রথম কমেন্টটি করো!</div>'

        delete_btn = ""
        if p["user_id"] == me:
            delete_btn = f'<form method="post" action="/post/{p["id"]}/delete" style="flex:0"><button class="secondary" style="padding:10px 12px;width:auto" onclick="return confirm(\'পোস্টটি মুছে ফেলবে?\')">🗑️</button></form>'

        posts_html += f"""
        <div class="card">
          <div class="post-header">
            {pic_html}
            <div class="meta">
              <b>{html.escape(p["username"])}</b>
              <span class="muted">{html.escape(str(p["created_at"]))}</span>
            </div>
          </div>
          {caption_html}
          {img_html}
          <div class="post-actions">
            <form method="post" action="/post/{p["id"]}/like">
              <button class="{like_cls}">{like_label}</button>
            </form>
            {delete_btn}
          </div>
          <div class="comments">
            <b>কমেন্ট ({len(post_comments)})</b>
            {comments_list}
            <form class="comment-form" method="post" action="/post/{p["id"]}/comment">
              <input name="body" maxlength="500" placeholder="কমেন্ট লেখো..." required>
              <button>Send</button>
            </form>
          </div>
        </div>
        """

    if not posts_html:
        posts_html = '<div class="card"><p class="muted">এখনো কোনো পোস্ট নেই। প্রথম ছবি বা লেখা পোস্ট করো!</p></div>'

    return render_template_string(PAGE, content=create_box + posts_html)


@app.route("/post/<int:post_id>/like", methods=["POST"])
@login_required
def toggle_like(post_id):
    me = session["user_id"]
    with db() as con:
        post = con.execute("SELECT id FROM posts WHERE id=?", (post_id,)).fetchone()
        if post:
            liked = con.execute("SELECT 1 FROM post_likes WHERE post_id=? AND user_id=?", (post_id, me)).fetchone()
            if liked:
                con.execute("DELETE FROM post_likes WHERE post_id=? AND user_id=?", (post_id, me))
            else:
                con.execute("INSERT INTO post_likes(post_id, user_id) VALUES(?,?)", (post_id, me))
    return redirect(url_for("feed"))


@app.route("/post/<int:post_id>/comment", methods=["POST"])
@login_required
def add_comment(post_id):
    body = request.form.get("body", "").strip()
    if body and len(body) <= 500:
        with db() as con:
            post = con.execute("SELECT id FROM posts WHERE id=?", (post_id,)).fetchone()
            if post:
                con.execute("INSERT INTO post_comments(post_id, user_
