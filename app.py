import os, re, sqlite3, random, html, json
from flask import Flask, g, render_template, request, redirect, url_for, session, abort

DB = os.environ.get("DB_PATH", "/data/deepdumps.db")
USER = os.environ.get("APP_USER", "admin")
PASS = os.environ.get("APP_PASS", "changeme")
app = Flask(__name__)
app.secret_key = os.environ.get("SECRET", "x" * 32)
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SECURE=True,
                  SESSION_COOKIE_SAMESITE="Lax", PERMANENT_SESSION_LIFETIME=86400)

SCHEMA = """
CREATE TABLE IF NOT EXISTS streams(key TEXT PRIMARY KEY, value TEXT, count INT);
CREATE TABLE IF NOT EXISTS papers(stream TEXT, paperid TEXT, papername TEXT, papertitle TEXT,
  fetched INT, PRIMARY KEY(stream, paperid));
CREATE TABLE IF NOT EXISTS questions(id INTEGER PRIMARY KEY AUTOINCREMENT,
  stream TEXT, paperid TEXT, qnum INT, topic INT, verified INT,
  exam_que TEXT, exam_ans TEXT, exam_ans_desc TEXT, is_doubt INT);
CREATE INDEX IF NOT EXISTS ix_q_paper ON questions(stream, paperid);
CREATE TABLE IF NOT EXISTS results(user TEXT, stream TEXT, paperid TEXT,
  correct INT, total INT, ts INT);
"""
# Seed DB from committed gzip parts on first boot (DB too big for git as-is).
if not (os.path.exists(DB) and os.path.getsize(DB)):
    import subprocess, glob
    parts = sorted(glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), "deepdumps.db.gz.part*")))
    if parts:
        with open(DB, "wb") as out:
            p1 = subprocess.Popen(["cat"] + parts, stdout=subprocess.PIPE)
            p2 = subprocess.Popen(["gunzip"], stdin=p1.stdout, stdout=out)
            p1.stdout.close()
            p2.wait()
            p1.wait()
with sqlite3.connect(DB) as _c:
    _c.executescript(SCHEMA)

def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA journal_mode=WAL")
        g.db.execute("PRAGMA synchronous=NORMAL")
        g.db.execute("PRAGMA busy_timeout=5000")
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db

@app.route("/health")
def health():
    db().execute("SELECT 1")
    return {"ok": True}

@app.teardown_appcontext
def close(e):
    if "db" in g: g.db.close()

LI_RE = re.compile(r"<li[^>]*>(.*?)</li>", re.S | re.I)
TAG_RE = re.compile(r"<[^>]+>")

def clean(h):
    if not h: return ""
    h = re.sub(r"<br\s*/?>", "\n", h)
    h = re.sub(r"<img[^>]*>", "", h)
    h = TAG_RE.sub("", h)
    return html.unescape(h).strip()

def options_of(q):
    items = LI_RE.findall(q["exam_que"] or "")
    opts = [clean(i) for i in items]
    return [o for o in opts if o] or None

def ans_matches(ans, chosen_idx, opts):
    a = (ans or "").strip()
    if re.fullmatch(r"[A-E]", a):
        return chosen_idx == ord(a) - 65
    m = re.search(r"<p>\s*([A-E])\s*</p>", a)
    if m:
        return chosen_idx == ord(m.group(1)) - 65
    if opts and chosen_idx is not None:
        return clean(a).lower() == (opts[chosen_idx] or "").lower()
    return False

@app.template_filter("qhtml")
def qhtml(h):
    h = re.sub(r"</?(html|head|body)[^>]*>", "", h or "")
    h = re.sub(r"^(HOTSPOT|MULTIPLE CHOICE|BUILD LIST|DRAG DROP|ORDER|CASE STUDY|TESTLET)\s*[-–:]\s*", "", h.strip(), flags=re.I)
    h = re.sub(r"[⇒→➔▶⇐←⇢➜➞□▪▫]", "•", h)
    return h

@app.template_filter("qbul")
def qbul(h):
    return re.sub(r"[⇒→➔▶⇐←⇢➜➞□▪▫]", "•", h or "")

def login_required(f):
    def w(*a, **k):
        if not session.get("u"):
            return redirect(url_for("login", next=request.path))
        return f(*a, **k)
    w.__name__ = f.__name__
    return w

@app.route("/login", methods=["GET", "POST"])
def login():
    err = ""
    if request.method == "POST":
        if request.form.get("u") == USER and request.form.get("p") == PASS:
            session["u"] = USER
            return redirect(request.args.get("next") or url_for("index"))
        err = "Sai tài khoản hoặc mật khẩu"
    return render_template("login.html", err=err)

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))

@app.route("/")
def index():
    rows = db().execute("SELECT * FROM streams ORDER BY count DESC").fetchall()
    tot = db().execute("SELECT COUNT(*) c FROM questions").fetchone()["c"]
    np = db().execute("SELECT COUNT(*) c FROM papers").fetchone()["c"]
    sample = db().execute("SELECT * FROM questions WHERE exam_ans IN ('A','B','C','D') AND exam_que LIKE '%Which%' LIMIT 1").fetchone()
    sq = dict(sample) if sample else None
    if sq: sq["opts"] = options_of(sample) or []
    return render_template("index.html", streams=rows, tot=tot, np=np, sq=sq)

@app.route("/<stream>")
def exams(stream):
    rows = db().execute(
        "SELECT * FROM papers WHERE stream=? ORDER BY papername", (stream,)).fetchall()
    if not rows: abort(404)
    last = {r["paperid"]: (r["correct"], r["total"]) for r in db().execute(
        "SELECT paperid, correct, total FROM results WHERE stream=? AND ts IN "
        "(SELECT MAX(ts) FROM results WHERE stream=? GROUP BY paperid)", (stream, stream))}
    return render_template("exams.html", stream=stream, papers=rows, last=last)

@app.route("/<stream>/<paperid>/practice")
@login_required
def practice(stream, paperid):
    n = min(int(request.args.get("n", 10)), 50)
    rows = db().execute(
        "SELECT * FROM questions WHERE stream=? AND paperid=? ORDER BY RANDOM() LIMIT ?",
        (stream, paperid, n)).fetchall()
    qs = []
    for q in rows:
        d = dict(q)
        d["opts"] = options_of(q)
        qs.append(d)
    return render_template("practice.html", stream=stream, paperid=paperid, qs=qs)

@app.route("/<stream>/<paperid>/submit", methods=["POST"])
@login_required
def submit(stream, paperid):
    ids = [int(x) for x in request.form.getlist("qid")]
    rows = []
    for i in ids:
        q = db().execute("SELECT * FROM questions WHERE id=?", (i,)).fetchone()
        if not q: continue
        d = dict(q)
        d["opts"] = options_of(q)
        sel = request.form.get(f"q{i}")
        d["sel"] = int(sel) if sel is not None and sel != "" else None
        d["ok"] = ans_matches(q["exam_ans"], d["sel"], d["opts"])
        rows.append(d)
    correct = sum(1 for r in rows if r["ok"])
    db().execute("INSERT INTO results VALUES(?,?,?,?,?,?)",
                 (session["u"], stream, paperid, correct, len(rows), int(__import__("time").time())))
    db().commit()
    return render_template("review.html", stream=stream, paperid=paperid,
                           qs=rows, correct=correct, total=len(rows))

@app.route("/shop")
def shop():
    import os
    d = os.path.join(os.path.dirname(__file__), 'packs')
    prices = {'cisco':'19$','microsoft':'14$','vmware':'12$','dell':'12$','fortinet':'12$'}
    names = {'cisco':'Cisco','microsoft':'Microsoft','vmware':'VMware','dell':'Dell','fortinet':'Fortinet'}
    man = {}
    try:
        man = {m["name"]: m for m in json.load(open(os.path.join(d, "manifest.json")))}
    except Exception:
        pass
    perm = {}
    try:
        perm = json.load(open(os.path.join(d, "permalinks.json")))
    except Exception:
        pass
    packs = []
    for name, m in sorted(man.items(), key=lambda kv: -kv[1]["n"]):
        packs.append({'name': name, 'file': m["file"], 'n': m["n"],
                      'price': '15$' if m["n"] >= 100 else '12$',
                      'url': perm.get(name, ''),
                      'size': (f"{os.path.getsize(os.path.join(d, m['file']))//1024} KB"
                               if os.path.exists(os.path.join(d, m['file'])) else 'zip')})
    return render_template('shop.html', packs=packs)

@app.route("/packs/<path:f>")
def pack(f):
    from flask import send_from_directory
    import os
    return send_from_directory(os.path.join(os.path.dirname(__file__), 'packs'), f)

@app.route("/search")
@login_required
def search():
    q = (request.args.get("q") or "").strip()
    rows = []
    if q:
        rows = db().execute(
            "SELECT * FROM questions WHERE exam_que LIKE ? OR exam_ans LIKE ? LIMIT 60",
            (f"%{q}%", f"%{q}%")).fetchall()
        qs = []
        for r in rows:
            d = dict(r); d["opts"] = options_of(r); qs.append(d)
        rows = qs
    return render_template("search.html", q=q, qs=rows)

@app.route("/<key>.txt")
def indexnow_key(key):
    return "dumps-truongsinhai-20261216\n"

@app.route("/robots.txt")
def robots():
    return "User-agent: *\nAllow: /\nSitemap: https://dumps.truongsinhai.id.vn/sitemap.xml\n"

@app.route("/sitemap.xml")
def sitemap():
    rows = db().execute("SELECT stream, paperid, COUNT(*) c FROM questions GROUP BY stream, paperid HAVING c>=40").fetchall()
    urls = ["https://dumps.truongsinhai.id.vn/", "https://dumps.truongsinhai.id.vn/shop"]
    for r in rows:
        urls.append(f"https://dumps.truongsinhai.id.vn/{r['stream']}/{r['paperid']}/preview")
    body = "".join(f"<url><loc>{u}</loc></url>" for u in urls)
    return app.response_class(f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</urlset>', mimetype="application/xml")

@app.route("/<stream>/<paperid>/all")
@login_required
def full_bank(stream, paperid):
    page = max(int(request.args.get("page", 1)), 1)
    per = 100
    tot = db().execute("SELECT COUNT(*) c FROM questions WHERE stream=? AND paperid=?",
                       (stream, paperid)).fetchone()["c"]
    rows = db().execute(
        "SELECT * FROM questions WHERE stream=? AND paperid=? ORDER BY qnum LIMIT ? OFFSET ?",
        (stream, paperid, per, (page - 1) * per)).fetchall()
    qs = []
    for q in rows:
        d = dict(q); d["opts"] = options_of(q); qs.append(d)
    pages = max((tot + per - 1) // per, 1)
    return render_template("all.html", stream=stream, paperid=paperid, qs=qs,
                           page=page, pages=pages, tot=tot)

@app.route("/<stream>/<paperid>/preview")
def preview(stream, paperid):
    tot = db().execute("SELECT COUNT(*) c FROM questions WHERE stream=? AND paperid=?",
                       (stream, paperid)).fetchone()["c"]
    rows = db().execute(
        "SELECT * FROM questions WHERE stream=? AND paperid=? ORDER BY qnum LIMIT 20",
        (stream, paperid)).fetchall()
    qs = []
    for q in rows:
        d = dict(q); d["opts"] = options_of(q); qs.append(d)
    return render_template("all.html", stream=stream, paperid=paperid, qs=qs,
                           page=1, pages=1, tot=tot, preview=True)

@app.route("/<stream>/<paperid>/review/<int:qid>")
@login_required
def review_one(stream, paperid, qid):
    q = db().execute("SELECT * FROM questions WHERE id=? AND stream=? AND paperid=?",
                     (qid, stream, paperid)).fetchone()
    if not q: abort(404)
    d = dict(q); d["opts"] = options_of(q)
    return render_template("review_one.html", q=d, stream=stream, paperid=paperid)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8090)))

@app.errorhandler(404)
def notfound(e):
    return render_template("404.html"), 404
