"""Remove Perjalanan Dinas (Travel Request) link from HRM sidebar so HRD accesses it via native Frappe HR."""

from custom_hr.patches.optimize_hrm_sidebar import execute as sync_sidebar


def execute():
	sync_sidebar()
