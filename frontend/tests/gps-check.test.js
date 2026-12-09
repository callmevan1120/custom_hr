import test from "node:test"
import assert from "node:assert/strict"

import {
	checkGpsAvailability,
	GPS_REASON_MESSAGES,
	gpsReasonFromError,
	queryGpsPermissionState,
} from "../src/utils/gpsCheck.js"

test("returns unsupported when navigator.geolocation is absent", async () => {
	const result = await checkGpsAvailability({})
	assert.deepEqual(result, {
		ok: false,
		reason: "unsupported",
		messageKey: GPS_REASON_MESSAGES.unsupported,
	})
})

test("short-circuits with permission_denied when Permissions API reports denied", async () => {
	let getPosCalled = false
	const nav = {
		permissions: {
			async query() {
				return { state: "denied" }
			},
		},
		geolocation: {
			getCurrentPosition() {
				getPosCalled = true
			},
		},
	}

	const result = await checkGpsAvailability(nav)
	assert.equal(getPosCalled, false)
	assert.deepEqual(result, {
		ok: false,
		reason: "permission_denied",
		messageKey: GPS_REASON_MESSAGES.permission_denied,
	})
})

test("returns ok with coordinates when getCurrentPosition succeeds", async () => {
	const coords = { latitude: -6.2, longitude: 106.8, accuracy: 12 }
	const nav = {
		permissions: {
			async query() {
				return { state: "granted" }
			},
		},
		geolocation: {
			getCurrentPosition(onSuccess) {
				onSuccess({ coords })
			},
		},
	}

	const result = await checkGpsAvailability(nav)
	assert.deepEqual(result, { ok: true, coords })
})

test("maps geolocation error codes cleanly and falls back when Permissions API throws", async () => {
	assert.equal(gpsReasonFromError({ code: 1 }), "permission_denied")
	assert.equal(gpsReasonFromError({ code: 2 }), "position_unavailable")
	assert.equal(gpsReasonFromError({ code: 3 }), "timeout")
	assert.equal(gpsReasonFromError({ code: 99 }), "unknown")
	assert.equal(gpsReasonFromError(null), "unknown")

	const navWithThrowingPerms = (code) => ({
		permissions: {
			async query() {
				throw new Error("not supported")
			},
		},
		geolocation: {
			getCurrentPosition(_ok, onError) {
				onError({ code })
			},
		},
	})

	assert.equal(await queryGpsPermissionState(navWithThrowingPerms(2)), null)

	const unavailable = await checkGpsAvailability(navWithThrowingPerms(2))
	assert.deepEqual(unavailable, {
		ok: false,
		reason: "position_unavailable",
		messageKey: GPS_REASON_MESSAGES.position_unavailable,
	})

	const timedOut = await checkGpsAvailability(navWithThrowingPerms(3))
	assert.deepEqual(timedOut, {
		ok: false,
		reason: "timeout",
		messageKey: GPS_REASON_MESSAGES.timeout,
	})

	const denied = await checkGpsAvailability(navWithThrowingPerms(1))
	assert.deepEqual(denied, {
		ok: false,
		reason: "permission_denied",
		messageKey: GPS_REASON_MESSAGES.permission_denied,
	})
})
