# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Rekap Lembur Outlet: matriks tanggal per kru outlet + akumulasi jam & upah."""

from custom_hr.services.rekap_lembur import GROUP_OUTLET, execute_rekap_lembur


def execute(filters=None):
	return execute_rekap_lembur(filters, GROUP_OUTLET)
