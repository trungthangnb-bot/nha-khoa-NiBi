"""
Script đồng bộ dữ liệu từ Turso Cloud về file SQLite nội bộ trên máy tính (data/nibi.db).
Đảm bảo máy tính phòng khám luôn luôn giữ một bản sao lưu (backup) đầy đủ 100% dữ liệu gốc.
"""
import os
import sys

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

import sqlite3
import libsql_client

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)
from app.db import _get_turso_config

DB_PATH = os.path.join(BASE_DIR, "data", "nibi.db")
BACKUP_PATH = os.path.join(BASE_DIR, "data", "nibi_backup.db")

TURSO_URL, TURSO_TOKEN = _get_turso_config()

def sync_cloud_to_local():
    if not TURSO_URL or not TURSO_TOKEN:
        print("❌ Thiếu cấu hình TURSO_DATABASE_URL hoặc TURSO_AUTH_TOKEN (biến môi trường hoặc turso_config.json).")
        return False
    print("⏳ Đang đồng bộ dữ liệu từ Turso Cloud về máy tính phòng khám...")
    try:
        client = libsql_client.create_client_sync(TURSO_URL, auth_token=TURSO_TOKEN)
    except Exception as e:
        print(f"❌ Không thể kết nối Turso: {e}")
        return False

    tables = ["users", "sessions", "settings", "patients", "treatments", "payments", "appointments", "audit_logs", "supplies", "supply_transactions"]

    local_conn = sqlite3.connect(DB_PATH)
    local_cur = local_conn.cursor()

    try:
        # Disable foreign keys temporarily during sync
        local_cur.execute("PRAGMA foreign_keys=OFF")

        for t in tables:
            # Fetch from Turso
            res = client.execute(f'SELECT * FROM "{t}"')
            cols = res.columns
            rows = res.rows

            # Clear local table
            local_cur.execute(f'DELETE FROM "{t}"')

            # Insert cloud rows into local
            if rows:
                placeholders = ", ".join(["?"] * len(cols))
                col_str = ", ".join([f'"{c}"' for c in cols])
                insert_sql = f'INSERT INTO "{t}" ({col_str}) VALUES ({placeholders})'
                local_cur.executemany(insert_sql, [list(r) for r in rows])

            print(f"  ✅ Bảng {t}: {len(rows)} dòng")

        local_conn.commit()
        local_cur.execute("PRAGMA foreign_keys=ON")
        print("🎉 Đồng bộ hoàn tất! File dữ liệu gốc trên máy tính đã được cập nhật mới nhất.")
        return True
    except Exception as e:
        print(f"❌ Lỗi trong quá trình đồng bộ: {e}")
        local_conn.rollback()
        return False
    finally:
        client.close()
        local_conn.close()

if __name__ == "__main__":
    sync_cloud_to_local()
