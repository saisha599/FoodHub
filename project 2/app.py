import secrets, sqlite3
from datetime import date, timedelta
from pathlib import Path
from flask import Flask, g, render_template, request, redirect, url_for, session, flash, abort
from werkzeug.security import generate_password_hash, check_password_hash

DB = Path(__file__).parent / "db.sqlite"
app = Flask(__name__)
app.secret_key = secrets.token_hex(32)
PER_PAGE = 5
STATUSES = ["Pending", "Preparing", "Delivered", "Cancelled"]
KIND = "<any(food,category,customer,order):kind>"

ENTITIES = {
    "food": dict(table="foods", fields=["name", "category_id", "price", "available"], id="f.id",
        sql="SELECT f.*, c.name category FROM foods f JOIN categories c ON c.id=f.category_id",
        search=["f.name", "c.name"], filter="f.category_id"),
    "category": dict(table="categories", fields=["name", "description", "status"], id="c.id",
        sql="SELECT c.*, (SELECT COUNT(*) FROM foods WHERE category_id=c.id) food_count FROM categories c",
        search=["c.name", "c.description"], filter="c.status"),
    "customer": dict(table="customers", fields=["name", "email", "phone", "city"], id="c.id",
        sql="SELECT c.* FROM customers c",
        search=["c.name", "c.email", "c.phone"], filter="c.city"),
    "order": dict(table="orders", fields=["customer_id", "food_id", "quantity", "status"], id="o.id",
        sql="SELECT o.*, c.name customer, f.name food FROM orders o "
            "JOIN customers c ON c.id=o.customer_id JOIN foods f ON f.id=o.food_id",
        search=["c.name", "f.name"], filter="o.status"),
}

def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db

@app.teardown_appcontext
def close_db(_):
    if "db" in g:
        g.pop("db").close()

def query(sql, args=()):
    return db().execute(sql, args).fetchall()

def init_db():
    con = sqlite3.connect(DB)
    con.executescript("""
    CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE, password TEXT, role TEXT);
    CREATE TABLE IF NOT EXISTS categories(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL,
        description TEXT, status TEXT);
    CREATE TABLE IF NOT EXISTS foods(id INTEGER PRIMARY KEY, name TEXT NOT NULL,
        category_id INTEGER NOT NULL REFERENCES categories(id), price REAL, available TEXT);
    CREATE TABLE IF NOT EXISTS customers(id INTEGER PRIMARY KEY, name TEXT, email TEXT UNIQUE,
        phone TEXT, city TEXT);
    CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY,
        customer_id INTEGER NOT NULL REFERENCES customers(id),
        food_id INTEGER NOT NULL REFERENCES foods(id),
        quantity INTEGER, status TEXT, total REAL, created_at TEXT DEFAULT (date('now','localtime')));
    """)
    if not con.execute("SELECT 1 FROM users").fetchone():
        for u, p, r in [("admin", "admin123", "admin"), ("user", "user123", "user")]:
            con.execute("INSERT INTO users(username,password,role) VALUES(?,?,?)",
                        (u, generate_password_hash(p), r))
        con.executemany("INSERT INTO categories(name,description,status) VALUES(?,?,'Active')",
            [("Starters", "Small plates"), ("Main Course", "Hearty meals"), ("Fast Food", "Quick bites"),
             ("Desserts", "Sweet treats"), ("Beverages", "Hot and cold drinks")])
        foods = [("Paneer Tikka",1,220), ("Veg Spring Roll",1,150), ("Chicken Biryani",2,280),
                 ("Butter Naan Thali",2,240), ("Veg Burger",3,120), ("Margherita Pizza",3,260),
                 ("Gulab Jamun",4,80), ("Chocolate Brownie",4,140), ("Masala Chai",5,30), ("Mango Lassi",5,90)]
        con.executemany("INSERT INTO foods(name,category_id,price,available) VALUES(?,?,?,'Yes')", foods)
        people = [("Aarav Patil","Belagavi"), ("Sneha Kulkarni","Hubballi"), ("Rahul Desai","Belagavi"),
                  ("Priya Nair","Bengaluru"), ("Imran Shaikh","Dharwad"), ("Kavya Rao","Mysuru")]
        for i, (n, city) in enumerate(people, 1):
            con.execute("INSERT INTO customers(name,email,phone,city) VALUES(?,?,?,?)",
                        (n, f"customer{i}@example.com", f"900000000{i}", city))
        for i in range(18):
            food_id, qty = (i * 3) % 10 + 1, i % 3 + 1
            con.execute("INSERT INTO orders(customer_id,food_id,quantity,status,total,created_at) VALUES(?,?,?,?,?,?)",
                (i % 6 + 1, food_id, qty, STATUSES[i % 4], foods[food_id - 1][2] * qty,
                 (date.today() - timedelta(days=i % 7)).isoformat()))
    con.commit()
    con.close()

def can_edit(kind):
    return session.get("role") == "admin" or kind in ("customer", "order")

@app.before_request
def protect():
    if request.method == "POST" and request.form.get("csrf") != session.get("csrf"):
        abort(400)
    if request.endpoint not in ("index", "login", "static") and "user" not in session:
        return redirect(url_for("login"))

@app.context_processor
def inject():
    session.setdefault("csrf", secrets.token_hex(16))
    return dict(can_edit=can_edit)

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = db().execute("SELECT * FROM users WHERE username=?", (request.form.get("username"),)).fetchone()
        if u and check_password_hash(u["password"], request.form.get("password", "")):
            session.clear()
            session.update(user=u["username"], role=u["role"])
            return redirect(url_for("home"))
        flash("Wrong username or password.", "danger")
    return render_template("login.html")

@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))

@app.route("/home")
def home():
    return render_template("home.html")

@app.route("/dashboard")
def dashboard():
    one = lambda s: query(s)[0][0]
    stats = {"Food items": one("SELECT COUNT(*) FROM foods"),
             "Categories": one("SELECT COUNT(*) FROM categories"),
             "Customers": one("SELECT COUNT(*) FROM customers"),
             "Orders": one("SELECT COUNT(*) FROM orders"),
             "Revenue (₹)": int(one("SELECT COALESCE(SUM(total),0) FROM orders WHERE status!='Cancelled'"))}
    def series(sql):
        rows = query(sql)
        return [[r[0] for r in rows], [r[1] for r in rows]]
    days = [(date.today() - timedelta(days=i)).isoformat() for i in range(6, -1, -1)]
    daily = dict(query("SELECT created_at, SUM(total) FROM orders WHERE status!='Cancelled' GROUP BY created_at"))
    charts = {
        "status": series("SELECT status, COUNT(*) FROM orders GROUP BY status"),
        "category": series("SELECT c.name, SUM(o.total) FROM orders o JOIN foods f ON f.id=o.food_id "
                           "JOIN categories c ON c.id=f.category_id WHERE o.status!='Cancelled' GROUP BY c.id"),
        "daily": [[d[5:] for d in days], [daily.get(d, 0) for d in days]],
        "top": series("SELECT f.name, SUM(o.quantity) n FROM orders o JOIN foods f ON f.id=o.food_id "
                      "WHERE o.status!='Cancelled' GROUP BY f.id ORDER BY n DESC LIMIT 5"),
    }
    return render_template("dashboard.html", stats=stats, charts=charts)

def options(kind):
    pairs = lambda s: [(r[0], r[1]) for r in query(s)]
    if kind == "food":
        return pairs("SELECT id,name FROM categories ORDER BY name")
    if kind == "customer":
        return pairs("SELECT DISTINCT city,city FROM customers ORDER BY city")
    return [(s, s) for s in (STATUSES if kind == "order" else ["Active", "Inactive"])]

@app.route(f"/{KIND}")
def view(kind):
    e = ENTITIES[kind]
    q, f = request.args.get("q", "").strip(), request.args.get("f", "")
    where, args = [], []
    if q:
        where.append("(" + " OR ".join(f"{c} LIKE ?" for c in e["search"]) + ")")
        args += [f"%{q}%"] * len(e["search"])
    if f:
        where.append(f"{e['filter']}=?")
        args.append(f)
    sql = e["sql"] + (" WHERE " + " AND ".join(where) if where else "")
    total = query(f"SELECT COUNT(*) FROM ({sql})", args)[0][0]
    pages = max(1, -(-total // PER_PAGE))
    page = min(max(request.args.get("page", 1, type=int), 1), pages)
    rows = query(f"{sql} ORDER BY {e['id']} DESC LIMIT ? OFFSET ?",
                 args + [PER_PAGE, (page - 1) * PER_PAGE])
    return render_template(f"{kind}_view.html", kind=kind, rows=rows, q=q, f=f,
                           page=page, pages=pages, total=total, filters=options(kind))

def validate(kind, data, old):
    if not all(data.values()):
        raise ValueError("Fill in every field.")
    if kind == "food" and not 0 < float(data["price"]) < 100000:
        raise ValueError("Enter a price between 0 and 100000.")
    if kind == "order":
        qty = int(data["quantity"])
        if not 1 <= qty <= 100 or data["status"] not in STATUSES:
            raise ValueError("Use a quantity from 1 to 100 and a valid status.")
        food = db().execute("SELECT * FROM foods WHERE id=?", (data["food_id"],)).fetchone()
        same = old and str(old["food_id"]) == data["food_id"]
        if not food or (not same and food["available"] != "Yes"):
            raise ValueError("That food item is not available.")
        unit = old["total"] / old["quantity"] if same else food["price"]
        data["total"] = unit * qty

@app.route(f"/{KIND}/add", methods=["GET", "POST"])
@app.route(f"/{KIND}/edit/<int:id>", methods=["GET", "POST"])
def form(kind, id=None):
    if not can_edit(kind):
        abort(403)
    e, old = ENTITIES[kind], None
    if id:
        old = db().execute(f"SELECT * FROM {e['table']} WHERE id=?", (id,)).fetchone() or abort(404)
    d = dict(old) if old else {}
    if request.method == "POST":
        data = {k: request.form.get(k, "").strip() for k in e["fields"]}
        d = data
        try:
            validate(kind, data, old)
            cols = list(data)
            if id:
                sql = f"UPDATE {e['table']} SET {','.join(c + '=?' for c in cols)} WHERE id=?"
                args = [*data.values(), id]
            else:
                sql = f"INSERT INTO {e['table']}({','.join(cols)}) VALUES({','.join('?' * len(cols))})"
                args = list(data.values())
            with db():
                db().execute(sql, args)
            flash(f"{kind.title()} saved.", "success")
            return redirect(url_for("view", kind=kind))
        except ValueError as err:
            flash(str(err), "danger")
        except sqlite3.IntegrityError:
            flash("That name or email already exists, or a linked record is missing.", "danger")
    opts = {}
    if kind == "food":
        opts["categories"] = options("food")
    if kind == "order":
        opts["customers"] = query("SELECT id,name FROM customers ORDER BY name")
        opts["foods"] = query("SELECT id,name,price FROM foods ORDER BY name")
    return render_template(f"{kind}_add.html", kind=kind, d=d, id=id, statuses=STATUSES, **opts)

@app.post(f"/{KIND}/delete/<int:id>")
def delete(kind, id):
    if not can_edit(kind):
        abort(403)
    try:
        with db():
            db().execute(f"DELETE FROM {ENTITIES[kind]['table']} WHERE id=?", (id,))
        flash(f"{kind.title()} deleted.", "success")
    except sqlite3.IntegrityError:
        flash("Can't delete this: other records still use it.", "warning")
    return redirect(url_for("view", kind=kind))

init_db()
if __name__ == "__main__":
    app.run(debug=True)