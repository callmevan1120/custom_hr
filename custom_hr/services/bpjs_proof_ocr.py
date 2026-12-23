# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Local OCR verification for monthly employee BPJS payment proofs using RapidOCR (ONNX)."""

from __future__ import annotations

import base64
import binascii
from difflib import SequenceMatcher
import hashlib
import io
import re
import threading

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate
import numpy as np
from PIL import Image, ImageOps

DEFAULT_KESEHATAN_AMOUNT = 35000
DEFAULT_KETENAGAKERJAAN_AMOUNT = 36800
DEFAULT_OPEN_DAY = 26
DEFAULT_CLOSE_DAY = 30
NAME_MATCH_THRESHOLD = 80.0
SINGLE_WORD_NAME_THRESHOLD = 85.0
MAX_IMAGE_BYTES = 5_000_000
MAX_OCR_EDGE = 1280
MIN_AMOUNT = 1000
MAX_AMOUNT = 50_000_000

IMAGE_MAGIC = {
	"image/jpeg": b"\xff\xd8\xff",
	"image/png": b"\x89PNG\r\n\x1a\n",
	"image/webp": b"RIFF",
}

HONORIFICS = frozenset({"BPK", "BAPAK", "IBU", "SDR", "SDRI", "TN", "NY", "NN", "MR", "MRS", "MS", "DR", "H", "HJ"})

BPJS_COMMON_KEYWORDS = ("BPJS", "JKN", "KESEHATAN", "KETENAGAKERJAAN", "BPJSTK", "JAMSOSTEK", "JMO", "BPU", "88888")

# Formatted thousand-separated currency numbers (e.g. 35.000, 36.800, 35.000,00, 35,000.00).
# Leading digit must be 1-9 so NPWP/kode segments like 031.000 or 74.557.562.1 are never matched.
FORMATTED_AMOUNT_RE = re.compile(r"(?<![\d.,])([1-9]\d{0,2}(?:[.,]\d{3})+)(?:([.,])(\d{2}))?(?![.,]?\d)")
# Plain integers explicitly prefixed with Rp / IDR (e.g. Rp 35000, IDR 36800).
PREFIXED_PLAIN_AMOUNT_RE = re.compile(r"(?:RP\.?|IDR)\s*([1-9]\d{3,6})(?:[.,]\d{2})?(?!\d)", re.IGNORECASE)
# Date patterns like 21/12/2026 or 21-12-2026 or 2026-12-21 to avoid mistaking years for amounts.
DATE_TOKEN_RE = re.compile(r"\b(?:\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}[/-]\d{1,2}[/-]\d{1,2})\b")
# Indonesian NPWP (15-digit dotted format like 74.557.562.1-031.000) and NPWP footer lines.
NPWP_TOKEN_RE = re.compile(r"\b\d{2}\.\d{3}\.\d{3}\.\d-\d{3}\.\d{3}\b")
NPWP_LINE_RE = re.compile(r"\bNPWP\b", re.IGNORECASE)

_ocr_lock = threading.Lock()
_ocr_engine = None


def validate_hr_settings(doc, method=None) -> None:
	"""HR Settings validate hook for BPJS payment proof nominal and schedule fields."""
	for field, label in (
		("bpjs_proof_kesehatan_amount", _("Nominal Bukti BPJS Kesehatan")),
		("bpjs_proof_kt_amount", _("Nominal Bukti BPJS Ketenagakerjaan")),
	):
		if doc.get(field) is not None and flt(doc.get(field)) < 0:
			frappe.throw(_("{0} tidak boleh negatif.").format(label))
	for field, label in (
		("bpjs_proof_open_day", _("Tanggal Buka Upload BPJS")),
		("bpjs_proof_close_day", _("Tanggal Tutup Upload BPJS")),
	):
		raw = doc.get(field)
		if raw not in (None, "", 0) and not (1 <= cint(raw) <= 31):
			frappe.throw(_("{0} harus antara 1 sampai 31.").format(label))


def get_bpjs_proof_targets() -> dict[str, int]:
	"""Return expected monthly BPJS amounts from HR Settings, falling back to HRD defaults."""
	kesehatan = DEFAULT_KESEHATAN_AMOUNT
	kt = DEFAULT_KETENAGAKERJAAN_AMOUNT
	try:
		if frappe.db.exists("DocType", "HR Settings"):
			kes_val = flt(frappe.db.get_single_value("HR Settings", "bpjs_proof_kesehatan_amount"))
			kt_val = flt(frappe.db.get_single_value("HR Settings", "bpjs_proof_kt_amount"))
			if kes_val > 0:
				kesehatan = int(round(kes_val))
			if kt_val > 0:
				kt = int(round(kt_val))
	except Exception:
		pass
	return {"kesehatan": kesehatan, "kt": kt}


def get_bpjs_proof_window() -> dict[str, int]:
	"""Return monthly upload open/close days (1-31) from HR Settings, defaulting to 26-30."""
	open_day = DEFAULT_OPEN_DAY
	close_day = DEFAULT_CLOSE_DAY
	try:
		if frappe.db.exists("DocType", "HR Settings"):
			raw_open = cint(frappe.db.get_single_value("HR Settings", "bpjs_proof_open_day"))
			raw_close = cint(frappe.db.get_single_value("HR Settings", "bpjs_proof_close_day"))
			if 1 <= raw_open <= 31:
				open_day = raw_open
			if 1 <= raw_close <= 31:
				close_day = raw_close
	except Exception:
		pass
	return {"open_day": open_day, "close_day": close_day}


def is_bpjs_upload_window_open(today=None) -> bool:
	window = get_bpjs_proof_window()
	day = getdate(today or nowdate()).day
	open_day, close_day = window["open_day"], window["close_day"]
	if open_day <= close_day:
		return open_day <= day <= close_day
	# Supports wrap-around schedules across month end (e.g. day 28 to day 3).
	return day >= open_day or day <= close_day


def format_rupiah(amount: int | float | None) -> str:
	if amount is None:
		return "-"
	return "Rp " + f"{int(round(float(amount))):,}".replace(",", ".")


def validate_proof_image(data_url: str, label: str = "Bukti bayar") -> tuple[bytes, str, str]:
	"""Validate a base64 image data URL (JPEG/PNG/WebP <= 5 MB) and return (bytes, sha256, ext)."""
	invalid = _("{0} harus berupa gambar JPEG, PNG, atau WebP maksimal 5 MB.").format(label)
	if not isinstance(data_url, str) or not data_url.startswith("data:") or ";base64," not in data_url:
		frappe.throw(invalid)
	header, encoded = data_url[5:].split(";base64,", 1)
	mime = header.split(";", 1)[0].strip().lower()
	if mime not in IMAGE_MAGIC or not encoded or len(encoded) > MAX_IMAGE_BYTES * 4 // 3 + 16:
		frappe.throw(invalid)
	try:
		content = base64.b64decode(encoded, validate=True)
	except (binascii.Error, ValueError):
		frappe.throw(invalid)
	magic = IMAGE_MAGIC[mime]
	if not content.startswith(magic) or len(content) > MAX_IMAGE_BYTES:
		frappe.throw(invalid)
	if mime == "image/webp" and content[8:12] != b"WEBP":
		frappe.throw(invalid)
	ext = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}[mime]
	return content, hashlib.sha256(content).hexdigest(), ext


def _get_ocr_engine():
	global _ocr_engine
	if _ocr_engine is not None:
		return _ocr_engine
	with _ocr_lock:
		if _ocr_engine is None:
			from rapidocr import RapidOCR

			_ocr_engine = RapidOCR(
				params={
					# EXIF orientation is normalized before OCR; skipping per-line 180° cls cuts inference ~2-3x.
					"Global.use_cls": False,
					"EngineConfig.onnxruntime.intra_op_num_threads": 2,
					"EngineConfig.onnxruntime.inter_op_num_threads": 1,
				}
			)
	return _ocr_engine


def extract_ocr_lines(image_bytes: bytes) -> list[str]:
	"""Run RapidOCR on raw image bytes and return non-empty recognized lines."""
	with Image.open(io.BytesIO(image_bytes)) as opened:
		img = ImageOps.exif_transpose(opened).convert("RGB")
	longest = max(img.size)
	if longest > MAX_OCR_EDGE:
		scale = MAX_OCR_EDGE / longest
		img = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))), Image.Resampling.LANCZOS)

	engine = _get_ocr_engine()
	result = engine(np.array(img))
	txts = getattr(result, "txts", None) or []
	return [str(line).strip() for line in txts if str(line).strip()]


def _normalize_text(text: str) -> str:
	cleaned = re.sub(r"[^A-Za-z0-9\s]", " ", (text or "").upper())
	return re.sub(r"\s+", " ", cleaned).strip()


def _name_tokens(name: str) -> list[str]:
	tokens = [tok for tok in _normalize_text(name).split() if len(tok) >= 2 and tok not in HONORIFICS]
	if not tokens:
		tokens = [tok for tok in _normalize_text(name).split() if tok]
	return tokens


def _token_similarity(expected_tok: str, candidate_tok: str, *, allow_prefix: bool) -> float:
	if expected_tok == candidate_tok:
		return 1.0
	if allow_prefix and len(candidate_tok) >= 1 and expected_tok.startswith(candidate_tok):
		# Bank/BPJS receipts frequently truncate the last word (e.g. "SANTOSO" -> "S" or "SANT").
		return 0.88 if len(candidate_tok) >= 2 else 0.82
	if len(expected_tok) >= 3 and len(candidate_tok) >= 3:
		ratio = SequenceMatcher(None, expected_tok, candidate_tok).ratio()
		if ratio >= 0.80:
			return ratio
	return 0.0


def _score_candidate_line(expected_tokens: list[str], candidate_line: str) -> float:
	cand_tokens = [tok for tok in _normalize_text(candidate_line).split() if tok]
	if not cand_tokens or not expected_tokens:
		return 0.0

	# First count solid full/fuzzy matches so a lone initial like "S" only counts alongside a real word.
	full_scores = []
	for tok in expected_tokens:
		best = max((_token_similarity(tok, c, allow_prefix=False) for c in cand_tokens), default=0.0)
		full_scores.append(best)
	has_solid_anchor = any(score >= 0.80 and len(tok) >= 3 for tok, score in zip(expected_tokens, full_scores))

	if not has_solid_anchor:
		return round(sum(full_scores) / len(expected_tokens) * 100.0, 1)

	total = 0.0
	for idx, tok in enumerate(expected_tokens):
		is_trailing = idx == len(expected_tokens) - 1 and len(expected_tokens) >= 2
		best = max((_token_similarity(tok, c, allow_prefix=is_trailing) for c in cand_tokens), default=0.0)
		total += best
	return round(total / len(expected_tokens) * 100.0, 1)


def match_employee_name(expected_name: str, lines: list[str]) -> tuple[bool, float, str]:
	"""Return (matched, score_percent, best_matching_line) against OCR lines."""
	expected_tokens = _name_tokens(expected_name)
	if not expected_tokens or not lines:
		return False, 0.0, ""

	candidates: list[str] = list(lines)
	# Also check adjacent 2-line joins in case a long employee name wraps onto the next line.
	for i in range(len(lines) - 1):
		candidates.append(f"{lines[i]} {lines[i + 1]}")

	best_score = 0.0
	best_line = ""
	for candidate in candidates:
		score = _score_candidate_line(expected_tokens, candidate)
		if score > best_score:
			best_score = score
			best_line = candidate

	threshold = SINGLE_WORD_NAME_THRESHOLD if len(expected_tokens) == 1 else NAME_MATCH_THRESHOLD
	return best_score >= threshold, best_score, best_line[:140]


def _fix_ocr_digits(token: str) -> str:
	return token.translate(str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1"}))


def extract_rupiah_amounts(lines: list[str]) -> list[int]:
	"""Extract candidate Rupiah integer amounts from OCR lines while ignoring dates and long VA numbers."""
	found: list[int] = []
	seen: set[int] = set()

	def record(value: int) -> None:
		if MIN_AMOUNT <= value <= MAX_AMOUNT and value not in seen:
			seen.add(value)
			found.append(value)

	for raw_line in lines:
		if NPWP_LINE_RE.search(raw_line or ""):
			continue
		line = NPWP_TOKEN_RE.sub(" ", raw_line or "")
		line = DATE_TOKEN_RE.sub(" ", line)
		# Fix common O/l OCR slips only inside Rp/IDR-prefixed numeric runs.
		line = re.sub(
			r"(?i)(RP\.?|IDR)\s*([0-9OoIl.,]+)",
			lambda m: f"{m.group(1)} {_fix_ocr_digits(m.group(2))}",
			line,
		)

		for match in FORMATTED_AMOUNT_RE.finditer(line):
			int_part = re.sub(r"[.,]", "", match.group(1))
			if int_part.isdigit():
				record(int(int_part))

		for match in PREFIXED_PLAIN_AMOUNT_RE.finditer(line):
			raw_num = match.group(1)
			if raw_num.isdigit():
				record(int(raw_num))

	return found


def check_bpjs_context(lines: list[str]) -> bool:
	joined = _normalize_text(" ".join(lines))
	compact = joined.replace(" ", "")
	return any(kw in joined or kw in compact for kw in BPJS_COMMON_KEYWORDS)


def evaluate_receipt(
	image_bytes: bytes,
	employee_name: str,
	expected_amount: int,
	label: str,
	*,
	ocr_fn=None,
) -> dict:
	"""Run OCR on one receipt image and verify exact nominal, employee name, and BPJS context."""
	runner = ocr_fn or extract_ocr_lines
	try:
		lines = runner(image_bytes)
	except Exception as exc:
		return {
			"matched": False,
			"read_failed": True,
			"detected_name": "",
			"name_score": 0.0,
			"name_matched": False,
			"detected_amount": 0,
			"amount_matched": False,
			"bpjs_keyword_found": False,
			"ocr_text": "",
			"summary": f"{label}: gagal membaca gambar ({exc}).",
		}

	if not lines:
		return {
			"matched": False,
			"read_failed": True,
			"detected_name": "",
			"name_score": 0.0,
			"name_matched": False,
			"detected_amount": 0,
			"amount_matched": False,
			"bpjs_keyword_found": False,
			"ocr_text": "",
			"summary": f"{label}: tidak ada teks yang terbaca dari gambar (foto mungkin buram/kosong).",
		}

	name_matched, name_score, detected_name = match_employee_name(employee_name, lines)
	amounts = extract_rupiah_amounts(lines)
	amount_matched = expected_amount in amounts
	bpjs_ok = check_bpjs_context(lines)

	if amount_matched:
		detected_amount = expected_amount
	elif amounts:
		detected_amount = min(amounts, key=lambda val: abs(val - expected_amount))
	else:
		detected_amount = 0

	matched = name_matched and amount_matched and bpjs_ok

	if matched:
		summary = f"{label}: Cocok (nama {name_score:.0f}%, nominal {format_rupiah(expected_amount)})."
	else:
		issues = []
		if not name_matched:
			issues.append(f"nama kurang cocok ({name_score:.0f}%)")
		if not amount_matched:
			if detected_amount:
				diff = detected_amount - expected_amount
				if 0 < diff <= 10000:
					issues.append(
						f"nominal harus persis {format_rupiah(expected_amount)} "
						f"(terbaca {format_rupiah(detected_amount)}, selisih +{format_rupiah(diff)} kemungkinan biaya admin)"
					)
				else:
					issues.append(
						f"nominal {format_rupiah(expected_amount)} tidak ditemukan "
						f"(terbaca {format_rupiah(detected_amount)})"
					)
			else:
				issues.append(f"nominal {format_rupiah(expected_amount)} tidak terbaca")
		if not bpjs_ok:
			issues.append("kata kunci BPJS/JKN tidak terbaca")
		summary = f"{label}: Perlu Cek — " + "; ".join(issues) + "."

	return {
		"matched": matched,
		"read_failed": False,
		"detected_name": detected_name,
		"name_score": name_score,
		"name_matched": name_matched,
		"detected_amount": detected_amount,
		"amount_matched": amount_matched,
		"bpjs_keyword_found": bpjs_ok,
		"ocr_text": "\n".join(lines),
		"summary": summary,
	}


def combine_verdict(kesehatan: dict, kt: dict, *, duplicate_warning: str = "") -> dict:
	"""Combine both receipt checks into document-level OCR and HR review statuses."""
	both_failed = kesehatan["read_failed"] and kt["read_failed"]
	all_matched = kesehatan["matched"] and kt["matched"] and not duplicate_warning

	if all_matched:
		ocr_status = "Cocok"
		review_status = "Disetujui"
		auto_approved = 1
	elif both_failed:
		ocr_status = "Gagal Baca"
		review_status = "Perlu Cek"
		auto_approved = 0
	else:
		ocr_status = "Perlu Cek"
		review_status = "Perlu Cek"
		auto_approved = 0

	parts = [kesehatan["summary"], kt["summary"]]
	if duplicate_warning:
		parts.append(duplicate_warning)

	return {
		"ocr_status": ocr_status,
		"review_status": review_status,
		"auto_approved": auto_approved,
		"match_summary": "\n".join(parts),
	}
