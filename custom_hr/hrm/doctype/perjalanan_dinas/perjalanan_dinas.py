# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Perjalanan Dinas: surat tugas resmi untuk karyawan yang bertugas di luar lokasi kerja."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import date_diff, formatdate, getdate


class PerjalananDinas(Document):
	# Cancelling/deleting unlinks read-only references without cascade-cancelling Attendance.
	ignore_linked_doctypes = ("Attendance", "Employee Checkin")

	def validate(self):
		self._validate_dates()
		self._validate_employees()
		self._validate_no_overlap()

	def on_cancel(self):
		self._unlink_references()

	def on_trash(self):
		self._unlink_references()

	def _unlink_references(self):
		for doctype in ("Attendance", "Employee Checkin"):
			if not frappe.db.has_column(doctype, "perjalanan_dinas"):
				continue
			table = frappe.qb.DocType(doctype)
			frappe.qb.update(table).set(table.perjalanan_dinas, None).where(
				table.perjalanan_dinas == self.name
			).run()

	def _validate_dates(self):
		if not self.from_date or not self.to_date:
			frappe.throw(_("Tanggal Mulai dan Tanggal Selesai wajib diisi."))
		start = getdate(self.from_date)
		end = getdate(self.to_date)
		if end < start:
			frappe.throw(_("Tanggal Selesai tidak boleh sebelum Tanggal Mulai."))
		self.total_days = date_diff(end, start) + 1

	def _validate_employees(self):
		if not self.employees:
			frappe.throw(_("Pilih minimal satu karyawan pada Daftar Karyawan."))
		seen = set()
		employee_ids = []
		for row in self.employees:
			if not row.employee:
				frappe.throw(_("Semua baris karyawan wajib diisi."))
			if row.employee in seen:
				frappe.throw(_("Karyawan {0} tercatat lebih dari satu kali pada dokumen ini.").format(row.employee))
			seen.add(row.employee)
			employee_ids.append(row.employee)

		records = {
			emp.name: emp
			for emp in frappe.get_all(
				"Employee",
				filters={"name": ["in", employee_ids]},
				fields=["name", "employee_name", "status", "company", "department", "outlet", "designation"],
			)
		}
		for row in self.employees:
			emp = records.get(row.employee)
			if not emp:
				frappe.throw(_("Karyawan {0} tidak ditemukan.").format(row.employee))
			if emp.status != "Active":
				frappe.throw(_("Karyawan {0} ({1}) tidak berstatus Active.").format(emp.employee_name, emp.name))
			if self.company and emp.company != self.company:
				frappe.throw(
					_("Karyawan {0} ({1}) berada di Company {2}, bukan {3}.").format(
						emp.employee_name, emp.name, emp.company, self.company
					)
				)
			row.employee_name = emp.employee_name
			row.department = emp.department
			row.outlet = emp.outlet
			row.designation = emp.designation

	def _validate_no_overlap(self):
		employee_ids = [row.employee for row in self.employees]
		conflicts = frappe.db.sql(
			"""
			SELECT pd.name, pd.from_date, pd.to_date, pde.employee, pde.employee_name
			FROM `tabPerjalanan Dinas` pd
			INNER JOIN `tabPerjalanan Dinas Employee` pde
				ON pde.parent = pd.name AND pde.parenttype = 'Perjalanan Dinas'
			WHERE pd.docstatus = 1
				AND pd.name != %s
				AND pde.employee IN %s
				AND pd.from_date <= %s
				AND pd.to_date >= %s
			ORDER BY pd.from_date ASC
			LIMIT 1
			""",
			(self.name or "", tuple(employee_ids), getdate(self.to_date), getdate(self.from_date)),
			as_dict=True,
		)
		if conflicts:
			c = conflicts[0]
			frappe.throw(
				_("Karyawan {0} ({1}) sudah memiliki Perjalanan Dinas {2} pada rentang {3} s.d. {4}.").format(
					c.employee_name or c.employee,
					c.employee,
					c.name,
					formatdate(c.from_date),
					formatdate(c.to_date),
				)
			)
