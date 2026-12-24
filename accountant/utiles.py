import html
import json
import application
from threading import Thread
import requests
from packaging.version import Version
import wx
from winsound import PlaySound
import os
import subprocess
import tempfile
from database import Product, Payment
from wifi import WifiReceipt
from config import config_get
import pdfkit


def format_number(n):
	return round(n, 1) if n-int(n) != 0.0 else int(n)

def get_events(account, reverse=False):
		events = list(account.products)
		events.extend(account.payments)
		return sorted(events, key=lambda e: e.date, reverse=reverse)


def check_for_updates(quiet=False):
	url = "https://sulaiman-alqusaimi.com/media/versions/accountant_version_info.json"
	try:
		r = requests.get(url)
		if r.status_code != 200:
			wx.MessageBox(
				"حدث خطأ ما أثناء الاتصال بخدمة العثور على التحديثات. تأكد من وجود اتصال مستقر بالإنترنت ثم عاود المحاولة", 
				"خطأ", 
				parent=wx.GetApp().GetTopWindow(), style=wx.ICON_ERROR
			) if not quiet else None
			return
		info = r.json()
		if Version(info["version"]) > Version(application.version):
			url = info["url"]
			message = wx.MessageBox("هناك تحديث جديد متوفر. هل ترغب في تنزيله الآن؟", "تحديث جديد", parent=wx.GetApp().GetTopWindow(), style=wx.YES_NO)
			if message == wx.YES:
				from gui.update_dialog import UpdateDialog
				wx.CallAfter(UpdateDialog, wx.GetApp().GetTopWindow(), url)
			return
		wx.MessageBox("لا يوجد إصدار أحدث من الإصدار الحالي.", "لا يوجد تحديث", parent=wx.GetApp().GetTopWindow()) if not quiet else None
	except (requests.RequestException, ValueError, KeyError, TypeError):
		wx.MessageBox(
			"حدث خطأ ما أثناء الاتصال بخدمة العثور على التحديثات. تأكد من وجود اتصال مستقر بالإنترنت ثم عاود المحاولة", 
			"خطأ", 
			parent=wx.GetApp().GetTopWindow(), style=wx.ICON_ERROR
		) if not quiet else None

def play(sound):
		path = os.path.join("sounds", f"{sound}.wav")
		PlaySound(path, 1)


def export_finished(path):
	if not os.path.getsize(path):
		raise OSError("ملف التصدير فارغ.")
	try:
		play("report")
	except RuntimeError:
		# A missing audio device does not invalidate the exported file.
		pass


def _escape(value):
	return html.escape(str(value if value is not None else ""))


def _bdi(value):
	return f"""<bdi dir="auto">{_escape(value)}</bdi>"""


def _detail_row(label, value, important=False):
	value_class = "value highlight" if important else "value"
	return f"""
		<div class="detail-row">
			<div class="label">{_escape(label)}</div>
			<div class="{value_class}">{_bdi(value)}</div>
		</div>"""


def _receipt_path_info(data, extension):
	if isinstance(data, Product):
		title = f"إيصال المنتج_رقم {data.id}_{data.account.name}.{extension}"
		path = os.path.join(config_get("default_path"), data.account.name, "المنتجات")
	elif isinstance(data, Payment):
		title = f"إيصال الدفع_رقم {data.id}_{data.account.name}.{extension}"
		path = os.path.join(config_get("default_path"), data.account.name, "المدفوعات")
	elif isinstance(data, WifiReceipt):
		title = f"إيصال كرت وايفاي_{data.date:%Y%m%d_%H%M%S_%f}.{extension}"
		path = os.path.join(config_get("default_path"), "كروت الوايفاي")
	else:
		raise TypeError("نوع الإيصال غير مدعوم")
	return path, title


def _wkhtml_exe(name):
	return os.path.join(os.getcwd(), "wkhtmltopdf", "bin", name)


def prepare_receet(obj):
	if isinstance(obj, Payment):
		title = "إيصال دفع"
		subtitle = f"اسم العميل: {_bdi(obj.account.name)}"
		rows = [
			("رقم الهاتف", obj.phone, False),
			("التاريخ والوقت", obj.date.strftime("%d/%m/%Y %I:%M %p"), True),
			("المبلغ المضاف", f"{format_number(obj.amount)} ريال", True),
			("الحساب السابق", f"{format_number(obj.account.total + obj.amount)} ريال", False),
			("إجمالي الحساب", f"{format_number(obj.account.total)} ريال", True),
		]
		if obj.notes:
			rows.append(("ملاحظات الدفع", obj.notes, False))
	elif isinstance(obj, Product):
		title = "إيصال المنتج"
		subtitle = f"اسم العميل: {_bdi(obj.account.name)}"
		rows = [
			("رقم الهاتف", obj.phone, False),
			("اسم المنتج", obj.name, False),
			("القيمة", f"{format_number(obj.price)} ريال", True),
			("التاريخ والوقت", obj.date.strftime("%d/%m/%Y %I:%M %p"), True),
			("إجمالي الحساب الحالي", f"{format_number(obj.account.total)} ريال", True),
		]
	elif isinstance(obj, WifiReceipt):
		title = "إيصال كرت وايفاي"
		subtitle = f'رقم البطاقة: <bdi dir="ltr" class="card-code">{_escape(obj.code)}</bdi>'
		rows = [(label, value, False) for label, value in obj.details()]
	else:
		raise TypeError("نوع الإيصال غير مدعوم")

	details = "".join(
		_detail_row(label, value, important)
		for label, value, important in rows
	)

	template = f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
	<meta charset="UTF-8">
	<meta name="viewport" content="width=device-width, initial-scale=1.0">
	<title>{_escape(title)}</title>
	<style>
		* {{
			box-sizing: border-box;
		}}
		html {{
			direction: rtl;
		}}
		body {{
			font-family: Tahoma, Arial, sans-serif;
			background-color: #eef3f8;
			color: #17202a;
			margin: 0;
			padding: 32px;
			width: 720px;
			text-align: right;
		}}
		.receipt-container {{
			width: 100%;
			background-color: #fff;
			border: 1px solid #d8e1eb;
			border-radius: 14px;
			box-shadow: 0 18px 45px rgba(23, 32, 42, 0.14);
			overflow: hidden;
		}}
		.header {{
			background-color: #0f4c81;
			color: #fff;
			padding: 26px 30px 24px;
			border-bottom: 5px solid #19a7ce;
		}}
		.header h1 {{
			margin: 0;
			font-size: 30px;
			font-weight: bold;
			line-height: 1.4;
		}}
		.header p {{
			margin: 8px 0 0;
			font-size: 16px;
			color: #dff6ff;
			line-height: 1.8;
		}}
		.card-code {{
			display: inline-block;
			max-width: 100%;
			color: #fff;
			font: bold 24px Consolas, monospace;
			white-space: pre-wrap;
			word-wrap: break-word;
		}}
		.details {{
			padding: 24px 30px 10px;
		}}
		.detail-row {{
			display: table;
			width: 100%;
			table-layout: fixed;
			border-bottom: 1px solid #edf1f5;
			padding: 12px 0;
		}}
		.detail-row:last-child {{
			border-bottom: 0;
		}}
		.label, .value {{
			display: table-cell;
			vertical-align: top;
			font-size: 17px;
			line-height: 1.9;
			white-space: pre-line;
			overflow-wrap: break-word;
			word-wrap: break-word;
			text-align: right;
			direction: rtl;
		}}
		.label {{
			width: 38%;
			color: #627386;
			padding-left: 18px;
		}}
		.value {{
			color: #182433;
			font-weight: bold;
		}}
		.highlight {{
			color: #0f4c81;
		}}
		bdi {{
			unicode-bidi: embed;
		}}
		.footer {{
			margin: 8px 30px 30px;
			padding: 16px 18px;
			background-color: #f6fafc;
			border: 1px solid #e5edf4;
			border-radius: 10px;
			color: #526170;
			text-align: center;
			font-size: 15px;
			line-height: 1.8;
		}}
		</style>
</head>
<body>
<div class="receipt-container">
	<div class="header">
		<h1>{_escape(title)}</h1>
		<p>{subtitle}</p>
	</div>
	<div class="details">
{details}
	</div>
	<div class="footer">
		<p>شكراً لاستخدامكم خدماتنا</p>
	</div>
</div>
</body>
</html>
"""
	return template

def save_html_receet(data):
	path, title = _receipt_path_info(data, "html")
	receet = prepare_receet(data)

	try:
		os.makedirs(path, exist_ok=True)
	except FileExistsError:
		pass
	path = os.path.join(path, title)
	with open(path, "w", encoding="utf-8") as file:
		file.write(receet)
	export_finished(path)
	return path


def save_pdf_receet(data):
	path, title = _receipt_path_info(data, "pdf")
	receet = prepare_receet(data)

	try:
		os.makedirs(path, exist_ok=True)
	except FileExistsError:
		pass
	path = os.path.join(path, title)
	exe = _wkhtml_exe("wkhtmltopdf.exe")
	config = pdfkit.configuration(wkhtmltopdf=exe)
	pdfkit.from_string(receet, path, configuration=config)
	export_finished(path)
	return path


def save_image_receet(data):
	path, title = _receipt_path_info(data, "png")
	receet = prepare_receet(data)

	try:
		os.makedirs(path, exist_ok=True)
	except FileExistsError:
		pass
	path = os.path.join(path, title)
	exe = _wkhtml_exe("wkhtmltoimage.exe")
	temp_file = tempfile.NamedTemporaryFile("w", delete=False, suffix=".html", encoding="utf-8")
	try:
		with temp_file:
			temp_file.write(receet)
		result = subprocess.run(
			[
				exe,
				"--encoding", "utf-8",
				"--format", "png",
				"--quality", "100",
				"--width", "720",
				temp_file.name,
				path,
			],
			capture_output=True,
			text=True,
			encoding="utf-8",
			errors="replace",
		)
		if result.returncode != 0:
			message = result.stderr.strip() or result.stdout.strip() or "تعذر إنشاء الصورة"
			raise RuntimeError(message)
	finally:
		try:
			os.unlink(temp_file.name)
		except OSError:
			pass
	export_finished(path)
	return path
