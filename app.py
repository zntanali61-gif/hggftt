import os
import sqlite3
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, session, jsonify, abort
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or os.urandom(24)
DB_PATH = os.path.join(os.path.dirname(__file__), "pos.db")

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'cashier'
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            barcode TEXT UNIQUE,
            price REAL NOT NULL,
            stock INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS invoices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            total REAL NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS invoice_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            quantity INTEGER NOT NULL,
            unit_price REAL NOT NULL,
            line_total REAL NOT NULL,
            FOREIGN KEY(invoice_id) REFERENCES invoices(id),
            FOREIGN KEY(product_id) REFERENCES products(id)
        )
        """
    )
    conn.commit()
    conn.close()

def require_login():
    if "user_id" not in session:
        return redirect(url_for("login"))
    return None

@app.route("/")
def index():
    if "user_id" in session:
        return redirect(url_for("pos"))
    return redirect(url_for("login"))

@app.route("/signup", methods=["GET", "POST"])
def signup():
    init_db()
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "").strip()
        if not username or not password:
            return render_template("signup.html", error="يرجى إدخال اسم المستخدم وكلمة المرور")
        conn = get_db()
        cur = conn.cursor()
        try:
            cur.execute(
                "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
                (username, generate_password_hash(password), "cashier"),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.close()
            return render_template("signup.html", error="اسم المستخدم موجود بالفعل")
        conn.close()
        return redirect(url_for("login"))
    return render_template("signup.html")

@app.route("/login", methods=["GET", "POST"])
def login():
    init_db()
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "").strip()
        conn = get_db()
        cur = conn.cursor()
        cur.execute("SELECT * FROM users WHERE username = ?", (username,))
        user = cur.fetchone()
        conn.close()
        if not user or not check_password_hash(user["password_hash"], password):
            return render_template("login.html", error="بيانات الدخول غير صحيحة")
        session["user_id"] = user["id"]
        session["username"] = user["username"]
        return redirect(url_for("pos"))
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

@app.route("/pos")
def pos():
    r = require_login()
    if r:
        return r
    return render_template("pos.html", username=session.get("username"))

@app.route("/admin/products", methods=["GET", "POST"])
def admin_products():
    r = require_login()
    if r:
        return r
    init_db()
    conn = get_db()
    cur = conn.cursor()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        barcode = request.form.get("barcode", "").strip() or None
        price = request.form.get("price", "0").strip()
        stock = request.form.get("stock", "0").strip()
        try:
            price_val = float(price)
            stock_val = int(stock)
        except ValueError:
            conn.close()
            return render_template("products.html", error="قيمة السعر أو المخزون غير صحيحة", products=[])
        try:
            cur.execute(
                "INSERT INTO products (name, barcode, price, stock) VALUES (?, ?, ?, ?)",
                (name, barcode, price_val, stock_val),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.close()
            return render_template("products.html", error="الباركود موجود بالفعل", products=[])
    cur.execute("SELECT * FROM products ORDER BY id DESC")
    products = cur.fetchall()
    conn.close()
    return render_template("products.html", products=products)

@app.route("/api/search")
def api_search():
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify([])
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "SELECT id, name, barcode, price, stock FROM products WHERE name LIKE ? OR barcode = ? LIMIT 20",
        (f"%{q}%", q),
    )
    rows = cur.fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])

@app.route("/api/checkout", methods=["POST"])
def api_checkout():
    r = require_login()
    if r:
        abort(401)
    data = request.get_json(silent=True) or {}
    items = data.get("items", [])
    if not items:
        return jsonify({"error": "لا توجد عناصر"}), 400
    init_db()
    conn = get_db()
    cur = conn.cursor()
    total = 0.0
    for it in items:
        product_id = int(it.get("product_id", 0))
        qty = int(it.get("quantity", 0))
        if qty <= 0 or product_id <= 0:
            conn.close()
            return jsonify({"error": "بيانات غير صالحة"}), 400
        cur.execute("SELECT id, price, stock FROM products WHERE id = ?", (product_id,))
        p = cur.fetchone()
        if not p or p["stock"] < qty:
            conn.close()
            return jsonify({"error": "المخزون غير كاف"}), 400
        total += float(p["price"]) * qty
    cur.execute(
        "INSERT INTO invoices (user_id, created_at, total) VALUES (?, ?, ?)",
        (session["user_id"], datetime.utcnow().isoformat(), total),
    )
    invoice_id = cur.lastrowid
    for it in items:
        product_id = int(it.get("product_id"))
        qty = int(it.get("quantity"))
        cur.execute("SELECT price, stock FROM products WHERE id = ?", (product_id,))
        p = cur.fetchone()
        unit_price = float(p["price"])
        line_total = unit_price * qty
        cur.execute(
            "INSERT INTO invoice_items (invoice_id, product_id, quantity, unit_price, line_total) VALUES (?, ?, ?, ?, ?)",
            (invoice_id, product_id, qty, unit_price, line_total),
        )
        cur.execute("UPDATE products SET stock = stock - ? WHERE id = ?", (qty, product_id))
    conn.commit()
    conn.close()
    return jsonify({"invoice_id": invoice_id, "total": total})

@app.route("/receipt/<int:invoice_id>")
def receipt(invoice_id):
    r = require_login()
    if r:
        return r
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,))
    inv = cur.fetchone()
    if not inv:
        conn.close()
        abort(404)
    cur.execute(
        """
        SELECT ii.quantity, ii.unit_price, ii.line_total, p.name, p.barcode
        FROM invoice_items ii
        JOIN products p ON p.id = ii.product_id
        WHERE ii.invoice_id = ?
        """,
        (invoice_id,),
    )
    items = cur.fetchall()
    conn.close()
    return render_template("receipt.html", invoice=inv, items=items)

if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=5000, debug=True)

