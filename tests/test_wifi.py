import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "accountant"))
# database creates tables at import time. Keep that away from the installed database.
with patch("sqlalchemy.create_engine", return_value=create_engine("sqlite://")):
    import database
    import utiles
    import wifi


class WifiTests(unittest.TestCase):
    def temporary_file(self, suffix):
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as file:
            path = Path(file.name)
        self.addCleanup(path.unlink)
        return path

    def setUp(self):
        engine = create_engine(f"sqlite:///{self.temporary_file('.db')}")
        self.addCleanup(engine.dispose)
        database.Base.metadata.create_all(engine)
        self.sessions = sessionmaker(bind=engine)
        sessions = patch.object(wifi, "Session", self.sessions)
        sessions.start()
        self.addCleanup(sessions.stop)
        self.category = wifi.add_category("يوم واحد")

    def test_import_and_delete(self):
        other = wifi.add_category("أسبوع")
        self.assertEqual(wifi.list_categories()[0].remaining, 0)
        self.assertEqual(wifi.add_cards(other, ["ABC"]), (1, 0))
        path = self.temporary_file(".txt")
        path.write_text(" 001 \n\nABC\n001\n002\n", encoding="utf-8-sig")
        self.assertEqual(wifi.add_cards(self.category, wifi.read_codes(path)), (2, 2))
        self.assertEqual([row.remaining for row in wifi.list_categories()], [2, 1])
        wifi.delete_category(self.category)
        self.assertEqual([row.id for row in wifi.list_categories()], [other])
        with self.sessions() as db:
            self.assertEqual(db.query(database.WifiCard).one().code, "ABC")

    def test_bad_inputs_leave_stock_unchanged(self):
        for name in (" ", " يوم واحد "):
            with self.assertRaises(ValueError):
                wifi.add_category(name)
        for codes in ([" "], ["A", "B\x00"]):
            with self.assertRaises(ValueError):
                wifi.add_cards(self.category, codes)
        wifi.add_cards(self.category, ["001"])
        for phone, account_id in [("", None), ("invalid", None), ("12345", 999)]:
            with self.assertRaises(ValueError):
                wifi.sell_card(self.category, phone, account_id)
        self.assertEqual(wifi.list_categories()[0].remaining, 1)
        self.assertEqual(wifi.list_sales(), [])

    def test_clear_cards_keeps_category_other_stock_and_sales(self):
        other = wifi.add_category("أسبوع")
        wifi.add_cards(self.category, ["001", "002", "003"])
        wifi.add_cards(other, ["101"])
        receipt = wifi.sell_card(self.category, "123")
        wifi.clear_cards(self.category)
        self.assertEqual([(c.id, c.remaining) for c in wifi.list_categories()],
                         [(self.category, 0), (other, 1)])
        self.assertEqual(wifi.list_sales(), [receipt])
        self.assertEqual(wifi.add_cards(self.category, ["002", "003"]), (2, 0))

    def test_clear_button_tracks_selection_and_remaining_stock(self):
        from gui.wifi_cards import InventoryDialog

        dialog = Mock(actions=[Mock()])
        dialog.categories.Selection = -1
        InventoryDialog.update_actions(dialog)
        dialog.clear_button.Enable.assert_called_once_with(False)
        dialog.categories.GetClientData.assert_not_called()

        dialog.categories.Selection = 0
        for remaining, enabled in [(0, False), (2, True), (0, False)]:
            dialog.categories.GetClientData.return_value.remaining = remaining
            InventoryDialog.update_actions(dialog)
            dialog.clear_button.Enable.assert_called_with(enabled)
            dialog.actions[0].Enable.assert_called_with(True)

    def test_clear_history_removes_receipts_without_returning_sold_codes(self):
        wifi.add_cards(self.category, ["001", "002", "003"])
        wifi.sell_card(self.category, "123")
        wifi.sell_card(self.category, "456")
        wifi.clear_sales()
        self.assertEqual(wifi.list_sales(), [])
        with self.sessions() as db:
            self.assertEqual(db.query(database.WifiSale).count(), 0)
            self.assertEqual(db.query(database.WifiCard).one().code, "003")
        self.assertEqual(wifi.add_cards(self.category, ["001", "002", "004"]), (1, 2))
        receipt = wifi.sell_card(self.category, "789")
        self.assertEqual(receipt.code, "003")
        self.assertEqual(wifi.list_sales(), [receipt])

    def test_customer_search_matches_partial_names_and_numbers(self):
        from gui.wifi_cards import search_key

        label = search_key("سالم أحمد، +968 9012-٣٤٥٦")
        for query in ("أحمد", "سالم أح", "٩٠١٢", "12345"):
            self.assertIn(search_key(query), label)
        self.assertNotIn(search_key("سعيد"), label)

    def test_guest_sale_consumes_one_code_and_escapes_html(self):
        wifi.add_cards(self.category, ["0001&<A>", "0002"])
        receipt = wifi.sell_card(self.category, "+968 12345678")
        self.assertEqual(receipt.summary().splitlines()[0], "رقم البطاقة: 0001&<A>")
        html = utiles.prepare_receet(receipt)
        self.assertIn("0001&amp;&lt;A&gt;", html)
        self.assertIn("يوم واحد", html)
        self.assertIn("+968 12345678", html)
        self.assertNotIn("اسم العميل", html)
        self.assertNotIn("ريال", html)
        with self.sessions() as db:
            self.assertEqual(db.query(database.WifiCard).one().code, "0002")
            self.assertEqual(db.query(database.Account).count(), 0)

    def test_customer_sale_keeps_account_unchanged(self):
        with self.sessions.begin() as db:
            customer = database.Account(name="عميل", phone="123")
            customer.products.append(database.Product(name="منتج", price=5))
            db.add(customer)
            db.flush()
            account_id = customer.id
        wifi.add_cards(self.category, ["012"])
        receipt = wifi.sell_card(self.category, "٠٠٤٥٦", account_id)
        self.assertIn("اسم العميل: عميل", receipt.summary())
        self.assertIn("٠٠٤٥٦", utiles.prepare_receet(receipt))
        with self.sessions() as db:
            account = db.get(database.Account, account_id)
            self.assertEqual((account.phone, account.total), ("123", 5))
            self.assertEqual((len(account.products), len(account.payments)), (1, 0))
            self.assertEqual(db.query(database.WifiCard).count(), 0)
        self.assertEqual(wifi.list_sales(), [receipt])

    def test_history_survives_category_deletion_and_blocks_reimport(self):
        wifi.add_cards(self.category, ["001", "002", "003"])
        first = wifi.sell_card(self.category, "00123")
        second = wifi.sell_card(self.category, "00456")
        wifi.delete_category(self.category)
        other = wifi.add_category("أسبوع")
        self.assertEqual(wifi.add_cards(other, ["001", "002", "003"]), (1, 2))
        self.assertEqual(wifi.add_cards(other, ["001"]), (0, 1))
        self.assertEqual(wifi.list_sales(), [second, first])
        self.assertEqual(wifi.list_categories()[0].remaining, 1)
        self.assertEqual(utiles.prepare_receet(wifi.list_sales()[0]), utiles.prepare_receet(second))

    def test_export_sound_only_for_completed_files(self):
        path = self.temporary_file(".html")
        with patch.object(utiles, "play") as play:
            with self.assertRaises(OSError):
                utiles.export_finished(path)
            play.assert_not_called()
            path.write_text("test", encoding="utf-8")
            utiles.export_finished(path)
            play.assert_called_once_with("report")

    def test_copy_card_code_and_full_receipt(self):
        from gui.dialogs import SummaryDialog

        wifi.add_cards(self.category, ["0001-A&B"])
        receipt = wifi.sell_card(self.category, "01234")
        dialog = Mock(data=receipt)
        dialog.summaryBox.Value = receipt.summary()
        with patch("gui.dialogs.pyperclip.copy") as copy:
            SummaryDialog.onCopyCardCode(dialog, None)
            copy.assert_called_once_with("0001-A&B")
            copy.reset_mock()
            SummaryDialog.onCopy(dialog, None)
            copy.assert_called_once_with(receipt.summary())

    def test_card_receipt_uses_account_receipt_sound(self):
        from gui import wifi_cards
        from gui.dialogs import BasePaymentDialog, BaseProductDialog

        wifi.add_cards(self.category, ["001"])
        receipt = wifi.sell_card(self.category, "12345")
        with patch.object(utiles, "PlaySound") as sound, patch.object(wifi_cards, "SummaryDialog") as dialog:
            BasePaymentDialog.onPay(None)
            BaseProductDialog.onAdd(None)
            wifi_cards.show_card_receipt(None, receipt)
            self.assertEqual(sound.call_count, 3)
            self.assertEqual(sound.call_args_list, [sound.call_args_list[0]] * 3)
            self.assertEqual(Path(sound.call_args.args[0]).name, "save.wav")
            dialog.assert_called_once_with(None, receipt.summary(), receipt)

            sound.side_effect = RuntimeError("No audio device")
            wifi_cards.show_card_receipt(None, receipt)
            self.assertEqual(dialog.call_count, 2)

    def test_last_card_can_only_be_sold_once(self):
        wifi.add_cards(self.category, ["001"])

        def buy(phone):
            try:
                return wifi.sell_card(self.category, phone).code
            except ValueError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(buy, ["123", "456"]), ["001", None])
        self.assertEqual(wifi.list_categories()[0].remaining, 0)
        self.assertEqual([sale.code for sale in wifi.list_sales()], ["001"])
