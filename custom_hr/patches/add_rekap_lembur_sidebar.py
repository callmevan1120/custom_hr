"""Add Rekap Lembur report link to HRM sidebar and sync Payroll PH/Outlet report permissions."""

from custom_hr.patches.optimize_hrm_sidebar import execute as sync_sidebar
from custom_hr.services.payroll_access import setup_payroll_roles_and_permissions


def execute():
	sync_sidebar()
	setup_payroll_roles_and_permissions()
