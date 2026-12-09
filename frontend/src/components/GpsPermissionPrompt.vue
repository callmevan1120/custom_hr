<template>
	<Dialog v-model="showDialog">
		<template #body-title>
			<div class="flex items-center gap-2">
				<span
					class="inline-flex h-8 w-8 items-center justify-center rounded-full bg-orange-100 text-orange-600"
				>
					<FeatherIcon name="map-pin" class="h-4 w-4" />
				</span>
				<h2 class="text-lg font-bold text-gray-900">{{ __("GPS Access Required") }}</h2>
			</div>
		</template>
		<template #body-content>
			<div class="space-y-2 text-sm text-gray-700">
				<p>{{ __(errorMessageKey) }}</p>
				<p class="text-xs text-gray-500">
					{{ __("GPS is needed to verify your location when checking in or out.") }}
				</p>
			</div>
		</template>
		<template #actions>
			<div class="flex w-full gap-2">
				<Button
					variant="subtle"
					class="w-1/2 py-5"
					:disabled="checking"
					@click="showDialog = false"
				>
					{{ __("Close") }}
				</Button>
				<Button
					variant="solid"
					class="w-1/2 py-5"
					:loading="checking"
					@click="verifyGps"
				>
					<template #prefix>
						<FeatherIcon name="refresh-cw" class="w-4" />
					</template>
					{{ __("Try Again") }}
				</Button>
			</div>
		</template>
	</Dialog>
</template>

<script setup>
import { inject, onBeforeUnmount, onMounted, ref, watch } from "vue"
import { Button, Dialog, FeatherIcon } from "frappe-ui"

import { session } from "@/data/session"
import { settings } from "@/data/settings"
import { logClientEvent } from "@/utils/activityLogger"
import { checkGpsAvailability, GPS_REASON_MESSAGES } from "@/utils/gpsCheck"

const __ = inject("$translate", (text) => text)

const showDialog = ref(false)
const checking = ref(false)
const errorMessageKey = ref(GPS_REASON_MESSAGES.unknown)

let initialChecked = false
let checkGeneration = 0
let disposed = false

async function verifyGps() {
	if (disposed || !session.isLoggedIn || !settings.data?.allow_geolocation_tracking) {
		showDialog.value = false
		return
	}
	const generation = ++checkGeneration
	checking.value = true
	try {
		const result = await checkGpsAvailability()
		if (disposed || generation !== checkGeneration) return
		if (result.ok) {
			showDialog.value = false
		} else {
			errorMessageKey.value = result.messageKey || GPS_REASON_MESSAGES.unknown
			showDialog.value = true
			logClientEvent({
				action: "client.gps_launch_check_failed",
				category: "Location",
				level: "Warning",
				summary: `GPS check failed: ${result.reason || "unknown"}`,
				error_type: "GpsUnavailable",
				error_message: result.messageKey || "",
				metadata: { reason: result.reason || "unknown" },
			})
		}
	} finally {
		if (!disposed && generation === checkGeneration) {
			checking.value = false
		}
	}
}

watch(
	[() => session.isLoggedIn, () => settings.data?.allow_geolocation_tracking],
	([loggedIn, geoEnabled]) => {
		if (!loggedIn || !geoEnabled) {
			initialChecked = false
			showDialog.value = false
			return
		}
		if (!initialChecked) {
			initialChecked = true
			verifyGps()
		}
	},
	{ immediate: true },
)

function handleVisibilityChange() {
	if (document.visibilityState === "visible" && showDialog.value && !checking.value) {
		verifyGps()
	}
}

onMounted(() => {
	document.addEventListener("visibilitychange", handleVisibilityChange)
})

onBeforeUnmount(() => {
	disposed = true
	document.removeEventListener("visibilitychange", handleVisibilityChange)
})
</script>
