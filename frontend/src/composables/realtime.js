import { getCurrentInstance, onBeforeUnmount, reactive } from "vue"

const subscribed = reactive({})

export function useListUpdate(socket, doctype, callback) {
	subscribe(socket, doctype)
	const handler = (data) => {
		if (data.doctype == doctype) {
			callback(data.name)
		}
	}
	socket.on("list_update", handler)
	const cleanup = () => socket.off("list_update", handler)
	if (getCurrentInstance()) {
		onBeforeUnmount(cleanup)
	}
	return cleanup
}

function subscribe(socket, doctype) {
	if (subscribed[doctype]) return

	socket.emit("doctype_subscribe", doctype)
	subscribed[doctype] = true
}
