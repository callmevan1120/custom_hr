import test from "node:test"
import assert from "node:assert/strict"
import fs from "node:fs/promises"

const source = await fs.readFile(new URL("../src/views/leave/Form.vue", import.meta.url), "utf8")

test("the leave form hides the approver choice: the server routes outlet and department leave by stage", () => {
	// a picked approver was overwritten at the first stage anyway (leave_approver.hand_over_to_approver_2)
	assert.match(source, /\["leave_approver", "leave_approver_name"\]\.includes\(field\.fieldname\)\) field\.hidden = true/)
})

test("a new leave form also drops the then-empty Approval section heading", () => {
	assert.match(source, /field\.fieldname === "section_break_7" && !props\.id\) field\.hidden = true/)
})

const formView = await fs.readFile(new URL("../src/components/FormView.vue", import.meta.url), "utf8")

test("the form header names who the leave waits for, coloured by its real stage", () => {
	assert.match(formView, /leaveDetailStatus\(formModel\.value, stateField\)/)
	assert.match(formView, /guessStatusColor\(props\.doctype, workflowState\.value\)/)
})

test("loading a saved leave never blanks its stored approver name", () => {
	// the approver options can arrive after the document; an unknown approver keeps the name the server stored
	assert.match(source, /if \(selected\) leaveApplication\.value\.leave_approver_name = selected\.full_name/)
	assert.doesNotMatch(source, /leave_approver_name = selected\?\.full_name \|\| ""/)
})

const workflow = await fs.readFile(new URL("../src/composables/workflow.js", import.meta.url), "utf8")

test("the app's workflow action sheet lists each action once, like the Working Calendar", () => {
	assert.match(workflow, /\.map\(\(transition\) => transition\.action\)[^]{0,160}?\.filter\(\(action, index, actions\) => actions\.indexOf\(action\) === index\)/)
})

test("an hourly leave type swaps the dates for a start and end time, rounded like the server", () => {
	// custom_hr.services.hourly_leave.round_half_hour: nearest 30 minutes, a quarter hour rounding up
	assert.match(source, /Math\.floor\(hours \* 2 \+ 0\.5\) \/ 2/)
	assert.match(source, /const DAY_FIELDS = \["to_date", "half_day", "total_leave_days", "leave_balance"\]/)
	assert.match(source, /if \(DAY_FIELDS\.includes\(field\.fieldname\)\) field\.hidden = hourly/)
})

const formField = await fs.readFile(new URL("../src/components/FormField.vue", import.meta.url), "utf8")

test("a Time field renders as a native time input (frappe-ui's Input has no time type)", () => {
	assert.match(formField, /<input\s+v-else-if="props\.fieldtype === 'Time'"\s+type="time"/)
})

const leaveDashboard = await fs.readFile(new URL("../src/views/leave/Dashboard.vue", import.meta.url), "utf8")
const requestActionSheet = await fs.readFile(new URL("../src/components/RequestActionSheet.vue", import.meta.url), "utf8")
const leavesData = await fs.readFile(new URL("../src/data/leaves.js", import.meta.url), "utf8")

test("mobile app leave balance views and fetches obey HR Settings show_leave_balance_in_mobile_app", () => {
	assert.match(leaveDashboard, /<LeaveBalance v-if="showLeaveBalance" \/>/)
	assert.match(leaveDashboard, /settings\.data\?\.show_leave_balance_in_mobile_app/)
	assert.match(source, /field\.fieldname === "leave_balance" && !isLeaveBalanceVisible\(\)\) field\.hidden = true/)
	assert.match(requestActionSheet, /field\.fieldname === "leave_balance" &&[\s\S]*!settings\.data\?\.show_leave_balance_in_mobile_app/)
	assert.match(leavesData, /if \(settings\.data\?\.show_leave_balance_in_mobile_app\) leaveBalance\.reload\(\)/)
	assert.match(leavesData, /url: "hrms\.api\.get_leave_balance_map",\s*auto: false/)
})

const fileUploader = await fs.readFile(new URL("../src/components/FileUploaderView.vue", import.meta.url), "utf8")
const composables = await fs.readFile(new URL("../src/composables/index.js", import.meta.url), "utf8")

test("leave form requires both reason (description) and attachment before submission", () => {
	assert.match(source, /if \(field\.fieldname === "description"\) field\.reqd = 1/)
	assert.match(source, /:requireAttachment="true"/)
	assert.match(formView, /if \(props\.requireAttachment && !fileAttachments\.value\.length\)/)
	assert.match(formView, /typeof val === "string" \? !val\.trim\(\) : !val/)
	assert.match(fileUploader, /props\.required \? `after:content-\['_\*'\] after:text-red-600` : ''/)
})

test("FormView waits for attachment uploads before confirming success and surfaces upload failures", () => {
	assert.match(formView, /const \{ failed \} = await uploadAllAttachments\(data\.doctype, data\.name, fileAttachments\.value\)/)
	assert.match(formView, /if \(failed\) \{[\s\S]*?lampiran gagal diunggah/)
	assert.match(composables, /reader\.onerror = \(error\) => reject\(error\)/)
})

test("leave form locks disallowed calendar dates via minDate per Leave Type and FormView blocks invalid fields", () => {
	assert.match(source, /url:\s*"custom_hr\.services\.leave_date_policy\.get_leave_type_date_policies",\s*method:\s*"GET"/)
	assert.match(source, /from_date_field\.minDate = minDate/)
	assert.match(source, /to_date_field\.minDate = /)
	assert.match(source, /leaveApplication\.value\.from_date < minDate/)
	assert.match(formView, /const invalidField = props\.fields\.find\(\(field\) => !field\.hidden && field\.error_message\)/)
	assert.match(formField, /:min="props\.minDate"/)
})

test("FormView surfaces all server error messages cleanly instead of only messages[0]", () => {
	assert.match(formView, /error\?\.messages\?\.filter\(Boolean\)\.join\("\\n"\)/)
	assert.doesNotMatch(formView, /error\?\.messages\?\.\[0\]/)
})
