import {
	addBreadcrumb,
	detectClientSource,
	getClientSessionId,
	logClientEvent,
	setLastInflightRequest,
} from "./activityLogger.js"

const BODY_PREVIEW_LIMIT = 240
const HTML_TAG_RE = /<[^>]+>/g

function stripPreview(raw) {
	return String(raw || "")
		.replace(HTML_TAG_RE, " ")
		.replace(/\s+/g, " ")
		.trim()
		.slice(0, BODY_PREVIEW_LIMIT)
}

function normalizeUrl(rawUrl) {
	if (!rawUrl) {
		throw new Error("[tracedFrappeRequest] options.url is required")
	}
	if (!rawUrl.startsWith("/") && !rawUrl.startsWith("http")) {
		return `/api/method/${rawUrl}`
	}
	return rawUrl
}

function isUserActivityEndpoint(url) {
	return String(url || "").includes("custom_hr.api.user_activity.")
}

function buildHeaders(options = {}) {
	const headers = Object.assign(
		{
			Accept: "application/json",
			"Content-Type": "application/json; charset=utf-8",
			"X-Frappe-Site-Name": typeof window !== "undefined" ? window.location.hostname : "",
			"X-Custom-HR-Source": detectClientSource(),
			"X-Client-Session-Id": getClientSessionId(),
			"X-Custom-HR-Route": typeof window !== "undefined" ? window.location?.pathname || "" : "",
		},
		options.headers || {},
	)
	if (typeof window !== "undefined" && window.csrf_token && window.csrf_token !== "{{ csrf_token }}") {
		headers["X-Frappe-CSRF-Token"] = window.csrf_token
	}
	return headers
}

function inferCategory(url) {
	const low = String(url || "").toLowerCase()
	if (low.includes("face")) return "Face"
	if (low.includes("location") || low.includes("gps")) return "Location"
	if (low.includes("checkin") || low.includes("attendance") || low.includes("shift")) return "Attendance"
	if (low.includes("grooming")) return "Grooming"
	if (low.includes("driver")) return "Driver"
	if (low.includes("overtime")) return "Overtime"
	if (low.includes("leave")) return "Leave"
	if (low.includes("salary") || low.includes("payroll")) return "Payroll"
	if (low.includes("login") || low.includes("logout")) return "Auth"
	return "Client Error"
}

function parseFrappeError(text, response, url) {
	let parsed = null
	try {
		parsed = text ? JSON.parse(text) : null
	} catch {
		parsed = null
	}

	if (!parsed || typeof parsed !== "object") {
		const preview = stripPreview(text)
		const err = new Error(
			`HTTP ${response.status} (${response.headers?.get?.("content-type") || "non-json"}): ${preview || response.statusText || "Server error"}`,
		)
		err.name = "NonJsonHttpError"
		err.status = response.status
		err.url = url
		err.contentType = response.headers?.get?.("content-type") || ""
		err.bodyPreview = preview
		err.response = response
		err.messages = [preview || response.statusText || "Internal Server Error"]
		return { err, nonJson: true }
	}

	const errorParts = [[url, parsed.exc_type, parsed._error_message].filter(Boolean).join(" ")]
	let exception = null
	if (parsed.exc) {
		exception = parsed.exc
		try {
			exception = JSON.parse(exception)[0]
		} catch {
			// keep raw
		}
	}
	const err = new Error(errorParts.join("\n") || `HTTP ${response.status}`)
	err.exc_type = parsed.exc_type
	err.exc = exception
	err.response = response
	err.status = response.status
	err.url = url

	let rawEntries = []
	if (parsed._server_messages) {
		try {
			rawEntries = JSON.parse(parsed._server_messages)
		} catch {
			rawEntries = [parsed._server_messages]
		}
	}
	const entries = rawEntries
		.map((m) => {
			try {
				const obj = JSON.parse(m)
				return { message: obj?.message, raise_exception: Boolean(obj?.raise_exception) }
			} catch {
				return { message: m, raise_exception: false }
			}
		})
		.filter((entry) => Boolean(entry.message))
	// Prefer blocking frappe.throw entries over earlier non-blocking frappe.msgprint warnings.
	const blocking = entries.filter((entry) => entry.raise_exception)
	err.messages = (blocking.length ? blocking : entries).map((entry) => entry.message)
	if (!blocking.length && parsed.message) {
		err.messages = err.messages.concat(parsed.message)
	}
	if (!err.messages.length) {
		err.messages = parsed._error_message ? [parsed._error_message] : ["Internal Server Error"]
	}
	return { err, nonJson: false }
}

export async function tracedFrappeRequest(_options = {}) {
	const options = Object.assign({}, _options)
	const baseUrl = normalizeUrl(options.url)
	const method = (options.method || "POST").toUpperCase()
	const headers = buildHeaders(options)

	let requestUrl = baseUrl
	let body
	if (options.params) {
		if (method === "GET") {
			const params = new URLSearchParams()
			for (const key in options.params) {
				params.append(key, options.params[key])
			}
			requestUrl = `${baseUrl}?${params.toString()}`
		} else {
			body = JSON.stringify(options.params)
		}
	}

	const startedAt = Date.now()
	if (!isUserActivityEndpoint(baseUrl)) {
		setLastInflightRequest({ url: baseUrl, method })
	}

	let response
	try {
		response = await fetch(requestUrl, {
			method,
			headers,
			body,
		})
	} catch (networkErr) {
		const durationMs = Date.now() - startedAt
		networkErr.url = baseUrl
		networkErr.method = method
		networkErr.durationMs = durationMs

		if (!isUserActivityEndpoint(baseUrl)) {
			addBreadcrumb("fetch_fail", `${method} ${baseUrl}: ${networkErr?.message || "network"}`)
			logClientEvent({
				action: "client.network_error",
				category: inferCategory(baseUrl),
				level: "Error",
				summary: `${networkErr?.message || "Failed to fetch"} (${method} ${baseUrl})`,
				error_type: networkErr?.name || "NetworkError",
				error_message: networkErr?.stack || String(networkErr || ""),
				request_path: baseUrl,
				http_method: method,
				http_status: 0,
				duration_ms: durationMs,
				metadata: {
					url: baseUrl,
					method,
					duration_ms: durationMs,
				},
			})
			networkErr._alreadyLogged = true
		}

		options.onError && options.onError(networkErr)
		throw networkErr
	}

	const durationMs = Date.now() - startedAt
	const contentType = response.headers?.get?.("content-type") || ""

	if (response.ok) {
		const rawText = await response.text()
		let data = null
		try {
			data = rawText ? JSON.parse(rawText) : null
		} catch (parseErr) {
			const preview = stripPreview(rawText)
			const err = new Error(
				`Non-JSON 200 response from ${baseUrl} (${contentType || "unknown"})${response.redirected ? ` -> ${response.url}` : ""}`,
			)
			err.name = "NonJsonResponseError"
			err.status = response.status
			err.url = baseUrl
			err.contentType = contentType
			err.bodyPreview = preview
			err.response = response

			if (!isUserActivityEndpoint(baseUrl)) {
				addBreadcrumb("non_json", `${baseUrl} (${contentType || "empty"})`)
				logClientEvent({
					action: "client.non_json_response",
					category: inferCategory(baseUrl),
					level: "Error",
					summary: `${err.message}: ${preview || "(empty body)"}`,
					error_type: "NonJsonResponseError",
					error_message: `${parseErr?.message || "JSON parse failed"} | body: ${preview || "(empty)"}`,
					request_path: baseUrl,
					http_method: method,
					http_status: response.status,
					duration_ms: durationMs,
					metadata: {
						url: baseUrl,
						final_url: response.url || "",
						redirected: Boolean(response.redirected),
						content_type: contentType,
						body_length: rawText.length,
						body_preview: preview,
					},
				})
				err._alreadyLogged = true
			}

			options.onError && options.onError(err)
			throw err
		}

		if (!data || typeof data !== "object") {
			return data
		}
		if (data.docs || baseUrl === "/api/method/login") {
			return data
		}
		if (data.exc) {
			try {
				console.groupCollapsed(baseUrl)
				console.log(options)
				const warning = JSON.parse(data.exc)
				for (const text of warning) {
					console.log(text)
				}
				console.groupEnd()
			} catch {
				// ignore debug log failures
			}
		}
		return data.message
	}

	const errorText = await response.text()
	const { err, nonJson } = parseFrappeError(errorText, response, baseUrl)
	if (nonJson && !isUserActivityEndpoint(baseUrl)) {
		addBreadcrumb("http_non_json", `${response.status} ${baseUrl}`)
		logClientEvent({
			action: "client.http_non_json_error",
			category: inferCategory(baseUrl),
			level: "Error",
			summary: err.message,
			error_type: `HTTP${response.status}NonJson`,
			error_message: err.bodyPreview || err.message,
			request_path: baseUrl,
			http_method: method,
			http_status: response.status,
			duration_ms: durationMs,
			metadata: {
				url: baseUrl,
				final_url: response.url || "",
				redirected: Boolean(response.redirected),
				content_type: contentType,
				body_preview: err.bodyPreview,
			},
		})
		err._alreadyLogged = true
	}

	options.onError && options.onError(err)
	throw err
}
