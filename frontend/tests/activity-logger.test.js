import test from "node:test"
import assert from "node:assert/strict"

import {
	addBreadcrumb,
	describeDevice,
	getBreadcrumbs,
	isLoggedInSession,
} from "../src/utils/activityLogger.js"
import { tracedFrappeRequest } from "../src/utils/tracedRequest.js"

test("describeDevice identifies iOS Safari PWA and Android Chrome cleanly", () => {
	const ios = describeDevice(
		{
			userAgent: "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Mobile/15E148 Safari/604.1",
			standalone: true,
			onLine: true,
		},
		{ innerWidth: 390, innerHeight: 844 },
		{ visibilityState: "visible" },
	)
	assert.equal(ios.platform, "iOS")
	assert.equal(ios.browser, "Safari")
	assert.equal(ios.standalone, true)
	assert.equal(ios.viewport, "390x844")

	const android = describeDevice(
		{
			userAgent: "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/125.0.0.0 Mobile Safari/537.36",
			onLine: false,
		},
		{ innerWidth: 412, innerHeight: 915 },
		{ visibilityState: "hidden" },
	)
	assert.equal(android.platform, "Android")
	assert.equal(android.browser, "Chrome")
	assert.equal(android.online, false)
	assert.equal(android.visibility, "hidden")
})

test("isLoggedInSession rejects Guest and empty cookies", () => {
	assert.equal(isLoggedInSession({ cookie: "" }), false)
	assert.equal(isLoggedInSession({ cookie: "user_id=Guest; sid=abc" }), false)
	assert.equal(isLoggedInSession({ cookie: "sid=abc; user_id=budi%40ropi.co.id" }), true)
})

test("addBreadcrumb maintains bounded ring buffer", () => {
	for (let i = 0; i < 15; i++) {
		addBreadcrumb("step", `step-${i}`)
	}
	const list = getBreadcrumbs()
	assert.equal(list.length, 10)
	assert.equal(list[0].detail, "step-5")
	assert.equal(list[9].detail, "step-14")
})

test("tracedFrappeRequest parses JSON 200 and flags non-JSON 200 HTML cleanly", async () => {
	const origFetch = globalThis.fetch
	const origWindow = globalThis.window
	const origDocument = globalThis.document
	const calls = []

	globalThis.document = { cookie: "user_id=budi@ropi.co.id", visibilityState: "visible" }
	globalThis.window = {
		location: { hostname: "hr.test", pathname: "/hrms/home" },
		csrf_token: "tok123",
		fetch: async (url, init) => {
			calls.push({ url, init })
			return { ok: true, status: 200 }
		},
	}

	try {
		// 1. Happy JSON response
		globalThis.fetch = async (url, init) => {
			assert.equal(init.headers["X-Custom-HR-Route"], "/hrms/home")
			assert.ok(init.headers["X-Client-Session-Id"])
			return {
				ok: true,
				status: 200,
				headers: new Map([["content-type", "application/json"]]),
				async text() {
					return JSON.stringify({ message: { allowed: true } })
				},
			}
		}
		const okRes = await tracedFrappeRequest({ url: "custom_hr.api.checkin.get_checkin_context", method: "GET" })
		assert.deepEqual(okRes, { allowed: true })

		// 2. Non-JSON 200 HTML redirect (Safari SyntaxError case)
		globalThis.fetch = async () => ({
			ok: true,
			status: 200,
			redirected: true,
			url: "https://hr.test/login",
			headers: new Map([["content-type", "text/html; charset=utf-8"]]),
			async text() {
				return "<html><body><h1>Login</h1></body></html>"
			},
		})
		await assert.rejects(
			() => tracedFrappeRequest({ url: "custom_hr.api.checkin.get_checkin_context", method: "GET" }),
			(err) => {
				assert.equal(err.name, "NonJsonResponseError")
				assert.equal(err.status, 200)
				assert.equal(err.url, "/api/method/custom_hr.api.checkin.get_checkin_context")
				assert.equal(err._alreadyLogged, true)
				assert.match(err.bodyPreview, /Login/)
				return true
			},
		)
		const nonJsonLog = calls.find((c) => c.url.includes("log_client_event"))
		assert.ok(nonJsonLog)
		const parsedBody = JSON.parse(nonJsonLog.init.body)
		assert.equal(parsedBody.action, "client.non_json_response")
		assert.equal(parsedBody.request_path, "/api/method/custom_hr.api.checkin.get_checkin_context")
		assert.equal(parsedBody.http_status, 200)

		// 3. HTTP 502 HTML gateway error (no crash on undefined.exc_type)
		globalThis.fetch = async () => ({
			ok: false,
			status: 502,
			statusText: "Bad Gateway",
			headers: new Map([["content-type", "text/html"]]),
			async text() {
				return "<html><title>502 Bad Gateway</title></html>"
			},
		})
		await assert.rejects(
			() => tracedFrappeRequest({ url: "custom_hr.api.get_hr_settings", method: "GET" }),
			(err) => {
				assert.equal(err.name, "NonJsonHttpError")
				assert.equal(err.status, 502)
				assert.equal(err._alreadyLogged, true)
				return true
			},
		)

		// 4. Network error (Failed to fetch)
		globalThis.fetch = async () => {
			throw new TypeError("Failed to fetch")
		}
		await assert.rejects(
			() => tracedFrappeRequest({ url: "custom_hr.api.face.get_face_status", method: "GET" }),
			(err) => {
				assert.equal(err.message, "Failed to fetch")
				assert.equal(err.url, "/api/method/custom_hr.api.face.get_face_status")
				assert.equal(err._alreadyLogged, true)
				return true
			},
		)

		// 5. Frappe JSON error with warning msgprint + blocking throw prefers raise_exception message
		globalThis.fetch = async () => ({
			ok: false,
			status: 417,
			statusText: "Expectation Failed",
			headers: new Map([["content-type", "application/json"]]),
			async text() {
				return JSON.stringify({
					exc_type: "AttendanceAlreadyMarkedError",
					_server_messages: JSON.stringify([
						JSON.stringify({
							message: "Warning: Insufficient leave balance for Leave Type <strong>Sick Leave</strong>.",
							title: "Warning",
							indicator: "orange",
						}),
						JSON.stringify({
							message: "Attendance for employee HR-EMP-00046 is already marked for the following dates: 29-12-2026",
							title: "Message",
							indicator: "red",
							raise_exception: 1,
						}),
					]),
				})
			},
		})
		await assert.rejects(
			() => tracedFrappeRequest({ url: "custom_hr.api.leave.create_leave_with_attachments", method: "POST" }),
			(err) => {
				assert.deepEqual(err.messages, [
					"Attendance for employee HR-EMP-00046 is already marked for the following dates: 29-12-2026",
				])
				return true
			},
		)

		// 6. Frappe JSON error without raise_exception keeps all server messages
		globalThis.fetch = async () => ({
			ok: false,
			status: 403,
			statusText: "Forbidden",
			headers: new Map([["content-type", "application/json"]]),
			async text() {
				return JSON.stringify({
					exc_type: "PermissionError",
					_server_messages: JSON.stringify([
						JSON.stringify({ message: "Not permitted" }),
					]),
				})
			},
		})
		await assert.rejects(
			() => tracedFrappeRequest({ url: "custom_hr.api.leave.create_leave_with_attachments", method: "POST" }),
			(err) => {
				assert.deepEqual(err.messages, ["Not permitted"])
				return true
			},
		)
	} finally {
		globalThis.fetch = origFetch
		globalThis.window = origWindow
		globalThis.document = origDocument
	}
})
