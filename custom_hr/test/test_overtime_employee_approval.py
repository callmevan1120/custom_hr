"""Employee decisions cannot promote/reject another member or bypass workflow."""

import unittest
from copy import deepcopy
from unittest.mock import patch

import frappe

from custom_hr.services import overtime_approval as service
from custom_hr.api import overtime_pay


def request():
	return frappe.get_doc({
		"doctype": "Overtime Request", "name": "OT-TEST", "owner": "requester@example.com",
		"status": "Menunggu Leader", "company": "Company", "date": "2026-10-28",
		"start_time": "17:00:00", "end_time": "19:00:00", "overtime_type": "Lembur",
		"employees": [{"name": "ROW-A", "employee": "EMP-A", "employee_name": "A"}, {"name": "ROW-B", "employee": "EMP-B", "employee_name": "B"}],
	})


class TestEmployeeOvertimeApproval(unittest.TestCase):
	def setUp(self):
		self.doc = request()
		self.workflow = frappe._dict(workflow_state_field="status", states=[frappe._dict(state=s, doc_status="0", update_field=None) for s in [*service.PENDING_STATES, *service.FINAL_STATES]])

	def tearDown(self):
		frappe.clear_messages()

	def transition(self, state):
		return frappe._dict(action="Setujui", next_state=state, transition_tasks=None)

	def decide(self, employee, next_state, access=True):
		with patch.object(service, "get_transitions", return_value=[self.transition(next_state)]), patch.object(service, "has_approval_access", return_value=access), patch.object(self.doc, "save") as save, patch.object(self.doc, "add_comment"):
			result = service.decide_employee(self.doc, employee, "Setujui", self.workflow)
		return result, save

	def test_approve_only_one_employee_and_keep_other_at_original_stage(self):
		result, save = self.decide("EMP-A", "Menunggu SPV")
		self.assertEqual(self.doc.employees[0].approval_state, "Menunggu SPV")
		self.assertEqual(self.doc.employees[1].approval_state, "Menunggu Leader")
		self.assertFalse(self.doc.employees[1].decision_by)
		self.assertEqual(result["request_status"], "Menunggu Leader")
		save.assert_called_once_with()
		self.assertNotIn("employee_decision_token", self.doc.flags)

	def test_mixed_final_decisions_preserved_and_parent_is_only_summary(self):
		self.doc.employees[0].approval_state = "Disetujui"
		self.doc.employees[1].approval_state = "Menunggu HRD"
		result, _ = self.decide("EMP-B", "Ditolak")
		self.assertEqual(result["request_status"], "Disetujui")
		self.assertEqual(self.doc.employees[0].approval_state, "Disetujui")
		self.assertEqual(self.doc.employees[1].approval_state, "Ditolak")

	def test_earliest_pending_stage_determines_parent_summary(self):
		self.doc.employees[0].approval_state = "Menunggu HRD"
		self.doc.employees[1].approval_state = "Menunggu SPV"
		self.assertEqual(service.aggregate_state(self.doc), "Menunggu SPV")

	def test_all_rejected_means_parent_rejected(self):
		for row in self.doc.employees:
			row.approval_state = "Ditolak"
		self.assertEqual(service.aggregate_state(self.doc), "Ditolak")

	def test_foreign_employee_or_final_employee_is_rejected(self):
		with self.assertRaises(frappe.PermissionError):
			service.decide_employee(self.doc, "FOREIGN", "Setujui", self.workflow)
		self.doc.employees[0].approval_state = "Ditolak"
		with self.assertRaises(frappe.ValidationError):
			service.decide_employee(self.doc, "EMP-A", "Setujui", self.workflow)

	def test_workflow_self_approval_condition_cannot_be_bypassed(self):
		with self.assertRaises(frappe.PermissionError):
			self.decide("EMP-A", "Disetujui", access=False)
		self.assertFalse(self.doc.employees[0].approval_state)

	def test_assignment_stamping_only_targets_approved_employee(self):
		self.doc.status = "Disetujui"
		self.doc.employees[0].approval_state = "Disetujui"
		self.doc.employees[1].approval_state = "Ditolak"
		with patch("frappe.get_all", return_value=[] ) as query:
			self.doc.stamp_assignments()
		self.assertEqual(query.call_count, 1)
		self.assertEqual(query.call_args.kwargs["filters"]["employee"], "EMP-A")

	def test_external_raw_document_cannot_edit_row_decision(self):
		old = deepcopy(self.doc)
		self.doc.employees[0].approval_state = "Disetujui"
		self.doc.flags.employee_decision_token = True  # Client boolean is not the token.
		with patch.object(self.doc, "get_doc_before_save", return_value=old), self.assertRaises(frappe.PermissionError):
			service.protect_employee_decisions(self.doc)

	def test_external_group_workflow_cannot_decide_multiple_employees(self):
		old = deepcopy(self.doc)
		self.doc.status = "Disetujui"
		with patch.object(self.doc, "get_doc_before_save", return_value=old), self.assertRaises(frappe.ValidationError):
			service.protect_employee_decisions(self.doc)

	def test_approved_row_cannot_be_removed_from_request(self):
		self.doc.employees[0].approval_state = "Disetujui"
		old = deepcopy(self.doc)
		self.doc.employees = [self.doc.employees[1]]
		with patch.object(self.doc, "get_doc_before_save", return_value=old), self.assertRaises(frappe.ValidationError):
			service.protect_employee_decisions(self.doc)

	def test_only_the_calendar_hour_correction_may_change_the_hours_after_decisions_started(self):
		for row in self.doc.employees:
			row.approval_state = "Menunggu SPV"
		old = deepcopy(self.doc)
		self.doc.end_time = "18:00:00"
		with patch.object(self.doc, "get_doc_before_save", return_value=old), self.assertRaises(frappe.ValidationError):
			service.protect_employee_decisions(self.doc)
		self.doc.flags.overtime_time_token = service.TIME_EDIT_TOKEN
		with patch.object(self.doc, "get_doc_before_save", return_value=old):
			service.protect_employee_decisions(self.doc)
			self.doc.date = "2026-10-29"  # the token unlocks the hours only
			with self.assertRaises(frappe.ValidationError):
				service.protect_employee_decisions(self.doc)
		self.doc.flags.overtime_time_token = object()  # a look-alike flag unlocks nothing
		self.doc.date = old.date
		with patch.object(self.doc, "get_doc_before_save", return_value=old), self.assertRaises(frappe.ValidationError):
			service.protect_employee_decisions(self.doc)

	def test_legacy_rows_keep_parent_state_until_first_individual_action(self):
		self.doc.status = "Menunggu HRD"
		self.assertEqual(service.employee_state(self.doc, self.doc.employees[0]), "Menunggu HRD")
		self.assertEqual(service.employee_view(self.doc, self.doc.employees[0]).status, "Menunggu HRD")

	def test_payroll_only_includes_approved_employee_even_when_parent_is_pending(self):
		settings = frappe._dict(overtime_hourly_divisor=173, overtime_salary_component="Lembur")
		requests = [frappe._dict(name="OT", date="2026-10-28", planned_hours=2, status="Menunggu HRD")]
		rows = [frappe._dict(parent="OT", employee="EMP-A", approval_state="Disetujui"), frappe._dict(parent="OT", employee="EMP-B", approval_state="Ditolak"), frappe._dict(parent="OT", employee="EMP-C", approval_state="Menunggu HRD")]
		attendance = [frappe._dict(employee="EMP-A", attendance_date="2026-10-28", actual_overtime_duration=2)]
		def query(doctype, **kwargs):
			return {"Overtime Request": requests, "Overtime Request Employee": rows, "Attendance": attendance}[doctype]
		with patch("frappe.get_cached_doc", return_value=settings), patch("frappe.get_all", side_effect=query), patch.object(overtime_pay, "_wage_base", return_value=1730000), patch("frappe.db.get_value", return_value=frappe._dict(employee_name="A", department="Office")):
			result = overtime_pay.collect_month("2026-10-01")
		self.assertEqual([r["employee"] for r in result["rows"]], ["EMP-A"])
		self.assertEqual(result["rows"][0]["amount"], 35000)

	def test_new_document_cannot_supply_preapproved_employee(self):
		doc = frappe.get_doc({"doctype": "Overtime Request", "employees": [{"employee": "EMP-A", "approval_state": "Disetujui"}]})
		with self.assertRaises(frappe.PermissionError):
			service.protect_employee_decisions(doc)

	def test_rejected_employee_can_be_re_requested_without_blocking_other_members(self):
		self.doc.employees[0].approval_state = "Ditolak"
		with patch("frappe.get_all", side_effect=[[frappe._dict(name="OTHER")], []]) as query:
			self.doc.validate_no_duplicate()
		self.assertEqual(query.call_args.kwargs["filters"]["employee"], ["in", ["EMP-B"]])

	def test_hr_manager_may_edit_approved_request_details_and_employees_but_not_locked_fields(self):
		self.doc.status = "Disetujui"
		for row in self.doc.employees:
			row.approval_state = "Disetujui"
		old = deepcopy(self.doc)
		self.doc.end_time = "21:00:00"
		self.doc.date = "2026-10-29"
		self.doc.employees = [self.doc.employees[0]]
		with (
			patch.object(self.doc, "get_doc_before_save", return_value=old),
			patch.dict(frappe.session, {"user": "hr@example.com"}),
			patch("frappe.get_roles", return_value=["HR Manager"]),
		):
			service.protect_employee_decisions(self.doc)
			# Status / company remain locked even for HR Manager
			self.doc.status = "Ditolak"
			with self.assertRaises(frappe.ValidationError):
				service.protect_employee_decisions(self.doc)

		# Non-HR user is still blocked from editing an approved request
		self.doc.status = "Disetujui"
		with (
			patch.object(self.doc, "get_doc_before_save", return_value=old),
			patch.dict(frappe.session, {"user": "leader@example.com"}),
			patch("frappe.get_roles", return_value=["Outlet Leader"]),
			self.assertRaises(frappe.ValidationError),
		):
			service.protect_employee_decisions(self.doc)

	def test_decide_employee_submits_when_parent_reaches_approved_docstatus_1(self):
		self.workflow = frappe._dict(
			workflow_state_field="status",
			states=[
				frappe._dict(state=s, doc_status="1" if s == "Disetujui" else ("2" if s == "Dibatalkan" else "0"), update_field=None)
				for s in [*service.PENDING_STATES, *service.FINAL_STATES]
			],
		)
		self.doc.employees[0].approval_state = "Disetujui"
		self.doc.employees[1].approval_state = "Menunggu HRD"
		with (
			patch.object(service, "get_transitions", return_value=[self.transition("Disetujui")]),
			patch.object(service, "has_approval_access", return_value=True),
			patch.object(self.doc, "submit") as submit,
			patch.object(self.doc, "save") as save,
			patch.object(self.doc, "add_comment"),
		):
			result = service.decide_employee(self.doc, "EMP-B", "Setujui", self.workflow)
		self.assertEqual(result["request_status"], "Disetujui")
		submit.assert_called_once_with()
		save.assert_not_called()

	def test_cancelled_request_reports_dibatalkan_and_is_excluded_from_payroll_and_duplicate_check(self):
		self.doc.docstatus = 2
		self.doc.status = "Dibatalkan"
		self.doc.employees[0].approval_state = "Disetujui"
		self.assertEqual(service.employee_state(self.doc, self.doc.employees[0]), "Dibatalkan")
		self.assertEqual(service.aggregate_state(self.doc), "Dibatalkan")
		with self.assertRaises(frappe.ValidationError):
			service.decide_employee(self.doc, "EMP-A", "Setujui", self.workflow)

		# Cancelled request (docstatus=2) must never be paid even if a child row retained Disetujui.
		settings = frappe._dict(overtime_hourly_divisor=173, overtime_salary_component="Lembur")
		requests = [frappe._dict(name="OT-CANC", date="2026-10-28", planned_hours=2, status="Dibatalkan", docstatus=2)]
		rows = [frappe._dict(parent="OT-CANC", employee="EMP-A", approval_state="Disetujui")]
		attendance = [frappe._dict(employee="EMP-A", attendance_date="2026-10-28", actual_overtime_duration=2)]

		def query(doctype, **kwargs):
			return {"Overtime Request": requests, "Overtime Request Employee": rows, "Attendance": attendance}[doctype]

		with patch("frappe.get_cached_doc", return_value=settings), patch("frappe.get_all", side_effect=query):
			result = overtime_pay.collect_month("2026-10-01")
		self.assertEqual(result["rows"], [])


class TestOvertimeRequestSubmittableLifecycleDB(unittest.TestCase):
	"""End-to-end DB test: submit on approval, edit after submit, cancel safely without touching Attendance."""

	def setUp(self):
		self._prev_user = frappe.session.user
		frappe.set_user("Administrator")
		self.addCleanup(self._cleanup)

	def _cleanup(self):
		frappe.db.rollback()
		frappe.set_user(self._prev_user)

	def test_submit_edit_and_cancel_unlinks_attendance_and_deletes_overtime_list_without_cancelling_attendance(self):
		from frappe.desk.form.linked_with import get_submitted_linked_docs
		from frappe.model.workflow import apply_workflow

		from custom_hr.api import leave_calendar

		emp = frappe.get_all("Employee", filters={"status": "Active"}, fields=["name", "company"], limit=1)
		ot_type = frappe.get_all("Overtime Type", filters={"disabled": 0}, pluck="name", limit=1)
		if not emp or not ot_type:
			self.skipTest("Requires at least one Active Employee and enabled Overtime Type")

		emp_name, company = emp[0].name, emp[0].company
		ot_date = "2026-12-28"
		# Ensure clean date for this employee in this rolled-back transaction.
		frappe.db.delete("Attendance", {"employee": emp_name, "attendance_date": ot_date})
		frappe.db.delete("Overtime List", {"employee": emp_name, "date": ot_date})

		# 1. Create a submitted Attendance with actual overtime duration.
		att = frappe.get_doc(
			{
				"doctype": "Attendance",
				"employee": emp_name,
				"company": company,
				"attendance_date": ot_date,
				"status": "Present",
				"actual_overtime_duration": 3.0,
			}
		)
		att.insert(ignore_permissions=True)
		att.submit()

		# 2. Create Draft Overtime Request and approve via Working Calendar (submits docstatus=1).
		ot = frappe.get_doc(
			{
				"doctype": "Overtime Request",
				"company": company,
				"date": ot_date,
				"overtime_type": ot_type[0],
				"start_time": "17:00:00",
				"end_time": "19:00:00",
				"reason": "test submittable cancel",
				"employees": [{"employee": emp_name}],
			}
		)
		ot.insert(ignore_permissions=True)
		if ot.status != "Menunggu HRD":
			ot.db_set("status", "Menunggu HRD")
		ot.reload()
		self.assertEqual(ot.docstatus, 0)

		wf = frappe.get_doc("Workflow", "Pengajuan Lembur")
		res = service.decide_employee(ot, emp_name, "Setujui", wf)
		self.assertEqual(res["request_status"], "Disetujui")
		ot.reload()
		att.reload()
		self.assertEqual(ot.docstatus, 1)
		self.assertEqual(ot.status, "Disetujui")
		self.assertTrue(frappe.db.exists("Overtime List", {"overtime_request": ot.name, "employee": emp_name}))
		self.assertEqual(att.overtime_request, ot.name)
		self.assertEqual(float(att.approved_overtime_hours), 2.0)
		self.assertEqual(float(att.paid_overtime_hours), 2.0)

		# 3. HR Manager can still update hours after submit via Working Calendar.
		leave_calendar.update_overtime_hours(ot.name, "2.30", str(ot.modified))
		ot.reload()
		att.reload()
		self.assertEqual(float(ot.planned_hours), 2.5)
		self.assertEqual(float(att.approved_overtime_hours), 2.5)
		self.assertEqual(
			float(frappe.db.get_value("Overtime List", {"overtime_request": ot.name, "employee": emp_name}, "planned_hours")),
			2.5,
		)

		# 4. Client cancel guard ignores Attendance & Overtime List so no "Cancel All Documents" prompt fires.
		linked = get_submitted_linked_docs(
			"Overtime Request", ot.name, ignore_doctypes_on_cancel_all=["Attendance", "Overtime List"]
		)
		self.assertEqual(linked["docs"], [])

		# 5. Cancel via Workflow action "Batalkan" -> docstatus=2, Attendance stays Submitted & unlinked, Overtime List gone.
		apply_workflow(ot, "Batalkan")
		ot.reload()
		att.reload()
		self.assertEqual(ot.docstatus, 2)
		self.assertEqual(ot.status, "Dibatalkan")
		self.assertFalse(frappe.db.exists("Overtime List", {"overtime_request": ot.name}))
		self.assertEqual(att.docstatus, 1)  # Attendance is NOT cancelled or deleted!
		self.assertIsNone(att.overtime_request)
		self.assertIsNone(att.overtime_type)
		self.assertEqual(float(att.approved_overtime_hours), 0.0)
		self.assertEqual(float(att.paid_overtime_hours), 0.0)
		self.assertEqual(overtime_pay.paid_overtime(ot_date, ot_date, employee=emp_name), {})

		# 6. Cancelled Overtime Request appears as 'cancelled' in Working Calendar and cannot be edited.
		cal = leave_calendar.get_leave_calendar(ot_date, ot_date, employee=emp_name, kind="overtime")
		matching = [i for i in cal["items"] if i["name"] == ot.name]
		self.assertEqual(len(matching), 1)
		self.assertEqual(matching[0]["calendar_status"], "cancelled")
		self.assertFalse(matching[0]["can_edit_hours"])
		with self.assertRaises(frappe.PermissionError):
			leave_calendar.update_overtime_hours(ot.name, "2", str(ot.modified))

		# 7. A new Overtime Request for the same employee & date is allowed after cancellation.
		ot2 = frappe.get_doc(
			{
				"doctype": "Overtime Request",
				"company": company,
				"date": ot_date,
				"overtime_type": ot_type[0],
				"start_time": "17:00:00",
				"end_time": "18:00:00",
				"reason": "re-request after cancel",
				"employees": [{"employee": emp_name}],
			}
		)
		ot2.insert(ignore_permissions=True)
		self.assertTrue(ot2.name)
