import os
from datetime import date
from decimal import Decimal
from functools import wraps

import psycopg2
from psycopg2.extras import RealDictCursor
from flask import Flask, render_template, request, redirect, url_for, session, flash
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "ganti-secret-key-ini")
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://postgres:david@localhost:5432/kasir_db")

def db():
    return psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor)

def query(sql, params=(), one=False, commit=False):
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            result = cur.fetchone() if one else (cur.fetchall() if cur.description else None)
        if commit:
            conn.commit()
        return result
    except:
        conn.rollback()
        raise
    finally:
        conn.close()

def expire_stock():
    """Barang kedaluwarsa otomatis dinolkan saat aplikasi menerima request."""
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                WITH candidates AS (
                    SELECT id_batch, remaining_stock
                    FROM product_batches
                    WHERE expiry_date < CURRENT_DATE AND remaining_stock > 0
                    FOR UPDATE
                ),
                expired AS (
                    UPDATE product_batches b
                    SET remaining_stock = 0
                    FROM candidates c
                    WHERE b.id_batch = c.id_batch
                    RETURNING b.id_batch, c.remaining_stock AS old_stock
                )
                INSERT INTO stock_movements (id_batch, movement_type, quantity, notes)
                SELECT id_batch, 'EXPIRED', old_stock, 'Stok otomatis dikurangi karena kedaluwarsa'
                FROM expired
            """)
        conn.commit()
    finally:
        conn.close()

@app.before_request
def automatic_expiry_check():
    if request.endpoint != "static":
        try:
            expire_stock()
        except Exception:
            # Halaman login tetap dapat dibuka saat database belum disiapkan.
            pass

def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if "user" not in session:
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapper

def roles(*allowed):
    def deco(fn):
        @wraps(fn)
        @login_required
        def wrapper(*args, **kwargs):
            if session["user"]["role"] not in allowed:
                flash("Anda tidak memiliki akses ke halaman tersebut.", "error")
                return redirect(url_for("dashboard"))
            return fn(*args, **kwargs)
        return wrapper
    return deco

@app.route("/")
def index():
    return redirect(url_for("dashboard") if "user" in session else url_for("login"))

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = query("SELECT * FROM users WHERE username=%s AND is_active=TRUE", (username,), one=True)
        if user and check_password_hash(user["password_hash"], password):
            session["user"] = {"id": user["id_user"], "username": user["username"], "role": user["role"]}
            return redirect(url_for("dashboard"))
        flash("Username atau password salah.", "error")
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

@app.route("/dashboard")
@login_required
def dashboard():
    return redirect(url_for("admin_dashboard" if session["user"]["role"] == "admin" else "cashier_dashboard"))

@app.route("/admin/dashboard")
@roles("admin")
def admin_dashboard():
    stats = query("""
        SELECT (SELECT COUNT(*) FROM products) AS products,
          (SELECT COALESCE(SUM(remaining_stock),0) FROM product_batches WHERE expiry_date >= CURRENT_DATE) AS stock,
          (SELECT COUNT(*) FROM product_batches WHERE remaining_stock > 0 AND expiry_date BETWEEN CURRENT_DATE AND CURRENT_DATE + 7) AS expiring,
          (SELECT COUNT(*) FROM sales WHERE sale_date::date=CURRENT_DATE) AS sales_today,
          (SELECT COALESCE(SUM(total),0) FROM sales WHERE sale_date::date=CURRENT_DATE) AS revenue,
          (SELECT COUNT(*) FROM users WHERE role='cashier' AND is_active=TRUE) AS cashiers
    """, one=True)
    batches = query("""SELECT b.id_batch,p.product_name,b.expiry_date,b.remaining_stock,
          (b.expiry_date-CURRENT_DATE) AS days_left
        FROM product_batches b JOIN products p USING(id_product)
        WHERE b.remaining_stock>0 AND b.expiry_date<=CURRENT_DATE+30
        ORDER BY b.expiry_date LIMIT 8""")

    # Rentang grafik disesuaikan dengan filter yang dipilih.
    chart_periods = {
        "day": ("day", "6 days", "1 day", "DD Mon", "HARIAN"),
        "week": ("week", "7 weeks", "1 week", "DD Mon", "MINGGUAN"),
        "month": ("month", "11 months", "1 month", "Mon YYYY", "BULANAN"),
        "year": ("year", "4 years", "1 year", "YYYY", "TAHUNAN"),
    }
    period = request.args.get("period", "day")
    if period not in chart_periods:
        period = "day"
    unit, lookback, step, label_format, period_label = chart_periods[period]
    revenue_rows = query(f"""
        SELECT to_char(d.period_start, %s) AS label,
               COALESCE(SUM(s.total),0) AS revenue
        FROM generate_series(
            date_trunc('{unit}', CURRENT_DATE) - interval '{lookback}',
            date_trunc('{unit}', CURRENT_DATE),
            interval '{step}'
        ) AS d(period_start)
        LEFT JOIN sales s
          ON date_trunc('{unit}', s.sale_date) = d.period_start
        GROUP BY d.period_start
        ORDER BY d.period_start
    """, (label_format,))

    top_products = query("""SELECT p.product_name, COALESCE(SUM(sd.quantity),0) AS qty
        FROM sale_details sd JOIN product_batches b USING(id_batch)
        JOIN products p USING(id_product) JOIN sales s USING(id_sale)
        WHERE s.sale_date >= CURRENT_DATE-30
        GROUP BY p.id_product,p.product_name ORDER BY qty DESC LIMIT 5""")
    recent = query("""SELECT s.id_sale,s.sale_date,s.total,s.payment_method,u.username
        FROM sales s JOIN users u USING(id_user)
        ORDER BY s.id_sale DESC LIMIT 10""")
    return render_template("admin_dashboard.html", stats=stats, batches=batches,
        chart_labels=[r['label'] for r in revenue_rows],
        chart_values=[float(r['revenue']) for r in revenue_rows],
        chart_period=period, chart_period_label=period_label,
        product_labels=[r['product_name'] for r in top_products],
        product_values=[int(r['qty']) for r in top_products], recent=recent)

@app.route("/cashier/dashboard")
@roles("cashier")
def cashier_dashboard():
    uid = session["user"]["id"]
    stats = query("""SELECT COUNT(*) AS sales_today,
        COALESCE(SUM(total),0) AS revenue_today,
        (SELECT COUNT(*) FROM sales WHERE id_user=%s) AS total_transactions
        FROM sales WHERE id_user=%s AND sale_date::date=CURRENT_DATE""", (uid,uid), one=True)
    daily = query("""SELECT to_char(d.day,'DD Mon') AS label, COALESCE(SUM(s.total),0) AS revenue
        FROM generate_series(CURRENT_DATE-6,CURRENT_DATE,interval '1 day') d(day)
        LEFT JOIN sales s ON s.sale_date::date=d.day::date AND s.id_user=%s
        GROUP BY d.day ORDER BY d.day""", (uid,))
    recent = query("SELECT id_sale,sale_date,total,payment_method FROM sales WHERE id_user=%s ORDER BY id_sale DESC LIMIT 6", (uid,))
    return render_template("cashier_dashboard.html", stats=stats, recent=recent,
        chart_labels=[r['label'] for r in daily], chart_values=[float(r['revenue']) for r in daily])

@app.route("/products", methods=["GET", "POST"])
@roles("admin")
def products():
    if request.method == "POST":
        query("""INSERT INTO products(id_category,product_name,selling_price)
                 VALUES(%s,%s,%s)""",
              (request.form["category"], request.form["name"], request.form["price"]), commit=True)
        flash("Produk berhasil ditambahkan.", "success")
        return redirect(url_for("products"))
    rows = query("""SELECT p.*,c.category_name FROM products p
                    LEFT JOIN categories c USING(id_category) ORDER BY p.id_product DESC""")
    categories = query("SELECT * FROM categories ORDER BY category_name")
    return render_template("products.html", rows=rows, categories=categories)

@app.route("/products/<int:item_id>/edit", methods=["GET", "POST"])
@roles("admin")
def edit_product(item_id):
    if request.method == "POST":
        query("""UPDATE products SET id_category=%s,product_name=%s,selling_price=%s
                 WHERE id_product=%s""",
              (request.form["category"], request.form["name"], request.form["price"], item_id), commit=True)
        flash("Produk diperbarui.", "success")
        return redirect(url_for("products"))
    item = query("SELECT * FROM products WHERE id_product=%s", (item_id,), one=True)
    categories = query("SELECT * FROM categories ORDER BY category_name")
    return render_template("edit_product.html", item=item, categories=categories)

@app.route("/products/<int:item_id>/delete", methods=["POST"])
@roles("admin")
def delete_product(item_id):
    try:
        query("DELETE FROM products WHERE id_product=%s", (item_id,), commit=True)
        flash("Produk dihapus.", "success")
    except psycopg2.errors.ForeignKeyViolation:
        flash("Produk tidak bisa dihapus karena sudah memiliki riwayat transaksi/stok.", "error")
    return redirect(url_for("products"))

@app.route("/categories", methods=["GET", "POST"])
@roles("admin")
def categories():
    if request.method == "POST":
        query("INSERT INTO categories(category_name) VALUES(%s)", (request.form["name"],), commit=True)
        return redirect(url_for("categories"))
    rows = query("SELECT * FROM categories ORDER BY id_category DESC")
    return render_template("simple_crud.html", title="Kategori", rows=rows, field="category_name",
                           add_url=url_for("categories"), delete_base="/categories", edit_base="/categories",
                           show_edit=False)

@app.route("/categories/<int:item_id>/delete", methods=["POST"])
@roles("admin")
def delete_category(item_id):
    query("DELETE FROM categories WHERE id_category=%s", (item_id,), commit=True)
    return redirect(url_for("categories"))

@app.route("/suppliers", methods=["GET", "POST"])
@roles("admin")
def suppliers():
    if request.method == "POST":
        query("INSERT INTO suppliers(supplier_name,phone) VALUES(%s,%s)",
              (request.form["name"], request.form.get("phone","")), commit=True)
        return redirect(url_for("suppliers"))
    rows = query("SELECT * FROM suppliers ORDER BY id_supplier DESC")
    return render_template("suppliers.html", rows=rows)

@app.route("/suppliers/<int:item_id>/delete", methods=["POST"])
@roles("admin")
def delete_supplier(item_id):
    query("DELETE FROM suppliers WHERE id_supplier=%s", (item_id,), commit=True)
    return redirect(url_for("suppliers"))

@app.route("/discounts", methods=["GET", "POST"])
@roles("admin")
def discounts():
    if request.method == "POST":
        query("""INSERT INTO discount_rules(id_product,min_days,max_days,discount_percent)
                 VALUES(%s,%s,%s,%s)""",
              (request.form["product"], request.form["min_days"], request.form["max_days"],
               request.form["discount"]), commit=True)
        return redirect(url_for("discounts"))
    rows = query("""SELECT d.*,p.product_name FROM discount_rules d
                    JOIN products p USING(id_product) ORDER BY d.min_days""")
    products_list = query("SELECT * FROM products ORDER BY product_name")
    return render_template("discounts.html", rows=rows, products=products_list)

@app.route("/discounts/<int:item_id>/delete", methods=["POST"])
@roles("admin")
def delete_discount(item_id):
    query("DELETE FROM discount_rules WHERE id_rule=%s", (item_id,), commit=True)
    return redirect(url_for("discounts"))

@app.route("/purchases", methods=["GET", "POST"])
@roles("admin")
def purchases():
    if request.method == "POST":
        conn = db()
        try:
            with conn.cursor() as cur:
                cur.execute("INSERT INTO purchases(id_supplier,id_user) VALUES(%s,%s) RETURNING id_purchase",
                            (request.form["supplier"], session["user"]["id"]))
                purchase_id = cur.fetchone()["id_purchase"]
                cur.execute("""INSERT INTO product_batches(id_product,id_purchase,expiry_date,initial_stock,remaining_stock)
                               VALUES(%s,%s,%s,%s,%s) RETURNING id_batch""",
                            (request.form["product"], purchase_id, request.form["expiry"],
                             request.form["quantity"], request.form["quantity"]))
                batch_id = cur.fetchone()["id_batch"]
                cur.execute("""INSERT INTO stock_movements(id_batch,movement_type,quantity,notes)
                               VALUES(%s,'IN',%s,'Stok masuk dari pembelian')""",
                            (batch_id, request.form["quantity"]))
            conn.commit()
            flash("Pembelian dan batch stok berhasil dicatat.", "success")
        except:
            conn.rollback()
            raise
        finally:
            conn.close()
        return redirect(url_for("purchases"))
    rows = query("""SELECT pu.id_purchase,pu.purchase_date,s.supplier_name,u.username,
                    COUNT(b.id_batch) AS batch_count
                    FROM purchases pu JOIN suppliers s USING(id_supplier)
                    JOIN users u USING(id_user) LEFT JOIN product_batches b USING(id_purchase)
                    GROUP BY pu.id_purchase,s.supplier_name,u.username ORDER BY pu.id_purchase DESC""")
    suppliers_list = query("SELECT * FROM suppliers ORDER BY supplier_name")
    products_list = query("SELECT * FROM products ORDER BY product_name")
    return render_template("purchases.html", rows=rows, suppliers=suppliers_list, products=products_list)

@app.route("/stock")
@roles("admin")
def stock():
    rows = query("""SELECT b.*,p.product_name,
                    CASE WHEN b.expiry_date<CURRENT_DATE THEN 'Expired'
                         WHEN b.expiry_date<=CURRENT_DATE+7 THEN 'Segera expired'
                         ELSE 'Aman' END AS status
                    FROM product_batches b JOIN products p USING(id_product)
                    ORDER BY b.expiry_date""")
    return render_template("stock.html", rows=rows)

def get_cart_items(cart):
    """Ambil detail batch yang ada di keranjang sesi."""
    if not cart:
        return []
    batch_ids = [int(item["batch_id"]) for item in cart]
    rows = query("""SELECT b.id_batch,b.id_product,p.product_name,p.selling_price,
                           b.expiry_date,b.remaining_stock,
                           COALESCE((SELECT MAX(d.discount_percent)
                             FROM discount_rules d
                             WHERE d.id_product=p.id_product
                               AND (b.expiry_date-CURRENT_DATE) BETWEEN d.min_days AND d.max_days),0)
                             AS discount_percent
                    FROM product_batches b JOIN products p USING(id_product)
                    WHERE b.id_batch = ANY(%s)
                      AND b.remaining_stock > 0
                      AND b.expiry_date >= CURRENT_DATE
                    ORDER BY b.expiry_date""", (batch_ids,))
    quantities = {int(item["batch_id"]): int(item["quantity"]) for item in cart}
    for row in rows:
        row["cart_quantity"] = quantities.get(row["id_batch"], 0)
    return rows


@app.route("/sales", methods=["GET", "POST"])
@roles("admin", "cashier")
def sales():
    if request.method == "POST":
        batch_id = int(request.form.get("batch_id", 0))
        qty = int(request.form.get("quantity", 0))
        batch = query("""SELECT id_batch,remaining_stock,expiry_date
                         FROM product_batches WHERE id_batch=%s""", (batch_id,), one=True)
        if not batch or batch["expiry_date"] < date.today() or batch["remaining_stock"] <= 0:
            flash("Batch tidak tersedia atau sudah kedaluwarsa.", "error")
            return redirect(url_for("sales"))
        if qty <= 0:
            flash("Jumlah produk harus lebih dari nol.", "error")
            return redirect(url_for("sales"))
        cart = session.get("cart", [])
        existing = next((item for item in cart if int(item["batch_id"]) == batch_id), None)
        current_qty = int(existing["quantity"]) if existing else 0
        if current_qty + qty > batch["remaining_stock"]:
            flash("Jumlah melebihi stok yang tersedia.", "error")
            return redirect(url_for("sales"))
        if existing:
            existing["quantity"] = current_qty + qty
        else:
            cart.append({"batch_id": batch_id, "quantity": qty})
        session["cart"] = cart
        session.modified = True
        flash("Produk ditambahkan ke keranjang.", "success")
        return redirect(url_for("sales"))

    batches = query("""SELECT b.id_batch,p.product_name,p.selling_price,c.category_name,
                       b.expiry_date,b.remaining_stock,
                       COALESCE((SELECT MAX(d.discount_percent) FROM discount_rules d
                         WHERE d.id_product=p.id_product
                         AND (b.expiry_date-CURRENT_DATE) BETWEEN d.min_days AND d.max_days),0) AS discount_percent
                       FROM product_batches b JOIN products p USING(id_product)
                       LEFT JOIN categories c USING(id_category)
                       WHERE b.remaining_stock>0 AND b.expiry_date>=CURRENT_DATE
                       ORDER BY b.expiry_date""")
    cart = session.get("cart", [])
    cart_items = get_cart_items(cart)
    valid_ids = {row["id_batch"] for row in cart_items}
    if len(valid_ids) != len(cart):
        session["cart"] = [item for item in cart if int(item["batch_id"]) in valid_ids]
        session.modified = True
    history_sql = """SELECT s.id_sale,s.sale_date,s.total,s.payment_method,u.username
                     FROM sales s JOIN users u USING(id_user)"""
    if session["user"]["role"] == "admin":
        history = query(history_sql + " ORDER BY s.id_sale DESC LIMIT 20")
    else:
        history = query(history_sql + " WHERE s.id_user=%s ORDER BY s.id_sale DESC LIMIT 20",
                        (session["user"]["id"],))
    return render_template("sales.html", batches=batches, cart_items=cart_items, history=history)


@app.route("/sales/cart/update", methods=["POST"])
@roles("admin", "cashier")
def update_cart():
    batch_id = int(request.form.get("batch_id", 0))
    qty = int(request.form.get("quantity", 0))
    cart = session.get("cart", [])
    item = next((entry for entry in cart if int(entry["batch_id"]) == batch_id), None)
    if item is None:
        flash("Produk tidak ditemukan di keranjang.", "error")
    elif qty <= 0:
        session["cart"] = [entry for entry in cart if int(entry["batch_id"]) != batch_id]
        session.modified = True
        flash("Produk dihapus dari keranjang.", "success")
    else:
        batch = query("SELECT remaining_stock FROM product_batches WHERE id_batch=%s", (batch_id,), one=True)
        if not batch or qty > batch["remaining_stock"]:
            flash("Jumlah melebihi stok yang tersedia.", "error")
        else:
            item["quantity"] = qty
            session["cart"] = cart
            session.modified = True
            flash("Keranjang diperbarui.", "success")
    return redirect(url_for("sales"))


@app.route("/sales/cart/remove", methods=["POST"])
@roles("admin", "cashier")
def remove_cart_item():
    batch_id = int(request.form.get("batch_id", 0))
    session["cart"] = [item for item in session.get("cart", [])
                       if int(item["batch_id"]) != batch_id]
    session.modified = True
    flash("Produk dihapus dari keranjang.", "success")
    return redirect(url_for("sales"))


@app.route("/sales/checkout", methods=["GET", "POST"])
@roles("admin", "cashier")
def checkout():
    cart = session.get("cart", [])
    if not cart:
        flash("Keranjang masih kosong.", "error")
        return redirect(url_for("sales"))

    if request.method == "GET":
        items = get_cart_items(cart)
        if not items:
            session.pop("cart", None)
            flash("Stok pada keranjang sudah tidak tersedia.", "error")
            return redirect(url_for("sales"))
        subtotal = Decimal("0")
        total_discount = Decimal("0")
        for item in items:
            line_subtotal = Decimal(str(item["selling_price"])) * item["cart_quantity"]
            line_discount = (line_subtotal * Decimal(str(item["discount_percent"])) /
                             Decimal("100")).quantize(Decimal("0.01"))
            item["line_subtotal"] = line_subtotal
            item["line_discount"] = line_discount
            item["line_total"] = line_subtotal - line_discount
            subtotal += line_subtotal
            total_discount += line_discount
        return render_template("checkout.html", items=items, subtotal=subtotal,
                               total_discount=total_discount, total=subtotal-total_discount)

    payment_method = request.form.get("payment_method", "").lower()
    if payment_method not in ("qris", "transfer", "cash"):
        flash("Pilih metode pembayaran yang tersedia.", "error")
        return redirect(url_for("checkout"))

    conn = db()
    try:
        with conn.cursor() as cur:
            batch_ids = [int(item["batch_id"]) for item in cart]
            cur.execute("""SELECT b.*,p.selling_price,p.product_name
                           FROM product_batches b JOIN products p USING(id_product)
                           WHERE b.id_batch = ANY(%s)
                           ORDER BY b.id_batch FOR UPDATE OF b""", (batch_ids,))
            locked_batches = {row["id_batch"]: row for row in cur.fetchall()}
            prepared = []
            total = Decimal("0")
            for cart_item in cart:
                batch_id = int(cart_item["batch_id"])
                qty = int(cart_item["quantity"])
                batch = locked_batches.get(batch_id)
                if (not batch or batch["expiry_date"] < date.today()
                        or qty <= 0 or qty > batch["remaining_stock"]):
                    raise ValueError("Stok tidak cukup atau batch sudah kedaluwarsa. Periksa kembali keranjang.")
                days = (batch["expiry_date"] - date.today()).days
                cur.execute("""SELECT discount_percent FROM discount_rules
                               WHERE id_product=%s AND %s BETWEEN min_days AND max_days
                               ORDER BY discount_percent DESC LIMIT 1""", (batch["id_product"], days))
                rule = cur.fetchone()
                discount_pct = Decimal(str(rule["discount_percent"])) if rule else Decimal("0")
                subtotal = Decimal(str(batch["selling_price"])) * qty
                discount_amount = (subtotal * discount_pct / Decimal("100")).quantize(Decimal("0.01"))
                line_total = subtotal - discount_amount
                total += line_total
                prepared.append((batch_id, qty, discount_amount, line_total))
            cur.execute("""INSERT INTO sales(id_user,total,payment_method)
                           VALUES(%s,%s,%s) RETURNING id_sale""",
                        (session["user"]["id"], total, payment_method))
            sale_id = cur.fetchone()["id_sale"]
            for batch_id, qty, discount_amount, line_total in prepared:
                cur.execute("""INSERT INTO sale_details(id_sale,id_batch,quantity,discount)
                               VALUES(%s,%s,%s,%s)""",
                            (sale_id, batch_id, qty, discount_amount))
                cur.execute("""UPDATE product_batches
                               SET remaining_stock=remaining_stock-%s WHERE id_batch=%s""",
                            (qty, batch_id))
                cur.execute("""INSERT INTO stock_movements(id_batch,movement_type,quantity,notes)
                               VALUES(%s,'OUT',%s,'Stok keluar karena penjualan')""",
                            (batch_id, qty))
        conn.commit()
        session.pop("cart", None)
        flash(f"Transaksi #{sale_id} berhasil. Total bayar: Rp {total:,.0f}", "success")
    except Exception as e:
        conn.rollback()
        flash(str(e), "error")
    finally:
        conn.close()
    return redirect(url_for("sales"))


@app.route("/users", methods=["GET", "POST"])
@roles("admin")
def users():
    if request.method == "POST":
        query("""INSERT INTO users(username,password_hash,role)
                 VALUES(%s,%s,%s)""",
              (request.form["username"], generate_password_hash(request.form["password"]), request.form["role"]),
              commit=True)
        return redirect(url_for("users"))
    rows = query("SELECT id_user,username,role,is_active FROM users ORDER BY id_user")
    return render_template("users.html", rows=rows)

@app.route("/users/<int:item_id>/delete", methods=["POST"])
@roles("admin")
def delete_user(item_id):
    if item_id == session["user"]["id"]:
        flash("Anda tidak dapat menonaktifkan akun sendiri.", "error")
    else:
        query("UPDATE users SET is_active=FALSE WHERE id_user=%s", (item_id,), commit=True)
    return redirect(url_for("users"))

@app.cli.command("expire-stock")
def expire_stock_command():
    """Jalankan pemeriksaan batch expired secara manual/terjadwal."""
    expire_stock()
    print("Pemeriksaan stok expired selesai.")

if __name__ == "__main__":
    app.run(debug=True)
