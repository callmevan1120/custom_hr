"""Rekap BPJS & Pengeluaran Perusahaan per karyawan dari Salary Slip."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate

from custom_hr.api.payroll_match import nip_text
from custom_hr.hrm.report.rekap_pph_21.rekap_pph_21 import MONTH_NAMES_ID

DEFAULT_RATES = {
	"rate_kesehatan": 4.0,
	"rate_jht": 3.7,
	"rate_jkk": 0.89,
	"rate_jkm": 0.3,
}
SETTINGS_RATE_KODE_MAP = {
	"bpjs_kesehatan_perusahaan": "rate_kesehatan",
	"jkk": "rate_jkk",
	"jkm": "rate_jkm",
}
BPJS_SLIP_COMPONENTS = ("BPJS Kesehatan", "BPJS Ketenagakerjaan", "BPJS Pendapatan")


def _rate_label(value: float, *, decimals: int = 2) -> str:
	pct = flt(value)
	if pct == int(pct):
		return f"{int(pct)}%"
	return f"{pct:.{decimals}f}%"


def _health_cap(settings) -> float:
	"""Read upper salary cap for BPJS Kesehatan from Payroll Settings.bpjs_rates."""
	for row in settings.get("bpjs_rates") or ():
		kode = (row.get("kode") if hasattr(row, "get") else getattr(row, "kode", "")) or ""
		if kode.strip() == "iuran_bpjs_kesehatan":
			return max(flt(row.get("batas_atas") if hasattr(row, "get") else getattr(row, "batas_atas", 0)), 0.0)
	return 0.0


def _rates_from_filters(filters: dict, settings=None) -> dict[str, float]:
	defaults = dict(DEFAULT_RATES)
	if settings is not None:
		for row in settings.get("pph21_employer_bpjs") or ():
			kode = ((row.get("kode") if hasattr(row, "get") else getattr(row, "kode", "")) or "").strip().lower()
			rate_key = SETTINGS_RATE_KODE_MAP.get(kode)
			if rate_key:
				defaults[rate_key] = max(flt(row.get("persen") if hasattr(row, "get") else getattr(row, "persen", 0)), 0.0)
	rates = {}
	for key, default in defaults.items():
		val = filters.get(key)
		rates[key] = max(flt(default if val in (None, "") else val), 0.0)
	return rates


def _query_slips(filters: dict) -> list:
	conditions = ["ss.docstatus < 2"] if cint(filters.get("include_draft", 1)) else ["ss.docstatus = 1"]
	params = []

	if filters.get("payroll_entry"):
		conditions.append("ss.payroll_entry = %s")
		params.append(filters["payroll_entry"])
	else:
		if filters.get("from_date"):
			conditions.append("ss.end_date >= %s")
			params.append(filters["from_date"])
		if filters.get("to_date"):
			conditions.append("ss.end_date <= %s")
			params.append(filters["to_date"])

	if filters.get("company"):
		conditions.append("ss.company = %s")
		params.append(filters["company"])

	from custom_hr.services.payroll_access import employee_scope_sql

	if scope_cond := employee_scope_sql("emp"):
		conditions.append(scope_cond)

	where = " AND ".join(conditions)
	return frappe.db.sql(
		f"""
		SELECT
			ss.name, ss.employee, ss.employee_name, ss.company, ss.department, ss.designation,
			ss.start_date, ss.end_date, ss.docstatus,
			ss.dasar_bpjs, ss.gross_pay, ss.total_deduction, ss.net_pay,
			emp.employee_number AS nip, emp.nik, emp.tidak_ikut_bpjs
		FROM `tabSalary Slip` ss
		JOIN `tabEmployee` emp ON emp.name = ss.employee
		WHERE {where}
		ORDER BY ss.end_date DESC, ss.company, ss.employee_name
		""",
		params,
		as_dict=True,
	)


def _fetch_bpjs_details(slip_names: list[str]) -> dict[str, dict[str, float]]:
	"""Fetch BPJS employee deduction/earning components per slip without N+1 queries."""
	if not slip_names:
		return {}
	rows = frappe.get_all(
		"Salary Detail",
		filters={
			"parenttype": "Salary Slip",
			"parent": ["in", slip_names],
			"salary_component": ["in", list(BPJS_SLIP_COMPONENTS)],
		},
		fields=["parent", "parentfield", "salary_component", "amount"],
	)
	by_slip: dict[str, dict[str, float]] = {}
	for row in rows:
		slip = by_slip.setdefault(row.parent, {"_has_bpjs_row": 1.0})
		# Deductions hold the 1% Kesehatan and 2% Ketenagakerjaan employee shares.
		if row.parentfield == "deductions" or row.salary_component == "BPJS Pendapatan":
			slip[row.salary_component] = slip.get(row.salary_component, 0.0) + flt(row.amount)
	return by_slip


def build_report(slips, details_by_slip, settings, filters: dict | None = None):
	"""Build columns and rows for Rekap BPJS & Pengeluaran Perusahaan."""
	filters = filters or {}
	rates = _rates_from_filters(filters, settings=settings)
	only_participants = bool(cint(filters.get("hanya_peserta_bpjs", 1)))
	kes_cap = _health_cap(settings)

	money = {"fieldtype": "Currency", "options": "currency", "width": 135}
	cols = [
		{"fieldname": "bulan", "label": _("Bulan"), "fieldtype": "Data", "width": 95},
		{"fieldname": "nip", "label": _("NIP"), "fieldtype": "Data", "width": 95},
		{"fieldname": "employee", "label": _("Employee"), "fieldtype": "Link", "options": "Employee", "width": 125},
		{"fieldname": "employee_name", "label": _("Nama"), "fieldtype": "Data", "width": 180},
		{"fieldname": "company", "label": _("Company"), "fieldtype": "Link", "options": "Company", "width": 170},
		{"fieldname": "department", "label": _("Departemen"), "fieldtype": "Data", "width": 135},
		{"fieldname": "designation", "label": _("Jabatan"), "fieldtype": "Data", "width": 130},
		dict(money, fieldname="dasar_bpjs", label=_("Dasar BPJS")),
		dict(money, fieldname="bpjs_kes_karyawan", label=_("BPJS Kes Karyawan (1%)")),
		dict(money, fieldname="bpjs_tk_karyawan", label=_("BPJS TK Karyawan (2%)")),
		dict(money, fieldname="total_bpjs_karyawan", label=_("Total BPJS Karyawan")),
		dict(money, fieldname="total_gaji_bpjs", label=_("TOTAL GAJI + BPJS"), width=150),
		dict(money, fieldname="pengeluaran_perusahaan", label=_("PENGELUARAN PERUSAHAAN"), width=175),
		dict(money, fieldname="bpjs_kes_perusahaan", label=_("BPJS Kesehatan ({0})").format(_rate_label(rates["rate_kesehatan"]))),
		dict(money, fieldname="bpjs_tk_jht", label=_("BPJS TK – JHT ({0})").format(_rate_label(rates["rate_jht"]))),
		dict(money, fieldname="bpjs_tk_jkk", label=_("BPJS TK – JKK ({0})").format(_rate_label(rates["rate_jkk"]))),
		dict(money, fieldname="bpjs_tk_jkm", label=_("BPJS TK – JKM ({0})").format(_rate_label(rates["rate_jkm"]))),
		dict(money, fieldname="total_bpjs_perusahaan", label=_("Total BPJS Perusahaan"), width=155),
	]

	rows = []
	for slip in slips:
		comp = details_by_slip.get(slip.name, {})
		dasar = flt(slip.dasar_bpjs, 2)
		has_bpjs = bool(comp.get("_has_bpjs_row")) and not cint(slip.get("tidak_ikut_bpjs")) and dasar > 0
		if only_participants and not has_bpjs:
			continue

		end_dt = getdate(slip.end_date) if slip.end_date else None
		month_num = end_dt.month if end_dt else 0

		bpjs_kes_emp = flt(comp.get("BPJS Kesehatan"), 2) if has_bpjs else 0.0
		bpjs_tk_emp = flt(comp.get("BPJS Ketenagakerjaan"), 2) if has_bpjs else 0.0
		total_emp = flt(bpjs_kes_emp + bpjs_tk_emp, 2)

		if has_bpjs:
			kes_base = min(dasar, kes_cap) if kes_cap else dasar
			kes_co = flt(kes_base * rates["rate_kesehatan"] / 100.0, 2)
			jht_co = flt(dasar * rates["rate_jht"] / 100.0, 2)
			jkk_co = flt(dasar * rates["rate_jkk"] / 100.0, 2)
			jkm_co = flt(dasar * rates["rate_jkm"] / 100.0, 2)
		else:
			kes_co = jht_co = jkk_co = jkm_co = 0.0

		total_co = flt(kes_co + jht_co + jkk_co + jkm_co, 2)
		total_gaji_bpjs = flt(slip.gross_pay, 2)
		pengeluaran = flt(total_gaji_bpjs + total_co, 2)

		rows.append(
			{
				"currency": "IDR",
				"bulan": MONTH_NAMES_ID[month_num] if 1 <= month_num <= 12 else "",
				"nip": nip_text(slip.nip),
				"employee": slip.employee,
				"employee_name": slip.employee_name,
				"company": slip.company,
				"department": slip.department,
				"designation": slip.designation,
				"dasar_bpjs": dasar if has_bpjs else 0.0,
				"bpjs_kes_karyawan": bpjs_kes_emp,
				"bpjs_tk_karyawan": bpjs_tk_emp,
				"total_bpjs_karyawan": total_emp,
				"total_gaji_bpjs": total_gaji_bpjs,
				"pengeluaran_perusahaan": pengeluaran,
				"bpjs_kes_perusahaan": kes_co,
				"bpjs_tk_jht": jht_co,
				"bpjs_tk_jkk": jkk_co,
				"bpjs_tk_jkm": jkm_co,
				"total_bpjs_perusahaan": total_co,
			}
		)

	return cols, rows


def execute(filters=None):
	filters = filters or {}
	frappe.has_permission("Salary Slip", "read", throw=True)
	if filters.get("payroll_entry"):
		frappe.has_permission("Payroll Entry", "read", filters["payroll_entry"], throw=True)

	slips = _query_slips(filters)
	details = _fetch_bpjs_details([s.name for s in slips])
	settings = frappe.get_cached_doc("Payroll Settings")
	return build_report(slips, details, settings, filters=filters)
