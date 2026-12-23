import test from "node:test"
import assert from "node:assert/strict"

import {
	checkGpsAvailability,
	GPS_REASON_MESSAGES,
	gpsReasonFromError,
	isSupportedGeolocation,
	queryGpsPermissionState,
	startAccurateLocation,
	warmUpLocation,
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

test("startAccurateLocation locks immediately when accuracy meets target", async () => {
	let cleared = null
	const nav = {
		geolocation: {
			watchPosition(onSuccess) {
				onSuccess({ coords: { latitude: -7.7, longitude: 110.6, accuracy: 14 }, timestamp: 100000 })
				return 42
			},
			clearWatch(id) {
				cleared = id
			},
		},
	}
	const fix = await startAccurateLocation({ nav, targetAccuracy: 25, settleMs: 5000, now: () => 100000 }).promise
	assert.equal(fix.coords.latitude, -7.7)
	assert.equal(fix.accuracy, 14)
	assert.equal(fix.samples, 1)
	assert.equal(fix.source, "browser")
	assert.equal(cleared, 42)
})

test("startAccurateLocation refines coarse fix, ignores worse jumps, and resolves sharpest sample", async () => {
	let emit
	let cleared = null
	const progress = []
	const nav = {
		geolocation: {
			watchPosition(onSuccess) {
				emit = onSuccess
				return 7
			},
			clearWatch(id) {
				cleared = id
			},
		},
	}
	const handle = startAccurateLocation({
		nav,
		targetAccuracy: 25,
		settleMs: 40,
		timeoutMs: 1000,
		now: () => 200000,
		onProgress: (best) => progress.push(best.accuracy),
	})
	emit({ coords: { latitude: -7.1, longitude: 110.1, accuracy: 180 }, timestamp: 200000 })
	emit({ coords: { latitude: -7.2, longitude: 110.2, accuracy: 45 }, timestamp: 200010 })
	emit({ coords: { latitude: -7.9, longitude: 110.9, accuracy: 110 }, timestamp: 200020 })

	const fix = await handle.promise
	assert.equal(fix.coords.latitude, -7.2)
	assert.equal(fix.accuracy, 45)
	assert.equal(fix.samples, 3)
	assert.deepEqual(progress, [180, 45, 45])
	assert.equal(cleared, 7)
})

test("startAccurateLocation ignores stale cached fixes older than staleMs", async () => {
	let emit
	const nav = {
		geolocation: {
			watchPosition(onSuccess) {
				emit = onSuccess
				return 9
			},
			clearWatch() {},
		},
	}
	const handle = startAccurateLocation({ nav, targetAccuracy: 25, staleMs: 30000, now: () => 500000 })
	// 5 minutes old cached fix from home claims 10m accuracy: must be ignored
	emit({ coords: { latitude: -6.0, longitude: 106.0, accuracy: 10 }, timestamp: 200000 })
	// Fresh fix arrives at real workplace
	emit({ coords: { latitude: -7.7, longitude: 110.6, accuracy: 18 }, timestamp: 499500 })

	const fix = await handle.promise
	assert.equal(fix.coords.latitude, -7.7)
	assert.equal(fix.accuracy, 18)
	assert.equal(fix.samples, 1)
})

test("startAccurateLocation keeps best fix on transient timeout but rejects permission denied", async () => {
	let emit
	let fail
	const nav = {
		geolocation: {
			watchPosition(onSuccess, onError) {
				emit = onSuccess
				fail = onError
				return 11
			},
			clearWatch() {},
		},
	}
	const handle = startAccurateLocation({ nav, targetAccuracy: 25, settleMs: 5000, now: () => 100000 })
	emit({ coords: { latitude: -7.5, longitude: 110.5, accuracy: 60 }, timestamp: 100000 })
	fail({ code: 3, message: "timeout" })
	const fix = await handle.promise
	assert.equal(fix.coords.latitude, -7.5)
	assert.equal(fix.accuracy, 60)

	const deniedHandle = startAccurateLocation({ nav, targetAccuracy: 25, settleMs: 5000, now: () => 100000 })
	emit({ coords: { latitude: -7.5, longitude: 110.5, accuracy: 60 }, timestamp: 100000 })
	fail({ code: 1, message: "denied" })
	await assert.rejects(deniedHandle.promise, { code: 1 })
})

test("startAccurateLocation cancel clears watch and resolves null", async () => {
	let cleared = null
	const nav = {
		geolocation: {
			watchPosition() {
				return 55
			},
			clearWatch(id) {
				cleared = id
			},
		},
	}
	const handle = startAccurateLocation({ nav, settleMs: 5000, timeoutMs: 5000 })
	handle.cancel()
	assert.equal(await handle.promise, null)
	assert.equal(cleared, 55)
})

test("startAccurateLocation prefers Capacitor native Geolocation plugin and clears late watch ids on cancel", async () => {
	let capCallback
	let resolveWatchId
	const clearedIds = []
	const host = {
		Capacitor: {
			isNativePlatform: () => true,
			Plugins: {
				Geolocation: {
					watchPosition(_opts, cb) {
						capCallback = cb
						return new Promise((r) => { resolveWatchId = r })
					},
					clearWatch({ id }) {
						clearedIds.push(id)
						return Promise.resolve()
					},
				},
			},
		},
	}
	assert.equal(isSupportedGeolocation({}, host), true)

	const handle = startAccurateLocation({ nav: {}, host, targetAccuracy: 25, now: () => 300000 })
	capCallback({ coords: { latitude: -7.8, longitude: 110.4, accuracy: 12 }, timestamp: 300000 }, null)
	const fix = await handle.promise
	assert.equal(fix.source, "capacitor")
	assert.equal(fix.coords.latitude, -7.8)
	// Watch ID arrives after lock: must still be cleared to avoid leaking native watcher
	resolveWatchId("cap-watch-1")
	await new Promise((r) => setImmediate(r))
	assert.deepEqual(clearedIds, ["cap-watch-1"])
})

test("startAccurateLocation extends settle window for coarse indoor fix and locks once it sharpens", async () => {
	let emit
	let cleared = null
	let fakeNow = 100000
	const nav = {
		geolocation: {
			watchPosition(onSuccess) {
				emit = onSuccess
				return 88
			},
			clearWatch(id) {
				cleared = id
			},
		},
	}
	const handle = startAccurateLocation({
		nav,
		targetAccuracy: 25,
		coarseAccuracy: 50,
		settleMs: 25,
		coarseSettleMs: 250,
		timeoutMs: 1000,
		now: () => fakeNow,
	})
	emit({ coords: { latitude: -7.1, longitude: 110.1, accuracy: 120 }, timestamp: fakeNow })
	// Wait past initial settleMs (25ms): should still be extending because 120m > 50m
	await new Promise((r) => setTimeout(r, 45))
	fakeNow += 45
	assert.equal(cleared, null)
	// Indoor fix sharpens to 38m (<= 50m): should lock immediately during extension
	emit({ coords: { latitude: -7.75, longitude: 110.65, accuracy: 38 }, timestamp: fakeNow })
	const fix = await handle.promise
	assert.equal(fix.coords.latitude, -7.75)
	assert.equal(fix.accuracy, 38)
	assert.equal(cleared, 88)
})

test("warmUpLocation only runs when permission is already granted and never prompts", async () => {
	let watches = 0
	let cleared = 0
	const makeNav = (state) => ({
		permissions: { query: async () => ({ state }) },
		geolocation: {
			watchPosition(onSuccess) {
				watches++
				onSuccess({ coords: { latitude: -7.7, longitude: 110.6, accuracy: 15 }, timestamp: Date.now() })
				return watches
			},
			clearWatch() {
				cleared++
			},
		},
	})

	await warmUpLocation({ nav: makeNav("prompt"), durationMs: 50 }).promise
	await warmUpLocation({ nav: makeNav("denied"), durationMs: 50 }).promise
	assert.equal(watches, 0)

	await warmUpLocation({ nav: makeNav("granted"), durationMs: 50 }).promise
	assert.equal(watches, 1)
	assert.equal(cleared, 1)
})
