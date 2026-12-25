
import paths
from sqlalchemy import create_engine, inspect, Column, Integer, String, Boolean, Float, Text, DateTime, ForeignKey
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, relationship
from sqlalchemy.exc import SQLAlchemyError
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
import os

path = os.path.join(paths.data_path, "accountant.db")
# Create a SQLite database
engine = create_engine(f'sqlite:///{path}')

# Create a session factory
Session = sessionmaker(bind=engine)
session = Session()

# Create a base class for declarative models
Base = declarative_base()

def add_account(name, phone):
	account = Account(name=name, phone=phone, date=datetime.now())
	session.add(account)
	session.commit()
	return account.id

def delete_account(account_id):
	account = session.query(Account).get(account_id)
	session.delete(account)
	session.commit()

def get_accounts():
	accounts = list(session.query(Account))
	return accounts


def get_account_by_id(account_id):
	data = session.query(Account).filter_by(id=account_id)
	return list(data)[0]


# Define the "accounts" model class
class Account(Base):
    __tablename__ = 'accounts'

    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    phone = Column(String, nullable=False)
    active = Column(Boolean, default=True)
    maximum = Column(Float, default=None)
    notes = Column(Text, default="")
    date = Column(DateTime)
    payments = relationship("Payment", back_populates="account", cascade="all, delete")
    products = relationship("Product", back_populates="account", cascade="all, delete")
    notifications = relationship("Notification", back_populates="account", cascade="all, delete")
    @property
    def total(self):
        total_products = sum(product.price for product in self.products)
        total_payments = sum(payment.amount for payment in self.payments)
        return total_products - total_payments

# Define the "payments" model class
class Payment(Base):
    __tablename__ = 'payments'

    id = Column(Integer, primary_key=True)
    date = Column(DateTime, default=datetime.now())
    amount = Column(Float)
    phone = Column(String)
    notes = Column(Text)
    account_id = Column(Integer, ForeignKey('accounts.id'))

    account = relationship("Account", back_populates="payments")
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.date = datetime.now()

# Define the "products" model class
class Product(Base):
    __tablename__ = 'products'

    id = Column(Integer, primary_key=True)
    name = Column(String)
    price = Column(Float)
    phone = Column(String)
    date = Column(DateTime, default=datetime.now())
    account_id = Column(Integer, ForeignKey('accounts.id'))

    account = relationship("Account", back_populates="products")
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.date = datetime.now()


# Define the "notifications" model class
class Notification(Base):
    __tablename__ = 'notifications'

    id = Column(Integer, primary_key=True)
    title = Column(String)
    body = Column(Text)
    account_id = Column(Integer, ForeignKey('accounts.id'))

    account = relationship("Account", back_populates="notifications")


class WifiCategory(Base):
    __tablename__ = "wifi_categories"
    __table_args__ = {"sqlite_autoincrement": True}

    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False, unique=True)


class WifiCard(Base):
    __tablename__ = "wifi_cards"

    id = Column(Integer, primary_key=True)
    category_id = Column(Integer, ForeignKey("wifi_categories.id"), nullable=False, index=True)
    code = Column(String, nullable=False, unique=True)


class WifiSale(Base):
    __tablename__ = "wifi_sales"

    id = Column(Integer, primary_key=True)
    code = Column(String, nullable=False, unique=True)
    category = Column(String, nullable=False)
    phone = Column(String, nullable=False)
    customer = Column(String, nullable=False)
    date = Column(DateTime, nullable=False)


class ClearedWifiCode(Base):
    __tablename__ = "wifi_cleared_codes"

    fingerprint = Column(String(64), primary_key=True)


ACCOUNT_TABLES = [Account.__table__, Product.__table__, Payment.__table__, Notification.__table__]
WIFI_TABLES = [WifiCategory.__table__, WifiCard.__table__, WifiSale.__table__, ClearedWifiCode.__table__]


def backup_before_wifi(connection):
    filename = connection.engine.url.database
    if not filename or filename == ":memory:":
        return
    source = Path(filename)
    prefix = f"{source.stem}.pre-wifi-{datetime.now():%Y%m%d-%H%M%S}-"
    with NamedTemporaryFile(dir=source.parent, prefix=prefix, suffix=".tmp", delete=False) as temp:
        pending = Path(temp.name)
    try:
        # SQLite includes committed WAL changes. Only publish a finished backup.
        connection.exec_driver_sql("VACUUM INTO ?", (str(pending),))
        pending.rename(pending.with_suffix(".db"))
    finally:
        pending.unlink(missing_ok=True)


def initialize_database(bind):
    existing = set(inspect(bind).get_table_names())
    Base.metadata.create_all(bind, tables=ACCOUNT_TABLES, checkfirst=True)
    if all(table.name in existing for table in WIFI_TABLES):
        return True
    try:
        with bind.begin() as connection:
            if existing:
                backup_before_wifi(connection)
            # sqlite3 otherwise commits individual CREATE statements independently.
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            Base.metadata.create_all(connection, tables=WIFI_TABLES, checkfirst=True)
    except (SQLAlchemyError, OSError):
        # Accounts remain usable. Retry when the user next opens the Wi-Fi menu.
        return False
    return True


wifi_ready = initialize_database(engine)


def ensure_wifi_ready():
    global wifi_ready
    if not wifi_ready:
        wifi_ready = initialize_database(engine)
    if not wifi_ready:
        raise ValueError(
            "تعذر تجهيز جداول كروت الوايفاي. تأكد من وجود مساحة كافية وإمكانية الكتابة "
            "في مجلد البيانات، ثم أعد المحاولة. يمكنك متابعة استخدام الحسابات."
        )
