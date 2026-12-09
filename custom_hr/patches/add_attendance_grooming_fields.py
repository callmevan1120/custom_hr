"""Add read-only Grooming review summary fields to Attendance and backfill existing records."""

from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from custom_hr.services.attendance_grooming import sync_existing_attendances

CUSTOM_FIELDS = {
	"Attendance": [
		{
			"fieldname": "grooming_check",
			"fieldtype": "Link",
			"label": "Dokumen Grooming",
			"options": "Grooming Check",
			"insert_after": "perjalanan_dinas",
			"read_only": 1,
			"no_copy": 1,
			"allow_on_submit": 1,
			"module": "HRM",
			"description": "Terisi otomatis dari dokumen Grooming Check pada tanggal yang sama.",
		},
		{
			"fieldname": "grooming_review_status",
			"fieldtype": "Data",
			"label": "Review Grooming",
			"insert_after": "grooming_check",
			"read_only": 1,
			"no_copy": 1,
			"allow_on_submit": 1,
			"in_standard_filter": 1,
			"module": "HRM",
			"description": "Hasil review Grooming (Menunggu / Sesuai / Tidak Sesuai) yang disinkronkan otomatis.",
		},
		{
			"fieldname": "nail_review_status",
			"fieldtype": "Data",
			"label": "Review Kuku",
			"insert_after": "grooming_review_status",
			"read_only": 1,
			"no_copy": 1,
			"allow_on_submit": 1,
			"module": "HRM",
			"description": "Hasil review Grooming Kuku (Menunggu / Sesuai / Tidak Sesuai) yang disinkronkan otomatis.",
		},
	]
}


def execute():
	create_custom_fields(CUSTOM_FIELDS, update=True)
	sync_existing_attendances()
