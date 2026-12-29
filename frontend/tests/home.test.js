import test from "node:test"
import assert from "node:assert/strict"
import fs from "node:fs/promises"

const home = await fs.readFile(new URL("../src/views/Home.vue", import.meta.url), "utf8")

test("SOP Grooming and Bukti Bayar BPJS are gated on the home screen", () => {
	assert.match(home, /if \(link\.route === "GroomingView"\) return Boolean\(employee\.data\?\.outlet\)/)
	assert.match(home, /if \(link\.route === "BpjsProofView"\) return isBpjsMenuVisible\(employee\.data\)/)
})

test("Home RequestPanel shows only My Requests without Team Requests tab", async () => {
	const panel = await fs.readFile(new URL("../src/components/RequestPanel.vue", import.meta.url), "utf8")
	assert.doesNotMatch(panel, /Team Requests|teamLeaves|teamClaims|teamShiftRequests|teamAttendanceRequests/)
})
