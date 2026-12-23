<template>
	<ion-page>
		<ion-content class="ion-no-padding">
			<div class="flex flex-col min-h-screen w-full sm:w-96 sm:mx-auto bg-gray-50">
				<header class="flex flex-row bg-white py-3 px-3 items-center gap-1 border-b border-gray-200 sticky top-0 z-10">
					<button
						type="button"
						class="h-11 w-11 -ml-1 inline-flex items-center justify-center rounded-md text-gray-800 hover:bg-gray-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gray-900"
						:aria-label="__('Kembali')"
						@click="router.back()"
					>
						<FeatherIcon name="chevron-left" class="h-5 w-5" />
					</button>
					<h2 class="text-lg font-semibold text-gray-900">{{ __("Bukti Bayar BPJS") }}</h2>
				</header>

				<div class="flex flex-col gap-5 p-4 pb-10">
					<p v-if="loading" class="text-sm text-gray-600 text-center py-10">{{ __("Memuat data BPJS...") }}</p>
					<p v-else-if="loadError" class="text-sm text-red-700 bg-red-50 border border-red-200 rounded-lg p-3" role="alert">
						{{ loadError }}
					</p>

					<template v-else-if="status">
						<!-- Current month period header (read-only, follows server month) -->
						<div class="flex flex-col gap-0.5">
							<span class="text-xs font-medium text-gray-700 uppercase tracking-wide">
								{{ __("Periode Pembayaran") }}
							</span>
							<p class="text-lg font-semibold text-gray-900">{{ formatPeriodLabel(currentPeriod) }}</p>
						</div>

						<!-- Current period result when already submitted -->
						<section
							v-if="current && !reuploading"
							class="bg-white rounded-lg border border-gray-200 p-4 flex flex-col gap-4"
							aria-label="Status pengajuan periode terpilih"
						>
							<div class="flex flex-row items-start justify-between gap-3">
								<div class="min-w-0">
									<p class="text-base font-semibold text-gray-900">{{ formatPeriodLabel(current.period_month) }}</p>
									<p v-if="current.submitted_at" class="text-xs text-gray-600 mt-0.5">
										{{ __("Dikirim") }} {{ dayjs(current.submitted_at).format("D MMM YYYY, HH:mm") }}
									</p>
								</div>
								<span
									class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md border text-xs font-medium shrink-0"
									:class="currentStyle.badge"
								>
									<FeatherIcon :name="currentStyle.icon" class="h-3.5 w-3.5" :class="currentStyle.iconTone" />
									{{ currentStyle.label }}
								</span>
							</div>

							<div class="flex flex-col gap-2.5 border-t border-gray-200 pt-3">
								<div class="flex items-start gap-2 text-sm">
									<FeatherIcon
										:name="current.kesehatan_matched ? 'check-circle' : isVerifying ? 'clock' : 'alert-circle'"
										class="h-4 w-4 mt-0.5 shrink-0"
										:class="current.kesehatan_matched ? 'text-green-700' : isVerifying ? 'text-blue-700' : 'text-amber-700'"
									/>
									<p class="text-gray-800 leading-snug">
										{{ __("BPJS Kesehatan") }}:
										{{
											current.kesehatan_matched
												? __("Terverifikasi")
												: isVerifying
													? __("Sedang diverifikasi otomatis...")
													: __("Menunggu pengecekan HRD")
										}}
									</p>
								</div>
								<div class="flex items-start gap-2 text-sm">
									<FeatherIcon
										:name="current.kt_matched ? 'check-circle' : isVerifying ? 'clock' : 'alert-circle'"
										class="h-4 w-4 mt-0.5 shrink-0"
										:class="current.kt_matched ? 'text-green-700' : isVerifying ? 'text-blue-700' : 'text-amber-700'"
									/>
									<p class="text-gray-800 leading-snug">
										{{ __("BPJS Ketenagakerjaan") }}:
										{{
											current.kt_matched
												? __("Terverifikasi")
												: isVerifying
													? __("Sedang diverifikasi otomatis...")
													: __("Menunggu pengecekan HRD")
										}}
									</p>
								</div>
								<div v-if="current.review_note" class="bg-gray-50 rounded-md p-3 border border-gray-200">
									<p class="text-xs font-medium text-gray-700">{{ __("Catatan HRD") }}</p>
									<p class="text-sm text-gray-900 mt-0.5">{{ current.review_note }}</p>
								</div>
							</div>

							<div class="grid grid-cols-2 gap-3 pt-1">
								<button
									v-if="current.kesehatan_image"
									type="button"
									class="flex flex-col gap-1.5 text-left rounded-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gray-900"
									@click="zoom = { src: current.kesehatan_image, title: 'BPJS Kesehatan' }"
								>
									<img
										:src="current.kesehatan_image"
										alt="Bukti BPJS Kesehatan"
										loading="lazy"
										class="w-full h-36 object-cover rounded-md border border-gray-200 bg-gray-100"
									/>
									<span class="text-xs font-medium text-gray-700">{{ __("BPJS Kesehatan") }}</span>
								</button>
								<button
									v-if="current.kt_image"
									type="button"
									class="flex flex-col gap-1.5 text-left rounded-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gray-900"
									@click="zoom = { src: current.kt_image, title: 'BPJS Ketenagakerjaan' }"
								>
									<img
										:src="current.kt_image"
										alt="Bukti BPJS Ketenagakerjaan"
										loading="lazy"
										class="w-full h-36 object-cover rounded-md border border-gray-200 bg-gray-100"
									/>
									<span class="text-xs font-medium text-gray-700">{{ __("BPJS Ketenagakerjaan") }}</span>
								</button>
							</div>

							<button
								v-if="status.can_upload"
								type="button"
								class="w-full min-h-[44px] rounded-lg border border-gray-300 bg-white px-4 py-2.5 text-sm font-medium text-gray-900 hover:bg-gray-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gray-900"
								@click="startReupload"
							>
								{{ __("Upload Ulang Kedua Bukti") }}
							</button>
						</section>

						<!-- Upload window closed notice (outside days 26-30) -->
						<section
							v-if="!current && !uploadWindowOpen"
							class="bg-white rounded-lg border border-gray-200 p-5 flex flex-col items-center text-center gap-2"
							aria-label="Jadwal buka upload bukti BPJS"
						>
							<FeatherIcon name="calendar" class="h-8 w-8 text-gray-700" />
							<h3 class="text-base font-semibold text-gray-900">{{ __("Upload Belum Dibuka") }}</h3>
							<p class="text-sm text-gray-600">
								{{ __("Upload bukti bayar BPJS hanya dibuka setiap tanggal {0} sampai {1}.", [windowStartDay, windowEndDay]) }}
							</p>
						</section>

						<!-- Upload form: both Kesehatan and Ketenagakerjaan are mandatory -->
						<section
							v-if="uploadWindowOpen && (!current || reuploading)"
							class="bg-white rounded-lg border border-gray-200 p-4 flex flex-col gap-5"
							aria-label="Form unggah bukti bayar BPJS"
						>
							<div class="flex flex-row items-start justify-between gap-2">
								<div>
									<h3 class="text-base font-semibold text-gray-900">
										{{ __("Upload Bukti") }} {{ formatPeriodLabel(currentPeriod) }}
									</h3>
									<p class="text-xs text-gray-600 mt-1">
										{{ __("Lampirkan kedua bukti sekaligus. Pastikan nama Anda dan nominal pembayaran terlihat jelas.") }}
									</p>
								</div>
								<button
									v-if="reuploading"
									type="button"
									class="min-h-[44px] px-2 text-xs font-medium text-gray-700 underline shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gray-900 rounded"
									@click="cancelReupload"
								>
									{{ __("Batal") }}
								</button>
							</div>

							<!-- Slot 1: BPJS Kesehatan -->
							<div class="flex flex-col gap-2">
								<span class="text-sm font-semibold text-gray-900">1. {{ __("BPJS Kesehatan") }}</span>
								<input
									ref="kesInput"
									type="file"
									accept="image/*"
									class="sr-only"
									@change="onPickFile('kesehatan', $event)"
								/>
								<template v-if="kesehatanPhoto">
									<img
										:src="kesehatanPhoto"
										alt="Pratinjau BPJS Kesehatan"
										class="w-full max-h-60 object-contain rounded-md border border-gray-200 bg-gray-100"
									/>
									<button
										type="button"
										class="w-full min-h-[44px] rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm font-medium text-gray-800 hover:bg-gray-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gray-900"
										:disabled="sending"
										@click="kesInput?.click()"
									>
										{{ __("Ganti Gambar Kesehatan") }}
									</button>
								</template>
								<button
									v-else
									type="button"
									class="w-full min-h-[84px] rounded-lg border border-dashed border-gray-400 bg-gray-50 px-4 py-4 flex flex-col items-center justify-center gap-1.5 text-gray-800 hover:bg-gray-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gray-900"
									@click="kesInput?.click()"
								>
									<FeatherIcon name="upload" class="h-5 w-5 text-gray-700" />
									<span class="text-sm font-medium">{{ __("Pilih Gambar BPJS Kesehatan") }}</span>
									<span class="text-xs text-gray-600">{{ __("JPG, PNG, atau WebP (maks. 5 MB)") }}</span>
								</button>
							</div>

							<!-- Slot 2: BPJS Ketenagakerjaan -->
							<div class="flex flex-col gap-2 border-t border-gray-200 pt-4">
								<span class="text-sm font-semibold text-gray-900">2. {{ __("BPJS Ketenagakerjaan") }}</span>
								<input
									ref="ktInput"
									type="file"
									accept="image/*"
									class="sr-only"
									@change="onPickFile('kt', $event)"
								/>
								<template v-if="ktPhoto">
									<img
										:src="ktPhoto"
										alt="Pratinjau BPJS Ketenagakerjaan"
										class="w-full max-h-60 object-contain rounded-md border border-gray-200 bg-gray-100"
									/>
									<button
										type="button"
										class="w-full min-h-[44px] rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm font-medium text-gray-800 hover:bg-gray-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gray-900"
										:disabled="sending"
										@click="ktInput?.click()"
									>
										{{ __("Ganti Gambar Ketenagakerjaan") }}
									</button>
								</template>
								<button
									v-else
									type="button"
									class="w-full min-h-[84px] rounded-lg border border-dashed border-gray-400 bg-gray-50 px-4 py-4 flex flex-col items-center justify-center gap-1.5 text-gray-800 hover:bg-gray-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gray-900"
									@click="ktInput?.click()"
								>
									<FeatherIcon name="upload" class="h-5 w-5 text-gray-700" />
									<span class="text-sm font-medium">{{ __("Pilih Gambar BPJS Ketenagakerjaan") }}</span>
									<span class="text-xs text-gray-600">{{ __("JPG, PNG, atau WebP (maks. 5 MB)") }}</span>
								</button>
							</div>

							<p v-if="error" class="text-sm text-red-700 bg-red-50 border border-red-200 rounded-md p-3" role="alert">
								{{ error }}
							</p>

							<Button
								theme="green"
								variant="solid"
								class="w-full min-h-[48px] text-sm font-semibold"
								:disabled="!ready"
								:loading="sending"
								@click="send"
							>
								{{ sending ? __("Mengirim bukti...") : __("Kirim & Verifikasi") }}
							</Button>
						</section>

						<!-- History -->
						<section v-if="history.length" class="flex flex-col gap-2" aria-label="Riwayat bukti bayar BPJS">
							<h3 class="text-xs font-medium text-gray-700 uppercase tracking-wide">{{ __("Riwayat Pengajuan") }}</h3>
							<div class="flex flex-col bg-white rounded-lg border border-gray-200 divide-y divide-gray-200">
								<div
									v-for="item in history"
									:key="item.name"
									class="flex flex-row p-3.5 items-start gap-3"
								>
									<FeatherIcon
										:name="proofStatusStyle(item.review_status, item.auto_approved, item.ocr_status).icon"
										class="h-5 w-5 mt-0.5 shrink-0"
										:class="proofStatusStyle(item.review_status, item.auto_approved, item.ocr_status).iconTone"
									/>
									<div class="flex flex-col gap-0.5 min-w-0">
										<span class="text-sm font-semibold text-gray-900">
											{{ formatPeriodLabel(item.period_month) }}
										</span>
										<span class="text-xs font-medium text-gray-700">
											{{ proofStatusStyle(item.review_status, item.auto_approved, item.ocr_status).label }}
										</span>
										<span v-if="item.review_note" class="text-xs text-gray-600 line-clamp-2">
											{{ item.review_note }}
										</span>
									</div>
								</div>
							</div>
						</section>
					</template>
				</div>

				<!-- Fullscreen receipt zoom -->
				<div
					v-if="zoom"
					class="fixed inset-0 z-50 bg-black/90 flex flex-col items-center justify-center p-4"
					role="dialog"
					aria-modal="true"
					:aria-label="zoom.title"
					@click="zoom = null"
				>
					<img :src="zoom.src" :alt="zoom.title" class="max-h-[80vh] max-w-full rounded-md" @click.stop />
					<p class="text-sm text-gray-100 mt-3">{{ zoom.title }}</p>
					<button
						type="button"
						class="absolute top-4 right-4 h-11 w-11 rounded-full bg-white/15 text-white inline-flex items-center justify-center focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white"
						:aria-label="__('Tutup')"
						@click.stop="zoom = null"
					>
						<FeatherIcon name="x" class="h-5 w-5" />
					</button>
				</div>
			</div>
		</ion-content>
	</ion-page>
</template>

<script setup>
import { computed, inject, onBeforeUnmount, onMounted, ref } from "vue"
import { useRouter } from "vue-router"
import { IonContent, IonPage } from "@ionic/vue"
import { Button, FeatherIcon, createResource, toast } from "frappe-ui"

import { fitWithin } from "@/utils/grooming"
import {
	canSubmitProof,
	formatPeriodLabel,
	isAllowedProofFile,
	proofStatusStyle,
} from "@/utils/bpjsProof"

const __ = inject("$translate")
const dayjs = inject("$dayjs")
const router = useRouter()

const status = ref(null)
const loading = ref(true)
const loadError = ref("")
const error = ref("")
const sending = ref(false)
const reuploading = ref(false)
const zoom = ref(null)

const kesInput = ref(null)
const ktInput = ref(null)
const kesehatanPhoto = ref("")
const ktPhoto = ref("")

const statusResource = createResource({
	url: "custom_hr.api.bpjs_proof.get_bpjs_proof_status",
	method: "GET",
	onError() {},
})
const submitResource = createResource({
	url: "custom_hr.api.bpjs_proof.submit_bpjs_proof",
	method: "POST",
	onError() {},
})

const currentPeriod = computed(() => status.value?.period_month || status.value?.current_month || "")
const uploadWindowOpen = computed(() => Boolean(status.value?.upload_window_open))
const windowStartDay = computed(() => status.value?.upload_window_start_day ?? 26)
const windowEndDay = computed(() => status.value?.upload_window_end_day ?? 30)
const current = computed(() => status.value?.current || null)
const history = computed(() => status.value?.history || [])
const isVerifying = computed(
	() => current.value?.ocr_status === "Menunggu" && current.value?.review_status === "Perlu Cek",
)
const currentStyle = computed(() =>
	proofStatusStyle(current.value?.review_status, current.value?.auto_approved, current.value?.ocr_status),
)
const ready = computed(() => canSubmitProof(kesehatanPhoto.value, ktPhoto.value, sending.value))

const OCR_POLL_INTERVAL_MS = 2500
const OCR_POLL_MAX_ATTEMPTS = 15
let pollTimer = null
let pollAttempts = 0

function stopPolling() {
	if (pollTimer) {
		clearTimeout(pollTimer)
		pollTimer = null
	}
}

function schedulePolling() {
	stopPolling()
	if (!isVerifying.value || reuploading.value || pollAttempts >= OCR_POLL_MAX_ATTEMPTS) return
	pollTimer = setTimeout(async () => {
		pollTimer = null
		pollAttempts += 1
		try {
			status.value = await statusResource.fetch()
		} catch {
			// Ignore transient poll errors; next tick or user revisit will refresh.
		}
		schedulePolling()
	}, OCR_POLL_INTERVAL_MS)
}

function extractError(err) {
	return err?.messages?.filter(Boolean).join("\n") || err?.message || __("Terjadi kesalahan. Silakan coba lagi.")
}

function fileToCompressedDataUrl(file) {
	return new Promise((resolve, reject) => {
		const reader = new FileReader()
		reader.onerror = () => reject(new Error(__("Gagal membaca file gambar.")))
		reader.onload = () => {
			const original = String(reader.result || "")
			const img = new Image()
			img.onerror = () => resolve(original)
			img.onload = () => {
				try {
					const { width, height } = fitWithin(img.naturalWidth || img.width, img.naturalHeight || img.height, 1280)
					const canvas = document.createElement("canvas")
					canvas.width = width
					canvas.height = height
					const ctx = canvas.getContext("2d")
					if (!ctx) {
						resolve(original)
						return
					}
					// Fill white background before JPEG export so transparent PNG screenshots stay readable for OCR.
					ctx.fillStyle = "#ffffff"
					ctx.fillRect(0, 0, width, height)
					ctx.drawImage(img, 0, 0, width, height)
					resolve(canvas.toDataURL("image/jpeg", 0.85))
				} catch {
					resolve(original)
				}
			}
			img.src = original
		}
		reader.readAsDataURL(file)
	})
}

async function onPickFile(kind, event) {
	const file = event?.target?.files?.[0]
	if (event?.target) event.target.value = ""
	if (!file) return
	if (!isAllowedProofFile(file)) {
		error.value = __("Format gambar harus JPG, PNG, atau WebP.")
		return
	}
	error.value = ""
	try {
		const dataUrl = await fileToCompressedDataUrl(file)
		if (!/^data:image\/(jpeg|jpg|png|webp);base64,/i.test(dataUrl)) {
			error.value = __("Format gambar tidak dapat dibaca browser ini. Simpan atau screenshot sebagai JPG/PNG lalu coba lagi.")
			return
		}
		if (kind === "kesehatan") kesehatanPhoto.value = dataUrl
		else ktPhoto.value = dataUrl
	} catch (err) {
		error.value = extractError(err)
	}
}

function startReupload() {
	stopPolling()
	error.value = ""
	kesehatanPhoto.value = ""
	ktPhoto.value = ""
	reuploading.value = true
}

function cancelReupload() {
	error.value = ""
	kesehatanPhoto.value = ""
	ktPhoto.value = ""
	reuploading.value = false
	schedulePolling()
}

async function load() {
	stopPolling()
	loading.value = true
	loadError.value = ""
	try {
		status.value = await statusResource.fetch()
		reuploading.value = false
		pollAttempts = 0
		schedulePolling()
	} catch (err) {
		loadError.value = extractError(err)
	} finally {
		loading.value = false
	}
}

async function send() {
	if (!ready.value) return
	sending.value = true
	error.value = ""
	try {
		const res = await submitResource.submit({
			kesehatan_photo: kesehatanPhoto.value,
			kt_photo: ktPhoto.value,
		})
		const queued = res?.ocr_status === "Menunggu"
		const approved = res?.review_status === "Disetujui"
		toast({
			title: queued
				? __("Bukti Terkirim")
				: approved
					? __("Disetujui Otomatis")
					: __("Terkirim — Perlu Cek HRD"),
			text: queued
				? __("Sedang diverifikasi otomatis. Status akan diperbarui beberapa detik lagi.")
				: approved
					? __("Nama dan nominal kedua bukti BPJS cocok.")
					: __("Bukti tersimpan dan menunggu verifikasi HRD."),
			icon: queued ? "clock" : approved ? "check-circle" : "alert-circle",
			position: "bottom-center",
			iconClasses: queued ? "text-blue-600" : approved ? "text-green-600" : "text-amber-600",
		})
		kesehatanPhoto.value = ""
		ktPhoto.value = ""
		reuploading.value = false
		await load()
	} catch (err) {
		error.value = extractError(err)
	} finally {
		sending.value = false
	}
}

function onKeydown(event) {
	if (event.key === "Escape" && zoom.value) {
		zoom.value = null
	}
}

onMounted(() => {
	window.addEventListener("keydown", onKeydown)
	load()
})

onBeforeUnmount(() => {
	stopPolling()
	window.removeEventListener("keydown", onKeydown)
})
</script>
