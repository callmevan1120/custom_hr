"""Date-based approval inbox. Native permissions and workflows remain authoritative."""

from datetime import date, datetime, timedelta

import frappe
from frappe import _
from frappe.model.workflow import (
	apply_workflow,
	get_transitions,
	get_workflow,
	get_workflow_name,
	has_approval_access,
)
from frappe.utils import cint, flt, get_fullname, get_time, getdate
from hrms.hr.doctype.leave_application.leave_application import get_leave_balance_on

from custom_hr.api.overtime_pay import format_hmm, parse_hmm_to_hours
from custom_hr.services.leave_approver import stage_label
from custom_hr.services.overtime_approval import (
	FINAL_STATES,
	TIME_EDIT_TOKEN,
	can_edit_approved_overtime,
	decide_employee,
	employee_state,
	employee_view,
)
from custom_hr.services.overtime_approval import stage_label as overtime_stage_label

TYPES = {"leave": "Leave Application", "overtime": "Overtime Request"}
ENABLED_KINDS = frozenset({"leave", "overtime"})
HR_ROLES = {"HR Manager", "System Manager"}
MAX_REQUESTS = 500
LEAVE_CALENDAR_STATUSES = ("leave_request", "approved_leave", "rejected", "cancelled")
OVERTIME_CALENDAR_STATUSES = ("overtime_request", "approved_overtime")
CALENDAR_STATUSES = (*LEAVE_CALENDAR_STATUSES, *OVERTIME_CALENDAR_STATUSES)
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")
IMAGE_TYPES = frozenset({"PNG", "JPG", "JPEG", "GIF", "WEBP", "BMP"})


def _safe_file_url(url: str | None) -> str | None:
	cleaned = (url or "").strip()
	if not cleaned:
		return None
	if cleaned.startswith("/") or cleaned.startswith(("http://", "https://")):
		return cleaned
	return None


def _is_image_attachment(file_url: str, file_name: str, file_type: str | None) -> bool:
	if (file_type or "").strip().upper() in IMAGE_TYPES:
		return True
	lowered = (file_name or file_url).lower()
	return lowered.endswith(IMAGE_EXTENSIONS)


def _attachments_by_doc(doctype: str, names: list[str]) -> dict[str, list[dict]]:
	"""Batch-load File attachments for readable calendar documents (no N+1 per row)."""
	docnames = list(dict.fromkeys(str(name) for name in names if name))
	if not docnames:
		return {}
	rows = frappe.get_all(
		"File",
		filters={"attached_to_doctype": doctype, "attached_to_name": ["in", docnames]},
		fields=["name", "attached_to_name", "file_name", "file_url", "file_type"],
		order_by="creation asc",
		ignore_permissions=True,
	)
	grouped: dict[str, list[dict]] = {}
	for row in rows:
		url = _safe_file_url(row.get("file_url"))
		if not url:
			continue
		file_name = (row.get("file_name") or url.rsplit("/", 1)[-1] or row.get("name") or "").strip()
		grouped.setdefault(row.attached_to_name, []).append(
			{
				"name": row.get("name"),
				"file_name": file_name,
				"file_url": url,
				"is_image": _is_image_attachment(url, file_name, row.get("file_type")),
			}
		)
	return grouped


def _range(start_date, end_date):
	try:
		if not start_date or not end_date:
			raise ValueError
		start, end = getdate(start_date), getdate(end_date)
		if not 0 <= (end - start).days < 62:
			raise ValueError
	except (ValueError, TypeError, OverflowError):
		frappe.throw(_("Choose a valid date range of at most 62 days."))
	return start, end


def _workflow(doctype):
	return get_workflow(doctype) if get_workflow_name(doctype) else None


def _actions(doc, workflow=None):
	if doc.doctype == "Overtime Request" and "overtime" not in ENABLED_KINDS:
		return []
	if cint(doc.docstatus) != 0 or not doc.has_permission("read") or not doc.has_permission("write"):
		return []
	if workflow:
		result = []
		for transition in get_transitions(doc, workflow):
			if not has_approval_access(frappe.session.user, doc, transition):
				continue
			label = transition.action.casefold().strip()
			if label.startswith(("setujui", "approve")):
				kind = "approve"
			elif label.startswith(("tolak", "reject")):
				kind = "reject"
			else:
				continue
			action = {"action": transition.action, "kind": kind, "next_state": transition.next_state}
			# one button per action: a user holding several allowed roles matches one row per role
			if action not in result:
				result.append(action)
		return result
	if doc.doctype != "Leave Application" or doc.status != "Open" or not doc.has_permission("submit"):
		return []
	user = frappe.session.user
	is_hr = user == "Administrator" or bool(HR_ROLES & set(frappe.get_roles()))
	if doc.leave_approver != user and not is_hr:
		return []
	prevent_self = cint(frappe.db.get_single_value("HR Settings", "prevent_self_leave_approval"))
	employee_user = frappe.db.get_value("Employee", doc.employee, "user_id")
	result = [{"action": "Reject", "kind": "reject", "next_state": "Rejected"}]
	if not (prevent_self and employee_user == user):
		result.insert(0, {"action": "Approve", "kind": "approve", "next_state": "Approved"})
	return result


def _leave_calendar_status(doc):
	# Native leave status/docstatus, not a PL/intermediate Workflow approval,
	# determines whether this is actual approved leave.
	if cint(doc.docstatus) == 2 or doc.status == "Cancelled":
		return "cancelled"
	if doc.status == "Rejected":
		return "rejected"
	if doc.status == "Approved" and cint(doc.docstatus) == 1:
		return "approved_leave"
	return "leave_request"


def _overtime_calendar_status(state, docstatus=0):
	if cint(docstatus) == 2 or state == "Dibatalkan":
		return "cancelled"
	if state == "Disetujui":
		return "approved_overtime"
	if state == "Ditolak":
		return "rejected"
	return "overtime_request"


def _leave_balance(doc):
	"""Remaining entitlement of the requested leave type, so the approver can judge the request."""
	rules = frappe.db.get_value("Leave Type", doc.leave_type, ["is_lwp", "allow_negative"], as_dict=True) or {}
	if cint(rules.get("is_lwp")):
		return {"leave_balance": None, "exceeds_balance": False}
	# leave_application lets approvers who can read this request (but not the Employee) see the balance
	balance = flt(get_leave_balance_on(doc.employee, doc.leave_type, getdate(doc.from_date), leave_application=doc.name))
	exceeds = flt(doc.total_leave_days) > balance and not cint(rules.get("allow_negative"))
	return {"leave_balance": balance, "exceeds_balance": bool(exceeds)}


def _timestamp_text(value) -> str | None:
	if not value:
		return None
	if isinstance(value, datetime):
		return value.strftime("%Y-%m-%d %H:%M:%S")
	return str(value).split(".", 1)[0]


def _employee_outlets(employees: list[str]) -> dict[str, str | None]:
	names = sorted({emp for emp in employees if emp})
	if not names:
		return {}
	rows = frappe.db.sql(
		"SELECT name, outlet FROM `tabEmployee` WHERE name IN %s",
		(tuple(names),),
	)
	return dict(rows)


def _request(doc, kind, actions, workflow, overtime_row=None, attachments=None, *, outlet_map=None):
	if kind == "leave":
		employees = [{"employee": doc.employee, "employee_name": doc.employee_name or doc.employee}]
		start, end = getdate(doc.from_date), getdate(doc.to_date)
		details = doc.leave_type
		if cint(doc.half_day):
			details += " · " + _("Half Day")
		description = doc.description or ""
	else:
		if overtime_row is None:
			frappe.throw(_("Choose the employee to process."))
		employees = [{"employee": overtime_row.employee, "employee_name": overtime_row.employee_name or overtime_row.employee}]
		start = end = getdate(doc.date)
		start_text, end_text = _clock_text(doc.start_time), _clock_text(doc.end_time)
		details = f"{start_text} – {end_text} ({format_hmm(doc.planned_hours)} " + _("hours") + ")"
		description = doc.get("reason") or ""
		can_edit_hours = bool(actions) or (
			employee_state(doc, overtime_row) == "Disetujui"
			and cint(doc.get("docstatus")) != 2
			and can_edit_approved_overtime()
		)
		overtime = {
			"start_time": start_text,
			"end_time": end_text,
			"planned_hours": doc.planned_hours,
			"employee_count": len(doc.employees),
			"can_edit_hours": can_edit_hours,
		}
	return {
		"doctype": doc.doctype, "name": doc.name, "kind": kind,
		"employee": employees[0]["employee"],
		"calendar_status": _leave_calendar_status(doc) if kind == "leave" else _overtime_calendar_status(employee_state(doc, overtime_row), doc.get("docstatus")),
		"from_date": str(start), "to_date": str(end), "employees": employees,
		"status": overtime_stage_label(doc, employee_state(doc, overtime_row)) if overtime_row else (stage_label(doc.get(workflow.workflow_state_field), doc) if workflow else doc.status),
		"details": details, "description": description, "company": doc.company,
		"outlet": (
			outlet_map.get(doc.employee)
			if outlet_map is not None
			else frappe.db.get_value("Employee", doc.employee, "outlet")
		)
		if kind == "leave"
		else doc.get("outlet"),
		"creation": _timestamp_text(doc.get("creation")),
		"modified": str(doc.modified), "actions": actions,
		"attachments": list(attachments or []),
		**((_leave_balance(doc) if cint(doc.get("docstatus")) == 0 else {}) if kind == "leave" else overtime),
	}


@frappe.whitelist(methods=["GET"])
def approver_companies():
	"""Company filter options for a non-HR approver: their outlets (named after their Company) and their departments' companies."""
	from custom_hr.api.overtime import _their_outlets

	user = frappe.session.user
	departments = frappe.get_all(
		"Department Approver",
		filters={"approver": user, "parenttype": "Department", "parentfield": "leave_approvers", "idx": ["<=", 2]},
		pluck="parent", ignore_permissions=True,
	)
	companies = frappe.get_all("Department", filters={"name": ["in", departments]}, pluck="company", ignore_permissions=True) if departments else []
	return sorted(set(_their_outlets(user)) | {company for company in companies if company})


@frappe.whitelist(methods=["GET"])
def get_leave_calendar(start_date, end_date, employee=None, company=None, kind=None, department=None):
	"""Readable requests at every stage; actions remain native permission-gated."""
	start, end = _range(start_date, end_date)
	staff = _department_staff(department)
	if kind and kind not in TYPES:
		frappe.throw(_("Invalid request type."))
	if kind and kind not in ENABLED_KINDS:
		frappe.throw(_("Overtime approval in the Working Calendar is temporarily disabled. The current focus is leave."))
	items = []
	for category, doctype in TYPES.items():
		if category not in ENABLED_KINDS:
			continue
		if kind and kind != category:
			continue
		if not frappe.has_permission(doctype, "read"):
			continue
		workflow = _workflow(doctype)
		filters = {}
		if company:
			filters["company"] = company
		if category == "leave":
			filters.update(from_date=["<=", end], to_date=[">=", start])
			if employee:
				filters["employee"] = employee
			if department:
				filters["department"] = department
		else:
			filters["date"] = ["between", [start, end]]  # every stage, approved, rejected, and cancelled included, like leave
		# Never use get_all/ignore_permissions: list counts must not leak other teams.
		rows = frappe.get_list(doctype, filters=filters, fields=["name"], order_by="creation asc", limit_page_length=MAX_REQUESTS + 1)
		if len(rows) > MAX_REQUESTS:
			frappe.throw(_("Too many requests. Narrow the date range or filters."))
		readable_docs = []
		for row in rows:
			doc = frappe.get_doc(doctype, row.name)
			if not doc.has_permission("read"):
				continue
			readable_docs.append(doc)
		attachments_map = _attachments_by_doc(doctype, [doc.name for doc in readable_docs])
		outlet_map = _employee_outlets([doc.employee for doc in readable_docs]) if category == "leave" else None
		for doc in readable_docs:
			members = doc.employees if category == "overtime" else [None]
			for member in members:
				if member and employee and member.employee != employee:
					continue
				if member and staff is not None and member.employee not in staff:
					continue
				view = employee_view(doc, member) if member else doc
				item = _request(
					doc, category, _actions(view, workflow), workflow, member,
					attachments=attachments_map.get(doc.name), outlet_map=outlet_map,
				)
				if getdate(item["from_date"]) <= end and getdate(item["to_date"]) >= start:
					items.append(item)
	return {"items": items, "counts": _tally(items, start, end), "start_date": str(start), "end_date": str(end)}


def _department_staff(department):
	"""Employees now in the Department: an overtime request has no department, only its employees do."""
	if not department:
		return None
	# names only, matched against rows the user can already read, so nothing leaks
	return set(frappe.get_all("Employee", filters={"department": department}, pluck="name", ignore_permissions=True))


def _tally(items, start, end):
	counts = {}
	for item in items:
		day, last = max(start, getdate(item["from_date"])), min(end, getdate(item["to_date"]))
		while day <= last:
			day_counts = counts.setdefault(str(day), {"leave": 0, "overtime": 0, **{s: 0 for s in CALENDAR_STATUSES}})
			day_counts[item["kind"]] += 1
			status = item.get("calendar_status")
			if status in day_counts:
				day_counts[status] += 1
			day += timedelta(days=1)
	return counts


@frappe.whitelist(methods=["GET"])
def get_leave_counts(start_date, end_date, employee=None, company=None, department=None):
	"""Month-grid counts only: one list query, no per-document load or workflow evaluation.

	Rows come from get_list, so permission conditions still scope what each user counts.
	Day details and actions stay in get_leave_calendar.
	"""
	start, end = _range(start_date, end_date)
	items = []
	if frappe.has_permission("Leave Application", "read"):
		filters = {"from_date": ["<=", end], "to_date": [">=", start]}
		if company:
			filters["company"] = company
		if employee:
			filters["employee"] = employee
		if department:
			filters["department"] = department
		rows = frappe.get_list(
			"Leave Application", filters=filters, fields=["from_date", "to_date", "status", "docstatus"], limit_page_length=0
		)
		items += [
			{"kind": "leave", "calendar_status": _leave_calendar_status(row), "from_date": row.from_date, "to_date": row.to_date}
			for row in rows
		]
	if frappe.has_permission("Overtime Request", "read"):
		items += _overtime_count_items(start, end, employee, company, _department_staff(department))
	return {"counts": _tally(items, start, end), "total": len(items), "start_date": str(start), "end_date": str(end)}


def _overtime_count_items(start, end, employee, company, staff=None):
	"""One item per employee at any stage, the same rows the day detail lists."""
	filters = {"date": ["between", [start, end]]}
	if company:
		filters["company"] = company
	requests = {row.name: row for row in frappe.get_list("Overtime Request", filters=filters, fields=["name", "date", "status", "docstatus"], limit_page_length=0)}
	if not requests:
		return []
	# the parents above are already permission-scoped, so reading their rows directly leaks nothing
	members = frappe.get_all(
		"Overtime Request Employee", filters={"parent": ["in", list(requests)], "parenttype": "Overtime Request"},
		fields=["parent", "employee", "approval_state"],
	)
	return [
		{
			"kind": "overtime",
			"calendar_status": _overtime_calendar_status(
				row.get("approval_state") or requests[row.parent].get("status"),
				requests[row.parent].get("docstatus"),
			),
			"from_date": requests[row.parent].date,
			"to_date": requests[row.parent].date,
		}
		for row in members
		if (not employee or row.employee == employee) and (staff is None or row.employee in staff)
	]


@frappe.whitelist(methods=["POST"])
def decide_approval(doctype, name, action, modified, employee=None):
	"""Recheck authority/state under a row lock; run the real document lifecycle."""
	if doctype not in TYPES.values() or not name or not modified:
		frappe.throw(_("Invalid request."))
	if doctype == "Overtime Request" and "overtime" not in ENABLED_KINDS:
		frappe.throw(_("Overtime approval in the Working Calendar is temporarily disabled. The current focus is leave."))
	# Verify read access before acquiring locks, and never trust a client document.
	doc = frappe.get_doc(doctype, name)
	doc.check_permission("read")
	frappe.db.get_value(doctype, name, "name", for_update=True)
	doc.reload()
	if str(doc.modified) != modified:
		frappe.throw(_("The request has changed. Reload the list before processing."))
	workflow = _workflow(doctype)
	if doctype == "Overtime Request":
		if not employee:
			frappe.throw(_("Choose the employee to process."))
		row = next((r for r in doc.employees if r.employee == employee), None)
		allowed = _actions(employee_view(doc, row), workflow) if row else []
		if action not in {item["action"] for item in allowed}:
			frappe.throw(_("You are not allowed to process this employee."), frappe.PermissionError)
		return decide_employee(doc, employee, action, workflow)
	if employee and employee != doc.employee:
		frappe.throw(_("The employee does not match the request."), frappe.PermissionError)
	allowed = _actions(doc, workflow)
	if action not in {item["action"] for item in allowed}:
		frappe.throw(_("You are not allowed to process this request at its current stage."), frappe.PermissionError)
	if workflow:
		result = apply_workflow(doc, action)
	else:
		doc.status = "Approved" if action == "Approve" else "Rejected"
		doc.submit()
		result = doc
	return {"name": result.name, "status": result.get(workflow.workflow_state_field) if workflow else result.status}


@frappe.whitelist(methods=["POST"])
def update_overtime_hours(name, hours, modified):
	"""The approver of the current stage corrects the total overtime hours; the end time follows from the start.

	The change applies to the whole request, so to every employee on it.
	"""
	if not name or not modified:
		frappe.throw(_("Invalid request."))
	hours = parse_hmm_to_hours(hours)
	doc = frappe.get_doc("Overtime Request", name)
	doc.check_permission("read")
	frappe.db.get_value("Overtime Request", name, "name", for_update=True)
	doc.reload()
	if str(doc.modified) != modified:
		frappe.throw(_("The request has changed. Reload the list before processing."))
	if cint(doc.get("docstatus")) == 2 or doc.status == "Dibatalkan":
		frappe.throw(_("Pengajuan lembur yang sudah dibatalkan tidak dapat diubah."), frappe.PermissionError)
	workflow = _workflow("Overtime Request")
	pending = [row for row in doc.employees if employee_state(doc, row) not in FINAL_STATES]
	is_approver = any(_actions(employee_view(doc, row), workflow) for row in pending)
	is_approved_editor = doc.status == "Disetujui" and cint(doc.get("docstatus")) != 2 and can_edit_approved_overtime()
	if not is_approver and not is_approved_editor:
		frappe.throw(_("Hanya approver tahap ini yang dapat mengubah jam lembur."), frappe.PermissionError)
	before = _hours_label(doc)
	start = datetime.combine(date.min, get_time(doc.start_time))
	# both as text: the stored start is a timedelta, which validate_times cannot subtract from a string
	doc.start_time = start.time().strftime("%H:%M:%S")
	doc.end_time = (start + timedelta(minutes=int(round(hours * 60)))).time().strftime("%H:%M:%S")  # past midnight wraps, as validate_times expects
	doc.flags.overtime_time_token = TIME_EDIT_TOKEN
	try:
		doc.save()  # normal write permission and every overtime rule, including the hour cap of the type
	finally:
		doc.flags.pop("overtime_time_token", None)
	doc.add_comment("Info", _("Total jam lembur diubah oleh {0}: {1} → {2}").format(get_fullname(frappe.session.user), before, _hours_label(doc)))
	return {"name": doc.name, "start_time": _clock_text(doc.start_time), "end_time": _clock_text(doc.end_time), "planned_hours": doc.planned_hours, "modified": str(doc.modified)}


def _clock_text(value) -> str:
	if value in (None, ""):
		return ""
	return get_time(value).strftime("%H:%M:%S")


def _hours_label(doc):
	return f"{format_hmm(doc.planned_hours)} " + _("jam") + f" ({_clock_text(doc.start_time)[:5]}–{_clock_text(doc.end_time)[:5]})"
