// Pure helpers for the BPJS Payment Proof PWA screen (status styles, period options, Rupiah formatting).

const MONTH_NAMES_ID = [
	"Januari",
	"Februari",
	"Maret",
	"April",
	"Mei",
	"Juni",
	"Juli",
	"Agustus",
	"September",
	"Oktober",
	"November",
	"Desember",
]

export function formatRupiah(amount) {
	const value = Number(amount || 0)
	if (!Number.isFinite(value) || value <= 0) return "-"
	return "Rp " + Math.round(value).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ".")
}

export function formatPeriodLabel(periodMonth) {
	const match = /^(\d{4})-(\d{2})$/.exec(String(periodMonth || ""))
	if (!match) return String(periodMonth || "-")
	const year = Number(match[1])
	const monthIndex = Number(match[2]) - 1
	const name = MONTH_NAMES_ID[monthIndex]
	return name ? `${name} ${year}` : periodMonth
}

export function proofStatusStyle(reviewStatus, autoApproved = false, ocrStatus = "") {
	if (reviewStatus === "Disetujui") {
		return {
			label: autoApproved ? "Disetujui Otomatis" : "Disetujui HRD",
			icon: "check-circle",
			badge: "bg-green-50 text-green-800 border-green-200",
			iconTone: "text-green-700",
		}
	}
	if (reviewStatus === "Ditolak") {
		return {
			label: "Ditolak — Perlu Upload Ulang",
			icon: "x-circle",
			badge: "bg-red-50 text-red-800 border-red-200",
			iconTone: "text-red-700",
		}
	}
	if (ocrStatus === "Menunggu") {
		return {
			label: "Sedang Diverifikasi",
			icon: "clock",
			badge: "bg-blue-50 text-blue-800 border-blue-200",
			iconTone: "text-blue-700",
		}
	}
	return {
		label: "Perlu Cek HRD",
		icon: "alert-circle",
		badge: "bg-amber-50 text-amber-900 border-amber-200",
		iconTone: "text-amber-700",
	}
}

const ALLOWED_IMAGE_TYPES = new Set([
	"image/jpeg",
	"image/jpg",
	"image/png",
	"image/webp",
	"image/heic",
	"image/heif",
])
const ALLOWED_IMAGE_EXT = /\.(jpe?g|png|webp|heic|heif)$/i

export function isAllowedProofFile(file) {
	if (!file) return false
	const type = String(file.type || "").toLowerCase().trim()
	if (type) return ALLOWED_IMAGE_TYPES.has(type)
	// Some mobile gallery pickers leave file.type empty; allow image extensions or canvas conversion check.
	const name = String(file.name || "").trim()
	return !name || ALLOWED_IMAGE_EXT.test(name)
}

export function canSubmitProof(kesehatanPhoto, ktPhoto, sending = false) {
	return Boolean(kesehatanPhoto && ktPhoto && !sending)
}

export function isBpjsMenuVisible(employeeData = null, date = new Date()) {
	if (employeeData && typeof employeeData === "object" && !(employeeData instanceof Date)) {
		if (!employeeData.outlet) return false
		if (typeof employeeData.bpjs_proof_open === "boolean") {
			return employeeData.bpjs_proof_open
		}
	}
	const targetDate = employeeData instanceof Date ? employeeData : date
	const d = targetDate instanceof Date ? targetDate : new Date(targetDate)
	const day = d.getDate()
	return Number.isFinite(day) && day >= 26 && day <= 30
}
