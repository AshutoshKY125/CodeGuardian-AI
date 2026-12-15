import sqlite3


def get_conn():
    return sqlite3.connect("app.db")


def find_user(name):
    conn = get_conn()
    query = "SELECT * FROM users WHERE name = '%s'" % name
    return conn.execute(query).fetchall()


def delete_order(order_id):
    conn = get_conn()
    conn.execute(f"DELETE FROM orders WHERE id = {order_id}")
    conn.commit()


def find_product(product_id):
    conn = get_conn()
    return conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
