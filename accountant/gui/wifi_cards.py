import wx
from sqlalchemy.exc import SQLAlchemyError

import wifi
from database import ensure_wifi_ready, get_accounts
from utiles import play
from .dialogs import SummaryDialog


def show_card_receipt(parent, receipt):
    try:
        play("save")
    except RuntimeError:
        # Keep the receipt accessible even if Windows cannot play the sound.
        pass
    SummaryDialog(parent, receipt.summary(), receipt).Destroy()


def category_label(category):
    return f"{category.name}، المتبقي {category.remaining}"


def action_handler(parent, action):
    def run(event):
        try:
            action()
        except ValueError as error:
            wx.MessageBox(str(error), "تنبيه", wx.ICON_WARNING, parent)
        except SQLAlchemyError:
            wx.MessageBox("تعذر الوصول إلى قاعدة البيانات. أعد المحاولة.", "خطأ", wx.ICON_ERROR, parent)
    return run


class CardsDialog(wx.Dialog):
    def __init__(self, parent, title):
        super().__init__(parent, title=title, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER | wx.TAB_TRAVERSAL)
        self.layout = wx.BoxSizer(wx.VERTICAL)
        self.layout.SetMinSize(self.FromDIP((380, -1)))

    def add_field(self, label, control, proportion=0):
        self.layout.Add(label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 12)
        self.layout.Add(control, proportion, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 12)
        control.SetName(label.GetLabelText())

    def button(self, label, action):
        button = wx.Button(self, label=label)
        button.Bind(wx.EVT_BUTTON, action_handler(self, action))
        self.layout.Add(button, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 12)
        return button

    def finish(self, label="إغلاق"):
        self.layout.Add(wx.Button(self, wx.ID_CANCEL, label), 0, wx.EXPAND | wx.ALL, 12)
        self.SetSizerAndFit(self.layout)
        self.CenterOnParent()


class WifiMenu(wx.Menu):
    def __init__(self, frame):
        super().__init__()
        self.frame = frame
        manage = self.Append(wx.ID_ANY, "إدارة الكروت...")
        sell = self.Append(wx.ID_ANY, "بيع كرت...")
        sold = self.Append(wx.ID_ANY, "البطاقات المباعة...")
        frame.Bind(wx.EVT_MENU, action_handler(frame, self.manage), manage)
        frame.Bind(wx.EVT_MENU, action_handler(frame, self.sell), sell)
        frame.Bind(wx.EVT_MENU, action_handler(frame, self.show_sales), sold)

    def manage(self):
        ensure_wifi_ready()
        with InventoryDialog(self.frame) as dialog:
            dialog.ShowModal()

    def sell(self):
        ensure_wifi_ready()
        available = [category for category in wifi.list_categories() if category.remaining]
        if not available:
            raise ValueError("لا توجد كروت متاحة للبيع. أضف كروتًا من إدارة الكروت.")
        with SaleDialog(self.frame, available) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            receipt = dialog.receipt
        show_card_receipt(self.frame, receipt)

    def show_sales(self):
        ensure_wifi_ready()
        with SoldCardsDialog(self.frame, wifi.list_sales()) as dialog:
            dialog.ShowModal()


class SoldCardsDialog(CardsDialog):
    def __init__(self, parent, receipts):
        super().__init__(parent, "البطاقات المباعة")
        label = wx.StaticText(self, label="الكروت المباعة")
        self.sales = wx.ListBox(self, style=wx.LB_SINGLE | wx.LB_HSCROLL)
        self.add_field(label, self.sales, 1)
        self.sales.SetMinSize(self.FromDIP((600, 240)))
        for receipt in receipts:
            self.sales.Append(receipt.summary().replace("\n", "، "), receipt)
        self.show_button = self.button("عرض الإيصال...", self.show_receipt)
        self.show_button.Enable(bool(receipts))
        self.show_button.SetDefault()
        self.clear_button = self.button("تفريغ السجل...", self.clear_history)
        self.clear_button.Enable(bool(receipts))
        self.sales.Bind(wx.EVT_LISTBOX_DCLICK, action_handler(self, self.show_receipt))
        self.finish()
        if receipts:
            self.sales.SetSelection(0)
        self.sales.SetFocus()

    def show_receipt(self):
        if self.sales.Selection == wx.NOT_FOUND:
            return
        receipt = self.sales.GetClientData(self.sales.Selection)
        show_card_receipt(self, receipt)
        self.sales.SetFocus()

    def clear_history(self):
        if not self.sales.Count:
            return
        if wx.MessageBox(
            f"هل تريد حذف جميع إيصالات الكروت المباعة وعددها {self.sales.Count}؟\n"
            "لا يمكن التراجع عن الحذف. لن تعود الكروت المباعة إلى المخزون.",
            "تفريغ السجل", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) == wx.YES:
            wifi.clear_sales()
            self.sales.Clear()
            self.show_button.Disable()
            self.clear_button.Disable()
            self.sales.SetFocus()


class EntryDialog(CardsDialog):
    def __init__(self, parent, title, prompt):
        super().__init__(parent, title)
        label = wx.StaticText(self, label=prompt)
        self.text = wx.TextCtrl(self)
        self.add_field(label, self.text)
        self.button("إضافة", self.submit).SetDefault()
        self.finish("إلغاء")
        self.text.SetFocus()

    def submit(self):
        if not self.text.Value.strip():
            self.text.SetFocus()
            raise ValueError("يرجى تعبئة الحقل.")
        self.EndModal(wx.ID_OK)


class InventoryDialog(CardsDialog):
    def __init__(self, parent):
        super().__init__(parent, "إدارة الكروت")
        categories_label = wx.StaticText(self, label="الفئات")
        self.categories = wx.ListBox(self)
        self.add_field(categories_label, self.categories, 1)
        self.categories.SetMinSize(self.FromDIP((380, 160)))
        self.new_category = self.button("إضافة فئة...", self.add_category)
        self.actions = [
            self.button("إضافة كرت...", self.add_card),
            self.button("استيراد كروت من ملف TXT...", self.import_cards),
        ]
        self.clear_button = self.button("تفريغ الفئة", self.clear_cards)
        self.actions.append(self.button("حذف الفئة وكروتها...", self.delete_category))
        self.categories.Bind(wx.EVT_LISTBOX, self.update_actions)
        self.finish()
        self.refresh()

    def refresh(self, selected_id=None):
        self.categories.Clear()
        for category in wifi.list_categories():
            index = self.categories.Append(category_label(category), category)
            if category.id == selected_id:
                self.categories.SetSelection(index)
        if self.categories.Count and self.categories.Selection == wx.NOT_FOUND:
            self.categories.SetSelection(0)
        self.update_actions()
        if self.categories.Count:
            self.categories.SetFocus()
        else:
            self.new_category.SetFocus()

    def update_actions(self, event=None):
        selected = self.categories.Selection
        for button in self.actions:
            button.Enable(selected != wx.NOT_FOUND)
        self.clear_button.Enable(
            selected != wx.NOT_FOUND and self.categories.GetClientData(selected).remaining > 0
        )

    def selected_id(self):
        if self.categories.Selection == wx.NOT_FOUND:
            raise ValueError("اختر فئة أولًا.")
        return self.categories.GetClientData(self.categories.Selection).id

    def add_category(self):
        with EntryDialog(self, "إضافة فئة", "اسم الفئة") as dialog:
            if dialog.ShowModal() == wx.ID_OK:
                self.refresh(wifi.add_category(dialog.text.Value))

    def add_card(self):
        category_id = self.selected_id()
        with EntryDialog(self, "إضافة كرت", "رمز الكرت") as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            added, _ = wifi.add_cards(category_id, [dialog.text.Value])
        if not added:
            raise ValueError("رمز الكرت موجود في المخزون أو سبق بيعه.")
        self.refresh(category_id)

    def import_cards(self):
        category_id = self.selected_id()
        with wx.FileDialog(
            self, "اختر ملفًا يحتوي على رمز كرت واحد في كل سطر",
            wildcard="ملفات نصية (*.txt)|*.txt", style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
        ) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            try:
                codes = wifi.read_codes(dialog.Path)
            except OSError:
                raise ValueError("تعذر فتح الملف المحدد.") from None
        added, duplicates = wifi.add_cards(category_id, codes)
        self.refresh(category_id)
        wx.MessageBox(
            f"عدد الكروت المضافة: {added}\nعدد الرموز المكررة أو المباعة التي تم تخطيها: {duplicates}",
            "نتيجة الاستيراد", wx.ICON_INFORMATION, self,
        )

    def clear_cards(self):
        category_id = self.selected_id()
        if wx.MessageBox(
            f"{self.categories.StringSelection}\nهل تريد حذف جميع الكروت المتبقية في هذه الفئة نهائيًا؟\n"
            "سيصبح عدد الكروت 0 وستبقى الفئة وسجل المبيعات.",
            "تفريغ الفئة", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) == wx.YES:
            wifi.clear_cards(category_id)
            self.refresh(category_id)

    def delete_category(self):
        category_id = self.selected_id()
        label = self.categories.StringSelection
        if wx.MessageBox(
            f"{label}\nهل تريد حذف الفئة وجميع كروتها نهائيًا؟",
            "حذف الفئة", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) == wx.YES:
            wifi.delete_category(category_id)
            self.refresh()


SEARCH_TRANSLATION = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789", " -()+")


def search_key(value):
    return value.casefold().translate(SEARCH_TRANSLATION)


class CustomerSearchDialog(CardsDialog):
    def __init__(self, parent, customers):
        super().__init__(parent, "البحث عن عميل")
        # Keep the original choice index, including for customers with identical names.
        self.customers = [(index, label, search_key(label)) for index, label in enumerate(customers, 1)]
        query_label = wx.StaticText(self, label="اسم العميل أو رقم الهاتف")
        self.query = wx.TextCtrl(self)
        self.add_field(query_label, self.query)
        results_label = wx.StaticText(self, label="نتائج البحث")
        self.results = wx.ListBox(self, style=wx.LB_SINGLE | wx.LB_HSCROLL)
        self.add_field(results_label, self.results, 1)
        self.results.SetMinSize(self.FromDIP((380, 160)))
        self.choose_button = self.button("اختيار العميل", self.choose)
        self.choose_button.SetDefault()
        self.query.Bind(wx.EVT_TEXT, self.filter_results)
        self.results.Bind(wx.EVT_LISTBOX_DCLICK, action_handler(self, self.choose))
        self.finish("إلغاء")
        self.filter_results()
        self.query.SetFocus()

    def filter_results(self, event=None):
        query = search_key(self.query.Value)
        self.results.Freeze()
        try:
            self.results.Clear()
            for index, label, key in self.customers:
                if query in key:
                    self.results.Append(label, index)
            self.choose_button.Enable(bool(self.results.Count))
            if not self.results.Count:
                self.results.Append("لا توجد نتائج", None)
            self.results.SetSelection(0)
        finally:
            self.results.Thaw()

    def choose(self):
        if not self.choose_button.IsEnabled() or self.results.Selection == wx.NOT_FOUND:
            return
        self.customer_index = self.results.GetClientData(self.results.Selection)
        self.EndModal(wx.ID_OK)


class SaleDialog(CardsDialog):
    def __init__(self, parent, available):
        super().__init__(parent, "بيع كرت")
        category_label_text = wx.StaticText(self, label="الفئة")
        self.category = wx.Choice(self)
        self.add_field(category_label_text, self.category)
        for category in available:
            self.category.Append(category_label(category), category.id)
        self.category.SetSelection(0)
        customer_label = wx.StaticText(self, label="العميل (اختياري)")
        self.customer = wx.Choice(self)
        self.add_field(customer_label, self.customer)
        self.customer.Append("بدون اختيار عميل", None)
        for account in sorted(get_accounts(), key=lambda item: item.name):
            self.customer.Append(f"{account.name}، {account.phone}", (account.id, account.phone))
        self.customer.SetSelection(0)
        self.customer.Bind(wx.EVT_CHOICE, self.change_customer)
        search = self.button("البحث عن عميل...", self.search_customer)
        search.Enable(self.customer.Count > 1)
        self.SetAcceleratorTable(wx.AcceleratorTable([(wx.ACCEL_CTRL, ord("F"), search.Id)]))
        self.Bind(wx.EVT_MENU, action_handler(self, self.search_customer), id=search.Id)
        phone_label = wx.StaticText(self, label="رقم الهاتف")
        self.phone = wx.TextCtrl(self)
        self.add_field(phone_label, self.phone)
        self.phone.SetLayoutDirection(wx.Layout_LeftToRight)
        self.button("بيع وإصدار الإيصال", self.sell).SetDefault()
        self.finish("إلغاء")
        self.category.SetFocus()

    def search_customer(self):
        if self.customer.Count <= 1:
            return
        with CustomerSearchDialog(self, self.customer.GetStrings()[1:]) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            self.customer.SetSelection(dialog.customer_index)
        self.change_customer(None)
        self.customer.SetFocus()

    def change_customer(self, event):
        customer = self.customer.GetClientData(self.customer.Selection)
        self.phone.SetValue(customer[1] if customer else "")

    def sell(self):
        customer = self.customer.GetClientData(self.customer.Selection)
        category_id = self.category.GetClientData(self.category.Selection)
        self.receipt = wifi.sell_card(category_id, self.phone.Value, customer[0] if customer else None)
        self.EndModal(wx.ID_OK)
