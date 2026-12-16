const ENDPOINT = "/api/method/custom_hr.api.user_activity.log_client_event"
const DEDUPE_WINDOW_MS = 5000
const MAX_BREADCRUMBS = 10
const MAX_PENDING_QUEUE = 15
const SESSION_ID_KEY = "custom_hr_client_session_id"

const recentKeys = new Map()
const breadcrumbs = []
const pendingQueue = []
let lastVisibleAt = Date.now()
let lastInflightRequest = null
let flushingQueue = false
let globalInstalled = false

function randomId(prefix = "cs") {
	try {
		if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
			return `${prefix}_${crypto.randomUUID().replace(/-/g, "").slice(0, 16)}`
		}
	} catch {
		// fall back to Math.random
	}
	return `${prefix}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 10)}`
}

export function getClientSessionId() {
	try {
		if (typeof window !== "undefined" && window.sessionStorage) {
			let existing = window.sessionStorage.getItem(SESSION_ID_KEY)
			if (!existing) {
				existing = randomId("cs")
				window.sessionStorage.setItem(SESSION_ID_KEY, existing)
			}
			return existing
		}
	} catch {
		// ignore storage restrictions
	}
	if (!getClientSessionId._fallback) {
		getClientSessionId._fallback = randomId("cs")
	}
	return getClientSessionId._fallback
}

export function detectClientSource(win = typeof window !== "undefined" ? window : null) {
	try {
		if (win?.Capacitor?.isNativePlatform?.()) return "Android"
	} catch {
		return "Mobile PWA"
	}
	return "Mobile PWA"
}

export function isLoggedInSession(doc = typeof document !== "undefined" ? document : null) {
	try {
		const raw = doc?.cookie || ""
		if (!raw) return false
		const cookies = new URLSearchParams(raw.split("; ").join("&"))
		const uid = cookies.get("user_id")
		return Boolean(uid && uid !== "Guest")
	} catch {
		return false
	}
}

export function describeDevice(
	nav = typeof navigator !== "undefined" ? navigator : null,
	win = typeof window !== "undefined" ? window : null,
	doc = typeof document !== "undefined" ? document : null,
) {
	const ua = String(nav?.userAgent || "")
	const low = ua.toLowerCase()

	let platform = "Desktop"
	if (/iphone|ipad|ipod/.test(low)) platform = "iOS"
	else if (/android/.test(low)) platform = "Android"

	let browser = "Browser"
	if (win?.Capacitor?.isNativePlatform?.() || low.includes("; wv)")) browser = "WebView"
	else if (low.includes("edg/")) browser = "Edge"
	else if (low.includes("crios") || (low.includes("chrome") && !low.includes("edg"))) browser = "Chrome"
	else if (low.includes("firefox") || low.includes("fxios")) browser = "Firefox"
	else if (low.includes("safari")) browser = "Safari"

	const standalone = Boolean(
		nav?.standalone ||
			(typeof win?.matchMedia === "function" && win.matchMedia("(display-mode: standalone)")?.matches),
	)

	const conn = nav?.connection || nav?.mozConnection || nav?.webkitConnection
	const network = conn
		? {
				effective_type: conn.effectiveType || "",
				rtt: typeof conn.rtt === "number" ? conn.rtt : null,
				downlink: typeof conn.downlink === "number" ? conn.downlink : null,
		  }
		: null

	return {
		platform,
		browser,
		standalone,
		online: nav ? nav.onLine !== false : true,
		visibility: doc?.visibilityState || "visible",
		ms_since_visible: Math.max(0, Date.now() - lastVisibleAt),
		viewport: win?.innerWidth && win?.innerHeight ? `${win.innerWidth}x${win.innerHeight}` : "",
		...(network ? { network } : {}),
	}
}

export function addBreadcrumb(type, detail = "") {
	const item = {
		at: new Date().toISOString().slice(11, 23),
		type: String(type || "event").slice(0, 40),
		detail: String(detail || "").slice(0, 140),
	}
	breadcrumbs.push(item)
	if (breadcrumbs.length > MAX_BREADCRUMBS) {
		breadcrumbs.splice(0, breadcrumbs.length - MAX_BREADCRUMBS)
	}
}

export function getBreadcrumbs() {
	return breadcrumbs.slice()
}

export function setLastInflightRequest(info) {
	lastInflightRequest = info ? { ...info, at: Date.now() } : null
}

export function getLastInflightRequest() {
	if (!lastInflightRequest) return null
	return {
		...lastInflightRequest,
		age_ms: Math.max(0, Date.now() - lastInflightRequest.at),
	}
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

function postTelemetry(payload, { allowQueue = true } = {}) {
	if (typeof window === "undefined" || typeof window.fetch !== "function") return
	if (!isLoggedInSession()) return

	const headers = {
		"Content-Type": "application/json",
		Accept: "application/json",
		"X-Custom-HR-Source": payload.source || detectClientSource(),
		"X-Client-Session-Id": getClientSessionId(),
	}
	const csrf = getCsrfToken()
	if (csrf) headers["X-Frappe-CSRF-Token"] = csrf

	const enqueue = () => {
		if (!allowQueue) return
		pendingQueue.push(payload)
		if (pendingQueue.length > MAX_PENDING_QUEUE) {
			pendingQueue.shift()
		}
	}

	if (typeof navigator !== "undefined" && navigator.onLine === false) {
		enqueue()
		return
	}

	window
		.fetch(ENDPOINT, {
			method: "POST",
			credentials: "same-origin",
			keepalive: true,
			headers,
			body: JSON.stringify(payload),
		})
		.then((resp) => {
			if (!resp?.ok && resp?.status >= 500) {
				enqueue()
			}
		})
		.catch(() => {
			enqueue()
		})
}

export function flushPendingClientEvents() {
	if (flushingQueue || !pendingQueue.length) return
	if (typeof navigator !== "undefined" && navigator.onLine === false) return
	if (!isLoggedInSession()) return
	flushingQueue = true
	try {
		const batch = pendingQueue.splice(0, pendingQueue.length)
		for (const payload of batch) {
			postTelemetry(payload, { allowQueue: false })
		}
	} finally {
		flushingQueue = false
	}
}

// Fire-and-forget telemetry to record client-side failures before or after server endpoints.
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
	trace_id = "",
	http_status = 0,
	duration_ms = 0,
	request_path = "",
	http_method = "CLIENT",
	metadata = null,
} = {}) {
	try {
		if (typeof window === "undefined" || typeof window.fetch !== "function") return
		if (!isLoggedInSession()) return

		const cleanAction = String(action || "client.event").slice(0, 140)
		const cleanSummary = String(summary || error_message || cleanAction).slice(0, 300)
		const cleanPath = String(request_path || "").slice(0, 140)
		const dedupeKey = `${cleanAction}|${cleanPath}|${cleanSummary}`
		if (!shouldSend(dedupeKey)) return

		const source = detectClientSource()
		const device = describeDevice()
		const enrichedMeta = {
			client_session_id: getClientSessionId(),
			route: window.location?.pathname || "",
			device: `${device.platform} ${device.browser}${device.standalone ? " (PWA)" : ""}`,
			...device,
			breadcrumbs: getBreadcrumbs(),
			...(metadata && typeof metadata === "object" ? metadata : {}),
		}

		const payload = {
			action: cleanAction,
			category,
			level,
			summary: cleanSummary,
			error_type: String(error_type || "").slice(0, 140),
			error_message: String(error_message || "").slice(0, 2500),
			reference_doctype: String(reference_doctype || "").slice(0, 140),
			reference_name: String(reference_name || "").slice(0, 140),
			request_id: String(request_id || "").slice(0, 140),
			trace_id: String(trace_id || "").slice(0, 140),
			http_status: Number(http_status) || 0,
			duration_ms: Number(duration_ms) || 0,
			request_path: cleanPath,
			http_method: String(http_method || "CLIENT").slice(0, 16),
			client_timestamp: new Date().toISOString(),
			source,
			metadata: JSON.stringify(enrichedMeta),
		}

		postTelemetry(payload, { allowQueue: true })
	} catch {
		// Telemetry must never disrupt the user flow.
	}
}

export function installGlobalErrorLogging(app, router = null) {
	if (typeof window === "undefined") return

	if (router && typeof router.afterEach === "function") {
		router.afterEach((to) => {
			addBreadcrumb("route", to?.fullPath || to?.path || "")
		})
	}

	if (globalInstalled) return
	globalInstalled = true

	if (typeof document !== "undefined") {
		document.addEventListener("visibilitychange", () => {
			const state = document.visibilityState
			if (state === "visible") {
				lastVisibleAt = Date.now()
				flushPendingClientEvents()
			}
			addBreadcrumb("visibility", state)
		})
	}

	window.addEventListener("online", () => {
		addBreadcrumb("network", "online")
		flushPendingClientEvents()
	})
	window.addEventListener("offline", () => {
		addBreadcrumb("network", "offline")
	})

	if (app?.config) {
		const previous = app.config.errorHandler
		app.config.errorHandler = (err, instance, info) => {
			if (!err?._alreadyLogged) {
				logClientEvent({
					action: "client.vue_error",
					category: "Client Error",
					level: "Error",
					summary: err?.message || "Unhandled Vue error",
					error_type: err?.name || "VueError",
					error_message: err?.stack || String(err || ""),
					request_path: err?.url || "",
					http_status: err?.status || 0,
					metadata: {
						info: String(info || ""),
						component: instance?.$options?.name || instance?.$options?.__name || "",
						last_request: getLastInflightRequest(),
					},
				})
			}
			if (typeof previous === "function") previous(err, instance, info)
			else console.error(err)
		}
	}

	window.addEventListener("error", (event) => {
		const err = event?.error
		if (err?._alreadyLogged) return
		logClientEvent({
			action: "client.window_error",
			category: "Client Error",
			level: "Error",
			summary: event?.message || err?.message || "Unhandled script error",
			error_type: err?.name || "WindowError",
			error_message: err?.stack || event?.message || "",
			metadata: {
				filename: event?.filename || "",
				lineno: event?.lineno || 0,
				colno: event?.colno || 0,
				last_request: getLastInflightRequest(),
			},
		})
	})

	window.addEventListener("unhandledrejection", (event) => {
		const reason = event?.reason
		if (reason?._alreadyLogged) return
		const lastReq = getLastInflightRequest()
		const msg = reason?.message || String(reason || "Unhandled promise rejection")
		const pathHint = reason?.url || (lastReq && lastReq.age_ms <= 15000 ? lastReq.url : "")
		logClientEvent({
			action: "client.unhandled_rejection",
			category: "Client Error",
			level: "Error",
			summary: pathHint ? `${msg} (${pathHint})` : msg,
			error_type: reason?.exc_type || reason?.name || "UnhandledRejection",
			error_message: reason?.stack || String(reason || ""),
			request_path: pathHint,
			http_status: reason?.status || 0,
			metadata: {
				reason_name: reason?.name || "",
				content_type: reason?.contentType || "",
				body_preview: reason?.bodyPreview || "",
				last_request: lastReq,
			},
		})
	})
}
