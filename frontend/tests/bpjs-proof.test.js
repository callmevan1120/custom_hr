import test from "node:test"
import assert from "node:assert/strict"

import {
	canSubmitProof,
	formatPeriodLabel,
	formatRupiah,
	isAllowedProofFile,
	isBpjsMenuVisible,
	proofStatusStyle,
} from "../src/utils/bpjsProof.js"

test("formatRupiah formats Indonesian currency cleanly", () => {
	assert.equal(formatRupiah(35000), "Rp 35.000")
	assert.equal(formatRupiah(36800), "Rp 36.800")
	assert.equal(formatRupiah(0), "-")
})

test("formatPeriodLabel formats YYYY-MM in Indonesian", () => {
	assert.equal(formatPeriodLabel("2026-12"), "Desember 2026")
	assert.equal(formatPeriodLabel("2026-01"), "Januari 2026")
})

test("proofStatusStyle returns icon + text for all statuses (never color-only)", () => {
	const auto = proofStatusStyle("Disetujui", true)
	assert.equal(auto.label, "Disetujui Otomatis")
	assert.equal(auto.icon, "check-circle")

	const manual = proofStatusStyle("Disetujui", false)
	assert.equal(manual.label, "Disetujui HRD")

	const pending = proofStatusStyle("Perlu Cek", false)
	assert.equal(pending.label, "Perlu Cek HRD")
	assert.equal(pending.icon, "alert-circle")

	const verifying = proofStatusStyle("Perlu Cek", false, "Menunggu")
	assert.equal(verifying.label, "Sedang Diverifikasi")
	assert.equal(verifying.icon, "clock")

	const rejected = proofStatusStyle("Ditolak", false)
	assert.equal(rejected.icon, "x-circle")
})

test("canSubmitProof requires both Kesehatan and Ketenagakerjaan receipts", () => {
	assert.equal(canSubmitProof("", "", false), false)
	assert.equal(canSubmitProof("data:image/jpeg;base64,a", "", false), false)
	assert.equal(canSubmitProof("", "data:image/jpeg;base64,b", false), false)
	assert.equal(canSubmitProof("data:image/jpeg;base64,a", "data:image/jpeg;base64,b", true), false)
	assert.equal(canSubmitProof("data:image/jpeg;base64,a", "data:image/jpeg;base64,b", false), true)
})

test("isBpjsMenuVisible respects server bpjs_proof_open flag, outlet crew rule, and fallback dates", () => {
	// Server-provided boolean overrides device clock and requires outlet.
	assert.equal(isBpjsMenuVisible({ outlet: "Outlet A", bpjs_proof_open: true }, new Date(2026, 11, 5)), true)
	assert.equal(isBpjsMenuVisible({ outlet: "Outlet A", bpjs_proof_open: false }, new Date(2026, 11, 28)), false)
	assert.equal(isBpjsMenuVisible({ outlet: "", bpjs_proof_open: true }, new Date(2026, 11, 28)), false)

	// Fallback when only Date or older cached employee object without boolean is passed.
	assert.equal(isBpjsMenuVisible({ outlet: "Outlet A" }, new Date(2026, 11, 25)), false)
	assert.equal(isBpjsMenuVisible({ outlet: "Outlet A" }, new Date(2026, 11, 26)), true)
	assert.equal(isBpjsMenuVisible({ outlet: "Outlet A" }, new Date(2026, 11, 30)), true)
	assert.equal(isBpjsMenuVisible({ outlet: "Outlet A" }, new Date(2026, 11, 31)), false)
})

test("isAllowedProofFile accepts mobile image/jpg, empty MIME with image extension, and rejects non-images", () => {
	assert.equal(isAllowedProofFile({ type: "image/jpeg", name: "struk.jpg" }), true)
	assert.equal(isAllowedProofFile({ type: "image/jpg", name: "struk.jpg" }), true)
	assert.equal(isAllowedProofFile({ type: "image/heic", name: "IMG_001.HEIC" }), true)
	assert.equal(isAllowedProofFile({ type: "", name: "WhatsApp_Image.jpeg" }), true)
	assert.equal(isAllowedProofFile({ type: "", name: "" }), true)
	assert.equal(isAllowedProofFile({ type: "application/pdf", name: "struk.pdf" }), false)
	assert.equal(isAllowedProofFile({ type: "", name: "dokumen.pdf" }), false)
})
