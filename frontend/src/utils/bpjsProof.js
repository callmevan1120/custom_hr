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

export function proofStatusStyle(reviewStatus, autoApproved = false) {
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
	return {
		label: "Perlu Cek HRD",
		icon: "alert-circle",
		badge: "bg-amber-50 text-amber-900 border-amber-200",
		iconTone: "text-amber-700",
	}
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
