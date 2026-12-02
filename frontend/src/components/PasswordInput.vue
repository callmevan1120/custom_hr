<template>
	<div class="block" :class="$attrs.class">
		<label v-if="label" :for="inputId" class="mb-2 block text-sm leading-4 text-gray-700">
			{{ label }}
		</label>
		<div class="relative flex items-center">
			<Input
				v-bind="forwardedAttrs"
				:id="inputId"
				class="w-full"
				:type="showPassword ? 'text' : 'password'"
				:placeholder="placeholder"
				:inputClass="['pr-9', inputClass]"
				:modelValue="modelValue"
				@update:modelValue="emit('update:modelValue', $event)"
			/>
			<button
				type="button"
				class="absolute right-2.5 flex items-center justify-center rounded p-1 text-gray-500 hover:text-gray-800 focus:outline-none"
				:aria-label="showPassword ? __('Hide password') : __('Show password')"
				:aria-pressed="showPassword"
				@click="showPassword = !showPassword"
			>
				<FeatherIcon :name="showPassword ? 'eye-off' : 'eye'" class="h-4 w-4" />
			</button>
		</div>
	</div>
</template>

<script setup>
import { FeatherIcon, Input } from "frappe-ui"
import { computed, inject, ref, useAttrs, useId } from "vue"

defineOptions({ inheritAttrs: false })

defineProps({
	label: { type: String, default: "" },
	placeholder: { type: String, default: "" },
	inputClass: { type: [String, Array, Object], default: "" },
	modelValue: { type: [String, Number], default: "" },
})

const emit = defineEmits(["update:modelValue"])
const __ = inject("$translate", (s) => s)
const attrs = useAttrs()
const showPassword = ref(false)
const generatedId = useId()
const inputId = computed(() => attrs.id || generatedId)
const forwardedAttrs = computed(() => {
	const { class: _class, id: _id, ...rest } = attrs
	return rest
})
</script>
