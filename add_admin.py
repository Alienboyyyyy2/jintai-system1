"""
直接SQLiteにユーザーを追加するシンプルスクリプト
"""
import sqlite3
import os
import bcrypt as _bcrypt

def make_hash(pw):
    salt = _bcrypt.gensalt()
    return _bcrypt.hashpw(pw.encode("utf-8"), salt).decode("utf-8")

DB_PATH = os.path.join(os.path.dirname(__file__), "attendance.db")

def run():
    if not os.path.exists(DB_PATH):
        print("❌ attendance.db が見つかりません")
        return

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    # ── company ──────────────────────────────
    cur.execute("SELECT id FROM companies LIMIT 1")
    row = cur.fetchone()
    if row:
        company_id = row[0]
        print(f"✅ 企業あり: id={company_id}")
    else:
        cur.execute("INSERT INTO companies (name, code) VALUES (?, ?)",
                    ("株式会社サンプル", "SAMPLE001"))
        company_id = cur.lastrowid
        print(f"✅ 企業作成: id={company_id}")

    # ── site ─────────────────────────────────
    cur.execute("SELECT id FROM sites LIMIT 1")
    row = cur.fetchone()
    if row:
        site_id = row[0]
        print(f"✅ 現場あり: id={site_id}")
    else:
        cur.execute("""
            INSERT INTO sites (company_id, name, code, location,
                               latitude, longitude, gps_radius_meters, is_active)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1)
        """, (company_id, "東京本社", "TOKYO", "東京都千代田区", 35.6762, 139.6503, 200))
        site_id = cur.lastrowid
        print(f"✅ 現場作成: id={site_id}")

    # ── users カラム確認 ────────────────────
    cur.execute("PRAGMA table_info(users)")
    columns = [r[1] for r in cur.fetchall()]

    cur.execute("SELECT email FROM users")
    existing = [r[0] for r in cur.fetchall()]
    print(f"👥 既存ユーザー: {existing}")

    # ── ユーザー追加 ─────────────────────────
    users_to_add = [
        ("管理者 太郎",   "admin@example.com",   "admin1234",   "ADMIN",        "EMP001"),
        ("現場 花子",     "manager@example.com", "manager1234", "SITE_MANAGER", "EMP002"),
        ("スタッフ 一郎", "staff1@example.com",  "staff1234",   "STAFF",        "EMP003"),
    ]

    added = 0
    for name, email, password, role, emp_code in users_to_add:
        if email in existing:
            print(f"⏭️  スキップ: {email}")
            continue
        hashed = make_hash(password)

        col_names = ["name", "email", "hashed_password", "role"]
        col_vals  = [name, email, hashed, role]

        if "site_id" in columns:
            col_names.append("site_id"); col_vals.append(site_id)
        if "company_id" in columns:
            col_names.append("company_id"); col_vals.append(company_id)
        if "employee_code" in columns:
            col_names.append("employee_code"); col_vals.append(emp_code)
        if "is_active" in columns:
            col_names.append("is_active"); col_vals.append(1)

        sql = f"INSERT INTO users ({', '.join(col_names)}) VALUES ({', '.join(['?']*len(col_vals))})"
        cur.execute(sql, col_vals)
        print(f"✅ 追加: {email}")
        added += 1

    conn.commit()
    conn.close()

    print()
    print("=" * 50)
    print(f"✅ {added}人追加完了！")
    print("=" * 50)
    print("  admin@example.com    / admin1234")
    print("  manager@example.com  / manager1234")
    print("  staff1@example.com   / staff1234")
    print()
    print("次: ./start.sh でサーバー起動")

if __name__ == "__main__":
    run()
