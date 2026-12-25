from dataclasses import asdict, dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from sqlalchemy import bindparam, delete, func, literal, select, text
from sqlalchemy.dialects.sqlite import insert

from database import Account, ClearedWifiCode, Session, WifiCard, WifiCategory, WifiSale


def list_categories():
    with Session() as db:
        return db.execute(
            select(WifiCategory.id, WifiCategory.name, func.count(WifiCard.id).label("remaining"))
            .outerjoin(WifiCard)
            .group_by(WifiCategory.id)
            .order_by(WifiCategory.id)
        ).all()


def add_category(name):
    name = name.strip()
    if not name:
        raise ValueError("اكتب اسم الفئة.")
    with Session.begin() as db:
        result = db.execute(
            insert(WifiCategory.__table__).values(name=name)
            .on_conflict_do_nothing(index_elements=["name"])
        )
        if not result.rowcount:
            raise ValueError("توجد فئة بهذا الاسم.")
        return result.inserted_primary_key[0]


def clear_cards(category_id):
    with Session.begin() as db:
        db.execute(delete(WifiCard).where(WifiCard.category_id == category_id))


def delete_category(category_id):
    with Session.begin() as db:
        db.execute(delete(WifiCard).where(WifiCard.category_id == category_id))
        db.execute(delete(WifiCategory).where(WifiCategory.id == category_id))


def read_codes(filename):
    data = Path(filename).read_bytes()
    encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    try:
        return data.decode(encoding).splitlines()
    except UnicodeDecodeError:
        raise ValueError("تعذر قراءة الرموز. احفظ الملف بترميز UTF-8 ثم أعد المحاولة.") from None


def _fingerprint(code):
    return sha256(code.encode("utf-8")).hexdigest()


def add_cards(category_id, lines):
    codes = [line.strip() for line in lines if line.strip()]
    if not codes:
        raise ValueError("لم يتم إدخال أي رمز للكروت.")
    if any(not code.isprintable() for code in codes):
        raise ValueError("تأكد من أن كل سطر يحتوي على رمز كرت واحد دون محارف تحكم.")
    with Session.begin() as db:
        # Keep the category in place until the entire import has been committed.
        db.execute(text("BEGIN IMMEDIATE"))
        if db.get(WifiCategory, category_id) is None:
            raise ValueError("لم تعد الفئة موجودة.")
        # Re-importing a file must not put previously sold codes back in stock.
        code = bindparam("new_code")
        unsold = select(literal(category_id), code).where(
            ~select(WifiSale.id).where(WifiSale.code == code).exists(),
            ~select(ClearedWifiCode.fingerprint).where(
                ClearedWifiCode.fingerprint == bindparam("fingerprint")
            ).exists(),
        )
        statement = (
            insert(WifiCard.__table__).from_select(["category_id", "code"], unsold)
            .on_conflict_do_nothing(index_elements=["code"])
        )
        result = db.execute(statement, [
            {"new_code": value, "fingerprint": _fingerprint(value)} for value in codes
        ])
        return result.rowcount, len(codes) - result.rowcount


@dataclass(frozen=True)
class WifiReceipt:
    code: str
    category: str
    phone: str
    customer: str
    date: datetime

    def details(self):
        rows = [("الفئة", self.category)]
        if self.customer:
            rows.append(("اسم العميل", self.customer))
        rows.append(("رقم الهاتف", self.phone))
        rows.append(("التاريخ والوقت", self.date.strftime("%d/%m/%Y %I:%M %p")))
        return rows

    def summary(self):
        rows = [("رقم البطاقة", self.code), *self.details()]
        return "\n".join(f"{label}: {value}" for label, value in rows)


def list_sales():
    with Session() as db:
        rows = db.execute(
            select(WifiSale.code, WifiSale.category, WifiSale.phone, WifiSale.customer, WifiSale.date)
            .order_by(WifiSale.id.desc())
        )
        return [WifiReceipt(**row) for row in rows.mappings()]


def clear_sales():
    with Session.begin() as db:
        db.execute(text("BEGIN IMMEDIATE"))
        # Preserve duplicate detection without retaining receipts or customer data.
        codes = db.scalars(select(WifiSale.code))
        for batch in codes.partitions(500):
            db.execute(
                insert(ClearedWifiCode.__table__).on_conflict_do_nothing(),
                [{"fingerprint": _fingerprint(code)} for code in batch],
            )
        db.execute(delete(WifiSale))


def sell_card(category_id, phone, account_id=None):
    phone = phone.strip()
    digits = phone.removeprefix("+").translate(str.maketrans("", "", " ()-"))
    if not digits.isdecimal():
        raise ValueError("اكتب رقم هاتف صحيحًا.")
    with Session.begin() as db:
        # Reserve the write lock before selecting so two sales cannot issue the same code.
        db.execute(text("BEGIN IMMEDIATE"))
        customer = ""
        if account_id is not None:
            account = db.get(Account, account_id)
            if account is None:
                raise ValueError("لم يعد العميل المحدد موجودًا.")
            customer = account.name
        category = db.get(WifiCategory, category_id)
        if category is None:
            raise ValueError("لم تعد الفئة موجودة.")
        card = db.scalar(
            select(WifiCard).where(WifiCard.category_id == category_id)
            .order_by(WifiCard.id).limit(1)
        )
        if card is None:
            raise ValueError("لا توجد كروت متبقية في هذه الفئة.")
        receipt = WifiReceipt(card.code, category.name, phone, customer, datetime.now())
        db.add(WifiSale(**asdict(receipt)))
        db.delete(card)
        return receipt
