# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Unit and live-RapidOCR integration tests for monthly BPJS payment proof verification."""

import base64
import io
import unittest
from unittest.mock import patch

import frappe
from PIL import Image, ImageDraw, ImageFont

from custom_hr.api import bpjs_proof
from custom_hr.services import bpjs_proof_ocr as ocr


def _render_receipt_data_url(lines: list[str], *, bg: str = "white", fg: str = "black") -> str:
	img = Image.new("RGB", (720, max(280, 60 + len(lines) * 48)), bg)
	draw = ImageDraw.Draw(img)
	try:
		font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 22)
	except Exception:
		font = ImageFont.load_default()
	y = 30
	for line in lines:
		draw.text((28, y), line, fill=fg, font=font)
		y += 46
	buf = io.BytesIO()
	img.save(buf, format="PNG")
	return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


class TestBpjsOcrMatchingLogic(unittest.TestCase):
	def test_extract_rupiah_amounts_handles_indonesian_formats_and_ignores_dates_and_va(self):
		lines = [
			"Tanggal: 21/12/2026 10:15:30",
			"No. VA: 8888801234567890",
			"Iuran Pokok: Rp 35.000,00",
			"Biaya Admin: IDR 2,500.00",
			"Total Bayar: Rp37.500",
			"Tagihan KT: Rp 36800",
		]
		amounts = ocr.extract_rupiah_amounts(lines)
		self.assertIn(35000, amounts)
		self.assertIn(2500, amounts)
		self.assertIn(37500, amounts)
		self.assertIn(36800, amounts)
		self.assertNotIn(2026, amounts)

	def test_extract_rupiah_amounts_ignores_npwp_and_leading_zero_numbers(self):
		lines = [
			"Pay",
			"Rp 18.000",
			"Jumlah Pembayaran",
			"Rp18.000",
			"Jakarta Selatan 12950",
			"NPWP:74.557.562.1-031.000",
			"31.234.567.8-415.000",
			"Kode Cabang: 035.000",
		]
		self.assertEqual(ocr.extract_rupiah_amounts(lines), [18000])

		res = ocr.evaluate_receipt(
			b"fake",
			"Arni Ariyanti",
			35000,
			"BPJS Kesehatan",
			ocr_fn=lambda _: lines,
		)
		self.assertFalse(res["amount_matched"])
		self.assertEqual(res["detected_amount"], 18000)

	def test_fuzzy_name_matching_supports_truncated_bank_names_and_rejects_wrong_person(self):
		matched, score, line = ocr.match_employee_name(
			"MUHAMMAD HENDRAWAN SANTOSO",
			["BUKTI TRANSFER", "NAMA PESERTA: MUHAMMAD HENDRAWAN S", "NOMINAL RP 35.000"],
		)
		self.assertTrue(matched, (score, line))
		self.assertGreaterEqual(score, 80.0)

		# Small single-character OCR slip still passes.
		matched_slip, score_slip, _ = ocr.match_employee_name(
			"YESI RAHMAWATI",
			["Nama: YESI RAHMAWAT1"],
		)
		self.assertTrue(matched_slip, score_slip)

		# Different employee name fails cleanly.
		matched_other, score_other, _ = ocr.match_employee_name(
			"YESI RAHMAWATI",
			["Nama Peserta: ANGGA NUR PRADANA"],
		)
		self.assertFalse(matched_other)
		self.assertLess(score_other, 80.0)

	def test_exact_nominal_rule_flags_admin_fee_only_receipt_as_perlu_cek(self):
		# Receipt only shows total with admin fee (37.500), never exact 35.000 -> MUST go to Perlu Cek.
		res = ocr.evaluate_receipt(
			b"fake",
			"YESI RAHMAWATI",
			35000,
			"BPJS Kesehatan",
			ocr_fn=lambda _: [
				"PEMBAYARAN BPJS KESEHATAN",
				"Nama: YESI RAHMAWATI",
				"Total Pembayaran: Rp 37.500",
			],
		)
		self.assertFalse(res["matched"])
		self.assertFalse(res["amount_matched"])
		self.assertEqual(res["detected_amount"], 37500)
		self.assertIn("biaya admin", res["summary"])

	def test_combine_verdict_auto_approves_only_when_both_match_and_no_duplicate(self):
		ok_kes = {"matched": True, "read_failed": False, "summary": "BPJS Kesehatan: Cocok."}
		ok_kt = {"matched": True, "read_failed": False, "summary": "BPJS Ketenagakerjaan: Cocok."}
		fail_kt = {"matched": False, "read_failed": False, "summary": "BPJS Ketenagakerjaan: Perlu Cek."}

		auto = ocr.combine_verdict(ok_kes, ok_kt)
		self.assertEqual(auto["ocr_status"], "Cocok")
		self.assertEqual(auto["review_status"], "Disetujui")
		self.assertEqual(auto["auto_approved"], 1)

		partial = ocr.combine_verdict(ok_kes, fail_kt)
		self.assertEqual(partial["ocr_status"], "Perlu Cek")
		self.assertEqual(partial["review_status"], "Perlu Cek")
		self.assertEqual(partial["auto_approved"], 0)

		dup = ocr.combine_verdict(ok_kes, ok_kt, duplicate_warning="Gambar identik dengan bulan lalu.")
		self.assertEqual(dup["review_status"], "Perlu Cek")
		self.assertEqual(dup["auto_approved"], 0)


class TestBpjsProofLiveOcrAndEndToEndDB(unittest.TestCase):
	"""End-to-end DB + real RapidOCR test rolled back cleanly in tearDown."""

	def setUp(self):
		self.previous_user = frappe.session.user
		frappe.set_user("Administrator")
		frappe.db.rollback()
		self._commit_patch = patch.object(frappe.db, "commit", lambda *a, **kw: None)
		self._commit_patch.start()
		self.addCleanup(self._commit_patch.stop)

		# Isolate tests from whatever values the developer currently saved in HR Settings.
		frappe.db.set_single_value("HR Settings", "bpjs_proof_kesehatan_amount", 35000)
		frappe.db.set_single_value("HR Settings", "bpjs_proof_kt_amount", 36800)
		frappe.db.set_single_value("HR Settings", "bpjs_proof_open_day", 26)
		frappe.db.set_single_value("HR Settings", "bpjs_proof_close_day", 30)

		company = frappe.db.get_value("Company", {}, "name")
		outlet = frappe.db.get_value("Outlet", {}, "name")
		if not outlet:
			outlet = frappe.get_doc({"doctype": "Outlet", "outlet_name": "TEST-BPJS-OUTLET", "company": company}).insert(
				ignore_permissions=True
			).name
		self.outlet = outlet
		self.emp = frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": "YESI",
				"last_name": "RAHMAWATI",
				"gender": frappe.db.get_value("Gender", {}, "name") or "Female",
				"date_of_birth": "1996-05-12",
				"date_of_joining": "2025-01-01",
				"company": company,
				"outlet": outlet,
				"status": "Active",
			}
		).insert(ignore_permissions=True)
		self.office_emp = frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": "OFFICE",
				"last_name": "STAFF",
				"gender": frappe.db.get_value("Gender", {}, "name") or "Male",
				"date_of_birth": "1995-01-01",
				"date_of_joining": "2025-01-01",
				"company": company,
				"status": "Active",
			}
		).insert(ignore_permissions=True)

	def tearDown(self):
		frappe.db.rollback()
		frappe.set_user(self.previous_user)

	def _submit_and_run_ocr(self, kes_url: str, kt_url: str, *, day: str = "2026-12-26") -> dict:
		stored: dict[str, bytes] = {}
		queued: list[tuple[tuple, dict]] = []

		def fake_save(content, ext, attached_to_name, filename_prefix):
			url = f"/private/files/{filename_prefix}.{ext}"
			stored[url] = content
			return url

		def fake_enqueue(*args, **kwargs):
			queued.append((args, kwargs))

		with (
			patch.object(bpjs_proof, "nowdate", return_value=day),
			patch.object(bpjs_proof, "get_current_employee", return_value=self.emp.name),
			patch.object(bpjs_proof, "_save_private_proof", side_effect=fake_save),
			patch.object(frappe, "enqueue", side_effect=fake_enqueue),
		):
			pending = bpjs_proof.submit_bpjs_proof(kes_url, kt_url)

		self.assertEqual(pending["ocr_status"], "Menunggu")
		self.assertEqual(len(queued), 1)
		q_args, q_kwargs = queued[0]
		self.assertEqual(q_args[0], "custom_hr.api.bpjs_proof.process_bpjs_proof_ocr")
		self.assertEqual(q_kwargs["queue"], "short")
		self.assertTrue(q_kwargs["enqueue_after_commit"])

		with patch.object(bpjs_proof, "_read_attached_bytes", side_effect=lambda url: stored[url]):
			result = bpjs_proof.process_bpjs_proof_ocr(
				q_kwargs["name"],
				expected_kes_hash=q_kwargs["expected_kes_hash"],
				expected_kt_hash=q_kwargs["expected_kt_hash"],
			)
		self.assertIsNotNone(result)
		return result

	def test_live_rapidocr_auto_approves_matching_receipts_and_blocks_duplicate_reuse(self):
		kes_url = _render_receipt_data_url(
			[
				"BUKTI PEMBAYARAN BPJS KESEHATAN",
				"Tanggal: 21 Des 2026 09:30 WIB",
				"No VA: 8888801234567890",
				"Nama Peserta: YESI RAHMAWATI",
				"Tagihan: Rp 35.000",
				"Biaya Admin: Rp 2.500",
				"Total Bayar: Rp 37.500",
			]
		)
		kt_url = _render_receipt_data_url(
			[
				"BUKTI BAYAR BPJS KETENAGAKERJAAN BPU",
				"Tanggal: 21 Des 2026 09:32 WIB",
				"Nama: YESI RAHMAWATI",
				"Nominal Iuran: Rp 36.800",
				"Status: BERHASIL",
			]
		)

		with (
			patch.object(bpjs_proof, "nowdate", return_value="2026-12-26"),
			patch.object(bpjs_proof, "get_current_employee", return_value=self.emp.name),
		):
			# Identical image in both slots must be rejected immediately.
			with self.assertRaises(frappe.ValidationError):
				bpjs_proof.submit_bpjs_proof(kes_url, kes_url, period_month="2026-12")

			# Submitting a non-current month must be rejected by the server.
			with self.assertRaises(frappe.ValidationError):
				bpjs_proof.submit_bpjs_proof(kes_url, kt_url, period_month="2026-11")

		res = self._submit_and_run_ocr(kes_url, kt_url, day="2026-12-26")

		self.assertEqual(res["period_month"], "2026-12")
		self.assertEqual(res["ocr_status"], "Cocok", res)
		self.assertEqual(res["review_status"], "Disetujui", res)
		self.assertTrue(res["auto_approved"])
		self.assertTrue(res["kesehatan_matched"])
		self.assertTrue(res["kt_matched"])
		self.assertEqual(res["kesehatan_detected_amount"], 35000)
		self.assertEqual(res["kt_detected_amount"], 36800)

		# Reusing the exact same receipt image in the next month must NOT auto-approve (flagged duplicate).
		dup_res = self._submit_and_run_ocr(kes_url, kt_url, day="2027-01-26")

		self.assertEqual(dup_res["period_month"], "2027-01")
		self.assertEqual(dup_res["review_status"], "Perlu Cek", dup_res)
		self.assertFalse(dup_res["auto_approved"])
		self.assertIn("identik", dup_res["duplicate_warning"])

		# Once approved for 2026-12, employee cannot overwrite it.
		with (
			patch.object(bpjs_proof, "nowdate", return_value="2026-12-26"),
			patch.object(bpjs_proof, "get_current_employee", return_value=self.emp.name),
		):
			with self.assertRaises(frappe.ValidationError):
				bpjs_proof.submit_bpjs_proof(kes_url, kt_url)

	def test_live_rapidocr_sends_admin_only_total_to_perlu_cek_and_allows_reupload(self):
		kes_admin_only = _render_receipt_data_url(
			[
				"PEMBAYARAN BPJS KESEHATAN",
				"Nama Peserta: YESI RAHMAWATI",
				"Total Transaksi: Rp 37.500",
			]
		)
		kt_valid = _render_receipt_data_url(
			[
				"BPJS KETENAGAKERJAAN",
				"Nama: YESI RAHMAWATI",
				"Nominal: Rp 36.800",
			]
		)

		res = self._submit_and_run_ocr(kes_admin_only, kt_valid, day="2026-10-28")
		self.assertEqual(res["period_month"], "2026-10")
		self.assertEqual(res["review_status"], "Perlu Cek", res)
		self.assertFalse(res["kesehatan_matched"])
		self.assertTrue(res["kt_matched"])
		self.assertEqual(res["kesehatan_detected_amount"], 37500)

		with (
			patch.object(bpjs_proof, "nowdate", return_value="2026-10-28"),
			patch.object(bpjs_proof, "get_current_employee", return_value=self.emp.name),
		):
			# Employee can re-upload while status is Perlu Cek during the 26-30 window.
			status = bpjs_proof.get_bpjs_proof_status()
			self.assertEqual(status["period_month"], "2026-10")
			self.assertTrue(status["upload_window_open"])
			self.assertTrue(status["can_upload"])

			# HR can manually approve.
			reviewed = bpjs_proof.review_bpjs_proof(res["name"], "Disetujui", "Admin bank Rp 2.500 terverifikasi")
			self.assertEqual(reviewed["review_status"], "Disetujui")
			self.assertEqual(reviewed["review_note"], "Admin bank Rp 2.500 terverifikasi")

	def test_background_ocr_skips_stale_reupload_and_manual_review(self):
		kes_url = _render_receipt_data_url(["BPJS KESEHATAN", "Nama: YESI RAHMAWATI", "Tagihan: Rp 35.000"])
		kt_url = _render_receipt_data_url(["BPJS KETENAGAKERJAAN", "Nama: YESI RAHMAWATI", "Iuran: Rp 36.800"])
		with (
			patch.object(bpjs_proof, "nowdate", return_value="2026-11-26"),
			patch.object(bpjs_proof, "get_current_employee", return_value=self.emp.name),
			patch.object(bpjs_proof, "_save_private_proof", side_effect=lambda *a, **kw: f"/private/files/{a[3]}.{a[1]}"),
			patch.object(frappe, "enqueue"),
		):
			created = bpjs_proof.submit_bpjs_proof(kes_url, kt_url)

		# Stale job with outdated hash is ignored without touching the doc.
		self.assertIsNone(
			bpjs_proof.process_bpjs_proof_ocr(created["name"], expected_kes_hash="outdated-hash")
		)
		self.assertEqual(frappe.db.get_value("BPJS Payment Proof", created["name"], "ocr_status"), "Menunggu")

		# Manual HR decision completed while queued is never overwritten by a delayed worker.
		bpjs_proof.review_bpjs_proof(created["name"], "Ditolak", "Foto terpotong")
		self.assertIsNone(bpjs_proof.process_bpjs_proof_ocr(created["name"]))
		self.assertEqual(frappe.db.get_value("BPJS Payment Proof", created["name"], "review_status"), "Ditolak")

		# Recheck OCR must ALSO preserve an explicit manual HR rejection (Ditolak) instead of auto-approving it.
		kes_bytes = ocr.validate_proof_image(kes_url)[0]
		kt_bytes = ocr.validate_proof_image(kt_url)[0]
		with patch.object(bpjs_proof, "_read_attached_bytes", side_effect=[kes_bytes, kt_bytes]):
			rechecked = bpjs_proof.recheck_bpjs_proof(created["name"])
		self.assertEqual(rechecked["review_status"], "Ditolak")
		self.assertFalse(rechecked["auto_approved"])
		self.assertEqual(rechecked["ocr_status"], "Cocok")

		# If an outdated background job throws after a newer re-upload changed hashes,
		# its except handler must NOT clobber the fresh re-upload to "Gagal Baca".
		frappe.db.set_value(
			"BPJS Payment Proof",
			created["name"],
			{
				"ocr_status": "Menunggu",
				"review_status": "Perlu Cek",
				"reviewed_by": None,
				"kesehatan_hash": "fresh-hash-2",
				"kt_hash": "fresh-kt-2",
			},
		)
		with (
			patch.object(bpjs_proof, "_is_ocr_job_stale_or_reviewed", side_effect=[False, True]),
			patch.object(bpjs_proof, "_read_attached_bytes", side_effect=RuntimeError("stale image removed")),
		):
			self.assertIsNone(
				bpjs_proof.process_bpjs_proof_ocr(
					created["name"],
					expected_kes_hash="old-hash-1",
					expected_kt_hash="old-kt-1",
				)
			)
		self.assertEqual(frappe.db.get_value("BPJS Payment Proof", created["name"], "ocr_status"), "Menunggu")

	def test_upload_window_only_allows_days_26_to_30(self):
		self.assertFalse(bpjs_proof.is_bpjs_upload_window_open("2026-12-25"))
		self.assertTrue(bpjs_proof.is_bpjs_upload_window_open("2026-12-26"))
		self.assertTrue(bpjs_proof.is_bpjs_upload_window_open("2026-12-30"))
		self.assertFalse(bpjs_proof.is_bpjs_upload_window_open("2026-12-31"))

		with (
			patch.object(bpjs_proof, "nowdate", return_value="2026-12-21"),
			patch.object(bpjs_proof, "get_current_employee", return_value=self.emp.name),
		):
			status = bpjs_proof.get_bpjs_proof_status()
			self.assertFalse(status["upload_window_open"])
			self.assertFalse(status["can_upload"])
			with self.assertRaises(frappe.ValidationError):
				bpjs_proof.submit_bpjs_proof("data:image/png;base64,abc", "data:image/png;base64,def")

	def test_targets_read_single_hr_settings_values(self):
		self.assertEqual(ocr.get_bpjs_proof_targets(), {"kesehatan": 35000, "kt": 36800})
		frappe.db.set_single_value("HR Settings", "bpjs_proof_kesehatan_amount", 42000)
		frappe.db.set_single_value("HR Settings", "bpjs_proof_kt_amount", 40000)
		self.assertEqual(ocr.get_bpjs_proof_targets(), {"kesehatan": 42000, "kt": 40000})

	def test_upload_window_reads_hr_settings_and_supports_custom_days(self):
		# Custom range: days 15 to 22
		frappe.db.set_single_value("HR Settings", "bpjs_proof_open_day", 15)
		frappe.db.set_single_value("HR Settings", "bpjs_proof_close_day", 22)
		self.assertEqual(ocr.get_bpjs_proof_window(), {"open_day": 15, "close_day": 22})
		self.assertFalse(ocr.is_bpjs_upload_window_open("2026-12-14"))
		self.assertTrue(ocr.is_bpjs_upload_window_open("2026-12-21"))
		self.assertFalse(ocr.is_bpjs_upload_window_open("2026-12-26"))

		# Wrap-around range: day 28 to day 3 of next month
		frappe.db.set_single_value("HR Settings", "bpjs_proof_open_day", 28)
		frappe.db.set_single_value("HR Settings", "bpjs_proof_close_day", 3)
		self.assertTrue(ocr.is_bpjs_upload_window_open("2026-12-29"))
		self.assertTrue(ocr.is_bpjs_upload_window_open("2027-01-02"))
		self.assertFalse(ocr.is_bpjs_upload_window_open("2027-01-04"))

		# HR Settings validation rejects out-of-range days and negative amounts.
		with self.assertRaises(frappe.ValidationError):
			ocr.validate_hr_settings(frappe._dict(bpjs_proof_open_day=35, bpjs_proof_close_day=30))
		with self.assertRaises(frappe.ValidationError):
			ocr.validate_hr_settings(frappe._dict(bpjs_proof_kesehatan_amount=-1000))

	def test_non_outlet_employee_is_blocked(self):
		with (
			patch.object(bpjs_proof, "nowdate", return_value="2026-12-26"),
			patch.object(bpjs_proof, "get_current_employee", return_value=self.office_emp.name),
		):
			with self.assertRaises(frappe.PermissionError):
				bpjs_proof.get_bpjs_proof_status()
			with self.assertRaises(frappe.PermissionError):
				bpjs_proof.submit_bpjs_proof("data:image/png;base64,abc", "data:image/png;base64,def")

	def test_recheck_refreshes_employee_name_from_master(self):
		kes_url = _render_receipt_data_url(["BPJS KESEHATAN", "Nama: ARNI ARIYANTI", "Tagihan: Rp 35.000"])
		kt_url = _render_receipt_data_url(["BPJS KETENAGAKERJAAN", "Nama: ARNI ARIYANTI", "Iuran: Rp 36.800"])
		created = self._submit_and_run_ocr(kes_url, kt_url, day="2026-12-26")
		self.assertEqual(created["review_status"], "Perlu Cek")

		# Update master Employee name (mixed case) and recheck without editing the proof doc directly.
		frappe.db.set_value("Employee", self.emp.name, "employee_name", "Arni Ariyanti")
		kes_bytes = ocr.validate_proof_image(kes_url)[0]
		kt_bytes = ocr.validate_proof_image(kt_url)[0]
		with patch.object(bpjs_proof, "_read_attached_bytes", side_effect=[kes_bytes, kt_bytes]):
			rechecked = bpjs_proof.recheck_bpjs_proof(created["name"])

		self.assertEqual(rechecked["employee_name"], "Arni Ariyanti")
		self.assertEqual(rechecked["review_status"], "Disetujui", rechecked)
		self.assertTrue(rechecked["kesehatan_matched"])
		self.assertTrue(rechecked["kt_matched"])

	def test_gallery_filters_and_sidebar_section_grouping(self):
		from custom_hr.patches.add_bpjs_proof_sidebar import add_to_sidebar

		kes_url = _render_receipt_data_url(["BPJS KESEHATAN", "Nama: YESI RAHMAWATI", "Tagihan: Rp 35.000"])
		kt_url = _render_receipt_data_url(["BPJS KETENAGAKERJAAN", "Nama: YESI RAHMAWATI", "Iuran: Rp 36.800"])
		created = self._submit_and_run_ocr(kes_url, kt_url, day="2026-12-26")

		gallery = bpjs_proof.get_bpjs_proof_gallery(period_month="2026-12", outlet=self.outlet, review_status="Disetujui", search="YESI")
		self.assertEqual(gallery["total"], 1)
		self.assertEqual(gallery["rows"][0]["name"], created["name"])
		self.assertEqual(gallery["rows"][0]["outlet"], self.outlet)

		# Sidebar helper groups List + Gallery under a BPJS section and is idempotent.
		sb = frappe.get_doc(
			{
				"doctype": "Sidebar",
				"items": [
					{"type": "Section Break", "label": "Outlet", "link_type": "DocType", "child": 0},
					{"type": "Link", "label": "Outlet", "link_type": "DocType", "link_to": "Outlet", "child": 1},
					{"type": "Link", "label": "Bukti Bayar BPJS", "link_type": "DocType", "link_to": "BPJS Payment Proof", "child": 1},
					{"type": "Section Break", "label": "Lembur", "link_type": "DocType", "child": 0},
				],
			}
		)
		self.assertTrue(add_to_sidebar(sb))
		self.assertEqual(
			[(r.type, r.label, r.link_to, r.child) for r in sb.items],
			[
				("Section Break", "Outlet", None, 0),
				("Link", "Outlet", "Outlet", 1),
				("Section Break", "BPJS", None, 0),
				("Link", "Bukti Bayar BPJS", "BPJS Payment Proof", 1),
				("Link", "BPJS Gallery", "bpjs-proof-gallery", 1),
				("Section Break", "Lembur", None, 0),
			],
		)
		self.assertFalse(add_to_sidebar(sb))

	def test_optimize_hrm_sidebar_follows_erpnext_v16_model_and_keeps_custom_links(self):
		from custom_hr.patches.optimize_hrm_sidebar import HEADER_ICON, apply_optimized_layout, ensure_hrm_dock

		sb = frappe.get_doc(
			{
				"doctype": "Sidebar",
				"header_icon": "tool",
				"items": [
					{"type": "Link", "label": "Home", "link_type": "Workspace", "link_to": "HRM", "child": 0},
					{"type": "Section Break", "label": "Outlet", "link_type": "DocType", "child": 0},
					{"type": "Link", "label": "Outlet", "link_type": "DocType", "link_to": "Outlet", "child": 1},
					{"type": "Link", "label": "Perjalanan Dinas", "link_type": "DocType", "link_to": "Perjalanan Dinas", "child": 1},
					{"type": "Link", "label": "Perjalanan Dinas", "link_type": "DocType", "link_to": "Travel Request", "child": 0},
					{"type": "Link", "label": "Custom Admin Link", "link_type": "Report", "link_to": "Custom Rpt", "child": 0},
				],
			}
		)
		self.assertTrue(apply_optimized_layout(sb))
		self.assertEqual(sb.header_icon, HEADER_ICON)
		top_links = [r for r in sb.items if r.type == "Link" and not r.child and r.label != "Custom Admin Link"]
		self.assertEqual(
			[r.label for r in top_links],
			[
				"Home",
				"Working Calendar",
				"Attendance",
				"Galeri Absensi",
				"Galeri Driver",
				"Outlet",
				"Pengajuan Lembur",
				"Overtime List",
			],
		)
		self.assertFalse(any(r.link_to in ("Perjalanan Dinas", "Travel Request") for r in sb.items))
		self.assertTrue(any(r.link_to == "Rekap Perjalanan Dinas" and r.child == 1 for r in sb.items))
		self.assertTrue(all(r.icon for r in top_links))
		self.assertTrue(all(int(r.open_in_new_tab or 0) == 0 for r in sb.items if r.label != "Custom Admin Link"))

		sections = [(r.label, r.icon, int(r.indent or 0), int(r.keep_closed or 0)) for r in sb.items if r.type == "Section Break"]
		self.assertEqual(
			sections,
			[
				("Laporan", "sheet", 1, 1),
				("Grooming", "camera", 1, 1),
				("BPJS", "shield-check", 1, 1),
				("Pengaturan & Log", "database", 1, 1),
			],
		)
		self.assertTrue(any(r.link_to == "BPJS Payment Proof" and r.child == 1 for r in sb.items))
		self.assertTrue(any(r.link_to == "bpjs-proof-gallery" and r.child == 1 for r in sb.items))
		self.assertTrue(any(r.link_to == "HR Settings" and r.child == 1 for r in sb.items))
		self.assertEqual(sb.items[-1].label, "Custom Admin Link")
		self.assertFalse(apply_optimized_layout(sb))

		# Dock ships custom_hr as a standalone Desk app (not mounted onto Frappe HR) and stays idempotent.
		if frappe.db.exists("DocType", "Dock"):
			from frappe.desk.doctype.dock.dock import get_app_base, mounted_apps

			prev_dev = frappe.conf.developer_mode
			prev_import = frappe.flags.in_import
			try:
				frappe.conf.developer_mode = 0
				frappe.flags.in_import = True
				ensure_hrm_dock()
				self.assertFalse(ensure_hrm_dock())
			finally:
				frappe.conf.developer_mode = prev_dev
				frappe.flags.in_import = prev_import

			dock_doc = frappe.get_doc("Dock", "custom_hr")
			self.assertTrue(dock_doc.is_exported())
			self.assertFalse(dock_doc.mount_on)
			self.assertNotIn("custom_hr", mounted_apps())
			self.assertFalse(any(row["link_to"] == "HRM" for row in get_app_base("hrms")))
			self.assertTrue(any(row["link_to"] == "HRM" and row["icon"] == "users-soft" for row in get_app_base("custom_hr")))
