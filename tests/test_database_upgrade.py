import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine, event, inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "accountant"))
with patch("sqlalchemy.create_engine", return_value=create_engine("sqlite://")):
    import database
    import wifi


# Keep the pre-Wi-Fi schema independent of the application's current models.
LEGACY = """
CREATE TABLE accounts (id INTEGER PRIMARY KEY, name VARCHAR NOT NULL, phone VARCHAR NOT NULL,
    active BOOLEAN, maximum FLOAT, notes TEXT, date DATETIME);
CREATE TABLE payments (id INTEGER PRIMARY KEY, date DATETIME, amount FLOAT, phone VARCHAR,
    notes TEXT, account_id INTEGER REFERENCES accounts(id));
CREATE TABLE products (id INTEGER PRIMARY KEY, name VARCHAR, price FLOAT, phone VARCHAR,
    date DATETIME, account_id INTEGER REFERENCES accounts(id));
CREATE TABLE notifications (id INTEGER PRIMARY KEY, title VARCHAR, body TEXT,
    account_id INTEGER REFERENCES accounts(id));
INSERT INTO accounts VALUES (7,'عميل تجريبي','00123',1,100,'ملاحظة','2024-01-01 10:00:00');
INSERT INTO products VALUES (3,'منتج',25.75,'00123','2024-01-01 10:30:00',7);
INSERT INTO payments VALUES (6,'2024-01-01 11:00:00',10.5,'00123','دفعة',7);
INSERT INTO notifications VALUES (2,'إشعار','تفاصيل',7);
"""


def account_rows(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return [db.execute(f"SELECT * FROM {name}").fetchall()
                for name in ("accounts", "products", "payments", "notifications")]


class DatabaseUpgradeTests(unittest.TestCase):
    def setUp(self):
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as file:
            self.path = Path(file.name)
        self.addCleanup(self.path.unlink)
        self.addCleanup(self.remove_backups)
        self.engine = create_engine(f"sqlite:///{self.path}")
        self.addCleanup(self.engine.dispose)
        self.sessions = sessionmaker(bind=self.engine)
        sessions = patch.object(wifi, "Session", self.sessions)
        sessions.start()
        self.addCleanup(sessions.stop)

    def backups(self):
        return list(self.path.parent.glob(f"{self.path.stem}.pre-wifi-*.db"))

    def remove_backups(self):
        for path in self.backups():
            path.unlink()

    def legacy_database(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript(LEGACY)
        return account_rows(self.path)

    def test_upgrade_and_restart(self):
        original = self.legacy_database()
        self.assertTrue(database.initialize_database(self.engine))
        self.assertEqual(len(self.backups()), 1)
        self.assertEqual(account_rows(self.backups()[0]), original)
        with self.sessions() as db:
            self.assertEqual(db.get(database.Account, 7).total, 15.25)
        category = wifi.add_category("ساعة")
        wifi.add_cards(category, ["0001", "0002"])
        receipt = wifi.sell_card(category, "00123", 7)
        self.engine.dispose()
        self.assertTrue(database.initialize_database(self.engine))
        self.assertEqual(len(self.backups()), 1)
        self.assertEqual(account_rows(self.path), original)
        self.assertEqual(wifi.list_categories()[0].remaining, 1)
        self.assertEqual(wifi.list_sales(), [receipt])

    def test_inventory_before_sales_history(self):
        self.legacy_database()
        database.WifiCategory.__table__.create(self.engine)
        database.WifiCard.__table__.create(self.engine)
        with self.engine.begin() as conn:
            conn.exec_driver_sql("INSERT INTO wifi_categories VALUES (3, 'يوم')")
            conn.exec_driver_sql("INSERT INTO wifi_cards VALUES (4, 3, '009')")
        self.assertTrue(database.initialize_database(self.engine))
        self.assertEqual(wifi.list_sales(), [])
        self.assertEqual(wifi.sell_card(3, "0123").code, "009")

    def test_upgrade_existing_sales_before_history_clearing(self):
        self.legacy_database()
        database.Base.metadata.create_all(self.engine, tables=[
            database.WifiCategory.__table__, database.WifiCard.__table__, database.WifiSale.__table__,
        ])
        with self.engine.begin() as conn:
            conn.exec_driver_sql("INSERT INTO wifi_categories VALUES (1, 'ساعة')")
            conn.exec_driver_sql("INSERT INTO wifi_cards VALUES (1, 1, '008')")
            conn.exec_driver_sql("INSERT INTO wifi_sales VALUES (1, '007', 'ساعة', '123', '', '2025-01-01 12:00:00')")
        self.assertTrue(database.initialize_database(self.engine))
        self.assertEqual(wifi.list_sales()[0].code, "007")
        self.assertEqual(wifi.list_categories()[0].remaining, 1)
        wifi.clear_sales()
        self.assertEqual(wifi.add_cards(1, ["007"]), (0, 1))
        self.assertTrue(database.initialize_database(self.engine))
        self.assertEqual(len(self.backups()), 1)

    def test_failed_upgrade_rolls_back_and_retries(self):
        original = self.legacy_database()

        def fail_create(conn, cursor, sql, params, context, many):
            if "CREATE TABLE wifi_cards" in sql:
                raise OperationalError(sql, params, sqlite3.OperationalError("disk full"))

        event.listen(self.engine, "before_cursor_execute", fail_create)
        self.assertFalse(database.initialize_database(self.engine))
        self.assertFalse(any(name.startswith("wifi_") for name in inspect(self.engine).get_table_names()))
        self.assertEqual(account_rows(self.path), original)
        with self.sessions() as db:
            self.assertEqual(db.get(database.Account, 7).total, 15.25)
        event.remove(self.engine, "before_cursor_execute", fail_create)
        with patch.object(database, "engine", self.engine), patch.object(database, "wifi_ready", False):
            database.ensure_wifi_ready()
            self.assertTrue(database.wifi_ready)
        self.assertEqual(wifi.list_categories(), [])

    def test_backup_failure_preserves_old_database(self):
        original = self.legacy_database()
        with patch.object(database, "backup_before_wifi", side_effect=PermissionError):
            self.assertFalse(database.initialize_database(self.engine))
        self.assertEqual(account_rows(self.path), original)
        self.assertEqual(len(inspect(self.engine).get_table_names()), 4)

    def test_new_installation_needs_no_backup(self):
        self.assertTrue(database.initialize_database(self.engine))
        self.assertEqual(self.backups(), [])
        self.assertEqual(wifi.list_sales(), [])
