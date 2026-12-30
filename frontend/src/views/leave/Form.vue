<template>
	<ion-page>
		<ion-content :fullscreen="true">
			<FormView
				v-if="formFields.data"
				doctype="Leave Application"
				v-model="leaveApplication"
				:isSubmittable="true"
				:fields="formFields.data"
				:id="props.id"
				:showAttachmentView="true"
				:requireAttachment="true"
				@validateForm="validateForm"
			/>
		</ion-content>
	</ion-page>
</template>

<script setup>
import { IonPage, IonContent } from "@ionic/vue"
import { createResource } from "frappe-ui"
import { ref, watch, inject, nextTick } from "vue"

import FormView from "@/components/FormView.vue"
import { settings } from "@/data/settings"

const isLeaveBalanceVisible = () => Boolean(settings.data?.show_leave_balance_in_mobile_app)

const dayjs = inject("$dayjs")
const __ = inject("$translate")
const today = dayjs().format("YYYY-MM-DD")

const props = defineProps({
	id: {
		type: String,
		required: false,
	},
})

const sessionEmployee = inject("$employee")
const currEmployee = ref(sessionEmployee.data.name)

// reactive object to store form data
const leaveApplication = ref({})

// For existing docs, watchers fire during initial data population from the DB.
// This flag prevents setLeaveBalance() from overwriting the stored
// "leave balance before application" value during that initial load.
const isFormInitialized = ref(!props.id)
if (props.id) {
	watch(
		() => leaveApplication.value.name,
		(name) => {
			if (name && !isFormInitialized.value) {
				nextTick(() => {
					isFormInitialized.value = true
				})
			}
		}
	)
}

// get form fields
const formFields = createResource({
	url: "hrms.api.get_doctype_fields",
	params: { doctype: "Leave Application" },
	transform(data) {
		let fields = getFilteredFields(data)

		return fields.map((field) => {
			if (field.fieldname === "half_day_date") field.hidden = true

			// the server picks the approver (Outlet / Department stages, else the Employee's Leave Approver)
			if (["leave_approver", "leave_approver_name"].includes(field.fieldname)) field.hidden = true
			// a new form keeps nothing else in the Approval section (its status fields are excluded above)
			if (field.fieldname === "section_break_7" && !props.id) field.hidden = true

			if (field.fieldname === "posting_date") field.default = today

			// izin per jam: its times show only once an hourly leave type is picked (setHourly)
			if (field.fieldname === "izin_per_jam") field.hidden = true
			if (HOURLY_FIELDS.includes(field.fieldname)) field.hidden = true
			if (field.fieldname === "description") field.reqd = 1
			if (field.fieldname === "leave_balance" && !isLeaveBalanceVisible()) field.hidden = true

			return field
		})
	},
	onSuccess(_data) {
		leaveApprovalDetails.reload()
		leaveTypes.reload()
		hourlyLeaveTypes.reload()
		leaveDatePolicies.reload()
	},
})
formFields.reload()

const HOURLY_FIELDS = ["from_time", "to_time", "jam_izin"]
// fields a one-day hourly leave has no use for
const DAY_FIELDS = ["to_date", "half_day", "total_leave_days", "leave_balance"]

const hourlyLeaveTypes = createResource({
	url: "custom_hr.services.hourly_leave.get_hourly_leave_types",
	onSuccess() {
		setHourly()
	},
})

const leaveDatePolicies = createResource({
	url: "custom_hr.services.leave_date_policy.get_leave_type_date_policies",
	method: "GET",
	onSuccess() {
		applyLeaveDatePolicy()
	},
})

const leaveApprovalDetails = createResource({
	url: "hrms.api.get_leave_approval_details",
	params: { employee: currEmployee.value },
	onSuccess(data) {
		setLeaveApprovers(data)
	},
})

const leaveTypes = createResource({
	url: "custom_hr.api.get_leave_types",
	params: {
		employee: currEmployee.value,
		date: today,
	},
	onSuccess(data) {
		setLeaveTypes(data)
	},
})

// form scripts
watch(
	() => leaveApplication.value.employee,
	(employee_id) => {
		if (props.id && employee_id !== currEmployee.value) {
			// if employee is not the current user, set form as read only
			setFormReadOnly()
		}
		currEmployee.value = employee_id
		leaveTypes.fetch({ employee: currEmployee.value, date: today })
		leaveApprovalDetails.fetch({ employee: currEmployee.value })		
	}
)
watch(
	() => leaveApplication.value.leave_type,
	(leave_type) => {
		setLeaveBalance(leave_type)
		applyLeaveDatePolicy()
	}
)

watch(
	() => [leaveApplication.value.leave_type, leaveApplication.value.from_date, leaveApplication.value.from_time, leaveApplication.value.to_time],
	() => setHourly()
)

watch(
	() => settings.data?.show_leave_balance_in_mobile_app,
	() => setHourly()
)

watch(
	() => leaveApplication.value.half_day,
	(half_day) => setHalfDayDate(half_day)
)

watch(
	() => leaveApplication.value.half_day && leaveApplication.value.half_day_date,
	() => setTotalLeaveDays()
)

watch(
	() => leaveApplication.value.from_date,
	(from_date) => {
		if (!leaveApplication.value.to_date) {
			leaveApplication.value.to_date = from_date
		}

		// fetch leave types for the selected date
		leaveTypes.fetch({
			employee: currEmployee.value,
			date: from_date,
		})
	}
)

watch(
	() => [leaveApplication.value.from_date, leaveApplication.value.to_date],
	([from_date, to_date]) => {
		updateToDateMin()
		validateDates(from_date, to_date)
		setHalfDayDateRange()
		setTotalLeaveDays()
	}
)

watch(
	() => leaveApplication.value.leave_approver,
  	(newApprover) => {
			const approverField = formFields.data.find(f => f.fieldname === "leave_approver")
			const selected = approverField?.documentList?.find(opt => opt.value === newApprover)
			if (selected) leaveApplication.value.leave_approver_name = selected.full_name
  }
)

// helper functions
function getFilteredFields(fields) {
	// reduce noise from the form view by excluding unnecessary fields
	// ex: employee and other details can be fetched from the session user
	const excludeFields = [
		"naming_series",
		"sb_other_details",
		"salary_slip",
		"letter_head",
	]

	const employeeFields = [
		"employee",
		"employee_name",
		"department",
		"company",
		"follow_via_email",
		"status",
		"posting_date",
	]

	if (!props.id) excludeFields.push(...employeeFields)

	return fields.filter((field) => !excludeFields.includes(field.fieldname))
}

function setFormReadOnly() {
	if (leaveApplication.value.leave_approver === sessionEmployee.data.user_id) return
	formFields.data.map((field) => (field.read_only = true))
}

function getSelectedDatePolicy() {
	const leave_type = leaveApplication.value.leave_type
	if (!leave_type) return null
	return leaveDatePolicies.data?.policies?.[leave_type] || null
}

function updateToDateMin() {
	if (!formFields.data || props.id) return
	const to_date_field = formFields.data.find((field) => field.fieldname === "to_date")
	if (!to_date_field) return
	const policy = getSelectedDatePolicy()
	const minFrom = policy?.min_date || undefined
	const from_date = leaveApplication.value.from_date
	if (from_date && (!minFrom || from_date >= minFrom)) {
		to_date_field.minDate = from_date
	} else {
		to_date_field.minDate = minFrom
	}
}

function applyLeaveDatePolicy() {
	if (!formFields.data || props.id) return
	const from_date_field = formFields.data.find((field) => field.fieldname === "from_date")
	if (!from_date_field) return

	const policy = getSelectedDatePolicy()
	const minDate = policy?.min_date || undefined
	from_date_field.minDate = minDate

	if (minDate) {
		if (leaveApplication.value.from_date && leaveApplication.value.from_date < minDate) {
			leaveApplication.value.from_date = ""
		}
		if (leaveApplication.value.to_date && leaveApplication.value.to_date < minDate) {
			leaveApplication.value.to_date = ""
		}
		if (leaveApplication.value.half_day_date && leaveApplication.value.half_day_date < minDate) {
			leaveApplication.value.half_day_date = ""
		}
	}

	updateToDateMin()
	validateDates(leaveApplication.value.from_date, leaveApplication.value.to_date)
}

function validateDates(from_date, to_date) {
	if (!formFields.data) return
	const from_date_field = formFields.data.find(
		(field) => field.fieldname === "from_date"
	)
	if (!from_date_field) return

	let error_message = ""
	const policy = !props.id ? getSelectedDatePolicy() : null
	const minDate = policy?.min_date || ""

	if (from_date && minDate && from_date < minDate) {
		const minLabel = dayjs(minDate).format("DD-MM-YYYY")
		error_message =
			policy.min_hari_sebelum > 0
				? __("Pengajuan {0} minimal {1} hari sebelumnya (paling cepat {2})", [
						leaveApplication.value.leave_type,
						policy.min_hari_sebelum,
						minLabel,
				  ])
				: __("Pengajuan {0} tidak diperbolehkan backdate. Pilih tanggal {1} atau setelahnya", [
						leaveApplication.value.leave_type,
						minLabel,
				  ])
	} else if (from_date && to_date && from_date > to_date) {
		error_message = __("To Date cannot be before From Date")
	}

	from_date_field.error_message = error_message
}

function setTotalLeaveDays() {
	if (!areValuesSet()) return

	const leaveDays = createResource({
		url: "hrms.hr.doctype.leave_application.leave_application.get_number_of_leave_days",
		params: {
			employee: currEmployee.value,
			leave_type: leaveApplication.value.leave_type,
			from_date: leaveApplication.value.from_date,
			to_date: leaveApplication.value.to_date,
			half_day: leaveApplication.value.half_day,
			half_day_date: leaveApplication.value.half_day_date,
		},
		onSuccess(data) {
			leaveApplication.value.total_leave_days = data
		},
	})
	leaveDays.reload()
	setLeaveBalance()
}

function setLeaveBalance() {
	if (!areValuesSet()) return
	if (!isFormInitialized.value) return

	const leaveBalance = createResource({
		url: "hrms.hr.doctype.leave_application.leave_application.get_leave_balance_on",
		params: {
			employee: currEmployee.value,
			date: leaveApplication.value.from_date,
			to_date: leaveApplication.value.to_date,
			leave_type: leaveApplication.value.leave_type,
			consider_all_leaves_in_the_allocation_period: 1,
		},
		onSuccess(data) {
			leaveApplication.value.leave_balance = data
		},
	})
	leaveBalance.reload()
}

function setHalfDayDate(half_day) {
	const half_day_date = formFields.data.find(
		(field) => field.fieldname === "half_day_date"
	)
	half_day_date.hidden = !half_day
	half_day_date.reqd = half_day

	if (!half_day) return

	if (leaveApplication.value.from_date === leaveApplication.value.to_date) {
		leaveApplication.value.half_day_date = leaveApplication.value.from_date
	} else {
		setHalfDayDateRange()
	}
}

function setHalfDayDateRange() {
	const half_day_date = formFields.data.find(
		(field) => field.fieldname === "half_day_date"
	)
	half_day_date.minDate = leaveApplication.value.from_date
	half_day_date.maxDate = leaveApplication.value.to_date
}

function setLeaveApprovers(data) {
	const leave_approver = formFields.data?.find(
		(field) => field.fieldname === "leave_approver"
	)
	leave_approver.reqd = data?.is_mandatory
	leave_approver.documentList = data?.department_approvers.map((approver) => ({
		label: approver.name,
		full_name: approver.full_name,
		value: approver.name,
	}))
	if (!leaveApplication.value.leave_approver){
		leaveApplication.value.leave_approver = data?.leave_approver
		leaveApplication.value.leave_approver_name = data?.leave_approver_name
	}
	
}

function setLeaveTypes(data) {
	const leave_type = formFields.data.find(
		(field) => field.fieldname === "leave_type"
	)
	leave_type.documentList = data?.map((leave_type) => ({
		label: leave_type,
		value: leave_type,
	}))
}

// izin per jam: one day with a start and end time; the server rounds and stores jam_izin the same way
function setHourly() {
	if (!formFields.data) return
	const doc = leaveApplication.value
	const hourly = Boolean(doc.leave_type && hourlyLeaveTypes.data?.includes(doc.leave_type))
	formFields.data.forEach((field) => {
		if (HOURLY_FIELDS.includes(field.fieldname)) {
			field.hidden = !hourly
			field.reqd = hourly && field.fieldname !== "jam_izin"
			if (field.fieldname === "jam_izin") field.read_only = true
		}
		if (DAY_FIELDS.includes(field.fieldname)) field.hidden = hourly
		if (field.fieldname === "leave_balance" && !isLeaveBalanceVisible()) field.hidden = true
	})
	if (!hourly) return
	if (doc.from_date && doc.to_date !== doc.from_date) doc.to_date = doc.from_date
	if (doc.half_day) doc.half_day = 0
	doc.jam_izin = hourlyHours(doc.from_time, doc.to_time)
}

function hourlyHours(from_time, to_time) {
	if (!(from_time && to_time)) return 0
	const minutes = (time) => time.split(":").slice(0, 2).reduce((hours, part) => hours * 60 + Number(part), 0)
	const hours = (minutes(to_time) - minutes(from_time)) / 60
	return hours > 0 ? Math.floor(hours * 2 + 0.5) / 2 : 0
}

function areValuesSet() {
	return (
		leaveApplication.value.from_date &&
		leaveApplication.value.to_date &&
		leaveApplication.value.leave_type
	)
}

function validateForm() {
	validateDates(leaveApplication.value.from_date, leaveApplication.value.to_date)
	setHalfDayDate(leaveApplication.value.half_day)
	leaveApplication.value.employee = currEmployee.value
}
</script>
