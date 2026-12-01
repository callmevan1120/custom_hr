import frappe


def execute():
	if not frappe.db.table_exists("Department Shift Location") or not frappe.db.has_column("Department", "shift_location"):
		return

	departments = frappe.get_all(
		"Department",
		filters={"shift_location": ["is", "set"]},
		fields=["name", "shift_location"],
	)
	for dept in departments:
		location_name = (dept.shift_location or "").strip()
		if not location_name:
			continue

		already = frappe.db.exists(
			"Department Shift Location",
			{
				"parent": dept.name,
				"parenttype": "Department",
				"parentfield": "shift_locations",
				"shift_location": location_name,
			},
		)
		if not already:
			loc = frappe.db.get_value(
				"Shift Location",
				location_name,
				["checkin_radius", "latitude", "longitude"],
				as_dict=True,
			) or frappe._dict()
			existing_count = frappe.db.count(
				"Department Shift Location",
				{"parent": dept.name, "parenttype": "Department", "parentfield": "shift_locations"},
			)
			frappe.get_doc(
				{
					"doctype": "Department Shift Location",
					"parent": dept.name,
					"parenttype": "Department",
					"parentfield": "shift_locations",
					"idx": existing_count + 1,
					"shift_location": location_name,
					"checkin_radius": loc.get("checkin_radius") or 0,
					"latitude": loc.get("latitude") or 0,
					"longitude": loc.get("longitude") or 0,
				}
			).insert(ignore_permissions=True)

		frappe.db.set_value("Department", dept.name, "shift_location", None, update_modified=False)
