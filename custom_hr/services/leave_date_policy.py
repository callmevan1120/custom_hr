"""Per-Leave-Type backdate & minimum advance-notice date policy.

- `perbolehkan_backdate = 1`: employee may pick past dates (e.g. Sakit); `min_hari_sebelum` is ignored/0.
- `perbolehkan_backdate = 0`: employee may only pick `today + max(min_hari_sebelum, 0)` or later.
  - `min_hari_sebelum = 0` -> today and future allowed, past disabled.
  - `min_hari_sebelum = 7` -> H-7 and later allowed, anything earlier disabled.
"""

from __future__ import annotations

from datetime import date

import frappe
from frappe import _
from frappe.utils import add_days, cint, formatdate, getdate

EXEMPT_STATUSES = frozenset({"Rejected", "Cancelled"})
BYPASS_ROLES = frozenset({"System Manager", "HR Manager"})


def validate_leave_type_date_policy(doc, method=None) -> None:
	"""Leave Type validate: keep backdate and min lead days mutually consistent."""
	if cint(doc.get("perbolehkan_backdate")):
		doc.min_hari_sebelum = 0
		return
	if cint(doc.get("min_hari_sebelum")) < 0:
		frappe.throw(_("Minimal Pengajuan Sebelum Mulai (Hari) tidak boleh bernilai negatif."))


def get_leave_type_date_policy(leave_type: str | None) -> frappe._dict:
	if not leave_type:
		return frappe._dict(perbolehkan_backdate=0, min_hari_sebelum=0)
	row = frappe.db.get_value(
		"Leave Type",
		leave_type,
		["perbolehkan_backdate", "min_hari_sebelum"],
		as_dict=True,
	)
	if not row:
		return frappe._dict(perbolehkan_backdate=0, min_hari_sebelum=0)
	allow_backdate = cint(row.get("perbolehkan_backdate"))
	min_days = 0 if allow_backdate else max(cint(row.get("min_hari_sebelum")), 0)
	return frappe._dict(perbolehkan_backdate=allow_backdate, min_hari_sebelum=min_days)


def min_allowed_from_date(policy: dict | None, today=None) -> date | None:
	"""Earliest permitted `from_date` for a Leave Type, or None when backdate is allowed."""
	if not policy:
		return getdate(today)
	if cint(policy.get("perbolehkan_backdate")):
		return None
	lead_days = max(cint(policy.get("min_hari_sebelum")), 0)
	return add_days(getdate(today), lead_days)


def can_bypass_leave_date_policy(user: str | None = None) -> bool:
	"""Desk HR override so HR Manager / System Manager can record emergency/manual backdated leaves."""
	user = user or frappe.session.user
	if not user or user == "Administrator":
		return True
	roles = set(frappe.get_roles(user))
	if roles & BYPASS_ROLES:
		return True
	extra_role = frappe.db.get_single_value("HR Settings", "role_allowed_to_create_backdated_leave_application")
	return bool(extra_role and extra_role in roles)


def _should_enforce_on_doc(doc) -> bool:
	if frappe.flags.in_patch or frappe.flags.in_migrate:
		return False
	if not doc.get("leave_type") or not doc.get("from_date"):
		return False
	if (doc.get("status") or "") in EXEMPT_STATUSES:
		return False
	# Enforce when creating a new request, or when a draft modifies its leave_type/from_date.
	# Never block approving/submitting an existing request that was already valid when created.
	if doc.is_new():
		return True
	if cint(doc.get("docstatus")) != 0:
		return False
	return bool(doc.has_value_changed("from_date") or doc.has_value_changed("leave_type"))


def validate_leave_application_dates(doc, today=None) -> None:
	"""Validate Leave Application `from_date` against its Leave Type's backdate & lead-day policy."""
	if not _should_enforce_on_doc(doc):
		return
	force_enforce = bool(getattr(doc, "flags", None) and doc.flags.get("enforce_leave_date_policy"))
	if not force_enforce and can_bypass_leave_date_policy():
		return

	policy = get_leave_type_date_policy(doc.leave_type)
	min_date = min_allowed_from_date(policy, today=today)
	if not min_date:
		return

	from_date = getdate(doc.from_date)
	if from_date < min_date:
		if policy.min_hari_sebelum > 0:
			frappe.throw(
				_(
					"Pengajuan {0} minimal diajukan {1} hari sebelumnya (paling cepat mulai tanggal {2})."
				).format(frappe.bold(doc.leave_type), policy.min_hari_sebelum, formatdate(min_date))
			)
		frappe.throw(
			_(
				"Pengajuan {0} tidak diperbolehkan mundur (backdate). Pilih tanggal mulai {1} atau setelahnya."
			).format(frappe.bold(doc.leave_type), formatdate(min_date))
		)


@frappe.whitelist(methods=["GET", "POST"])
def get_leave_type_date_policies() -> dict:
	"""Return per-Leave-Type min_date rules (computed using server date) for PWA and Desk calendars."""
	today = getdate()
	rows = frappe.get_all(
		"Leave Type",
		fields=["name", "perbolehkan_backdate", "min_hari_sebelum"],
		ignore_permissions=True,
	)
	policies = {}
	for row in rows:
		allow_backdate = cint(row.get("perbolehkan_backdate"))
		min_days = 0 if allow_backdate else max(cint(row.get("min_hari_sebelum")), 0)
		min_date = None if allow_backdate else str(add_days(today, min_days))
		policies[row.name] = {
			"perbolehkan_backdate": allow_backdate,
			"min_hari_sebelum": min_days,
			"min_date": min_date,
		}
	return {
		"today": str(today),
		"can_bypass_in_desk": can_bypass_leave_date_policy(),
		"policies": policies,
	}
