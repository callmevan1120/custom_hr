<template>
	<div class="flex flex-col bg-white rounded w-full py-6 px-4 border-none">
		<h2 class="text-lg font-bold text-gray-900">{{ __("Hey, {0} 👋", [employee?.data?.first_name]) }}</h2>
		<template v-if="settings.data?.allow_employee_checkin_from_mobile_app && sameEmployee">
			<div class="font-medium text-sm text-gray-500 mt-1.5">
				<template v-if="lastLog">
					<span>{{ __("Last {0} was at {1}", [__(lastLog.log_type === 'IN' ? 'check-in' : 'check-out'), formatSiteDateTime(lastLog.time)]) }}</span>
					<span class="whitespace-pre"> &middot; </span>
				</template>
				<router-link :to="{ name: 'EmployeeCheckinListView' }" class="underline">{{ __("View List") }}</router-link>
			</div>
			<div v-if="context" class="mt-3 text-sm text-gray-700 space-y-1" aria-live="polite">
				<div v-if="context.outlet">{{ context.outlet }}</div>
				<div v-if="displayShift">{{ shiftLabel(displayShift) }}</div>
			</div>
			<div v-if="choices.length" class="mt-3">
				<label for="shift-choice" class="block text-xs text-gray-600 mb-1">{{ __("Choose your shift") }}</label>
				<select id="shift-choice" v-model="chosenShift" class="w-full rounded border border-gray-300 px-2 py-2 text-sm" :disabled="submission.busy">
					<option value="" disabled>{{ __("Select shift") }}</option>
					<option v-for="choice in choices" :key="choice.shift" :value="choice.shift">{{ shiftChoiceLabel(choice) }}</option>
				</select>
			</div>
			<div v-if="submission.pending?.uncertain && !submission.busy" class="mt-3 text-sm text-orange-700" role="status">
				<p>
					{{ __("The previous request is not confirmed. Check its status or retry the same action; do not start a new session.") }}
					<span v-if="submission.pending.work_date" class="block">{{ __("Original attempt work date") }}: {{ submission.pending.work_date }}</span>
				</p>
				<button type="button" class="mt-1 underline text-xs font-medium text-orange-800" :disabled="syncing" @click="discardUncertain">
					{{ __("Cancel pending attempt") }}
				</button>
			</div>
			<p v-if="contextWarning" class="mt-3 text-sm text-orange-700" role="status">{{ contextWarning }}</p>
			<p v-if="submitError" class="mt-2 text-sm text-red-600" role="alert">{{ submitError }}</p>
			<Button class="mt-4 mb-1 py-5 text-base" :theme="action === 'OUT' ? 'red' : 'green'" variant="solid" :loading="opening || submission.busy" :disabled="!canOpen" @click="openCheckin">
				<template #prefix><FeatherIcon :name="action === 'OUT' ? 'arrow-left-circle' : 'arrow-right-circle'" class="w-4" /></template>
				{{ actionLabel }}
			</Button>
		</template>
	</div>

	<ion-modal :is-open="modalOpen && sameEmployee && settings.data?.allow_employee_checkin_from_mobile_app" :initial-breakpoint="1" :breakpoints="[0, 1]" :can-dismiss="!submission.busy || !sameEmployee" @didDismiss="closeModal">
		<div v-if="modalOpen && sameEmployee && settings.data?.allow_employee_checkin_from_mobile_app" class="w-full min-h-full flex flex-col items-center gap-4 px-4 pt-6 pb-10 overflow-y-auto">
			<h3 class="font-bold text-xl">{{ actionLabel }}</h3>
			<template v-if="settings.data?.allow_geolocation_tracking">
				<p class="text-sm text-center" :class="locationValid ? 'text-green-700' : 'text-orange-700'" role="status" aria-live="polite">{{ locationStatus }}</p>
				<p v-if="weakGpsHint" class="text-xs text-gray-500 text-center">{{ weakGpsHint }}</p>
				<iframe v-if="gpsAvailable" class="w-full rounded border" height="170" :src="mapUrl" :title="__('Current location')" />
				<Button :disabled="locationChecking || submission.busy" variant="ghost" @click="() => fetchLocation()">{{ __("Retry location") }}</Button>
			</template>
			<p v-if="verifyError" class="text-sm text-red-600 text-center" role="alert">{{ verifyError }}</p>
			<template v-if="useFace">
				<p v-if="!faceStatusChecked" class="text-sm text-gray-600">{{ __("Checking face enrollment...") }}</p>
				<template v-else-if="faceStep === 'status_error'">
					<Button variant="solid" class="w-full py-5" :disabled="faceStatus.loading" @click="checkFaceStatus">{{ __("Try Again") }}</Button>
				</template>
				<template v-else-if="faceStep === 'enroll'">
					<p class="text-sm text-gray-600">{{ __("Enroll your face to start using face attendance.") }}</p>
					<FaceCapture mode="enroll" :samples-required="settings.data?.face_enroll_samples || 3" @captured="handleEnrolled" />
				</template>
				<FaceCapture v-else-if="faceStep === 'capture'" mode="verify" @captured="handleFaceCaptured" />
				<template v-else>
					<img v-if="capturedPhoto" :src="capturedPhoto" class="w-40 h-40 object-contain bg-black rounded-lg" :alt="__('Captured face')" />
					<p v-if="submission.busy" class="text-sm text-gray-600" role="status">{{ __("Submitting...") }}</p>
					<Button v-if="showRetry" variant="solid" class="w-full py-5" @click="submitAttempt">{{ __("Try Again") }}</Button>
					<Button :disabled="submission.busy" variant="ghost" class="w-full" @click="retakeFace">{{ __("Retake Face") }}</Button>
				</template>
			</template>
			<template v-else>
				<p v-if="submission.busy" class="text-sm text-gray-600" role="status">{{ __("Submitting...") }}</p>
				<Button v-if="showRetry" variant="solid" class="w-full py-5" @click="submitAttempt">{{ __("Try Again") }}</Button>
			</template>
			<Button :disabled="submission.busy" variant="ghost" @click="closeModal">{{ __("Close") }}</Button>
		</div>
	</ion-modal>
</template>

<script setup>
import { computed, inject, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue"
import { createListResource, createResource, FeatherIcon, toast } from "frappe-ui"
import { IonModal } from "@ionic/vue"
import FaceCapture from "@/components/FaceCapture.vue"
import { settings } from "@/data/settings"
import { shiftLabel } from "@/data/shiftTimes"
import { CheckinSubmission, formatSiteDateTime, hasCoordinates, shiftChoiceLabel, shiftChoices, validContext } from "@/utils/checkin"
import { requireAndroidAttendanceDevice } from "@/utils/androidDevice"
import { addBreadcrumb, logClientEvent } from "@/utils/activityLogger"
import { AUTO_RETRY_ACCURACY_M, isSupportedGeolocation, startAccurateLocation, warmUpLocation, WEAK_GPS_ACCURACY_M } from "@/utils/gpsCheck"

const employee = inject("$employee")
const socket = inject("$socket")
const __ = inject("$translate")
const employeeName = employee.data.name
let storage
try { storage = window.sessionStorage } catch { storage = null }
const submission = reactive(new CheckinSubmission(employeeName, storage, window.crypto))
const context = ref(null)
const contextError = ref("")
const syncing = ref(false)
const opening = ref(false)
const modalOpen = ref(false)
const latitude = ref(null)
const longitude = ref(null)
const locationAccuracy = ref(null)
const locationStatus = ref("")
const locationValid = ref(false)
const locationChecking = ref(false)
const faceStep = ref("capture")
const faceStatusChecked = ref(false)
const capturedFace = ref(null)
const capturedPhoto = ref(null)
const verifyError = ref("")
const submitError = ref("")
const online = ref(navigator.onLine !== false)
let disposed = false
let locationGeneration = 0
let faceStatusGeneration = 0
let activeLocation = null
let activeWarmUp = null
let lastWarmUpAt = 0
let refreshTimer
let confirming = false
// One automatic submit per verified attempt: a failure must wait for "Try Again", a new GPS
// check or a new face capture instead of looping.
let attempted = false

const requestContext = createResource({ url: "custom_hr.api.checkin.get_checkin_context", method: "GET", onError() {} })
const locationCheck = createResource({ url: "custom_hr.api.checkin.validate_checkin_location", method: "POST", onError() {} })
const requestResult = createResource({ url: "custom_hr.api.checkin.get_checkin_request_result", method: "GET", onError() {} })
const standardCheckin = createResource({ url: "custom_hr.api.checkin.submit_checkin", method: "POST", onError() {} })
const faceCheckin = createResource({ url: "custom_hr.api.face.face_checkin", method: "POST", onError() {} })
const faceStatus = createResource({ url: "custom_hr.api.face.get_face_status", method: "GET", onError() {} })
const enrollFace = createResource({ url: "custom_hr.api.face.enroll_face", method: "POST", onError() {} })
const checkins = createListResource({
	doctype: "Employee Checkin",
	fields: ["name", "log_type", "time", "shift", "outlet_at_checkin", "shift_work_date", "checkout_deadline", "paired_checkin", "attendance_source", "face_verified"],
	filters: { employee: employeeName }, orderBy: "time desc",
})
const lastLog = computed(() => checkins.data?.[0] || null)
const displayShift = computed(() => context.value?.candidate_shift || (context.value?.next_action === "DONE" ? submission.lastResult?.shift || lastLog.value?.shift : null))
const action = computed(() => submission.pending?.log_type || context.value?.next_action)
const chosenShift = ref(submission.pending?.shift || "")
const choices = computed(() => shiftChoices(context.value, action.value))
const choiceMade = computed(() => !choices.value.length || !!chosenShift.value)
watch(choices, (list) => {
	if (list.some((choice) => choice.shift === chosenShift.value)) return
	if (submission.pending?.shift && list.some((choice) => choice.shift === submission.pending.shift)) {
		chosenShift.value = submission.pending.shift
		return
	}
	chosenShift.value = ""
})
const actionLabel = computed(() => submission.pending?.uncertain && !submission.busy ? __("Retry {0}", [submission.pending.log_type]) : action.value === "OUT" ? __("Check Out") : action.value === "DONE" ? __("Attendance Completed") : __("Check In"))
const useFace = computed(() => submission.pending?.channel === "face" || settings.data?.enable_face_checkin || settings.data?.require_face_checkin)
const gpsAvailable = computed(() => hasCoordinates(latitude.value, longitude.value))
const weakGpsHint = computed(() => (
	!locationValid.value && !locationChecking.value && locationAccuracy.value && locationAccuracy.value > WEAK_GPS_ACCURACY_M
		? __("GPS signal is weak (±{0} m). Move near a door/window or enable Google Location Accuracy, then tap Retry location.", [locationAccuracy.value])
		: ""
))
const mapUrl = computed(() => `https://maps.google.com/maps?q=${latitude.value},${longitude.value}&hl=en&z=15&output=embed`)
const sameEmployee = computed(() => employee.data?.name === employeeName)
const canOpen = computed(() => sameEmployee.value && online.value && !syncing.value && !opening.value && !submission.busy && choiceMade.value && (submission.pending?.uncertain || (context.value?.allowed && ["IN", "OUT"].includes(context.value.next_action))))
const contextWarning = computed(() => {
	if (contextError.value) return contextError.value
	const c = context.value
	if (!c || c.allowed || !c.message) return ""
	if ((c.next_action === "DONE" && c.reason === "session_complete_or_expired") || (c.next_action === "OUT" && c.reason === "checkout_not_open")) return ""
	return c.message
})
const canSubmit = computed(() => settings.data?.allow_employee_checkin_from_mobile_app && sameEmployee.value && online.value && !syncing.value && !!submission.pending && choiceMade.value && (submission.pending.uncertain || (context.value?.allowed && context.value.next_action === submission.pending.log_type)) && (!settings.data?.allow_geolocation_tracking || (gpsAvailable.value && locationValid.value && !locationChecking.value)) && (!useFace.value || !!capturedFace.value))

const showRetry = computed(() => !submission.busy && !!(verifyError.value || submitError.value) && canSubmit.value)

watch(() => modalOpen.value && canSubmit.value, (ready) => {
	if (!ready || attempted) return
	attempted = true
	submitAttempt()
})

function message(error) {
	return error?.messages?.filter(Boolean).join("\n") || error?.message || __("Unable to confirm attendance. Refresh the status and retry.")
}

function saved(result) {
	submitError.value = ""
	toast({ title: __("Success"), text: __("{0} saved. Shift: {1}", [result.log_type, shiftLabel(result.shift) || "—"]), icon: "check-circle", position: "bottom-center", iconClasses: "text-green-500" })
	closeModal()
}

async function syncState(trigger = "auto") {
	if (disposed || !sameEmployee.value || syncing.value || submission.busy) return false
	syncing.value = true
	let stage = "recover"
	try {
		const recovered = await submission.recover((request_id) => requestResult.fetch({ request_id }))
		if (disposed || !sameEmployee.value) return false
		if (recovered) saved(recovered)
		stage = "context_and_settings"
		const [, data] = await Promise.all([settings.reload(), requestContext.fetch()])
		if (disposed || !sameEmployee.value) return false
		if (!validContext(data, employeeName)) throw new Error(__("Invalid check-in context. Refresh the page."))
		context.value = data
		submission.discardIfStale(data)
		contextError.value = ""
		stage = "checkins_reload"
		await checkins.reload()
		if (trigger === "mount" || trigger === "visible") maybeWarmUpLocation()
		return true
	} catch (error) {
		if (!disposed) {
			context.value = null // Never keep an old action enabled after a failed refresh.
			contextError.value = message(error)
			addBreadcrumb("checkin_sync_err", `${stage}/${trigger}: ${contextError.value}`)
			logClientEvent({
				action: "client.checkin_context_failed",
				category: "Attendance",
				level: "Error",
				summary: `[${stage}/${trigger}] ${contextError.value}`,
				error_type: error?.exc_type || error?.name || "ContextError",
				error_message: error?.stack || contextError.value,
				reference_doctype: "Employee",
				reference_name: employeeName,
				request_path: error?.url || "",
				http_status: error?.status || 0,
				duration_ms: error?.durationMs || 0,
				metadata: {
					stage,
					trigger,
					failed_url: error?.url || "",
					failed_method: error?.method || "",
					content_type: error?.contentType || "",
					body_preview: error?.bodyPreview || "",
				},
			})
		}
		return false
	} finally {
		syncing.value = false
	}
}

async function checkFaceStatus() {
	if (!useFace.value || !modalOpen.value || disposed) return
	const generation = ++faceStatusGeneration
	faceStatusChecked.value = false
	verifyError.value = ""
	try {
		const status = await faceStatus.fetch()
		if (!modalOpen.value || disposed || generation !== faceStatusGeneration) return
		faceStep.value = status?.enrolled ? "capture" : "enroll"
		faceStatusChecked.value = true
	} catch (error) {
		if (!modalOpen.value || disposed || generation !== faceStatusGeneration) return
		faceStep.value = "status_error"
		verifyError.value = message(error)
		faceStatusChecked.value = true
	}
}

async function openCheckin() {
	if (!canOpen.value) return
	opening.value = true
	addBreadcrumb("checkin", `open:${action.value || "IN"}`)
	try {
		await requireAndroidAttendanceDevice()
		if (disposed || !sameEmployee.value) return
		const wasUncertain = !!submission.pending?.uncertain
		if (!(await syncState("open_checkin")) && !submission.pending?.uncertain) return
		if (!sameEmployee.value || disposed || (wasUncertain && !submission.pending)) return
		if (!submission.pending?.uncertain && !context.value?.allowed) return
		submission.begin(context.value?.next_action, useFace.value ? "face" : "standard", { checkin: context.value?.paired_checkin, workDate: context.value?.shift_work_date, shift: chosenShift.value || null })
		submitError.value = ""
		verifyError.value = ""
		retakeFace()
		attempted = false
		modalOpen.value = true
		latitude.value = longitude.value = null
		// Do not request GPS permission when the server setting is disabled.
		if (settings.data?.allow_geolocation_tracking) fetchLocation()
		faceStatusChecked.value = !useFace.value
		if (useFace.value) await checkFaceStatus()
	} catch (error) {
		contextError.value = message(error)
		logClientEvent({
			action: "client.checkin_open_blocked",
			category: "Attendance",
			level: "Warning",
			summary: contextError.value,
			error_type: error?.code || error?.name || "CheckinBlocked",
			error_message: contextError.value,
			reference_doctype: "Employee",
			reference_name: employeeName,
		})
	}
	finally { opening.value = false }
}

function cancelWarmUp() {
	if (!activeWarmUp) return
	const handle = activeWarmUp
	activeWarmUp = null
	handle.cancel()
}

function maybeWarmUpLocation() {
	if (disposed || modalOpen.value || !sameEmployee.value || !settings.data?.allow_geolocation_tracking) return
	if (document.visibilityState !== "visible") return
	const nowMs = Date.now()
	if (nowMs - lastWarmUpAt < 60000) return
	lastWarmUpAt = nowMs
	cancelWarmUp()
	activeWarmUp = warmUpLocation({ nav: navigator, host: window })
}

function cancelActiveLocation() {
	cancelWarmUp()
	if (!activeLocation) return
	const handle = activeLocation
	activeLocation = null
	handle.cancel()
}

async function fetchLocation(retryCount = 0) {
	if (submission.busy || !modalOpen.value || !sameEmployee.value) return
	cancelActiveLocation()
	attempted = false
	const generation = ++locationGeneration
	latitude.value = longitude.value = null
	locationAccuracy.value = null
	locationValid.value = false
	locationChecking.value = false
	if (!isSupportedGeolocation(navigator, window)) {
		locationStatus.value = __("Geolocation is not supported by your current browser")
		logClientEvent({
			action: "client.gps_unsupported",
			category: "Location",
			level: "Warning",
			summary: locationStatus.value,
			error_type: "GeolocationUnsupported",
			reference_doctype: "Employee",
			reference_name: employeeName,
		})
		return
	}
	if (retryCount === 0) locationStatus.value = __("Locating...")
	const handle = startAccurateLocation({
		nav: navigator,
		host: window,
		onProgress(best) {
			if (disposed || !sameEmployee.value || !modalOpen.value || generation !== locationGeneration) return
			if (best.accuracy !== null) {
				locationStatus.value = __("Refining GPS (±{0} m)...", [Math.round(best.accuracy)])
			}
		},
	})
	activeLocation = handle
	let fix
	try {
		fix = await handle.promise
	} catch (geoErr) {
		if (activeLocation === handle) activeLocation = null
		if (!disposed && modalOpen.value && generation === locationGeneration) {
			locationStatus.value = __("Unable to retrieve your location. Enable location permission and retry.")
			logClientEvent({
				action: "client.gps_error",
				category: "Location",
				level: "Warning",
				summary: locationStatus.value,
				error_type: `GeolocationError_${geoErr?.code || "unknown"}`,
				error_message: geoErr?.message || locationStatus.value,
				reference_doctype: "Employee",
				reference_name: employeeName,
				request_id: submission.pending?.request_id || "",
				metadata: { code: geoErr?.code ?? null },
			})
		}
		return
	}
	if (activeLocation === handle) activeLocation = null
	if (!fix || disposed || !sameEmployee.value || !modalOpen.value || generation !== locationGeneration) return

	latitude.value = fix.coords.latitude
	longitude.value = fix.coords.longitude
	const accuracyMeters = fix.accuracy !== null ? Math.round(fix.accuracy) : null
	locationAccuracy.value = accuracyMeters
	locationStatus.value = accuracyMeters !== null
		? __("Checking location (±{0} m)...", [accuracyMeters])
		: __("Checking location...")
	locationChecking.value = true
	let autoRetrying = false
	try {
		const result = await locationCheck.submit({ latitude: latitude.value, longitude: longitude.value, log_type: submission.pending?.log_type, expected_checkin: submission.pending?.expected_checkin })
		if (disposed || !sameEmployee.value || !modalOpen.value || generation !== locationGeneration) return
		locationValid.value = result?.valid === true
		locationStatus.value = locationValid.value
			? (accuracyMeters !== null ? __("Location verified (±{0} m)", [accuracyMeters]) : __("Location verified"))
			: __("Unable to verify location. Please retry.")
	} catch (error) {
		if (!disposed && sameEmployee.value && modalOpen.value && generation === locationGeneration) {
			if (error?.exc_type === "CheckinRadiusExceededError" && accuracyMeters !== null && accuracyMeters > AUTO_RETRY_ACCURACY_M && retryCount < 1) {
				autoRetrying = true
				locationChecking.value = false
				locationStatus.value = __("GPS signal is weak (±{0} m), retrying automatically...", [accuracyMeters])
				fetchLocation(retryCount + 1)
				return
			}
			locationStatus.value = message(error)
			logClientEvent({
				action: "client.location_verify_failed",
				category: "Location",
				level: "Warning",
				summary: locationStatus.value,
				error_type: error?.exc_type || error?.name || "LocationVerifyError",
				error_message: locationStatus.value,
				reference_doctype: "Employee",
				reference_name: employeeName,
				request_id: submission.pending?.request_id || "",
				metadata: {
					latitude: latitude.value,
					longitude: longitude.value,
					accuracy: accuracyMeters,
					samples: fix.samples,
					source: fix.source,
					retry_count: retryCount,
				},
			})
		}
	} finally {
		if (!autoRetrying && generation === locationGeneration) locationChecking.value = false
	}
}

function retakeFace() {
	if (submission.busy) return
	attempted = false
	faceStep.value = "capture"
	capturedFace.value = capturedPhoto.value = null
	verifyError.value = ""
}

function handleFaceCaptured({ faces, photo }) {
	if (!modalOpen.value || !sameEmployee.value || submission.busy) return
	capturedFace.value = faces?.[0] || null
	capturedPhoto.value = photo
	faceStep.value = "confirm"
	verifyError.value = ""
}

async function handleEnrolled({ faces, photo }) {
	if (enrollFace.loading || submission.busy || !modalOpen.value || !sameEmployee.value) return
	try {
		await enrollFace.submit({ employee: employeeName, faces: JSON.stringify(faces), photo })
		if (modalOpen.value && !disposed) retakeFace()
	} catch (error) { verifyError.value = message(error) }
	finally { enrollFace.reset() }
}

async function discardUncertain() {
	if (submission.busy || syncing.value || !submission.pending?.uncertain) return
	const ok = await syncState("discard_uncertain")
	if (ok && submission.pending?.uncertain && !submission.busy) {
		submission.clear()
		submitError.value = ""
		verifyError.value = ""
		await syncState("after_discard")
	}
}

async function submitAttempt() {
	if (!canSubmit.value || submission.busy || !modalOpen.value || confirming) return
	confirming = true
	verifyError.value = ""
	let rejectedLocation = false
	let rejectedFace = false
	try {
		await requireAndroidAttendanceDevice()
		// Native checks are asynchronous: the modal/account may have changed.
		if (disposed || !sameEmployee.value || !modalOpen.value || !canSubmit.value) return
		const payload = { latitude: latitude.value, longitude: longitude.value }
		if (choices.value.length || submission.pending?.shift) payload.shift = chosenShift.value || submission.pending?.shift
		if (useFace.value) {
			payload.face = capturedFace.value
			payload.photo = capturedPhoto.value
		}
		const result = await submission.submit((params) => (useFace.value ? faceCheckin : standardCheckin).submit(params), payload)
		if (!disposed && result) saved(result)
	} catch (error) {
		const errText = message(error)
		rejectedLocation = error?.exc_type === "CheckinRadiusExceededError"
		rejectedFace = useFace.value && (
			error?.exc_type === "FaceVerificationError"
			|| /face verification failed|verifikasi wajah gagal/i.test(errText)
		)
		if (rejectedLocation) {
			// Keep the native server message verbatim inside the location section.
			locationValid.value = false
			locationStatus.value = errText
			submitError.value = ""
		} else if (rejectedFace) {
			// Keep the modal open so the employee can tap Retake Face without redoing GPS.
			capturedFace.value = null
			verifyError.value = errText
			submitError.value = ""
			logClientEvent({
				action: "client.checkin_submit_failed",
				category: "Face",
				level: "Warning",
				summary: errText,
				error_type: error?.exc_type || error?.name || "FaceVerificationError",
				error_message: errText,
				reference_doctype: "Employee Checkin",
				reference_name: submission.pending?.expected_checkin || "",
				request_id: submission.pending?.request_id || "",
				metadata: { log_type: submission.pending?.log_type || "", use_face: true },
			})
		} else {
			verifyError.value = errText
			submitError.value = errText
			logClientEvent({
				action: "client.checkin_submit_failed",
				category: useFace.value ? "Face" : "Attendance",
				level: "Error",
				summary: submitError.value,
				error_type: error?.exc_type || error?.name || "CheckinSubmitError",
				error_message: submitError.value,
				reference_doctype: "Employee Checkin",
				reference_name: submission.pending?.expected_checkin || "",
				request_id: submission.pending?.request_id || "",
				metadata: { log_type: submission.pending?.log_type || "", use_face: Boolean(useFace.value) },
			})
			if (!submission.pending) closeModal()
		}
	} finally {
		confirming = false
		faceCheckin.reset()
		standardCheckin.reset()
		if (!disposed) await syncState("after_submit")
		if ((rejectedLocation || rejectedFace) && !disposed && sameEmployee.value && modalOpen.value && !submission.pending && context.value?.allowed) {
			// A definitive rejection cleared the UUID. Prepare an unsent retry;
			// another GPS check or face retake is still required.
			submission.begin(context.value.next_action, useFace.value ? "face" : "standard", { checkin: context.value.paired_checkin, workDate: context.value.shift_work_date, shift: chosenShift.value || null })
		}
	}
}

function closeModal() {
	if (submission.busy) return
	cancelActiveLocation()
	attempted = false
	modalOpen.value = false
	locationGeneration++
	faceStatusGeneration++
	locationValid.value = false
	locationChecking.value = false
	locationAccuracy.value = null
	latitude.value = longitude.value = null
	retakeFace()
	faceCheckin.reset()
	standardCheckin.reset()
	if (!enrollFace.loading) enrollFace.reset()
	submission.cancelUnsent()
}

function onListUpdate(data) { if (data.doctype === "Employee Checkin") syncState("socket_update") }
function onOnline() { online.value = true; syncState("online") }
function onOffline() { online.value = false }
function onVisible() { if (document.visibilityState === "visible") syncState("visible") }
function onPoll() { if (document.visibilityState === "visible") syncState("poll_30s") }

onMounted(() => {
	socket?.emit("doctype_subscribe", "Employee Checkin")
	socket?.on("list_update", onListUpdate)
	socket?.on("connect", onOnline)
	window.addEventListener("online", onOnline)
	window.addEventListener("offline", onOffline)
	window.addEventListener("focus", onVisible)
	document.addEventListener("visibilitychange", onVisible)
	refreshTimer = window.setInterval(onPoll, 30000)
	syncState("mount")
})

onBeforeUnmount(() => {
	disposed = true
	cancelActiveLocation()
	locationGeneration++
	faceStatusGeneration++
	socket?.emit("doctype_unsubscribe", "Employee Checkin")
	socket?.off("list_update", onListUpdate)
	socket?.off("connect", onOnline)
	window.removeEventListener("online", onOnline)
	window.removeEventListener("offline", onOffline)
	window.removeEventListener("focus", onVisible)
	document.removeEventListener("visibilitychange", onVisible)
	window.clearInterval(refreshTimer)
	capturedFace.value = capturedPhoto.value = null
	submission.cancelUnsent()
})
</script>
