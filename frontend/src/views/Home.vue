<template>
	<BaseLayout>
		<template #body>
			<div class="flex flex-col items-center my-7 p-4 gap-7">
				<CheckInPanel />
				<DriverReportCard v-if="isDriver" />
				<QuickLinks :items="quickLinks" :title="__('Quick Links')" />
				<RequestPanel />
			</div>
		</template>
	</BaseLayout>
</template>

<script setup>
import { computed, inject, markRaw } from "vue"

import CheckInPanel from "@/components/CheckInPanel.vue"
import DriverReportCard from "@/components/DriverReportCard.vue"
import QuickLinks from "@/components/QuickLinks.vue"
import BaseLayout from "@/components/BaseLayout.vue"
import RequestPanel from "@/components/RequestPanel.vue"
import AttendanceIcon from "@/components/icons/AttendanceIcon.vue"
import ShiftIcon from "@/components/icons/ShiftIcon.vue"
import LeaveIcon from "@/components/icons/LeaveIcon.vue"
import ExpenseIcon from "@/components/icons/ExpenseIcon.vue"
import GroomingIcon from "@/components/icons/GroomingIcon.vue"
import BpjsIcon from "@/components/icons/BpjsIcon.vue"
import OvertimeIcon from "@/components/icons/OvertimeIcon.vue"
import SalaryIcon from "@/components/icons/SalaryIcon.vue"
import { isBpjsMenuVisible } from "@/utils/bpjsProof"

const __ = inject("$translate")
const employee = inject("$employee")

const links = [
	{
		icon: markRaw(GroomingIcon),
		title: __("SOP Grooming"),
		route: "GroomingView",
	},
	{
		icon: markRaw(BpjsIcon),
		title: __("Bukti Bayar BPJS"),
		route: "BpjsProofView",
	},
	{
		icon: markRaw(OvertimeIcon),
		title: __("Request Overtime"),
		route: "OvertimeView",
	},
	{
		icon: markRaw(LeaveIcon),
		title: __("Request Leave"),
		route: "LeaveApplicationFormView",
	},
	{
		icon: markRaw(AttendanceIcon),
		title: __("Request Attendance"),
		route: "AttendanceRequestFormView",
	},
	{
		icon: markRaw(ShiftIcon),
		title: __("Request a Shift"),
		route: "ShiftRequestFormView",
	},
	{
		icon: markRaw(ExpenseIcon),
		title: __("Claim an Expense"),
		route: "ExpenseClaimFormView",
	},
	{
		icon: markRaw(SalaryIcon),
		title: __("View Salary Slips"),
		route: "SalarySlipsDashboard",
	},
]
// SOP Grooming is for outlet employees only; Bukti Bayar BPJS follows Payroll Settings schedule for outlet crew.
const quickLinks = computed(() =>
	links.filter((link) => {
		if (link.route === "GroomingView") return Boolean(employee.data?.outlet)
		if (link.route === "BpjsProofView") return isBpjsMenuVisible(employee.data)
		return true
	}),
)
// same rule as the server (custom_hr.api.driver_report.is_driver)
const isDriver = computed(() => (employee.data?.designation || "").toUpperCase().includes("DRIVER"))
</script>
