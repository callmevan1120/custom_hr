# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Rekap Lembur PH (Non-Outlet): matriks tanggal per karyawan + akumulasi Reguler, Holiday & upah."""

from custom_hr.services.rekap_lembur import GROUP_PH, execute_rekap_lembur


def execute(filters=None):
	return execute_rekap_lembur(filters, GROUP_PH)
