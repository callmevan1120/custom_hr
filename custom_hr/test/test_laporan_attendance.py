import datetime
import json
import unittest
from unittest.mock import patch

import frappe

from custom_hr.hrm.report.laporan_attendance import laporan_attendance as report
from custom_hr.patches.add_attendance_report_to_hrm import add_to_sidebar, add_to_workspace


def _sample_rows():
	return [
		frappe._dict(
			attendance="HR-ATT-0001",
			attendance_date=datetime.date(2026, 12, 1),
			employee="EMP-001",
			employee_name="Budi Santoso",
			department="Operasional - ROPI",
			outlet="Outlet A",
			employee_outlet="Outlet A",
			shift="Pagi",
			status="Present",
			leave_type=None,
			leave_application=None,
			travel_request="HR-TRQ-2026-0001",
			perjalanan_dinas=None,
			grooming_check="GRM-EMP-001-2026-12-01",
			grooming_status="Sesuai",
			nail_review_status="Tidak Sesuai",
			grooming_note="Kuku: Panjang",
		),
		frappe._dict(
			attendance="HR-ATT-0002",
			attendance_date=datetime.date(2026, 12, 2),
			employee="EMP-001",
			employee_name="Budi Santoso",
			department="Operasional - ROPI",
			outlet="Outlet A",
			employee_outlet="Outlet A",
			shift="Pagi",
			status="Half Day",
			leave_type=None,
			leave_application=None,
			perjalanan_dinas=None,
			grooming_check="GRM-EMP-001-2026-12-02",
			grooming_status="Tidak Sesuai",
			nail_review_status="Sesuai",
			grooming_note="Sepatu belum hitam",
		),
		frappe._dict(
			attendance="HR-ATT-0003",
			attendance_date=datetime.date(2026, 12, 3),
			employee="EMP-001",
			employee_name="Budi Santoso",
			department="Operasional - ROPI",
			outlet="Outlet A",
			employee_outlet="Outlet A",
			shift="Pagi",
			status="Absent",
			leave_type=None,
			leave_application=None,
			perjalanan_dinas=None,
		),
		frappe._dict(
			attendance="HR-ATT-0004",
			attendance_date=datetime.date(2026, 12, 1),
			employee="EMP-002",
			employee_name="Ani Wijaya",
			department="IT - ROPI",
			outlet=None,
			employee_outlet=None,
			shift="Senin - Kamis",
			status="On Leave",
			leave_type="Cuti Tahunan",
			leave_application="HR-LAP-0001",
			perjalanan_dinas=None,
		),
		frappe._dict(
			attendance="HR-ATT-0005",
			attendance_date=datetime.date(2026, 12, 2),
			employee="EMP-002",
			employee_name="Ani Wijaya",
			department="IT - ROPI",
			outlet=None,
			employee_outlet=None,
			shift="Senin - Kamis",
			status="Present",
			leave_type=None,
			leave_application=None,
			perjalanan_dinas=None,
		),
	]


class TestLaporanAttendance(unittest.TestCase):
	def test_invalid_date_range_throws(self):
		with self.assertRaises(frappe.ValidationError):
			report.execute({"from_date": "2026-12-10", "to_date": "2026-12-01"})

	def test_summary_mode_aggregates_statuses_and_rate(self):
		with patch.object(report, "_fetch_attendance_rows", return_value=_sample_rows()):
			columns, data, _, chart, summary = report.execute({"view_mode": report.VIEW_SUMMARY})

		self.assertEqual(
			[c["fieldname"] for c in columns],
			[
				"employee",
				"employee_name",
				"department",
				"outlet",
				"total_days",
				"present",
				"absent",
				"on_leave",
				"half_day",
				"business_trip",
				"attendance_rate",
				"grooming_sesuai",
				"grooming_tidak_sesuai",
				"grooming_menunggu",
				"nail_sesuai",
				"nail_tidak_sesuai",
			],
		)
		# Sorted alphabetically by employee_name: Ani Wijaya then Budi Santoso
		self.assertEqual([r.employee for r in data], ["EMP-002", "EMP-001"])

		ani, budi = data
		self.assertEqual(
			(ani.total_days, ani.present, ani.absent, ani.on_leave, ani.half_day, ani.business_trip),
			(2, 1, 0, 1, 0, 0),
		)
		self.assertEqual(ani.attendance_rate, 50.0)
		self.assertEqual((ani.grooming_sesuai, ani.grooming_tidak_sesuai, ani.nail_sesuai, ani.nail_tidak_sesuai), (0, 0, 0, 0))

		self.assertEqual(
			(budi.total_days, budi.present, budi.absent, budi.on_leave, budi.half_day, budi.business_trip),
			(3, 1, 1, 0, 1, 1),
		)
		self.assertEqual((budi.grooming_sesuai, budi.grooming_tidak_sesuai, budi.grooming_menunggu, budi.nail_sesuai, budi.nail_tidak_sesuai), (1, 1, 0, 1, 1))
		# (1 present + 0.5 half_day) / 3 = 50.0%
		self.assertEqual(budi.attendance_rate, 50.0)

		summary_by_label = {item["label"]: item["value"] for item in summary}
		self.assertEqual(summary_by_label["Total Karyawan"], 2)
		self.assertEqual(summary_by_label["Hadir"], 2)
		self.assertEqual(summary_by_label["Absent"], 1)
		self.assertEqual(summary_by_label["Cuti / Izin"], 1)
		self.assertEqual(summary_by_label["Half Day"], 1)
		self.assertEqual(summary_by_label["Dinas"], 1)
		self.assertNotIn("WFH", summary_by_label)
		self.assertEqual(chart["data"]["datasets"][0]["values"], [2, 1, 1, 1, 1])

	def test_detail_mode_returns_daily_rows(self):
		with patch.object(report, "_fetch_attendance_rows", return_value=_sample_rows()):
			columns, data, _, _, _ = report.execute({"view_mode": report.VIEW_DETAIL})

		self.assertEqual(
			[c["fieldname"] for c in columns],
			[
				"attendance_date",
				"attendance",
				"employee",
				"employee_name",
				"department",
				"outlet",
				"shift",
				"status",
				"leave_type",
				"travel_request",
				"leave_application",
				"grooming_status",
				"nail_review_status",
				"grooming_note",
				"grooming_check",
			],
		)
		self.assertEqual(len(data), 5)
		self.assertEqual(data[0].attendance, "HR-ATT-0001")
		self.assertEqual(data[0].travel_request, "HR-TRQ-2026-0001")
		self.assertEqual(data[0].grooming_status, "Sesuai")
		self.assertEqual(data[0].nail_review_status, "Tidak Sesuai")
		self.assertEqual(data[0].grooming_note, "Kuku: Panjang")
		self.assertEqual(data[0].grooming_check, "GRM-EMP-001-2026-12-01")
		self.assertEqual(data[3].leave_type, "Cuti Tahunan")
		self.assertEqual(data[3].leave_application, "HR-LAP-0001")

	def test_business_trip_fallback_populates_missing_trip_and_filters_status(self):
		raw_rows = [
			frappe._dict(
				attendance="HR-ATT-10",
				attendance_date=datetime.date(2026, 12, 5),
				employee="EMP-010",
				employee_name="Citra",
				department="Operasional - ROPI",
				outlet="Outlet B",
				employee_outlet="Outlet B",
				shift="Pagi",
				status="Present",
				leave_type=None,
				leave_application=None,
				travel_request=None,
				perjalanan_dinas=None,
			),
			frappe._dict(
				attendance="HR-ATT-11",
				attendance_date=datetime.date(2026, 12, 6),
				employee="EMP-010",
				employee_name="Citra",
				department="Operasional - ROPI",
				outlet="Outlet B",
				employee_outlet="Outlet B",
				shift="Pagi",
				status="Present",
				leave_type=None,
				leave_application=None,
				travel_request=None,
				perjalanan_dinas=None,
			),
		]
		tr_trips = [
			frappe._dict(
				employee="EMP-010",
				trip_name="HR-TRQ-2026-0099",
				from_date=datetime.date(2026, 12, 4),
				to_date=datetime.date(2026, 12, 5),
			)
		]

		with (
			patch.object(frappe.db, "sql", side_effect=[raw_rows, tr_trips, [], []]),
			patch.object(frappe.db, "exists", return_value=True),
			patch.object(frappe.db, "has_column", return_value=True),
		):
			filtered = report._fetch_attendance_rows(
				frappe._dict(
					from_date="2026-12-01",
					to_date="2026-12-31",
					status=report.STATUS_BUSINESS_TRIP,
				)
			)

		self.assertEqual(len(filtered), 1)
		self.assertEqual(filtered[0].attendance, "HR-ATT-10")
		self.assertEqual(filtered[0].travel_request, "HR-TRQ-2026-0099")

	def test_grooming_attachment_and_filter(self):
		raw_rows = [
			frappe._dict(
				attendance="HR-ATT-20",
				attendance_date=datetime.date(2026, 12, 5),
				employee="EMP-020",
				employee_name="Dewi",
				department="Operasional - ROPI",
				outlet="Outlet C",
				employee_outlet="Outlet C",
				shift="Pagi",
				status="Present",
				leave_type=None,
				leave_application=None,
				perjalanan_dinas="PD-1",
			),
			frappe._dict(
				attendance="HR-ATT-21",
				attendance_date=datetime.date(2026, 12, 6),
				employee="EMP-020",
				employee_name="Dewi",
				department="Operasional - ROPI",
				outlet="Outlet C",
				employee_outlet="Outlet C",
				shift="Pagi",
				status="Present",
				leave_type=None,
				leave_application=None,
				perjalanan_dinas="PD-1",
			),
		]
		checks = [
			frappe._dict(
				name="GRM-EMP-020-2026-12-05",
				employee="EMP-020",
				grooming_date=datetime.date(2026, 12, 5),
				review_status="Tidak Sesuai",
				review_note="Atribut tidak lengkap",
				nail_review_status="Sesuai",
				nail_review_note=None,
			)
		]
		with patch.object(frappe.db, "sql", side_effect=[raw_rows, checks]), patch.object(
			frappe.db, "exists", return_value=True
		):
			filtered = report._fetch_attendance_rows(
				frappe._dict(
					from_date="2026-12-01",
					to_date="2026-12-31",
					grooming_status="Tidak Sesuai",
				)
			)

		self.assertEqual(len(filtered), 1)
		self.assertEqual(filtered[0].grooming_check, "GRM-EMP-020-2026-12-05")
		self.assertEqual(filtered[0].grooming_status, "Tidak Sesuai")
		self.assertEqual(filtered[0].nail_review_status, "Sesuai")
		self.assertEqual(filtered[0].grooming_note, "Atribut tidak lengkap")

	def test_navigation_patch_is_idempotent(self):
		sb = frappe.get_doc(
			{
				"doctype": "Sidebar",
				"items": [
					{"type": "Section Break", "label": "Reports", "link_type": "DocType"},
					{"type": "Link", "label": "Laporan Lembur", "link_type": "Report", "link_to": "Laporan Lembur"},
				],
			}
		)
		self.assertTrue(add_to_sidebar(sb))
		self.assertEqual([r.label for r in sb.items], ["Reports", "Laporan Attendance", "Laporan Lembur"])
		self.assertEqual([r.idx for r in sb.items], [1, 2, 3])
		self.assertFalse(add_to_sidebar(sb))

		ws = frappe.get_doc(
			{
				"doctype": "Workspace",
				"label": "HRM",
				"title": "HRM",
				"content": json.dumps(
					[
						{"id": "sc4", "type": "shortcut", "data": {"shortcut_name": "Laporan Lembur", "col": 4}},
					]
				),
				"shortcuts": [
					{"label": "Laporan Lembur", "link_to": "Laporan Lembur", "type": "Report"},
				],
			}
		)
		self.assertTrue(add_to_workspace(ws))
		self.assertEqual([s.label for s in ws.shortcuts], ["Laporan Attendance", "Laporan Lembur"])
		blocks = json.loads(ws.content)
		self.assertEqual(
			[b["data"]["shortcut_name"] for b in blocks],
			["Laporan Attendance", "Laporan Lembur"],
		)
		self.assertFalse(add_to_workspace(ws))
