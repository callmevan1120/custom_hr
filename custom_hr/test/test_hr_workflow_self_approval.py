"""HR Workflows are Desk-owned (not overwritten by fixtures) with allow_self_approval enabled."""

import os
import unittest
from unittest.mock import patch

import frappe

from custom_hr import hooks
from custom_hr.patches import (
	enable_hr_workflow_self_approval,
	setup_native_leave_workflow,
	setup_overtime_workflow,
)


class TestHrWorkflowSelfApproval(unittest.TestCase):
	def test_overtime_workflow_is_not_in_fixtures(self):
		workflow_fixtures = [
			item for item in hooks.fixtures
			if isinstance(item, dict) and item.get("doctype") == "Workflow"
		]
		self.assertEqual(workflow_fixtures, [])
		fixture_path = os.path.join(os.path.dirname(__file__), "..", "fixtures", "workflow.json")
		self.assertFalse(os.path.exists(fixture_path))
		self.assertIn("custom_hr.patches.setup_overtime_workflow.execute", hooks.after_install)

	def test_default_hr_workflow_configs_check_self_approval_on_all_transitions(self):
		for cfg in (setup_overtime_workflow.configuration(), setup_native_leave_workflow.configuration()):
			self.assertTrue(cfg["transitions"])
			self.assertTrue(
				all(row["allow_self_approval"] == 1 for row in cfg["transitions"]),
				cfg["workflow_name"],
			)

	def test_setup_overtime_workflow_never_overwrites_existing_workflow(self):
		with patch("frappe.db.exists", return_value="Pengajuan Lembur"), patch("frappe.get_doc") as get_doc:
			setup_overtime_workflow.execute()
		get_doc.assert_not_called()

	def test_patch_checks_allow_self_approval_without_altering_other_fields(self):
		saved = []
		rows = [
			frappe._dict(state="Menunggu SPV", action="Setujui", condition="doc.outlet", allow_self_approval=0),
			frappe._dict(state="Menunggu HRD", action="Setujui", condition="", allow_self_approval=1),
		]
		wf = frappe._dict(transitions=rows, save=lambda ignore_permissions=False: saved.append(ignore_permissions))
		with patch("frappe.db.exists", return_value="Pengajuan Lembur"), patch("frappe.get_doc", return_value=wf):
			changed = enable_hr_workflow_self_approval.enable_self_approval("Pengajuan Lembur")
		self.assertTrue(changed)
		self.assertEqual([r.allow_self_approval for r in rows], [1, 1])
		self.assertEqual([r.condition for r in rows], ["doc.outlet", ""])
		self.assertEqual(saved, [True])
