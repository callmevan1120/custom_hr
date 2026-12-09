const PERMISSION_DENIED = 1
const POSITION_UNAVAILABLE = 2
const TIMEOUT = 3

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
