<template>
	<BaseLayout :pageTitle="__('Leaves & Holidays')">
		<template #body>
			<div class="flex flex-col items-center mt-7 mb-7 py-4">
				<LeaveBalance v-if="showLeaveBalance" />

				<div :class="[showLeaveBalance ? 'mt-5' : '', 'w-full']">
					<LeaveUsageSummary />
				</div>

				<div class="flex flex-col gap-7 mt-5 px-4 w-full">
					<router-link :to="{ name: 'LeaveApplicationFormView' }" v-slot="{ navigate }">
						<Button @click="navigate" variant="solid" class="py-5 text-base w-full">
							{{ __("Request a Leave") }}
						</Button>
					</router-link>
					<div>
						<div class="flex flex-row justify-between items-center">
							<div class="text-lg text-gray-800 font-bold">{{ __("Recent Leaves") }}</div>
							<router-link
								v-if="!showLeaveBalance"
								:to="{ name: 'LeaveApplicationListView' }"
								v-slot="{ navigate }"
							>
								<div
									@click="navigate"
									class="text-sm text-gray-800 font-semibold cursor-pointer underline underline-offset-2"
								>
									{{ __("View Leave History") }}
								</div>
							</router-link>
						</div>
						<RequestList
							:component="markRaw(LeaveRequestItem)"
							:items="myLeaves.data"
							:addListButton="true"
							listButtonRoute="LeaveApplicationListView"
						/>
					</div>
					<Holidays />
				</div>
			</div>
		</template>
	</BaseLayout>
</template>

<script setup>
import { computed, markRaw, watch } from "vue"

import BaseLayout from "@/components/BaseLayout.vue"
import LeaveBalance from "@/components/LeaveBalance.vue"
import LeaveUsageSummary from "@/components/LeaveUsageSummary.vue"
import RequestList from "@/components/RequestList.vue"
import LeaveRequestItem from "@/components/LeaveRequestItem.vue"
import Holidays from "@/components/Holidays.vue"

import { leaveBalance, myLeaves } from "@/data/leaves"
import { settings } from "@/data/settings"

const showLeaveBalance = computed(() => Boolean(settings.data?.show_leave_balance_in_mobile_app))

watch(
	showLeaveBalance,
	(show) => {
		if (show) leaveBalance.reload()
	},
	{ immediate: true }
)
</script>
