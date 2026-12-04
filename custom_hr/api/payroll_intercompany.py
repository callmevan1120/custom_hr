"""Native 1:1 Inter Company Journal Entry generator for centralized payroll payments."""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate, strip_html

from custom_hr.api.payroll_input import period_bounds
from custom_hr.services.payroll_access import company_matches_payroll_scope, require_company_payroll_scope

SETTINGS = "Payroll Settings"
DEFAULT_PAYER_COMPANY = "PT. JUARA ROTI INDONESIA"
PAYMENT_VOUCHER_TYPES = ("Bank Entry", "Cash Entry", "Inter Company Journal Entry")


def _settings():
	return frappe.get_cached_doc(SETTINGS)


def _default_payer_company() -> str:
	if frappe.db.exists("Company", DEFAULT_PAYER_COMPANY):
		return DEFAULT_PAYER_COMPANY
	return frappe.db.get_single_value("Global Defaults", "default_company") or ""


def resolve_account_by_number(company: str | None, number: str | None) -> str | None:
	num = (number or "").strip()
	if not company or not num:
		return None
	return frappe.db.get_value(
		"Account",
		{"company": company, "account_number": num, "is_group": 0},
		"name",
	)


def resolve_outlet_credit_account(
	company: str | None,
	*,
	hint: str | None = None,
	fallback_number: str | None = None,
	override_account: str | None = None,
) -> str | None:
	"""Find an existing non-group account in the outlet company without creating or modifying CoA."""
	if not company:
		return None

	if override_account:
		valid = frappe.db.get_value(
			"Account",
			{"name": override_account, "company": company, "is_group": 0},
			"name",
		)
		return valid

	hint_text = (hint or "").strip()
	if hint_text:
		exact_name = frappe.db.get_value(
			"Account", {"name": hint_text, "company": company, "is_group": 0}, "name"
		)
		if exact_name:
			return exact_name

		exact_num = resolve_account_by_number(company, hint_text)
		if exact_num:
			return exact_num

		candidates = [hint_text]
		if " - " in hint_text:
			candidates.append(hint_text.rsplit(" - ", 1)[0].strip())

		for acc_name in candidates:
			matched = frappe.db.get_value(
				"Account", {"account_name": acc_name, "company": company, "is_group": 0}, "name"
			)
			if matched:
				return matched

		for acc_name in candidates:
			like_matches = frappe.get_all(
				"Account",
				filters={"company": company, "is_group": 0, "account_name": ["like", f"%{acc_name}%"]},
				pluck="name",
				limit=2,
			)
			if len(like_matches) == 1:
				return like_matches[0]

	if fallback_number:
		return resolve_account_by_number(company, fallback_number)

	return None


def _existing_payment_jes(pe_names: list[str]) -> dict[str, dict]:
	"""Return {payroll_entry_name: je_info} for active Bank/Cash/Inter Company JEs referencing each Payroll Entry."""
	if not pe_names:
		return {}
	rows = frappe.db.sql(
		"""
		SELECT jea.reference_name AS payroll_entry, je.name AS journal_entry, je.voucher_type,
			je.docstatus, je.inter_company_journal_entry_reference AS paired_je, je.posting_date
		FROM `tabJournal Entry Account` jea
		JOIN `tabJournal Entry` je ON je.name = jea.parent
		WHERE jea.reference_type = 'Payroll Entry'
			AND jea.reference_name IN %(names)s
			AND je.voucher_type IN %(voucher_types)s
			AND je.docstatus < 2
		ORDER BY je.creation DESC
		""",
		{"names": tuple(pe_names), "voucher_types": PAYMENT_VOUCHER_TYPES},
		as_dict=True,
	)
	out = {}
	for row in rows:
		out.setdefault(row.payroll_entry, row)
	return out


def _payroll_entry_payable_summary(pe_doc) -> tuple[float, dict, bool, int]:
	"""Mirror HRMS PayrollEntry.make_bank_entry net payable computation."""
	employee_wise = bool(
		cint(frappe.db.get_single_value(SETTINGS, "process_payroll_accounting_entry_based_on_employee"))
	)
	pe_doc.employee_based_payroll_payable_entries = {}
	salary_details = pe_doc.get_salary_slip_details(for_withheld_salaries=False)

	total = 0.0
	slips_seen = set()
	for detail in salary_details:
		slips_seen.add(detail.name)
		if frappe.get_cached_value("Salary Component", detail.salary_component, "statistical_component"):
			continue
		if detail.parentfield in ("earnings", "deductions"):
			if employee_wise:
				pe_doc.set_employee_based_payroll_payable_entries(
					detail.parentfield,
					detail.employee,
					detail.amount,
					detail.salary_structure,
				)
			if detail.parentfield == "earnings":
				total += flt(detail.amount)
			elif detail.parentfield == "deductions":
				total -= flt(detail.amount)

	total_loan = flt(pe_doc.process_loan_repayments_for_bank_entry(salary_details) or 0)
	total -= total_loan
	return flt(total, 2), pe_doc.employee_based_payroll_payable_entries, employee_wise, len(slips_seen)


def _require_access(submit: bool = False):
	if not frappe.has_permission("Payroll Entry", "read") or not frappe.has_permission("Journal Entry", "create"):
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	if submit and not frappe.has_permission("Journal Entry", "submit"):
		frappe.throw(_("Not permitted to submit Journal Entry"), frappe.PermissionError)


@frappe.whitelist(methods=["GET"])
def get_intercompany_targets(
	month: str | None = None,
	payroll_entry: str | None = None,
	payer_company: str | None = None,
	outlet_fallback_number: str | None = None,
) -> dict:
	"""List submitted non-payer Payroll Entries with net payable and existing intercompany/bank JE status."""
	_require_access(submit=False)
	settings = _settings()
	payer = payer_company or _default_payer_company()
	recv_num = (settings.get("intercompany_receivable_account_number") or "1132.003").strip()
	outlet_hint = (settings.get("intercompany_payable_account_name") or "Hutang Internal - JURI").strip()

	receivable_account = resolve_account_by_number(payer, recv_num) if payer else None
	bank_accounts = (
		frappe.get_all(
			"Account",
			filters={"company": payer, "account_type": ["in", ["Bank", "Cash"]], "is_group": 0, "disabled": 0},
			fields=["name", "account_number", "account_type"],
			order_by="account_number asc, name asc",
		)
		if payer
		else []
	)

	filters = {"docstatus": 1}
	start, end = None, None
	if payroll_entry:
		filters["name"] = payroll_entry
	else:
		start, end = period_bounds(month)
		filters["start_date"] = start
		filters["end_date"] = end
		if payer:
			filters["company"] = ["!=", payer]

	entries = frappe.get_all(
		"Payroll Entry",
		filters=filters,
		fields=[
			"name",
			"company",
			"start_date",
			"end_date",
			"posting_date",
			"payroll_payable_account",
			"cost_center",
			"currency",
			"status",
		],
		order_by="company asc, name asc",
	)
	if payroll_entry and payer:
		entries = [e for e in entries if e.company != payer]
	entries = [e for e in entries if company_matches_payroll_scope(e.company)]

	existing_map = _existing_payment_jes([e.name for e in entries])
	rows = []
	for entry in entries:
		pe_doc = frappe.get_doc("Payroll Entry", entry.name)
		amount, _emp_entries, _emp_wise, slip_count = _payroll_entry_payable_summary(pe_doc)
		existing = existing_map.get(entry.name)
		outlet_credit_acc = resolve_outlet_credit_account(
			entry.company, hint=outlet_hint, fallback_number=outlet_fallback_number
		)

		reason = None
		if existing:
			reason = _("Sudah dibuat {0}").format(existing.journal_entry)
		elif entry.status == "Queued":
			reason = _("Masih dalam antrean")
		elif slip_count == 0 or amount <= 0:
			reason = _("Belum ada Salary Slip disubmit")
		elif not entry.payroll_payable_account:
			reason = _("Payroll Payable Account kosong")
		elif not outlet_credit_acc:
			reason = _("Akun kredit outlet ({0}) tidak ditemukan di CoA").format(
				(outlet_fallback_number or outlet_hint or "-")
			)

		rows.append(
			{
				"payroll_entry": entry.name,
				"company": entry.company,
				"start_date": str(entry.start_date),
				"end_date": str(entry.end_date),
				"slips": slip_count,
				"amount": amount,
				"currency": entry.currency,
				"payroll_payable_account": entry.payroll_payable_account,
				"outlet_credit_account": outlet_credit_acc,
				"cost_center": entry.cost_center,
				"existing_je": existing.journal_entry if existing else None,
				"paired_je": existing.paired_je if existing else None,
				"existing_docstatus": existing.docstatus if existing else None,
				"existing_voucher_type": existing.voucher_type if existing else None,
				"reason": reason,
			}
		)

	return {
		"start_date": str(start) if start else (rows[0]["start_date"] if rows else None),
		"end_date": str(end) if end else (rows[0]["end_date"] if rows else None),
		"payer_company": payer,
		"receivable_account_number": recv_num,
		"receivable_account": receivable_account,
		"outlet_account_hint": outlet_hint,
		"bank_accounts": bank_accounts,
		"rows": rows,
	}


def _build_outlet_payable_lines(pe_doc, total_amount: float, employee_entries: dict, employee_wise: bool) -> list[dict]:
	precision = frappe.get_precision("Journal Entry Account", "debit_in_account_currency") or 2
	payable_account = pe_doc.payroll_payable_account
	lines = []

	if employee_wise and employee_entries:
		allocated = 0.0
		for employee, details in employee_entries.items():
			emp_amount = flt(
				flt(details.get("earnings")) - flt(details.get("deductions")) - flt(details.get("total_loan_repayment")),
				precision,
			)
			if emp_amount <= 0:
				continue
			cost_centers = pe_doc.get_payroll_cost_centers_for_employee(employee, details.get("salary_structure"))
			for cc, pct in cost_centers.items():
				part = flt(emp_amount * flt(pct) / 100.0, precision)
				if part <= 0:
					continue
				allocated = flt(allocated + part, precision)
				lines.append(
					{
						"account": payable_account,
						"debit_in_account_currency": part,
						"party_type": "Employee",
						"party": employee,
						"reference_type": pe_doc.doctype,
						"reference_name": pe_doc.name,
						"cost_center": cc or pe_doc.cost_center,
					}
				)
		diff = flt(total_amount - allocated, precision)
		if lines and abs(diff) > 0:
			lines[-1]["debit_in_account_currency"] = flt(lines[-1]["debit_in_account_currency"] + diff, precision)

	if not lines:
		lines.append(
			{
				"account": payable_account,
				"debit_in_account_currency": flt(total_amount, precision),
				"reference_type": pe_doc.doctype,
				"reference_name": pe_doc.name,
				"cost_center": pe_doc.cost_center,
			}
		)
	return lines


def _create_pair(
	*,
	pe_doc,
	posting_date: str,
	payer_company: str,
	payer_bank_account: str,
	payer_receivable_account: str,
	outlet_credit_account: str,
	batch_ref: str | None,
	submit: bool,
) -> dict:
	existing = _existing_payment_jes([pe_doc.name]).get(pe_doc.name)
	if existing:
		frappe.throw(_("Payroll Entry {0} sudah memiliki jurnal {1}.").format(pe_doc.name, existing.journal_entry))

	if pe_doc.docstatus != 1:
		frappe.throw(_("Payroll Entry {0} harus berstatus Submitted.").format(pe_doc.name))
	if pe_doc.company == payer_company:
		frappe.throw(_("Company Payroll Entry sama dengan Company Pembayar ({0}).").format(payer_company))
	if not pe_doc.payroll_payable_account:
		frappe.throw(_("Payroll Payable Account pada {0} kosong.").format(pe_doc.name))

	for label, acc, expected_company in (
		(_("Akun Bank Pembayar"), payer_bank_account, payer_company),
		(_("Akun Piutang Internal"), payer_receivable_account, payer_company),
		(_("Akun Kredit Outlet"), outlet_credit_account, pe_doc.company),
	):
		acc_info = frappe.db.get_value("Account", acc, ["company", "is_group"], as_dict=True)
		if not acc_info or acc_info.company != expected_company or acc_info.is_group:
			frappe.throw(_("{0} ({1}) harus berupa akun non-group milik {2}.").format(label, acc, expected_company))

	amount, employee_entries, employee_wise, slip_count = _payroll_entry_payable_summary(pe_doc)
	if slip_count == 0 or amount <= 0:
		frappe.throw(_("Payroll Entry {0} belum memiliki Salary Slip disubmit dengan nilai > 0.").format(pe_doc.name))

	precision = frappe.get_precision("Journal Entry Account", "debit_in_account_currency") or 2
	amount = flt(amount, precision)
	post_date = getdate(posting_date or nowdate())
	ref_no = (batch_ref or pe_doc.name).strip()
	payer_cc = frappe.get_cached_value("Company", payer_company, "cost_center")

	# JE 1: Payer company (e.g. PT. JUARA ROTI INDONESIA)
	je1 = frappe.get_doc(
		{
			"doctype": "Journal Entry",
			"voucher_type": "Inter Company Journal Entry",
			"company": payer_company,
			"posting_date": post_date,
			"cheque_no": ref_no,
			"cheque_date": post_date,
			"party_not_required": 1,
			"user_remark": _("Pembayaran Intercompany Payroll {0} ({1}) periode {2} s.d. {3}").format(
				pe_doc.name, pe_doc.company, pe_doc.start_date, pe_doc.end_date
			),
			"accounts": [
				{
					"account": payer_receivable_account,
					"debit_in_account_currency": amount,
					"cost_center": payer_cc,
					"user_remark": f"{pe_doc.company} · {pe_doc.name}",
				},
				{
					"account": payer_bank_account,
					"credit_in_account_currency": amount,
					"cost_center": payer_cc,
				},
			],
		}
	)
	je1.insert()

	# JE 2: Outlet company (clears Hutang Gaji against Payroll Entry -> credits Outlet Internal Account)
	outlet_lines = _build_outlet_payable_lines(pe_doc, amount, employee_entries, employee_wise)
	outlet_lines.append(
		{
			"account": outlet_credit_account,
			"credit_in_account_currency": amount,
			"cost_center": pe_doc.cost_center,
			"user_remark": f"{payer_company} · {je1.name}",
		}
	)
	je2 = frappe.get_doc(
		{
			"doctype": "Journal Entry",
			"voucher_type": "Inter Company Journal Entry",
			"company": pe_doc.company,
			"posting_date": post_date,
			"inter_company_journal_entry_reference": je1.name,
			"cheque_no": ref_no,
			"cheque_date": post_date,
			"party_not_required": 0 if employee_wise else 1,
			"user_remark": _("Pelunasan Hutang Gaji {0} dibayarkan oleh {1} (Ref: {2})").format(
				pe_doc.name, payer_company, je1.name
			),
			"accounts": outlet_lines,
		}
	)
	je2.insert()

	if submit:
		je1.submit()
		je2.submit()  # update_inter_company_jv() sets je1.inter_company_journal_entry_reference = je2.name
	else:
		# Link draft je1 -> je2 so Accounting can inspect both sides together before submitting
		frappe.db.set_value("Journal Entry", je1.name, "inter_company_journal_entry_reference", je2.name)

	return {
		"payroll_entry": pe_doc.name,
		"company": pe_doc.company,
		"payer_je": je1.name,
		"outlet_je": je2.name,
		"amount": amount,
		"docstatus": 1 if submit else 0,
	}


@frappe.whitelist(methods=["POST"])
def create_intercompany_journal(
	payroll_entry: str,
	posting_date: str | None = None,
	payer_company: str | None = None,
	payer_bank_account: str | None = None,
	payer_receivable_account: str | None = None,
	outlet_credit_account: str | None = None,
	outlet_fallback_number: str | None = None,
	batch_ref: str | None = None,
	submit: int | bool = 0,
) -> dict:
	"""Create one paired Inter Company Journal Entry for a single Payroll Entry; returns {ok, ...} or {ok: False, error}."""
	do_submit = bool(cint(submit))
	_require_access(submit=do_submit)
	settings = _settings()
	payer = (payer_company or _default_payer_company()).strip()
	recv_num = (settings.get("intercompany_receivable_account_number") or "1132.003").strip()
	outlet_hint = (settings.get("intercompany_payable_account_name") or "Hutang Internal - JURI").strip()

	if not payer:
		return {"ok": False, "payroll_entry": payroll_entry, "error": _("Company Pembayar wajib diisi.")}
	if not payer_bank_account:
		return {"ok": False, "payroll_entry": payroll_entry, "error": _("Akun Bank Pembayar wajib dipilih.")}

	recv_acc = payer_receivable_account or resolve_account_by_number(payer, recv_num)
	if not recv_acc:
		return {
			"ok": False,
			"payroll_entry": payroll_entry,
			"error": _("Akun Piutang Internal ({0}) tidak ditemukan di {1}.").format(recv_num, payer),
		}

	try:
		pe_doc = frappe.get_doc("Payroll Entry", payroll_entry)
		require_company_payroll_scope(pe_doc.company)
		credit_acc = resolve_outlet_credit_account(
			pe_doc.company,
			hint=outlet_hint,
			fallback_number=outlet_fallback_number,
			override_account=outlet_credit_account,
		)
		if not credit_acc:
			return {
				"ok": False,
				"payroll_entry": payroll_entry,
				"company": pe_doc.company,
				"error": _("Akun kredit outlet belum tersedia/dipilih di {0}.").format(pe_doc.company),
			}

		result = _create_pair(
			pe_doc=pe_doc,
			posting_date=posting_date or nowdate(),
			payer_company=payer,
			payer_bank_account=payer_bank_account,
			payer_receivable_account=recv_acc,
			outlet_credit_account=credit_acc,
			batch_ref=batch_ref,
			submit=do_submit,
		)
		frappe.db.commit()  # nosemgrep: per-entry request isolation matching bulk payroll
		return {"ok": True, **result}
	except Exception as exc:
		frappe.db.rollback()
		frappe.log_error(title=f"Intercompany Payroll JE: {payroll_entry}")
		return {"ok": False, "payroll_entry": payroll_entry, "error": strip_html(str(exc)) or exc.__class__.__name__}
	finally:
		frappe.clear_messages()
