const ENDPOINT = "/api/method/custom_hr.api.user_activity.log_client_event"
const DEDUPE_WINDOW_MS = 5000
const recentKeys = new Map()

function detectClientSource() {
	try {
		if (typeof window !== "undefined" && window.Capacitor?.isNativePlatform?.()) return "Android"
	} catch {
		return "Mobile PWA"
	}
	return "Mobile PWA"
}

function shouldSend(key) {
	const now = Date.now()
	const prev = recentKeys.get(key)
	if (prev && now - prev < DEDUPE_WINDOW_MS) return false
	recentKeys.set(key, now)
	if (recentKeys.size > 50) {
		for (const [k, ts] of recentKeys.entries()) {
			if (now - ts > DEDUPE_WINDOW_MS) recentKeys.delete(k)
		}
	}
	return true
}

function getCsrfToken() {
	if (typeof window !== "undefined" && window.csrf_token && window.csrf_token !== "{{ csrf_token }}") {
		return window.csrf_token
	}
	return ""
}

// Fire-and-forget telemetry to record client-side failures before they reach server endpoints.
export function logClientEvent({
	action,
	category = "Client Error",
	level = "Warning",
	summary = "",
	error_type = "",
	error_message = "",
	reference_doctype = "",
	reference_name = "",
	request_id = "",
	metadata = null,
} = {}) {
	try {
		if (typeof window === "undefined" || typeof window.fetch !== "function") return
		if (typeof navigator !== "undefined" && navigator.onLine === false) return
		const cleanAction = String(action || "client.event").slice(0, 140)
		const cleanSummary = String(summary || error_message || cleanAction).slice(0, 300)
		const dedupeKey = `${cleanAction}|${cleanSummary}`
		if (!shouldSend(dedupeKey)) return

		const source = detectClientSource()
		const headers = {
			"Content-Type": "application/json",
			Accept: "application/json",
			"X-Custom-HR-Source": source,
		}
		const csrf = getCsrfToken()
		if (csrf) headers["X-Frappe-CSRF-Token"] = csrf

		const payload = {
			action: cleanAction,
			category,
			level,
			summary: cleanSummary,
			error_type: String(error_type || "").slice(0, 140),
			error_message: String(error_message || "").slice(0, 2000),
			reference_doctype: String(reference_doctype || "").slice(0, 140),
			reference_name: String(reference_name || "").slice(0, 140),
			request_id: String(request_id || "").slice(0, 140),
			source,
			metadata: JSON.stringify({
				route: window.location?.pathname || "",
				online: typeof navigator !== "undefined" ? navigator.onLine !== false : true,
				...(metadata && typeof metadata === "object" ? metadata : {}),
			}),
		}

		window
			.fetch(ENDPOINT, {
				method: "POST",
				credentials: "same-origin",
				keepalive: true,
				headers,
				body: JSON.stringify(payload),
			})
			.catch(() => {})
	} catch {
		// Telemetry must never disrupt the user flow.
	}
}

export function installGlobalErrorLogging(app) {
	if (typeof window === "undefined") return
	if (app?.config) {
		const previous = app.config.errorHandler
		app.config.errorHandler = (err, instance, info) => {
			logClientEvent({
				action: "client.vue_error",
				category: "Client Error",
				level: "Error",
				summary: err?.message || "Unhandled Vue error",
				error_type: err?.name || "VueError",
				error_message: err?.stack || String(err || ""),
				metadata: { info: String(info || "") },
			})
			if (typeof previous === "function") previous(err, instance, info)
			else console.error(err)
		}
	}

	window.addEventListener("error", (event) => {
		const err = event?.error
		logClientEvent({
			action: "client.window_error",
			category: "Client Error",
			level: "Error",
			summary: event?.message || err?.message || "Unhandled script error",
			error_type: err?.name || "WindowError",
			error_message: err?.stack || event?.message || "",
			metadata: { filename: event?.filename || "", lineno: event?.lineno || 0 },
		})
	})

	window.addEventListener("unhandledrejection", (event) => {
		const reason = event?.reason
		logClientEvent({
			action: "client.unhandled_rejection",
			category: "Client Error",
			level: "Error",
			summary: reason?.message || String(reason || "Unhandled promise rejection"),
			error_type: reason?.name || "UnhandledRejection",
			error_message: reason?.stack || String(reason || ""),
		})
	})
}
