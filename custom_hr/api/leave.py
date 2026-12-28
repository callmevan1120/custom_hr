"""Atomic Leave Application creation with mandatory attachments for the mobile PWA."""

from __future__ import annotations

import base64
import binascii
import io
import os
from mimetypes import guess_type

import frappe
from frappe import _
from PIL import Image, ImageOps

from custom_hr.services.leave_approver import submit_to_approver

MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024  # 10 MB per file
ALLOWED_MIME_TYPES = frozenset(
	{
		"image/jpeg",
		"image/png",
		"image/webp",
		"application/pdf",
		"text/plain",
		"application/msword",
		"application/vnd.openxmlformats-officedocument.wordprocessingml.document",
		"application/vnd.ms-excel",
		"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
	}
)
IMAGE_MIME_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
SAFE_DOC_KEYS_BLOCKLIST = frozenset({"name", "docstatus", "owner", "creation", "modified", "modified_by", "leave_workflow_state"})


def _prepare_attachment(item: dict) -> tuple[str, bytes]:
	if not isinstance(item, dict):
		frappe.throw(_("Format lampiran tidak valid."))
	filename = os.path.basename((item.get("filename") or "").strip())
	raw_content = item.get("content") or ""
	if not filename or not raw_content:
		frappe.throw(_("Nama file dan isi lampiran wajib diisi."))
	if isinstance(raw_content, str) and "," in raw_content and raw_content.startswith("data:"):
		raw_content = raw_content.split(",", 1)[1]
	try:
		decoded = base64.b64decode(raw_content, validate=True)
	except (binascii.Error, ValueError):
		frappe.throw(_("Isi lampiran {0} tidak valid.").format(filename))
	if not decoded:
		frappe.throw(_("Lampiran {0} kosong.").format(filename))
	if len(decoded) > MAX_ATTACHMENT_BYTES:
		frappe.throw(_("Ukuran lampiran {0} melebihi batas maksimal 10 MB.").format(filename))

	content_type = (guess_type(filename)[0] or "").lower()
	if content_type not in ALLOWED_MIME_TYPES:
		# Mobile cameras occasionally save images with generic/unusual extensions; try opening via Pillow.
		try:
			with Image.open(io.BytesIO(decoded)) as probe:
				probe.verify()
			content_type = "image/webp"  # normalize to JPEG below
			stem = os.path.splitext(filename)[0] or "lampiran"
			filename = f"{stem}.jpg"
		except Exception:
			frappe.throw(_("Format lampiran {0} tidak didukung. Gunakan JPG, PNG, PDF, atau dokumen Office.").format(filename))

	if content_type in ("image/jpeg", "image/webp"):
		try:
			with Image.open(io.BytesIO(decoded)) as img:
				img = ImageOps.exif_transpose(img)
				if img.mode not in ("RGB", "L"):
					img = img.convert("RGB")
				buf = io.BytesIO()
				img.save(buf, format="JPEG", quality=85)
				decoded = buf.getvalue()
			if content_type == "image/webp":
				stem = os.path.splitext(filename)[0] or "lampiran"
				filename = f"{stem}.jpg"
		except Exception:
			frappe.throw(_("Gagal membaca gambar lampiran {0}. Silakan pilih foto lain.").format(filename))

	return filename, decoded


@frappe.whitelist(methods=["POST"])
def create_leave_with_attachments(doc, attachments) -> dict:
	"""Insert Leave Application + all attachments atomically, then advance workflow.

	If any validation or attachment write fails, Frappe rolls back the entire request so
	no attachment-less Leave Application can ever enter the approval queue.
	"""
	if isinstance(doc, str):
		doc = frappe.parse_json(doc)
	if isinstance(attachments, str):
		attachments = frappe.parse_json(attachments)
	if not isinstance(doc, dict):
		frappe.throw(_("Data pengajuan izin tidak valid."))
	if not isinstance(attachments, list) or not attachments:
		frappe.throw(_("Lampiran wajib diunggah sebelum mengirim pengajuan izin."))

	# Validate and decode every attachment before touching the database.
	prepared = [_prepare_attachment(item) for item in attachments]

	payload = {k: v for k, v in doc.items() if k not in SAFE_DOC_KEYS_BLOCKLIST}
	payload["doctype"] = "Leave Application"
	leave_doc = frappe.get_doc(payload)
	leave_doc.flags.defer_submit_until_attachment = True
	# Mobile PWA is employee self-service: always enforce Leave Type backdate & lead-day rules.
	leave_doc.flags.enforce_leave_date_policy = True
	leave_doc.insert()

	for filename, file_bytes in prepared:
		frappe.get_doc(
			{
				"doctype": "File",
				"attached_to_doctype": "Leave Application",
				"attached_to_name": leave_doc.name,
				"folder": "Home",
				"file_name": filename,
				"content": file_bytes,
				"is_private": 1,
			}
		).insert()

	leave_doc.flags.defer_submit_until_attachment = False
	leave_doc.reload()
	submit_to_approver(leave_doc)
	leave_doc.reload()
	return leave_doc.as_dict()
