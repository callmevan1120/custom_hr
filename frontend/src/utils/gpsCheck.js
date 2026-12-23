const PERMISSION_DENIED = 1
const POSITION_UNAVAILABLE = 2
const TIMEOUT = 3

export const DEFAULT_TARGET_ACCURACY_M = 25
export const DEFAULT_SETTLE_MS = 4500
export const DEFAULT_COARSE_SETTLE_MS = 9000
export const DEFAULT_GPS_TIMEOUT_MS = 15000
export const DEFAULT_STALE_FIX_MS = 30000
export const WEAK_GPS_ACCURACY_M = 50
export const AUTO_RETRY_ACCURACY_M = 40
export const DEFAULT_WARMUP_MS = 3000

const DEFAULT_OPTIONS = {
	enableHighAccuracy: true,
	timeout: 10000,
	maximumAge: 30000,
}

export const GPS_REASON_MESSAGES = {
	unsupported: "Your device or browser does not support GPS location access.",
	permission_denied:
		"Location permission is denied. Please allow location access for this app in your browser or device settings.",
	position_unavailable:
		"GPS is turned off or your location cannot be detected. Please enable Location (GPS) on your device and try again.",
	timeout:
		"Unable to get a GPS signal in time. Make sure GPS is turned on and try again in an area with better signal.",
	unknown: "GPS location cannot be accessed. Please enable GPS and allow location permission.",
}

export function gpsReasonFromError(error) {
	if (!error) return "unknown"
	if (error.code === PERMISSION_DENIED) return "permission_denied"
	if (error.code === POSITION_UNAVAILABLE) return "position_unavailable"
	if (error.code === TIMEOUT) return "timeout"
	return "unknown"
}

export function isSupportedGeolocation(nav = globalThis.navigator, host = globalThis.window) {
	const capGeo = host?.Capacitor?.isNativePlatform?.() ? host.Capacitor?.Plugins?.Geolocation : null
	if (capGeo && (typeof capGeo.watchPosition === "function" || typeof capGeo.getCurrentPosition === "function")) {
		return true
	}
	return Boolean(
		nav?.geolocation &&
			(typeof nav.geolocation.watchPosition === "function" || typeof nav.geolocation.getCurrentPosition === "function"),
	)
}

function validAccuracy(coords) {
	const raw = coords?.accuracy
	return Number.isFinite(raw) && raw > 0 ? raw : null
}

/**
 * Multi-sample GPS acquisition for mobile PWA and Capacitor Android.
 *
 * Uses watchPosition (native Capacitor Geolocation when available, else browser Geolocation)
 * to avoid locking onto the first coarse cell-tower/cached fix:
 * - Ignores stale cached fixes older than staleMs before the request started.
 * - Resolves immediately once accuracy <= targetAccuracy (or when accuracy is not reported).
 * - Otherwise refines up to settleMs after the first fresh fix and returns the sharpest sample.
 * - Falls back cleanly to single-shot getCurrentPosition when watchPosition is unavailable.
 */
export function startAccurateLocation({
	nav = globalThis.navigator,
	host = typeof window !== "undefined" ? window : globalThis,
	targetAccuracy = DEFAULT_TARGET_ACCURACY_M,
	coarseAccuracy = WEAK_GPS_ACCURACY_M,
	settleMs = DEFAULT_SETTLE_MS,
	coarseSettleMs = DEFAULT_COARSE_SETTLE_MS,
	timeoutMs = DEFAULT_GPS_TIMEOUT_MS,
	staleMs = DEFAULT_STALE_FIX_MS,
	now = () => Date.now(),
	onProgress = null,
} = {}) {
	const capGeo = host?.Capacitor?.isNativePlatform?.() ? host.Capacitor?.Plugins?.Geolocation : null
	const useCapacitor = Boolean(capGeo && typeof capGeo.watchPosition === "function")
	const geo = nav?.geolocation
	const useBrowserWatch = !useCapacitor && Boolean(geo && typeof geo.watchPosition === "function")
	const useBrowserSingle = !useCapacitor && !useBrowserWatch && Boolean(geo && typeof geo.getCurrentPosition === "function")
	const useCapSingle = !useCapacitor && !useBrowserWatch && !useBrowserSingle && Boolean(capGeo && typeof capGeo.getCurrentPosition === "function")

	if (!useCapacitor && !useBrowserWatch && !useBrowserSingle && !useCapSingle) {
		return {
			cancel() {},
			promise: Promise.reject(Object.assign(new Error("Geolocation unsupported"), { code: 0, unsupported: true })),
		}
	}

	const schedule = (fn, ms) => (typeof setTimeout === "function" ? setTimeout(fn, ms) : host?.setTimeout?.(fn, ms))
	const unschedule = (id) => {
		if (id == null) return
		if (typeof clearTimeout === "function") clearTimeout(id)
		else host?.clearTimeout?.(id)
	}

	const source = useCapacitor || useCapSingle ? "capacitor" : "browser"
	const startedAt = now()
	let settled = false
	let browserWatchId = null
	let capWatchId = null
	let capWatchCancelled = false
	let settleTimer = null
	let timeoutTimer = null
	let firstFixAt = null
	let extended = false
	let best = null
	let samples = 0
	let resolvePromise
	let rejectPromise

	const cleanup = () => {
		unschedule(settleTimer)
		unschedule(timeoutTimer)
		settleTimer = null
		timeoutTimer = null
		if (browserWatchId !== null && typeof geo?.clearWatch === "function") {
			try {
				geo.clearWatch(browserWatchId)
			} catch {}
			browserWatchId = null
		}
		capWatchCancelled = true
		if (capWatchId !== null && typeof capGeo?.clearWatch === "function") {
			const id = capWatchId
			capWatchId = null
			try {
				Promise.resolve(capGeo.clearWatch({ id })).catch(() => {})
			} catch {}
		}
	}

	const finish = (value) => {
		if (settled) return
		settled = true
		cleanup()
		resolvePromise(value)
	}

	const fail = (err) => {
		if (settled) return
		settled = true
		cleanup()
		rejectPromise(err)
	}

	const handleSample = (position) => {
		if (settled || !position?.coords) return
		const ts = position.timestamp
		// Ignore stale cached fixes from before the user opened check-in (common on Android Chrome).
		if (Number.isFinite(ts) && ts > 0 && startedAt - ts > staleMs) return

		samples += 1
		const acc = validAccuracy(position.coords)
		const candidate = {
			coords: position.coords,
			accuracy: acc,
			timestamp: ts || now(),
			samples,
			source,
		}

		const isBetter = !best || (acc !== null && (best.accuracy === null || acc < best.accuracy))
		if (isBetter) {
			best = candidate
		} else {
			best = { ...best, samples }
		}

		if (acc === null || acc <= targetAccuracy) {
			finish(best)
			return
		}

		// If we already extended past settleMs for an indoor coarse fix, lock as soon as it sharpens.
		if (extended && best.accuracy !== null && best.accuracy <= coarseAccuracy) {
			finish(best)
			return
		}

		onProgress?.(best)
		if (firstFixAt === null) firstFixAt = now()
		if (settleTimer === null) {
			settleTimer = schedule(() => {
				settleTimer = null
				if (settled) return
				const stillCoarse = best && best.accuracy !== null && best.accuracy > coarseAccuracy
				const remaining = coarseSettleMs - (now() - firstFixAt)
				if (stillCoarse && remaining > 0) {
					extended = true
					settleTimer = schedule(() => finish(best), remaining)
					return
				}
				finish(best)
			}, settleMs)
		}
	}

	const handleError = (error) => {
		if (settled) return
		if (error?.code === PERMISSION_DENIED) {
			fail(error)
			return
		}
		// Keep the sharpest reading already collected instead of throwing on a transient GPS drop.
		if (best) {
			finish(best)
			return
		}
		fail(error)
	}

	const promise = new Promise((resolve, reject) => {
		resolvePromise = resolve
		rejectPromise = reject

		const geoOptions = { enableHighAccuracy: true, maximumAge: 0, timeout: timeoutMs }

		if (useCapacitor) {
			timeoutTimer = schedule(() => {
				if (best) finish(best)
				else fail(Object.assign(new Error("GPS timeout"), { code: TIMEOUT }))
			}, timeoutMs)
			try {
				Promise.resolve(
					capGeo.watchPosition(geoOptions, (pos, err) => {
						if (err) handleError(err)
						else if (pos) handleSample(pos)
					}),
				)
					.then((id) => {
						if (capWatchCancelled || settled) {
							if (id != null && typeof capGeo.clearWatch === "function") {
								Promise.resolve(capGeo.clearWatch({ id })).catch(() => {})
							}
						} else {
							capWatchId = id
						}
					})
					.catch(handleError)
			} catch (err) {
				handleError(err)
			}
			return
		}

		if (useBrowserWatch) {
			timeoutTimer = schedule(() => {
				if (best) finish(best)
				else fail(Object.assign(new Error("GPS timeout"), { code: TIMEOUT }))
			}, timeoutMs)
			try {
				const watchId = geo.watchPosition(handleSample, handleError, geoOptions)
				if (settled) {
					if (watchId != null && typeof geo.clearWatch === "function") {
						try {
							geo.clearWatch(watchId)
						} catch {}
					}
				} else {
					browserWatchId = watchId
				}
			} catch (err) {
				handleError(err)
			}
			return
		}

		if (useCapSingle) {
			Promise.resolve(capGeo.getCurrentPosition(geoOptions))
				.then((pos) => finish({ coords: pos.coords, accuracy: validAccuracy(pos.coords), timestamp: pos.timestamp || now(), samples: 1, source }))
				.catch(handleError)
			return
		}

		try {
			geo.getCurrentPosition(
				(pos) => finish({ coords: pos.coords, accuracy: validAccuracy(pos.coords), timestamp: pos.timestamp || now(), samples: 1, source }),
				handleError,
				geoOptions,
			)
		} catch (err) {
			handleError(err)
		}
	})

	return {
		promise,
		cancel() {
			finish(null)
		},
	}
}

/**
 * Passive short GPS warm-up when geolocation permission is already granted.
 * Never prompts for permission; stops after durationMs or as soon as target accuracy locks.
 */
export function warmUpLocation({
	nav = globalThis.navigator,
	host = typeof window !== "undefined" ? window : globalThis,
	durationMs = DEFAULT_WARMUP_MS,
} = {}) {
	let cancelled = false
	let inner = null

	const run = async () => {
		const capGeo = host?.Capacitor?.isNativePlatform?.() ? host.Capacitor?.Plugins?.Geolocation : null
		const hasWatch = Boolean(
			(capGeo && typeof capGeo.watchPosition === "function") ||
				(nav?.geolocation && typeof nav.geolocation.watchPosition === "function"),
		)
		if (!hasWatch) return
		const state = await queryGpsPermissionState(nav)
		if (cancelled || state !== "granted") return
		inner = startAccurateLocation({
			nav,
			host,
			targetAccuracy: DEFAULT_TARGET_ACCURACY_M,
			settleMs: durationMs,
			coarseSettleMs: durationMs,
			timeoutMs: durationMs,
		})
		try {
			await inner.promise
		} catch {}
		inner = null
	}

	const promise = run()
	return {
		promise,
		cancel() {
			cancelled = true
			if (inner) {
				inner.cancel()
				inner = null
			}
		},
	}
}

export async function queryGpsPermissionState(nav = globalThis.navigator) {
	if (!nav?.permissions?.query) return null
	try {
		const status = await nav.permissions.query({ name: "geolocation" })
		return status?.state || null
	} catch {
		return null
	}
}

export async function checkGpsAvailability(nav = globalThis.navigator, options = {}) {
	if (!nav?.geolocation || typeof nav.geolocation.getCurrentPosition !== "function") {
		return {
			ok: false,
			reason: "unsupported",
			messageKey: GPS_REASON_MESSAGES.unsupported,
		}
	}

	const permissionState = await queryGpsPermissionState(nav)
	if (permissionState === "denied") {
		return {
			ok: false,
			reason: "permission_denied",
			messageKey: GPS_REASON_MESSAGES.permission_denied,
		}
	}

	const mergedOptions = { ...DEFAULT_OPTIONS, ...options }
	return new Promise((resolve) => {
		try {
			nav.geolocation.getCurrentPosition(
				(position) => {
					resolve({
						ok: true,
						coords: position?.coords || null,
					})
				},
				(error) => {
					const reason = gpsReasonFromError(error)
					resolve({
						ok: false,
						reason,
						messageKey: GPS_REASON_MESSAGES[reason] || GPS_REASON_MESSAGES.unknown,
					})
				},
				mergedOptions,
			)
		} catch {
			resolve({
				ok: false,
				reason: "unknown",
				messageKey: GPS_REASON_MESSAGES.unknown,
			})
		}
	})
}
