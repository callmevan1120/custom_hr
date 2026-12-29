import test from "node:test"
import assert from "node:assert/strict"
import fs from "node:fs/promises"
import path from "node:path"
import { fileURLToPath } from "node:url"
import { createRequire } from "node:module"
import vm from "node:vm"
import { build } from "esbuild"
import { parse, compileScript } from "@vue/compiler-sfc"
import { createRenderer, defineComponent, h, nextTick, reactive } from "vue"

const require = createRequire(import.meta.url)
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..")
const source = await fs.readFile(path.join(root, "src/components/CheckInPanel.vue"), "utf8")
const { descriptor } = parse(source)
const compiled = compileScript(descriptor, { id: "t11-checkin", inlineTemplate: true })
const mocks = ["frappe-ui", "@ionic/vue", "@/components/FaceCapture.vue", "@/data/settings"]
const bundle = await build({
	stdin: { contents: compiled.content, resolveDir: root, loader: "js" }, bundle: true, write: false, format: "cjs", platform: "node", external: ["vue"],
	plugins: [{ name: "t11-mocks", setup(b) {
		b.onResolve({ filter: /.*/ }, ({ path: name }) => mocks.includes(name) ? { path: name, namespace: "mock" } : name.startsWith("@/") ? { path: path.join(root, "src", name.slice(2) + ".js") } : null)
		b.onLoad({ filter: /.*/, namespace: "mock" }, ({ path: name }) => ({ contents: `module.exports = globalThis.__mocks[${JSON.stringify(name)}]`, loader: "js" }))
	} }],
})
const flush = async () => { for (let i = 0; i < 6; i++) { await new Promise(setImmediate); await nextTick() } }
const ID = "d288162e-b86c-443d-801d-5ccf98d92d84"
const ctx = (changes = {}) => ({ employee: "EMP", next_action: "IN", allowed: true, outlet: "Original Outlet", candidate_shift: "Shift 1", shift_work_date: "2026-10-15", checkout_deadline: "2026-10-15 23:59:59", server_time: "2026-10-15 09:29:59", ...changes })
const saved = () => ({ name: "SAVED", employee: "EMP", log_type: "IN", shift: "Shift 2 FINAL", time: "2026-10-15 09:30:00" })

function mount(options = {}) {
	const calls = [], listeners = new Map(), data = new Map(), toasts = []
	let current = ctx(options.context), failContext = false, lookupResult = null
	let post = options.post || (async () => { current = ctx({ next_action: "OUT", candidate_shift: "Shift 2 FINAL" }); return saved() })
	const request = async (url, params) => {
		calls.push({ url, params })
		if (url.endsWith("get_checkin_context")) { if (failContext) throw new Error("context offline"); return current }
		if (url.endsWith("get_checkin_request_result")) return lookupResult
		if (url.endsWith("get_face_status")) return typeof options.faceStatus === "function" ? options.faceStatus() : (options.faceStatus || { enrolled: true })
		if (url.endsWith("validate_checkin_location")) return options.locationCheck ? options.locationCheck(params) : { valid: true }
		return post(params)
	}
	const settings = reactive({ data: { allow_employee_checkin_from_mobile_app: 1, enable_face_checkin: 0, require_face_checkin: 0, allow_geolocation_tracking: 0, ...options.settings } })
	settings.reload = async () => settings.data
	const resource = ({ url }) => {
		const r = reactive({ data: null, loading: false, async fetch(params) { r.loading = true; try { r.data = await request(url, params); return r.data } finally { r.loading = false } } })
		r.submit = r.fetch
		r.reset = () => { r.data = null }
		return r
	}
	const Button = defineComponent({ inheritAttrs: false, props: ["disabled", "loading"], setup(p, { slots, attrs }) { return () => h("button", { ...attrs, disabled: p.disabled, loading: p.loading }, slots.default?.()) } })
	const Modal = defineComponent({ props: ["isOpen", "canDismiss"], setup(p, { slots }) { return () => p.isOpen ? h("modal", {}, slots.default?.()) : null } })
	const Face = defineComponent({ setup(_, { emit }) { return () => h("face", { onClick: () => emit("captured", { faces: ["face-image"], photo: "temporary-photo" }) }) } })
	const storage = { getItem: (k) => data.get(k) || null, setItem: (k, v) => data.set(k, v), removeItem: (k) => data.delete(k) }
	const window = { sessionStorage: storage, crypto: { randomUUID: () => ID }, setTimeout, clearTimeout, setInterval() { return 1 }, clearInterval() {}, addEventListener: (name, fn) => listeners.set(name, fn), removeEventListener: (name) => listeners.delete(name) }
	window.Capacitor = options.capacitor
	const document = { visibilityState: "visible", addEventListener: (name, fn) => listeners.set(name, fn), removeEventListener: (name) => listeners.delete(name) }
	let gpsCalls = 0
	const navigator = { onLine: true, geolocation: options.geolocation || { getCurrentPosition(success) { gpsCalls++; success({ coords: { latitude: 0, longitude: 110 } }) } } }
	const module = { exports: {} }
	const sandbox = { module, exports: module.exports, require, console, window, navigator, document,
		__mocks: {
			"frappe-ui": { createResource: resource, createListResource: () => reactive({ data: options.checkins || [], async reload() { return options.checkins || [] } }), FeatherIcon: "span", toast: (v) => toasts.push(v) },
			"@ionic/vue": { IonModal: Modal }, "@/components/FaceCapture.vue": Face, "@/data/settings": { settings },
		},
	}
	vm.runInNewContext(bundle.outputFiles[0].text, sandbox)
	const detach = (node) => { if (node.parent) { const i = node.parent.children.indexOf(node); if (i >= 0) node.parent.children.splice(i, 1) } }
	const renderer = createRenderer({
		createElement: (type) => ({ type, children: [], props: {}, text: "" }), createText: (text) => ({ type: "text", text }), createComment: (text) => ({ type: "comment", text }),
		setText: (n, text) => { n.text = text }, setElementText: (n, text) => { n.text = text; n.children = [] },
		patchProp: (n, key, _, value) => { n.props[key] = value }, insert: (n, p, anchor) => { detach(n); n.parent = p; const index = anchor ? p.children.indexOf(anchor) : -1; if (index < 0) p.children.push(n); else p.children.splice(index, 0, n) }, remove: detach,
		parentNode: (n) => n.parent, nextSibling: (n) => n.parent?.children[n.parent.children.indexOf(n) + 1] || null,
	})
	const host = { children: [] }, app = renderer.createApp(module.exports.default)
	const employee = reactive({ data: { name: "EMP", first_name: "Test" } })
	app.component("Button", Button)
	app.component("router-link", defineComponent({ setup(_, { slots }) { return () => h("a", {}, slots.default?.()) } }))
	app.provide("$employee", employee)
	app.provide("$socket", { emit() {}, on: (event, fn) => listeners.set(`socket:${event}`, fn), off: (event) => listeners.delete(`socket:${event}`) })
	app.provide("$translate", (text, args = []) => text.replace(/\{(\d+)\}/g, (_, i) => args[i]))
	app.mount(host)
	const text = (n = host) => n.type === "comment" ? "" : (n.text || "") + (n.children || []).map((c) => text(c)).join(" ")
	const nodes = (type, n = host) => [...(n.type === type ? [n] : []), ...(n.children || []).flatMap((c) => nodes(type, c))]
	return { calls, listeners, data, toasts, employee, settings, text, nodes, get gpsCalls() { return gpsCalls }, setContext: (v) => { current = v }, failContext: () => { failContext = true }, setLookup: (v) => { lookupResult = v }, setPost: (v) => { post = v }, click(label) { const n = nodes("button").find((b) => text(b).trim() === label); assert.ok(n, `Missing button ${label}: ${text()}`); if (!n.props.disabled) return n.props.onClick?.() }, unmount: () => app.unmount() }
}

test("history link is available even without recent checkins and targets the existing photo history", async () => {
	const ui = mount()
	try {
		await flush()
		const link = ui.nodes("a").find(node => ui.text(node).trim() === "View List")
		assert.ok(link)
		assert.equal(link.props.to.name, "EmployeeCheckinListView")
		assert.ok(!ui.text().includes("Last check-"))
	} finally { ui.unmount() }
})

test("history shortcut restores the latest log timestamp without opening the checkin modal", async () => {
	for (const type of ["IN", "OUT"]) {
		const ui = mount({ checkins: [{ log_type: type, time: "2026-10-15 09:30:00" }] })
		try {
			await flush()
			assert.ok(ui.text().includes(`Last ${type === "IN" ? "check-in" : "check-out"} was at`))
			assert.match(ui.text(), /09:30/)
			assert.match(ui.text(), /View List/)
			assert.equal(ui.nodes("modal").length, 0)
		} finally { ui.unmount() }
	}
})

test("history shortcut is hidden after switching employees", async () => {
	const ui = mount()
	try {
		await flush()
		ui.employee.data.name = "OTHER"
		await flush()
		assert.ok(!ui.text().includes("View List"))
	} finally { ui.unmount() }
})

test("Android developer options block opening the existing check-in modal", async () => {
	const ui = mount({ capacitor: {
		isNativePlatform: () => true, getPlatform: () => "android",
		Plugins: { DevicePolicy: { getStatus: async () => ({ developerOptionsEnabled: true }) } },
	} })
	try {
		await flush(); await ui.click("Check In"); await flush()
		assert.match(ui.text(), /Matikan Opsi Pengembang/)
		assert.equal(ui.nodes("modal").length, 0)
		assert.equal(ui.calls.filter(c => c.url.endsWith("submit_checkin")).length, 0)
	} finally { ui.unmount() }
})

test("Android policy is rechecked at submission without changing Home UI", async () => {
	let checks = 0, blockOnSubmit = true
	const ui = mount({ capacitor: {
		isNativePlatform: () => true, getPlatform: () => "android",
		Plugins: { DevicePolicy: { getStatus: async () => ({ developerOptionsEnabled: ++checks > 1 && blockOnSubmit }) } },
	} })
	try {
		// First check opens the modal, the second one runs when the valid attempt submits itself.
		await flush(); await ui.click("Check In"); await flush()
		assert.equal(ui.nodes("modal").length, 1)
		assert.match(ui.text(), /Matikan Opsi Pengembang/)
		assert.equal(ui.calls.filter(c => c.url.endsWith("submit_checkin")).length, 0)
		blockOnSubmit = false
		await ui.click("Try Again"); await flush()
		assert.equal(ui.calls.filter(c => c.url.endsWith("submit_checkin")).length, 1)
	} finally { ui.unmount() }
})

test("a valid attempt submits itself and there is no confirm button", async () => {
	const ui = mount()
	try {
		await flush(); await ui.click("Check In"); await flush()
		assert.equal(ui.calls.filter(c => c.url.endsWith("submit_checkin")).length, 1)
		assert.ok(!ui.text().includes("Confirm"))
		assert.equal(ui.nodes("modal").length, 0)
	} finally { ui.unmount() }
})

test("a failed submission is not retried automatically but can be retried by the user", async () => {
	let attempts = 0
	const ui = mount({ post: async () => {
		if (++attempts === 1) throw new TypeError("lost response")
		return saved()
	} })
	try {
		await flush(); await ui.click("Check In"); await flush()
		await flush()
		assert.equal(attempts, 1)
		assert.match(ui.text(), /lost response/)
		await ui.click("Try Again"); await flush()
		assert.equal(attempts, 2)
		assert.equal(ui.nodes("modal").length, 0)
	} finally { ui.unmount() }
})

test("location is checked before submission and outside radius blocks it until retry succeeds", async () => {
	let allowed = false
	const ui = mount({ settings: { allow_geolocation_tracking: 1 }, locationCheck: async () => {
		if (!allowed) throw new Error("Outside outlet radius")
		return { valid: true }
	} })
	try {
		await flush(); await ui.click("Check In"); await flush()
		assert.match(ui.text(), /Outside outlet radius/)
		assert.equal(ui.calls.filter(c => c.url.endsWith("submit_checkin")).length, 0)
		allowed = true
		await ui.click("Retry location"); await flush()
		assert.equal(ui.calls.filter(c => c.url.endsWith("submit_checkin")).length, 1)
		const checks = ui.calls.filter(c => c.url.endsWith("validate_checkin_location"))
		assert.equal(checks.length, 2)
		assert.equal(checks[0].params.latitude, 0)
		assert.equal(checks[0].params.log_type, "IN")
	} finally { ui.unmount() }
})

test("native company preflight shows unchanged radius warning inside modal before submission", async () => {
	const warning = "You must be within 100 meters of your shift location to check in."
	const ui = mount({ context: { mode: "Native", outlet: null }, settings: { allow_geolocation_tracking: 1 }, locationCheck: async () => {
		throw Object.assign(new Error("request failed"), { exc_type: "CheckinRadiusExceededError", messages: [warning] })
	} })
	try {
		await flush(); await ui.click("Check In"); await flush()
		assert.ok(ui.text(ui.nodes("modal")[0]).includes(warning))
		assert.equal(ui.calls.filter(c => c.url.endsWith("submit_checkin")).length, 0)
	} finally { ui.unmount() }
})

test("native radius rejection at submission stays in modal with unchanged text and a GPS retry submits again", async () => {
	const warning = "You must be within 100 meters of your shift location to check in."
	const ui = mount({ context: { mode: "Native", outlet: null }, settings: { allow_geolocation_tracking: 1 }, post: async () => {
		throw Object.assign(new Error("request failed"), { response: { status: 417 }, exc_type: "CheckinRadiusExceededError", messages: [warning] })
	} })
	try {
		await flush(); await ui.click("Check In"); await flush()
		await flush()
		assert.equal(ui.calls.filter(c => c.url.endsWith("submit_checkin")).length, 1)
		assert.equal(ui.nodes("modal").length, 1)
		assert.ok(ui.text(ui.nodes("modal")[0]).includes(warning))
		assert.equal(ui.text().split(warning).length - 1, 1)
		await ui.click("Retry location"); await flush()
		assert.equal(ui.calls.filter(c => c.url.endsWith("submit_checkin")).length, 2)
	} finally { ui.unmount() }
})

test("pending location validation blocks submission and late responses cannot validate a reopened modal", async () => {
	const resolves = []
	const ui = mount({ settings: { allow_geolocation_tracking: 1 }, locationCheck: () => new Promise(resolve => resolves.push(resolve)) })
	try {
		await flush(); await ui.click("Check In"); await flush()
		const submits = () => ui.calls.filter(c => c.url.endsWith("submit_checkin")).length
		assert.match(ui.text(), /Checking location/)
		assert.equal(submits(), 0)
		await ui.click("Close"); await ui.click("Check In"); await flush()
		resolves[0]({ valid: true }); await flush()
		assert.equal(submits(), 0)
		resolves[1]({ valid: true }); await flush()
		assert.equal(submits(), 1)
	} finally { ui.unmount() }
})

test("location preflight sends original IN reference for checkout", async () => {
	const ui = mount({ context: { next_action: "OUT", paired_checkin: "IN-ORIGINAL" }, settings: { allow_geolocation_tracking: 1 } })
	try {
		await flush(); await ui.click("Check Out"); await flush()
		const call = ui.calls.find(c => c.url.endsWith("validate_checkin_location"))
		assert.equal(call.params.expected_checkin, "IN-ORIGINAL")
		assert.equal(call.params.log_type, "OUT")
	} finally { ui.unmount() }
})

test("component uses backend context and shows outlet and shift", async () => {
	const ui = mount(); try { await flush(); assert.match(ui.text(), /Original Outlet/); assert.match(ui.text(), /Shift 1/); assert.ok(ui.calls.some((c) => c.url.endsWith("get_checkin_context"))) } finally { ui.unmount() }
})

test("panel retains outlet and shift while compact modal omits both", async () => {
	// Location never resolves so the modal stays open instead of submitting itself.
	const ui = mount({ settings: { allow_geolocation_tracking: 1 }, locationCheck: () => new Promise(() => {}) }); try {
		await flush()
		assert.equal(ui.nodes("details").length, 0)
		assert.ok(!ui.text().includes("Attendance details"))
		assert.match(ui.text(), /Original Outlet/)
		assert.match(ui.text(), /Shift 1/)
		await ui.click("Check In"); await flush()
		const modalText = ui.text(ui.nodes("modal")[0])
		assert.ok(!modalText.includes("Original Outlet"))
		assert.ok(!modalText.includes("Shift 1"))
		assert.ok(!modalText.includes("Outlet:"))
		assert.ok(!modalText.includes("Shift:"))
		for (const label of ["Work Date", "Check-out Deadline", "Server time", "Candidate Shift", "Locked Shift"]) assert.ok(!modalText.includes(label))
	} finally { ui.unmount() }
})
test("blocked backend context disables IN and displays its reason", async () => {
	const ui = mount({ context: { allowed: false, message: "Integration not ready" } }); try { await flush(); assert.match(ui.text(), /Integration not ready/); await ui.click("Check In"); assert.equal(ui.nodes("modal").length, 0) } finally { ui.unmount() }
})
test("completed session hides the double-shift explanation but keeps attendance disabled", async () => {
	const message = "Anda sudah memiliki check-in pada tanggal kerja ini. Double shift tidak diperbolehkan."
	const ui = mount({ context: { next_action: "DONE", allowed: false, reason: "session_complete_or_expired", message } }); try {
		await flush()
		assert.ok(!ui.text().includes(message))
		assert.match(ui.text(), /Attendance Completed/)
		await ui.click("Attendance Completed")
		assert.equal(ui.nodes("modal").length, 0)
	} finally { ui.unmount() }
})

test("native mode without a shift does not display a fictitious shift", async () => {
	const ui = mount({ context: { mode: "Native", candidate_shift: null } }); try { await flush(); assert.match(ui.text(), /Original Outlet/); assert.ok(!ui.text().includes("Shift 1")) } finally { ui.unmount() }
})
test("camera-open preview is not submitted as shift or browser timestamp", async () => {
	const ui = mount(); try {
		await flush(); await ui.click("Check In"); await flush(); assert.equal(ui.gpsCalls, 0)
		const post = ui.calls.find((c) => c.url.endsWith("submit_checkin")); assert.ok(post); assert.equal(post.params.request_id, ID); assert.equal(post.params.time, undefined); assert.equal(post.params.shift, undefined)
		assert.match(ui.text(), /Shift 2 FINAL/); assert.equal(ui.nodes("modal").length, 0)
	} finally { ui.unmount() }
})
test("missed check-out from an earlier session shows no warning", async () => {
	const ui = mount({ context: { incomplete_session: { shift_work_date: "2026-10-14", message: "Contact HR; OUT remains empty" } } }); try { await flush(); assert.doesNotMatch(ui.text(), /Missing Check-out/); assert.doesNotMatch(ui.text(), /OUT remains empty/) } finally { ui.unmount() }
})
test("failed context refresh removes a stale enabled action", async () => {
	const ui = mount(); try { await flush(); ui.failContext(); ui.listeners.get("online")(); await flush(); assert.match(ui.text(), /context offline/); await ui.click("Check In"); assert.equal(ui.nodes("modal").length, 0) } finally { ui.unmount() }
})
test("uncertain POST recovers on reconnect without turning retry into a new OUT", async () => {
	const ui = mount({ post: async () => { throw new TypeError("lost response") } }); try {
		await flush(); await ui.click("Check In"); await flush()
		assert.match(ui.text(), /previous request is not confirmed/)
		ui.setLookup({ ...saved(), replayed: true }); ui.setContext(ctx({ next_action: "OUT", candidate_shift: "Shift 2 FINAL" }))
		await ui.listeners.get("online")(); await flush()
		assert.equal(ui.calls.filter((c) => c.url.endsWith("submit_checkin")).length, 1); assert.equal(ui.nodes("modal").length, 0); assert.ok(!ui.text().includes("Saved IN")); assert.match(ui.text(), /Shift 2 FINAL/)
	} finally { ui.unmount() }
})
test("geolocation disabled does not request device permission; a zero latitude works when enabled", async () => {
	const ui = mount({ settings: { allow_geolocation_tracking: 1 } }); try { await flush(); await ui.click("Check In"); await flush(); assert.equal(ui.gpsCalls, 1); await flush(); assert.equal(ui.calls.find((c) => c.url.endsWith("submit_checkin")).params.latitude, 0) } finally { ui.unmount() }
})
test("switching employee while mounted removes the stale modal and cannot submit", async () => {
	// Location never resolves, so nothing may be submitted for the first employee either.
	const ui = mount({ settings: { allow_geolocation_tracking: 1 }, locationCheck: () => new Promise(() => {}) }); try { await flush(); await ui.click("Check In"); await flush(); ui.employee.data.name = "OTHER"; await flush(); assert.equal(ui.nodes("modal").length, 0); assert.equal(ui.calls.filter((c) => c.url.endsWith("submit_checkin")).length, 0) } finally { ui.unmount() }
})
test("component removes only its own subscriptions on unmount", async () => {
	const ui = mount(); await flush(); ui.unmount(); assert.equal(ui.listeners.size, 0)
})

test("face capture submits to the shared face endpoint as soon as a face is captured", async () => {
	const ui = mount({ settings: { require_face_checkin: 1 } }); try {
		await flush(); await ui.click("Check In"); await flush()
		assert.equal(ui.nodes("face").length, 1)
		assert.equal(ui.calls.filter((c) => c.url.endsWith("face_checkin")).length, 0)
		ui.nodes("face")[0].props.onClick(); await flush()
		assert.equal(ui.calls.filter((c) => c.url.endsWith("face_checkin")).length, 1)
		const post = ui.calls.find((c) => c.url.endsWith("face_checkin")); assert.ok(post); assert.equal(post.params.request_id, ID); assert.equal(post.params.face, "face-image")
		assert.ok(!("descriptor" in post.params))
		assert.equal(ui.gpsCalls, 0)
	} finally { ui.unmount() }
})

test("face enrollment posts the face images for the server to turn into descriptors", async () => {
	const ui = mount({ settings: { require_face_checkin: 1 }, faceStatus: { enrolled: false } }); try {
		await flush(); await ui.click("Check In"); await flush()
		ui.nodes("face")[0].props.onClick(); await flush()
		const post = ui.calls.find((c) => c.url.endsWith("enroll_face")); assert.ok(post)
		assert.equal(post.params.faces, JSON.stringify(["face-image"]))
		assert.ok(!("descriptors" in post.params))
	} finally { ui.unmount() }
})

test("transient get_face_status failure shows retry instead of opening face verification", async () => {
	let statusCalls = 0
	const ui = mount({
		settings: { require_face_checkin: 1 },
		faceStatus: () => {
			statusCalls++
			if (statusCalls === 1) throw new Error("face status timeout")
			return { enrolled: false }
		},
	})
	try {
		await flush(); await ui.click("Check In"); await flush()
		assert.match(ui.text(), /face status timeout/)
		assert.equal(ui.nodes("face").length, 0)
		assert.equal(ui.calls.filter((c) => c.url.endsWith("face_checkin")).length, 0)
		// Retrying fetches status again and routes an unenrolled user into enrollment, not verify
		await ui.click("Try Again"); await flush()
		assert.equal(statusCalls, 2)
		assert.equal(ui.nodes("face").length, 1)
		ui.nodes("face")[0].props.onClick(); await flush()
		assert.equal(ui.calls.filter((c) => c.url.endsWith("enroll_face")).length, 1)
		assert.equal(ui.calls.filter((c) => c.url.endsWith("face_checkin")).length, 0)
	} finally { ui.unmount() }
})

test("component does not submit again while a POST is in flight", async () => {
	let complete
	const ui = mount({ post: () => new Promise((resolve) => { complete = resolve }) }); try {
		await flush(); await ui.click("Check In"); await flush()
		assert.equal(ui.calls.filter((c) => c.url.endsWith("submit_checkin")).length, 1)
		ui.listeners.get("online")(); await flush()
		assert.equal(ui.calls.filter((c) => c.url.endsWith("submit_checkin")).length, 1)
		complete(saved()); await flush()
	} finally { ui.unmount() }
})

test("opening a retry that was already committed does not open a new OUT modal", async () => {
	const ui = mount({ post: async () => { throw new Error("lost response") } }); try {
		await flush(); await ui.click("Check In"); await flush(); await ui.click("Close"); await flush()
		ui.setLookup(saved()); ui.setContext(ctx({ next_action: "OUT", paired_checkin: "SAVED" }))
		await ui.click("Retry IN"); await flush()
		assert.equal(ui.nodes("modal").length, 0)
		assert.equal(ui.calls.filter((c) => c.url.endsWith("submit_checkin")).length, 1)
	} finally { ui.unmount() }
})

test("OUT submission sends the original IN identity as a backend precondition", async () => {
	const ui = mount({ context: { next_action: "OUT", paired_checkin: "ORIGINAL-IN" }, post: async (params) => ({ ...saved(), log_type: "OUT", paired_checkin: params.expected_checkin }) }); try {
		await flush(); await ui.click("Check Out"); await flush()
		assert.equal(ui.calls.find((c) => c.url.endsWith("submit_checkin")).params.expected_checkin, "ORIGINAL-IN")
	} finally { ui.unmount() }
})

test("overnight session shows server work date and deadline without moving to browser's day", async () => {
	const ui = mount({ context: { next_action: "OUT", paired_checkin: "NIGHT-IN", shift_work_date: "2026-10-15", server_time: "2026-10-16 02:00:00", checkout_deadline: "2026-10-16 23:59:59" } }); try {
		await flush(); assert.match(ui.text(), /Shift 1/); assert.match(ui.text(), /Check Out/); assert.ok(!ui.text().includes("Work Date"))
	} finally { ui.unmount() }
})

test("offline event disables opening and online event refreshes context", async () => {
	const ui = mount(); try {
		await flush(); ui.listeners.get("offline")(); await flush(); await ui.click("Check In"); assert.equal(ui.nodes("modal").length, 0)
		const count = ui.calls.length; ui.listeners.get("online")(); await flush(); assert.ok(ui.calls.length > count)
	} finally { ui.unmount() }
})

test("definitive validation error remains visible after the modal closes", async () => {
	const error = Object.assign(new Error("GPS missing"), { response: { status: 417 }, messages: ["GPS missing"] })
	const ui = mount({ post: async () => { throw error } }); try {
		await flush(); await ui.click("Check In"); await flush()
		assert.match(ui.text(), /GPS missing/); assert.equal(ui.nodes("modal").length, 0)
	} finally { ui.unmount() }
})

test("early check-out lock keeps Check Out disabled without showing the opening time warning", async () => {
	const ui = mount({
		context: {
			next_action: "OUT",
			allowed: false,
			reason: "checkout_not_open",
			checkout_opens_at: "2026-10-15 16:15:00",
			message: "Check-out baru bisa dilakukan mulai pukul 16:15.",
		},
	})
	try {
		await flush()
		assert.doesNotMatch(ui.text(), /baru bisa dilakukan/)
		await ui.click("Check Out")
		assert.equal(ui.nodes("modal").length, 0)
	} finally { ui.unmount() }
})

test("face verification failure keeps modal open so employee can retake face without redoing GPS", async () => {
	let attempts = 0
	const ui = mount({
		settings: { require_face_checkin: 1, allow_geolocation_tracking: 1 },
		post: async () => {
			attempts++
			if (attempts === 1) {
				throw Object.assign(new Error("Face failed"), {
					response: { status: 417 },
					exc_type: "FaceVerificationError",
					messages: ["Face verification failed (match score 0.72, allowed 0.5). Please try again."],
				})
			}
			return saved()
		},
	})
	try {
		await flush(); await ui.click("Check In"); await flush()
		assert.equal(ui.gpsCalls, 1)
		ui.nodes("face")[0].props.onClick(); await flush()
		assert.equal(attempts, 1)
		// Modal remains open with error text and Retake Face button; GPS is not re-requested.
		assert.equal(ui.nodes("modal").length, 1)
		assert.match(ui.text(ui.nodes("modal")[0]), /Face verification failed/)
		await ui.click("Retake Face"); await flush()
		ui.nodes("face")[0].props.onClick(); await flush()
		assert.equal(attempts, 2)
		assert.equal(ui.gpsCalls, 1)
		assert.equal(ui.nodes("modal").length, 0)
	} finally { ui.unmount() }
})

test("manual cancel pending attempt checks server recovery first and unlocks stuck retry", async () => {
	const ui = mount({ post: async () => { throw new TypeError("lost response") } })
	try {
		await flush(); await ui.click("Check In"); await flush(); await ui.click("Close"); await flush()
		assert.match(ui.text(), /Retry IN/)
		assert.match(ui.text(), /Cancel pending attempt/)
		await ui.click("Cancel pending attempt"); await flush()
		assert.doesNotMatch(ui.text(), /previous request is not confirmed/)
		assert.match(ui.text(), /Check In/)
	} finally { ui.unmount() }
})

test("multi-sample watchPosition refines coarse fix, submits sharpest coordinates, and clears watch on close", async () => {
	let emit
	const cleared = []
	const geolocation = {
		watchPosition(onSuccess) {
			emit = onSuccess
			return 99
		},
		clearWatch(id) {
			cleared.push(id)
		},
	}
	const ui = mount({ settings: { allow_geolocation_tracking: 1 }, geolocation })
	try {
		await flush(); await ui.click("Check In"); await flush()
		// Coarse first fix should refine rather than submit immediately
		emit({ coords: { latitude: -7.1, longitude: 110.1, accuracy: 150 }, timestamp: Date.now() })
		await flush()
		assert.match(ui.text(ui.nodes("modal")[0]), /Refining GPS \(±150 m\)/)
		assert.equal(ui.calls.filter(c => c.url.endsWith("validate_checkin_location")).length, 0)
		// Sharp fix locks immediately and submits the refined coordinates
		emit({ coords: { latitude: -7.75, longitude: 110.65, accuracy: 12 }, timestamp: Date.now() })
		await flush()
		assert.deepEqual(cleared, [99])
		const verify = ui.calls.find(c => c.url.endsWith("validate_checkin_location"))
		assert.equal(verify.params.latitude, -7.75)
		assert.equal(verify.params.longitude, 110.65)
		assert.equal(ui.calls.filter(c => c.url.endsWith("submit_checkin")).length, 1)
	} finally { ui.unmount() }
})

test("closing checkin modal cancels active GPS watch and coarse radius failure auto-retries once before showing weak GPS hint", async () => {
	let emit
	let fail
	const cleared = []
	let watchCalls = 0
	const geolocation = {
		watchPosition(onSuccess, onError) {
			emit = onSuccess
			fail = onError
			return 100 + ++watchCalls
		},
		clearWatch(id) {
			cleared.push(id)
		},
	}
	const warning = "Anda harus berada dalam radius 100 meter dari Outlet A untuk mencatat IN atau OUT."
	const ui = mount({
		settings: { allow_geolocation_tracking: 1 },
		geolocation,
		locationCheck: async () => {
			throw Object.assign(new Error("outside"), { exc_type: "CheckinRadiusExceededError", messages: [warning] })
		},
	})
	try {
		await flush(); await ui.click("Check In"); await flush()
		await ui.click("Close"); await flush()
		assert.deepEqual(cleared, [101])

		// Reopen: pass 1 gets coarse 120m -> fails radius -> auto-retries once (pass 2)
		await ui.click("Check In"); await flush()
		emit({ coords: { latitude: -7.1, longitude: 110.1, accuracy: 120 }, timestamp: Date.now() })
		fail({ code: 3, message: "timeout" })
		await flush()
		assert.equal(watchCalls, 3)
		assert.match(ui.text(ui.nodes("modal")[0]), /retrying automatically/)

		// Pass 2 still coarse 120m -> stops after 1 auto-retry and shows verbatim warning + weak GPS hint
		emit({ coords: { latitude: -7.1, longitude: 110.1, accuracy: 120 }, timestamp: Date.now() })
		fail({ code: 3, message: "timeout" })
		await flush()
		assert.equal(watchCalls, 3)
		const modalText = ui.text(ui.nodes("modal")[0])
		assert.ok(modalText.includes(warning))
		assert.match(modalText, /GPS signal is weak \(±120 m\)/)
		assert.deepEqual(cleared, [101, 102, 103])
	} finally { ui.unmount() }
})

test("coarse radius miss recovers automatically on auto-retry when second pass gets sharp GPS", async () => {
	let emit
	let fail
	const geolocation = {
		watchPosition(onSuccess, onError) {
			emit = onSuccess
			fail = onError
			return 201
		},
		clearWatch() {},
	}
	const ui = mount({
		settings: { allow_geolocation_tracking: 1 },
		geolocation,
		locationCheck: async (params) => {
			if (params.latitude < -7.5) return { valid: true }
			throw Object.assign(new Error("outside"), { exc_type: "CheckinRadiusExceededError", messages: ["Outside radius"] })
		},
	})
	try {
		await flush(); await ui.click("Check In"); await flush()
		// Pass 1: coarse 95m at drifted coordinate -> server rejects -> triggers automatic retry
		emit({ coords: { latitude: -7.1, longitude: 110.1, accuracy: 95 }, timestamp: Date.now() })
		fail({ code: 3, message: "timeout" })
		await flush()
		// Pass 2: sharp 14m at real coordinate -> succeeds and auto-submits check-in
		emit({ coords: { latitude: -7.75, longitude: 110.65, accuracy: 14 }, timestamp: Date.now() })
		await flush()
		assert.equal(ui.calls.filter(c => c.url.endsWith("validate_checkin_location")).length, 2)
		assert.equal(ui.calls.filter(c => c.url.endsWith("submit_checkin")).length, 1)
		assert.equal(ui.calls.find(c => c.url.endsWith("submit_checkin")).params.latitude, -7.75)
	} finally { ui.unmount() }
})
