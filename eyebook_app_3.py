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
                con.execute("INSERT INTO post_comments(post_id, user_id, body) VALUES(?,?,?)",
                            (post_id, session["user_id"], body))
    return redirect(url_for("feed"))


@app.route("/post/<int:post_id>/delete", methods=["POST"])
@login_required
def delete_post(post_id):
    with db() as con:
        post = con.execute("SELECT image_file FROM posts WHERE id=? AND user_id=?", (post_id, session["user_id"])).fetchone()
        if post:
            con.execute("DELETE FROM post_comments WHERE post_id=?", (post_id,))
            con.execute("DELETE FROM post_likes WHERE post_id=?", (post_id,))
            con.execute("DELETE FROM posts WHERE id=?", (post_id,))
            if post["image_file"] and not str(post["image_file"]).startswith("http"):
                try:
                    os.remove(os.path.join(UPLOAD_DIR, post["image_file"]))
                except OSError:
                    pass
    return redirect(url_for("feed"))


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if not username or len(username) < 3 or len(username) > 24:
            flash("Username ৩ থেকে ২৪ অক্ষরের মধ্যে হতে হবে।")
        elif len(password) < 6:
            flash("Password কমপক্ষে ৬ অক্ষরের হতে হবে।")
        else:
            try:
                with db() as con:
                    con.execute("INSERT INTO users(username,password_hash) VALUES(?,?)",
                                (username, generate_password_hash(password)))
                flash("Account তৈরি হয়েছে। এবার লগইন করো।")
                return redirect(url_for("login"))
            except (sqlite3.IntegrityError, psycopg2.IntegrityError):
                flash("এই Username আগে থেকেই ব্যবহার করা হয়েছে।")
    content = render_template_string(AUTH, heading="নতুন Account", action="Create Account",
        other_text="আগে account আছে?", other_url="/login", other_link="Login")
    return render_template_string(PAGE, content=content)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        with db() as con:
            user = con.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            return redirect(url_for("feed"))
        flash("Username অথবা Password সঠিক নয়।")
    content = render_template_string(AUTH, heading="Eyebook Login", action="Login",
        other_text="নতুন এখানে?", other_url="/register", other_link="Create Account")
    return render_template_string(PAGE, content=content)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/dm/<username>")
@login_required
def direct_chat(username):
    with db() as con:
        other = con.execute("SELECT id, username FROM users WHERE username=?", (username,)).fetchone()
    if not other or other["id"] == session["user_id"]:
        flash("ব্যবহারকারী পাওয়া যায়নি।")
        return redirect(url_for("home"))
    content = """
    <div class="card">
      <h2>ব্যক্তিগত Chat: {{ username }}</h2>
      <div id="chatbox"></div>
      <div id="sendrow">
        <input id="message" maxlength="1000" placeholder="মেসেজ লেখো..." autocomplete="off">
        <button onclick="sendMessage()">Send</button>
      </div>
      <p><a href="/">হোমে ফিরে যাও</a></p>
    </div>
    <script>
    const other = {{ other_id|tojson }};
    let lastId = 0;
    async function loadMessages(){
      try{
        const r = await fetch('/api/dm/' + other + '?after=' + lastId);
        if(!r.ok) return;
        const data = await r.json();
        const box = document.getElementById('chatbox');
        for(const m of data){
          const div=document.createElement('div');
          div.className='msg ' + (m.sender_id === {{ my_id|tojson }} ? 'mine' : 'theirs');
          const name=document.createElement('b'); name.textContent=m.username;
          const body=document.createElement('div'); body.textContent=m.body;
          const time=document.createElement('time'); time.textContent=m.created_at;
          div.append(name,body,time); box.appendChild(div);
          lastId=Math.max(lastId,m.id); box.scrollTop=box.scrollHeight;
        }
      }catch(e){}
    }
    async function sendMessage(){
      const input=document.getElementById('message'), body=input.value.trim();
      if(!body) return;
      const r=await fetch('/api/dm/' + other,{method:'POST',
        headers:{'Content-Type':'application/json'},body:JSON.stringify({body})});
      if(r.ok){input.value='';loadMessages();}
    }
    document.getElementById('message').addEventListener('keydown',e=>{if(e.key==='Enter')sendMessage()});
    loadMessages(); setInterval(loadMessages,1800);
    </script>
    """
    return render_template_string(PAGE, content=render_template_string(
        content, username=other["username"], other_id=other["id"], my_id=session["user_id"]))


@app.route("/api/dm/<int:other_id>", methods=["GET", "POST"])
@login_required
def api_direct_messages(other_id):
    my_id = session["user_id"]
    with db() as con:
        other = con.execute("SELECT id FROM users WHERE id=?", (other_id,)).fetchone()
        if not other or other_id == my_id:
            return jsonify({"error": "User not found"}), 404
        if request.method == "POST":
            data = request.get_json(silent=True) or {}
            body = str(data.get("body", "")).strip()
            if not body or len(body) > 1000:
                return jsonify({"error": "Message must be 1-1000 characters"}), 400
            con.execute("INSERT INTO direct_messages(sender_id,receiver_id,body) VALUES(?,?,?)",
                        (my_id, other_id, body))
            return jsonify({"ok": True})
        try:
            after = max(0, int(request.args.get("after", "0")))
        except ValueError:
            after = 0
        rows = con.execute("""SELECT d.id,d.sender_id,d.receiver_id,d.body,d.created_at,u.username
            FROM direct_messages d JOIN users u ON u.id=d.sender_id
            WHERE ((d.sender_id=? AND d.receiver_id=?) OR
                   (d.sender_id=? AND d.receiver_id=?)) AND d.id>?
            ORDER BY d.id LIMIT 100""",
            (my_id, other_id, other_id, my_id, after)).fetchall()
    return jsonify([dict(row) for row in rows])


@app.route("/uploads/<path:filename>")
@login_required
def uploaded_file(filename):
    if filename.startswith("http"):
        return redirect(filename)
    return send_from_directory(UPLOAD_DIR, filename)


@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    if request.method == "POST":
        filename = save_uploaded_image(request.files.get("photo"))
        if not filename:
            flash("JPG, PNG অথবা WEBP ছবি নির্বাচন করো।")
            return redirect(url_for("profile"))
        with db() as con:
            con.execute("UPDATE users SET profile_pic=? WHERE id=?", (filename, session["user_id"]))
    with db() as con:
        u = con.execute("SELECT username,profile_pic FROM users WHERE id=?", (session["user_id"],)).fetchone()
    pic = '<img class="avatar" style="width:90px;height:90px" src="' + html.escape(u["profile_pic"]) + '">' if u["profile_pic"] else ""
    html_out = '<div class="card"><h2>My Profile</h2>' + pic + '<h3>' + html.escape(u["username"]) + '</h3><form method="post" enctype="multipart/form-data"><p>Profile Picture (সর্বোচ্চ ২ MB)</p><input type="file" name="photo" accept="image/*" required><button>ছবি আপলোড</button></form></div>'
    return render_template_string(PAGE, content=html_out)


@app.route("/people")
@login_required
def people():
    q = request.args.get("q", "").strip()
    with db() as con:
        rows = con.execute("SELECT id,username,profile_pic FROM users WHERE username LIKE ? AND id!=? ORDER BY username LIMIT 40", ("%" + q + "%", session["user_id"])).fetchall()
        sent = {r["receiver_id"] for r in con.execute("SELECT receiver_id FROM friend_requests WHERE sender_id=? AND status='pending'", (session["user_id"],)).fetchall()}
    items = ""
    for u in rows:
        pic = '<img class="avatar" src="' + html.escape(u["profile_pic"]) + '">' if u["profile_pic"] else ""
        action = "Request sent" if u["id"] in sent else '<form method="post" action="/friend-request/' + str(u["id"]) + '"><button class="secondary">Add Friend</button></form>'
        items += '<div class="person">' + pic + '<b>' + html.escape(u["username"]) + '</b><br><a href="/dm/' + html.escape(u["username"]) + '">Message directly</a>' + action + '</div>'
    html_out = '<div class="card"><h2>Find People</h2><form><input name="q" value="' + html.escape(q) + '" placeholder="Username দিয়ে খুঁজুন"><button>Search</button></form>' + (items or "<p>কোনো ব্যবহারকারী পাওয়া যায়নি।</p>") + '</div>'
    return render_template_string(PAGE, content=html_out)


@app.route("/friend-request/<int:user_id>", methods=["POST"])
@login_required
def send_friend_request(user_id):
    me = session["user_id"]
    if user_id != me:
        with db() as con:
            target = con.execute("SELECT id FROM users WHERE id=?", (user_id,)).fetchone()
            old = con.execute("SELECT id,status FROM friend_requests WHERE sender_id=? AND receiver_id=?", (me, user_id)).fetchone()
            if target and not old:
                con.execute("INSERT INTO friend_requests(sender_id,receiver_id) VALUES(?,?)", (me, user_id))
            elif target and old and old["status"] != "pending":
                con.execute("UPDATE friend_requests SET status='pending' WHERE id=?", (old["id"],))
    return redirect(url_for("people"))


@app.route("/requests", methods=["GET", "POST"])
@login_required
def friend_requests_page():
    if request.method == "POST":
        rid = request.form.get("request_id", type=int)
        action = request.form.get("action")
        with db() as con:
            req = con.execute("SELECT * FROM friend_requests WHERE id=? AND receiver_id=? AND status='pending'", (rid, session["user_id"])).fetchone()
            if req and action == "accept":
                a, b = sorted((req["sender_id"], req["receiver_id"]))
                con.execute("INSERT OR IGNORE INTO friendships(user1_id,user2_id) VALUES(?,?)", (a, b))
                con.execute("UPDATE friend_requests SET status='accepted' WHERE id=?", (rid,))
            elif req and action == "decline":
                con.execute("UPDATE friend_requests SET status='declined' WHERE id=?", (rid,))
        return redirect(url_for("friend_requests_page"))
    with db() as con:
        rows = con.execute("SELECT f.id,u.username,u.profile_pic FROM friend_requests f JOIN users u ON u.id=f.sender_id WHERE f.receiver_id=? AND f.status='pending' ORDER BY f.id DESC", (session["user_id"],)).fetchall()
    items = ""
    for u in rows:
        pic = '<img class="avatar" src="' + html.escape(u["profile_pic"]) + '">' if u["profile_pic"] else ""
        items += '<div class="person">' + pic + '<b>' + html.escape(u["username"]) + '</b><form method="post"><input type="hidden" name="request_id" value="' + str(u["id"]) + '"><button name="action" value="accept">Accept</button><button class="secondary" name="action" value="decline">Decline</button></form></div>'
    return render_template_string(PAGE, content='<div class="card"><h2>Friend Requests</h2>' + (items or "<p>কোনো নতুন Request নেই।</p>") + '</div>')


@app.route("/inbox")
@login_required
def inbox():
    me = session["user_id"]
    with db() as con:
        rows = con.execute("""
            SELECT u.id, u.username, u.profile_pic, MAX(d.id) AS last_id
            FROM direct_messages d
            JOIN users u ON u.id = CASE WHEN d.sender_id=? THEN d.receiver_id ELSE d.sender_id END
            WHERE d.sender_id=? OR d.receiver_id=?
            GROUP BY u.id, u.username, u.profile_pic
            ORDER BY last_id DESC
        """, (me, me, me)).fetchall()
        data = []
        for u in rows:
            last = con.execute("SELECT body FROM direct_messages WHERE (sender_id=? AND receiver_id=?) OR (sender_id=? AND receiver_id=?) ORDER BY id DESC LIMIT 1", (me, u["id"], u["id"], me)).fetchone()
            data.append((u, last["body"] if last else ""))
    items = ""
    for u, body in data:
        pic = '<img class="avatar" src="' + html.escape(u["profile_pic"]) + '">' if u["profile_pic"] else ""
        items += '<a class="person" href="/dm/' + html.escape(u["username"]) + '">' + pic + '<b>' + html.escape(u["username"]) + '</b><br>' + html.escape(body[:70]) + '</a>'
    return render_template_string(PAGE, content='<div class="card"><h2>Messenger Inbox</h2>' + (items or "<p>এখনো কোনো মেসেজ নেই। Find People থেকে কাউকে Message পাঠাও।</p>") + '</div>')


@app.route("/create-room", methods=["POST"])
@login_required
def create_room():
    alphabet = string.ascii_uppercase + string.digits
    code = "".join(secrets.choice(alphabet) for _ in range(6))
    return redirect(url_for("room", code=code))


@app.route("/join-room", methods=["POST"])
@login_required
def join_room():
    code = request.form.get("room_code", "").strip().upper()
    if len(code) != 6 or not code.isalnum():
        flash("রুম কোডটি ৬ অক্ষরের হতে হবে।")
        return redirect(url_for("home"))
    return redirect(url_for("room", code=code))


@app.route("/room/<code>")
@login_required
def room(code):
    if len(code) != 6 or not code.isalnum():
        return redirect(url_for("home"))
    content = """
    <div class="card">
      <h2>Eyebook Group Chat</h2>
      <p>Room Code: <b>{{ code }}</b></p>
      <div id="chatbox"></div>
      <div id="sendrow"><input id="message" maxlength="1000" placeholder="মেসেজ লেখো...">
      <button onclick="sendMessage()">Send</button></div>
      <p><a href="/">হোমে ফিরে যাও</a></p>
    </div>
    <script>
    const room={{ code|tojson }}; let lastId=0;
    async function loadMessages(){
      const r=await fetch('/api/messages/'+room+'?after='+lastId); if(!r.ok)return;
      for(const m of await r.json()){
        const d=document.createElement('div');d.className='msg';
        const b=document.createElement('b');b.textContent=m.username+': ';
        const s=document.createElement('span');s.textContent=m.body;
        d.append(b,s);document.getElementById('chatbox').append(d);
        lastId=Math.max(lastId,m.id);
      }
    }
    async function sendMessage(){
      const i=document.getElementById('message'),body=i.value.trim();if(!body)return;
      const r=await fetch('/api/messages/'+room,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({body})});
      if(r.ok){i.value='';loadMessages();}
    }
    loadMessages();setInterval(loadMessages,1800);
    </script>"""
    return render_template_string(PAGE, content=render_template_string(content, code=code))


@app.route("/api/messages/<code>", methods=["GET", "POST"])
@login_required
def api_messages(code):
    if len(code) != 6 or not code.isalnum():
        return jsonify({"error": "Invalid room"}), 400
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        body = str(data.get("body", "")).strip()
        if not body or len(body) > 1000:
            return jsonify({"error": "Message must be 1-1000 characters"}), 400
        with db() as con:
            con.execute("INSERT INTO messages(room_code,username,body) VALUES(?,?,?)",
                        (code, session["username"], body))
        return jsonify({"ok": True})
    try:
        after = max(0, int(request.args.get("after", "0")))
    except ValueError:
        after = 0
    with db() as con:
        rows = con.execute("""SELECT id,username,body,created_at FROM messages
                              WHERE room_code=? AND id>? ORDER BY id LIMIT 100""",
                           (code, after)).fetchall()
    return jsonify([dict(row) for row in rows])

@app.route("/ping")
def ping():
    with db() as con:
        con.execute("SELECT 1").fetchone()
    return "OK", 200
setup()
if __name__ == "__main__":
    print("Eyebook চালু হয়েছে: http://127.0.0.1:5000")
    app.run(host="0.0.0.0", port=5000, debug=False)
