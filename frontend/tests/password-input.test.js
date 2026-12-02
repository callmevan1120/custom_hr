import test from "node:test"
import assert from "node:assert/strict"
import fs from "node:fs/promises"

const passwordInput = await fs.readFile(new URL("../src/components/PasswordInput.vue", import.meta.url), "utf8")
const loginView = await fs.readFile(new URL("../src/views/Login.vue", import.meta.url), "utf8")
const changePasswordView = await fs.readFile(new URL("../src/views/ChangePassword.vue", import.meta.url), "utf8")

test("PasswordInput toggles between masked and plain text with a non-submitting eye button", () => {
	assert.match(passwordInput, /:type="showPassword \? 'text' : 'password'"/)
	assert.match(passwordInput, /type="button"/)
	assert.match(passwordInput, /:name="showPassword \? 'eye-off' : 'eye'"/)
	assert.match(passwordInput, /@click="showPassword = !showPassword"/)
})

test("Login and ChangePassword use PasswordInput for every password field", () => {
	assert.match(loginView, /<PasswordInput[\s\S]*v-model="password"/)
	assert.doesNotMatch(loginView, /<Input[^>]*type="password"/)
	assert.match(changePasswordView, /<PasswordInput[\s\S]*v-model="currentPassword"/)
	assert.match(changePasswordView, /<PasswordInput[\s\S]*v-model="newPassword"/)
	assert.match(changePasswordView, /<PasswordInput[\s\S]*v-model="confirmPassword"/)
	assert.doesNotMatch(changePasswordView, /<Input[^>]*type="password"/)
})
