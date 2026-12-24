# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Helper utilities and Jinja context for the 'Slip Gaji JURI Modern' print format."""

from __future__ import annotations

import base64
from io import BytesIO

import frappe
from frappe.utils import cint, flt, getdate

from custom_hr.services.pph21_ter import ptkp_info_for

BULAN_FULL = (
	"Januari",
	"Februari",
	"Maret",
	"April",
	"Mei",
	"Juni",
	"Juli",
	"Agustus",
	"September",
	"Oktober",
	"November",
	"Desember",
)

BULAN_SHORT = (
	"Jan",
	"Feb",
	"Mar",
	"Apr",
	"Mei",
	"Jun",
	"Jul",
	"Agu",
	"Sep",
	"Okt",
	"Nov",
	"Des",
)

_UNITS = (
	"",
	"Satu",
	"Dua",
	"Tiga",
	"Empat",
	"Lima",
	"Enam",
	"Tujuh",
	"Delapan",
	"Sembilan",
	"Sepuluh",
	"Sebelas",
)

DEFAULT_BRAND_COMPANY = "PT. JUARA ROTI INDONESIA"


def terbilang_id(n: int) -> str:
	"""Convert a non-negative integer to Indonesian words (Title Case)."""
	n = int(n)
	if n < 0:
		return f"Minus {terbilang_id(-n)}"
	if n == 0:
		return "Nol"
	if n < 12:
		return _UNITS[n]
	if n < 20:
		return f"{terbilang_id(n - 10)} Belas"
	if n < 100:
		tens, rem = divmod(n, 10)
		return f"{_UNITS[tens]} Puluh" + (f" {terbilang_id(rem)}" if rem else "")
	if n < 200:
		rem = n - 100
		return "Seratus" + (f" {terbilang_id(rem)}" if rem else "")
	if n < 1000:
		hundreds, rem = divmod(n, 100)
		return f"{_UNITS[hundreds]} Ratus" + (f" {terbilang_id(rem)}" if rem else "")
	if n < 2000:
		rem = n - 1000
		return "Seribu" + (f" {terbilang_id(rem)}" if rem else "")
	if n < 1_000_000:
		thousands, rem = divmod(n, 1000)
		return f"{terbilang_id(thousands)} Ribu" + (f" {terbilang_id(rem)}" if rem else "")
	if n < 1_000_000_000:
		millions, rem = divmod(n, 1_000_000)
		return f"{terbilang_id(millions)} Juta" + (f" {terbilang_id(rem)}" if rem else "")
	if n < 1_000_000_000_000:
		billions, rem = divmod(n, 1_000_000_000)
		return f"{terbilang_id(billions)} Miliar" + (f" {terbilang_id(rem)}" if rem else "")
	trillions, rem = divmod(n, 1_000_000_000_000)
	return f"{terbilang_id(trillions)} Triliun" + (f" {terbilang_id(rem)}" if rem else "")


def terbilang_rupiah(amount) -> str:
	"""Format Rupiah amount as Indonesian words wrapped in `# ... #`."""
	val = round(flt(amount))
	return f"# {terbilang_id(val)} Rupiah #"


def format_rupiah(amount) -> str:
	"""Format number in Indonesian Rupiah style: Rp 11.850.000 (or Rp 11.850.000,50 if fractional)."""
	val = flt(amount, 2)
	sign = "-" if val < 0 else ""
	abs_val = abs(val)
	if abs_val == int(abs_val):
		formatted = f"{int(abs_val):,}".replace(",", ".")
	else:
		whole, frac = f"{abs_val:,.2f}".split(".")
		formatted = f"{whole.replace(',', '.')},{frac}"
	return f"{sign}Rp {formatted}"


def format_number_clean(value) -> str:
	"""Format float cleanly: 22 -> '22', 4.5 -> '4,5'."""
	val = flt(value, 2)
	if val == int(val):
		return str(int(val))
	return f"{val:g}".replace(".", ",")


def format_hmm_value(value) -> str:
	"""Format HRD's H.MM overtime numeric value preserving two minute digits: 2.30 -> '2.30', 4.0 -> '4'."""
	val = flt(value, 2)
	if val <= 0:
		return "0"
	if val == int(val):
		return str(int(val))
	return f"{val:.2f}"


def make_qr_data_uri(payload: str, fill_rgb: tuple[int, int, int] = (78, 49, 29)) -> str:
	"""Render a crisp PNG QR code as a base64 data URI compatible with wkhtmltopdf."""
	if not payload:
		return ""
	try:
		import pyqrcode
		from PIL import Image

		qr = pyqrcode.create(payload, error="M")
		lines = [line for line in qr.text(quiet_zone=2).splitlines() if line]
		if not lines:
			return ""
		size = len(lines)
		scale = 5
		img = Image.new("RGB", (size * scale, size * scale), (255, 255, 255))
		px = img.load()
		for y, row in enumerate(lines):
			for x, ch in enumerate(row):
				if ch == "1":
					for dy in range(scale):
						for dx in range(scale):
							px[x * scale + dx, y * scale + dy] = fill_rgb
		buf = BytesIO()
		img.save(buf, format="PNG", optimize=True)
		encoded = base64.b64encode(buf.getvalue()).decode("ascii")
		return f"data:image/png;base64,{encoded}"
	except Exception:
		return ""


def _company_address_and_contact(company: str) -> tuple[str, str]:
	if not company:
		return "", ""
	comp = frappe.db.get_value(
		"Company", company, ["phone_no", "email", "website"], as_dict=True
	) or frappe._dict()
	addr_rows = frappe.db.sql(
		"""
		SELECT a.address_line1, a.address_line2, a.city, a.state, a.pincode, a.phone, a.email_id
		FROM `tabAddress` a
		INNER JOIN `tabDynamic Link` dl
			ON dl.parent = a.name AND dl.parenttype = 'Address'
		WHERE dl.link_doctype = 'Company' AND dl.link_name = %s
		ORDER BY a.is_primary_address DESC, a.creation ASC
		LIMIT 1
		""",
		(company,),
		as_dict=True,
	)
	addr = addr_rows[0] if addr_rows else frappe._dict()
	addr_parts = [
		part.strip()
		for part in (addr.get("address_line1"), addr.get("address_line2"), addr.get("city"), addr.get("state"))
		if part and part.strip()
	]
	address_line = ", ".join(addr_parts)

	phone = (comp.get("phone_no") or addr.get("phone") or "").strip()
	email = (comp.get("email") or addr.get("email_id") or "").strip()
	contact_parts = []
	if phone:
		contact_parts.append(f"Telp: {phone}")
	if email:
		contact_parts.append(email)
	return address_line, "  |  ".join(contact_parts)


def _leave_days_count(employee: str, start_date, end_date, fallback_lwp) -> float:
	if employee and start_date and end_date:
		count = frappe.db.count(
			"Attendance",
			{
				"employee": employee,
				"docstatus": 1,
				"status": "On Leave",
				"attendance_date": ["between", [getdate(start_date), getdate(end_date)]],
			},
		)
		if count:
			return float(count)
	return flt(fallback_lwp)


def _logo_for_company(company: str) -> str:
	logo = company and frappe.db.get_value("Company", company, "company_logo")
	if not logo and company != DEFAULT_BRAND_COMPANY and frappe.db.exists("Company", DEFAULT_BRAND_COMPANY):
		logo = frappe.db.get_value("Company", DEFAULT_BRAND_COMPANY, "company_logo")
	return logo or ""


def payslip_modern_context(doc) -> dict:
	"""Build all display values for the 'Slip Gaji JURI Modern' Jinja print format."""
	emp = (
		frappe.db.get_value(
			"Employee",
			doc.employee,
			[
				"employee_number",
				"department",
				"designation",
				"outlet",
				"marital_status",
				"dependents",
				"salary_mode",
				"bank_name",
				"bank_ac_no",
			],
			as_dict=True,
		)
		if doc.get("employee")
		else None
	) or frappe._dict()

	settings = frappe.get_cached_doc("Payroll Settings", "Payroll Settings")
	disable_rounding = cint(settings.get("disable_rounded_total"))
	payable_amount = flt(
		doc.get("net_pay") if (disable_rounding or not doc.get("rounded_total")) else doc.get("rounded_total"),
		2,
	)

	periode = getdate(doc.get("end_date") or doc.get("start_date") or frappe.utils.today())
	tanggal_cetak = getdate(doc.get("posting_date") or doc.get("end_date") or frappe.utils.today())

	dept_name = (doc.get("department") or emp.get("department") or "").strip()
	outlet_name = (emp.get("outlet") or "").strip()
	is_jakarta = "jakarta" in dept_name.lower() or "jakarta" in outlet_name.lower()
	lokasi = "Jakarta" if is_jakarta else "Klaten"

	ptkp_code, _ter_cat = ptkp_info_for(
		settings.get("pph21_ptkp_map"),
		emp.get("marital_status"),
		emp.get("dependents"),
	)

	bank_name = (doc.get("bank_name") or emp.get("bank_name") or "").strip()
	bank_ac_no = (doc.get("bank_account_no") or emp.get("bank_ac_no") or "").strip()
	if bank_name and bank_ac_no:
		bank_display = f"{bank_name} - {bank_ac_no}"
	else:
		bank_display = bank_name or bank_ac_no or "-"

	salary_mode_raw = (doc.get("mode_of_payment") or emp.get("salary_mode") or "").strip()
	mode_labels = {
		"Bank": "Transfer Bank",
		"Cash": "Tunai",
		"Cheque": "Cek",
	}
	payment_mode = mode_labels.get(salary_mode_raw, salary_mode_raw or "Transfer Bank")

	hari_kerja_val = doc.get("hari_kerja") if doc.get("hari_kerja") else doc.get("total_working_days") or 0
	hadir_val = doc.get("jumlah_hadir") if doc.get("jumlah_hadir") is not None else (doc.get("payment_days") or 0)
	cuti_val = _leave_days_count(
		doc.get("employee"), doc.get("start_date"), doc.get("end_date"), doc.get("leave_without_pay")
	)
	lembur_val = flt(doc.get("jam_lembur"), 2)

	deduction_qty_map = {
		"alpha": (doc.get("jumlah_alpha") or 0, "Hari", True),
		"potongan izin": (doc.get("jam_izin") or 0, "Jam", True),
		"izin": (doc.get("jam_izin") or 0, "Jam", False),
		"terlambat": (doc.get("jumlah_telat") or 0, "Hari", True),
		"pulang cepat": (doc.get("jumlah_pulang_cepat") or 0, "Hari", True),
		"tidak absen out": (doc.get("jumlah_tidak_out") or 0, "Hari", True),
	}

	overtime_names = {"upah lembur", "lembur", "lembur reguler", "lembur holiday", "lembur driver"}
	earning_rows = list(doc.get("earnings") or ())
	overtime_row_count = sum(
		1 for r in earning_rows if (r.get("salary_component") or "").strip().lower() in overtime_names
	)

	earnings = []
	for row in earning_rows:
		comp = (row.get("salary_component") or "").strip()
		comp_lower = comp.lower()
		qty_note = ""
		if lembur_val and (
			comp_lower == "upah lembur" or (overtime_row_count == 1 and comp_lower in overtime_names)
		):
			qty_note = f"({format_hmm_value(lembur_val)} Jam)"
		earnings.append(
			frappe._dict(
				label=comp,
				qty_note=qty_note,
				amount=flt(row.get("amount"), 2),
				amount_formatted=format_rupiah(row.get("amount")),
			)
		)

	deductions = []
	for row in doc.get("deductions") or ():
		comp = (row.get("salary_component") or "").strip()
		qty_note = ""
		info = deduction_qty_map.get(comp.lower())
		if info and (info[2] or info[0]):
			qty_note = f"({format_number_clean(info[0])} {info[1]})"
		deductions.append(
			frappe._dict(
				label=comp,
				qty_note=qty_note,
				amount=flt(row.get("amount"), 2),
				amount_formatted=format_rupiah(row.get("amount")),
			)
		)

	address_line, contact_line = _company_address_and_contact(doc.get("company"))
	if not address_line and doc.get("company") != DEFAULT_BRAND_COMPANY:
		address_line, fallback_contact = _company_address_and_contact(DEFAULT_BRAND_COMPANY)
		if not contact_line:
			contact_line = fallback_contact

	periode_label = f"{BULAN_FULL[periode.month - 1]} {periode.year}"
	tanggal_cetak_short = f"{tanggal_cetak.day} {BULAN_SHORT[tanggal_cetak.month - 1]} {tanggal_cetak.year}"
	tanggal_cetak_full = f"{tanggal_cetak.day} {BULAN_FULL[tanggal_cetak.month - 1]} {tanggal_cetak.year}"

	qr_payload = (
		f"SLIP:{doc.get('name') or ''}|"
		f"EMP:{emp.get('employee_number') or doc.get('employee') or ''}|"
		f"NAMA:{doc.get('employee_name') or ''}|"
		f"PERIODE:{periode_label}|"
		f"THP:{format_rupiah(payable_amount)}"
	)

	return frappe._dict(
		company_name=doc.get("company") or DEFAULT_BRAND_COMPANY,
		company_logo=_logo_for_company(doc.get("company")),
		address_line=address_line,
		contact_line=contact_line,
		nip=emp.get("employee_number") or doc.get("employee") or "-",
		employee_name=doc.get("employee_name") or doc.get("employee") or "-",
		designation=doc.get("designation") or emp.get("designation") or "-",
		org_label="Outlet" if outlet_name else "Departemen",
		org_value=outlet_name or dept_name or "-",
		ptkp_code=ptkp_code or "-",
		payment_mode=payment_mode,
		bank_display=bank_display,
		has_bank=bool(bank_name or bank_ac_no),
		periode_label=periode_label,
		tanggal_cetak_short=tanggal_cetak_short,
		tanggal_cetak_full=tanggal_cetak_full,
		lokasi=lokasi,
		hari_kerja_text=f"{format_number_clean(hari_kerja_val)} Hari",
		hadir_text=format_number_clean(hadir_val),
		cuti_text=format_number_clean(cuti_val),
		lembur_text=f"{format_hmm_value(lembur_val)} Jam",
		earnings=earnings,
		deductions=deductions,
		gross_pay_formatted=format_rupiah(doc.get("gross_pay")),
		total_deduction_formatted=format_rupiah(doc.get("total_deduction")),
		payable_formatted=format_rupiah(payable_amount),
		terbilang=terbilang_rupiah(payable_amount),
		qr_data_uri=make_qr_data_uri(qr_payload),
		slip_name=doc.get("name") or "",
	)
