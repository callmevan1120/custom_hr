#!/usr/bin/env python3
"""Pull attendance events from a Hikvision / Fingerspot Vivo (ISAPI) device on LAN
and sync them to Frappe HRMS (`custom_hr.api.biometric.sync_hikvision_events`).

Uses only the Python 3 standard library (no pip packages required).
"""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

VALID_MINORS = {1, 38, 75}  # 1=Card, 38=Fingerprint, 75=Face verify pass
PAGE_SIZE = 30
BATCH_SIZE = 100
DEFAULT_LOOKBACK_DAYS = 1
DEFAULT_OVERLAP_MINUTES = 5


def load_config(path: Path) -> dict:
	cfg: dict = {}
	if path.exists():
		cfg = json.loads(path.read_text(encoding="utf-8"))

	env_map = {
		"device_url": "DEVICE_URL",
		"device_user": "DEVICE_USER",
		"device_pass": "DEVICE_PASS",
		"hrms_url": "HRMS_URL",
		"hrms_api_key": "HRMS_API_KEY",
		"hrms_api_secret": "HRMS_API_SECRET",
		"state_file": "STATE_FILE",
		"debounce_minutes": "DEBOUNCE_MINUTES",
		"poll_seconds": "POLL_SECONDS",
		"lookback_days": "LOOKBACK_DAYS",
	}
	for key, env_name in env_map.items():
		val = os.environ.get(env_name)
		if val not in (None, ""):
			cfg[key] = val

	cfg["device_url"] = str(cfg.get("device_url") or "").rstrip("/")
	cfg["hrms_url"] = str(cfg.get("hrms_url") or "").rstrip("/")
	cfg["debounce_minutes"] = int(cfg.get("debounce_minutes", 10))
	cfg["poll_seconds"] = int(cfg.get("poll_seconds", 60))
	cfg["lookback_days"] = int(cfg.get("lookback_days", DEFAULT_LOOKBACK_DAYS))
	cfg["state_file"] = str(cfg.get("state_file") or (path.parent / "hikvision_sync_state.json"))
	return cfg


def build_device_opener(device_url: str, user: str, password: str) -> urllib.request.OpenerDirector:
	mgr = urllib.request.HTTPPasswordMgrWithDefaultRealm()
	mgr.add_password(None, device_url + "/", user, password)
	return urllib.request.build_opener(urllib.request.HTTPDigestAuthHandler(mgr))


def device_get_text(opener: urllib.request.OpenerDirector, url: str, timeout: int = 10) -> str:
	with opener.open(url, timeout=timeout) as resp:
		return resp.read().decode("utf-8", errors="replace")


def device_post_json(opener: urllib.request.OpenerDirector, url: str, payload: dict, timeout: int = 15) -> dict:
	data = json.dumps(payload).encode("utf-8")
	req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
	with opener.open(req, timeout=timeout) as resp:
		return json.loads(resp.read().decode("utf-8"))


def get_device_identity(opener: urllib.request.OpenerDirector, device_url: str) -> dict:
	xml_text = device_get_text(opener, f"{device_url}/ISAPI/System/deviceInfo")
	root = ET.fromstring(xml_text)

	def find_text(tag: str) -> str:
		for elem in root.iter():
			if elem.tag.split("}")[-1] == tag and elem.text:
				return elem.text.strip()
		return ""

	mac = find_text("macAddress")
	serial = find_text("serialNumber")
	model = find_text("model")
	return {
		"mac": mac,
		"serial": serial,
		"model": model,
		# Match Push webhook canonical key (MAC address) so push + pull deduplicate identically.
		"device_id": mac or serial or re.sub(r"^https?://", "", device_url),
	}


def fetch_acs_events(
	opener: urllib.request.OpenerDirector,
	device_url: str,
	start_iso: str,
	end_iso: str,
	*,
	after_serial: int | None = None,
) -> list[dict]:
	url = f"{device_url}/ISAPI/AccessControl/AcsEvent?format=json"
	search_id = f"sync-{int(time.time())}"
	pos = 0
	events: list[dict] = []

	while True:
		payload = {
			"AcsEventCond": {
				"searchID": search_id,
				"searchResultPosition": pos,
				"maxResults": PAGE_SIZE,
				"major": 5,
				"minor": 0,
				"startTime": start_iso,
				"endTime": end_iso,
			}
		}
		resp = device_post_json(opener, url, payload)
		acs = resp.get("AcsEvent") or {}
		batch = acs.get("InfoList") or []
		for item in batch:
			minor = item.get("minor")
			emp_no = str(item.get("employeeNoString") or item.get("employeeNo") or "").strip()
			serial = item.get("serialNo")
			if minor not in VALID_MINORS or not emp_no:
				continue
			if after_serial is not None and isinstance(serial, int) and serial <= after_serial:
				continue
			events.append(item)

		if acs.get("responseStatusStrg") != "MORE" or not batch:
			break
		pos += len(batch)

	events.sort(key=lambda e: (str(e.get("time") or ""), int(e.get("serialNo") or 0)))
	return events


def export_users_csv(opener: urllib.request.OpenerDirector, device_url: str, output_csv: Path) -> int:
	url = f"{device_url}/ISAPI/AccessControl/UserInfo/Search?format=json"
	pos = 0
	users: list[dict] = []
	while True:
		resp = device_post_json(
			opener,
			url,
			{"UserInfoSearchCond": {"searchID": "export-users", "searchResultPosition": pos, "maxResults": PAGE_SIZE}},
		)
		block = resp.get("UserInfoSearch") or {}
		batch = block.get("UserInfo") or []
		users.extend(batch)
		if block.get("responseStatusStrg") != "MORE" or not batch:
			break
		pos += len(batch)

	with output_csv.open("w", newline="", encoding="utf-8") as fh:
		writer = csv.writer(fh)
		writer.writerow(["attendance_device_id", "device_name", "num_of_face", "num_of_fp", "num_of_card"])
		for user in sorted(users, key=lambda u: str(u.get("employeeNo") or "")):
			writer.writerow([
				user.get("employeeNo", ""),
				user.get("name", ""),
				user.get("numOfFace", 0),
				user.get("numOfFP", 0),
				user.get("numOfCard", 0),
			])
	return len(users)


def post_to_hrms(cfg: dict, events: list[dict], device_id: str) -> dict:
	url = f"{cfg['hrms_url']}/api/method/custom_hr.api.biometric.sync_hikvision_events"
	auth = f"token {cfg['hrms_api_key']}:{cfg['hrms_api_secret']}"
	totals = {"created": 0, "skipped": 0, "ignored": 0, "errors": 0, "results": []}

	for i in range(0, len(events), BATCH_SIZE):
		chunk = events[i : i + BATCH_SIZE]
		body = json.dumps(
			{
				"events": chunk,
				"device_id": device_id,
				"debounce_minutes": cfg["debounce_minutes"],
			}
		).encode("utf-8")
		req = urllib.request.Request(
			url,
			data=body,
			headers={"Content-Type": "application/json", "Authorization": auth},
			method="POST",
		)
		with urllib.request.urlopen(req, timeout=30) as resp:
			payload = json.loads(resp.read().decode("utf-8"))
		msg = payload.get("message") or {}
		for key in ("created", "skipped", "ignored", "errors"):
			totals[key] += int(msg.get(key) or 0)
		totals["results"].extend(msg.get("results") or [])

	return totals


def load_state(path: Path) -> dict:
	if not path.exists():
		return {}
	try:
		return json.loads(path.read_text(encoding="utf-8"))
	except (OSError, ValueError):
		return {}


def save_state(path: Path, state: dict) -> None:
	path.parent.mkdir(parents=True, exist_ok=True)
	tmp = path.with_suffix(path.suffix + ".tmp")
	tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
	os.replace(tmp, path)


def format_local_iso(dt: datetime) -> str:
	return dt.astimezone().replace(microsecond=0).isoformat()


def run_sync_once(cfg: dict, *, since: str | None = None, dry_run: bool = False) -> int:
	for req_key in ("device_url", "device_user", "device_pass"):
		if not cfg.get(req_key):
			raise SystemExit(f"Konfigurasi '{req_key}' wajib diisi.")
	if not dry_run:
		for req_key in ("hrms_url", "hrms_api_key", "hrms_api_secret"):
			if not cfg.get(req_key):
				raise SystemExit(f"Konfigurasi '{req_key}' wajib diisi.")

	opener = build_device_opener(cfg["device_url"], cfg["device_user"], cfg["device_pass"])
	identity = get_device_identity(opener, cfg["device_url"])
	state_path = Path(cfg["state_file"])
	state = load_state(state_path)

	now_local = datetime.now().astimezone()
	end_iso = format_local_iso(now_local + timedelta(minutes=5))
	after_serial: int | None = None

	if since:
		start_iso = since
	elif state.get("last_time"):
		last_dt = datetime.fromisoformat(state["last_time"])
		start_iso = format_local_iso(last_dt - timedelta(minutes=DEFAULT_OVERLAP_MINUTES))
		if isinstance(state.get("last_serial_no"), int):
			after_serial = state["last_serial_no"]
	else:
		start_iso = format_local_iso(now_local - timedelta(days=cfg["lookback_days"]))

	events = fetch_acs_events(opener, cfg["device_url"], start_iso, end_iso, after_serial=after_serial)
	print(
		f"[{now_local.strftime('%Y-%m-%d %H:%M:%S')}] Device {identity['model']} ({identity['device_id']}): "
		f"{len(events)} valid event(s) since {start_iso}"
	)

	if not events:
		return 0

	if dry_run:
		for ev in events:
			print(
				f"  DRY-RUN serial={ev.get('serialNo')} minor={ev.get('minor')} "
				f"emp={ev.get('employeeNoString')} time={ev.get('time')} name={ev.get('name', '')}"
			)
		return 0

	totals = post_to_hrms(cfg, events, identity["device_id"])
	print(
		f"  HRMS result: created={totals['created']} skipped={totals['skipped']} "
		f"ignored={totals['ignored']} errors={totals['errors']}"
	)

	unmapped = sorted({
		r.get("employee_device_id")
		for r in totals["results"]
		if r.get("reason") == "employee_not_found" and r.get("employee_device_id")
	})
	if unmapped:
		print(f"  Unmapped Attendance Device ID(s): {', '.join(unmapped)}")

	# Only advance the cursor when no batch item raised a server error.
	if totals["errors"] == 0 and not since:
		serials = [e["serialNo"] for e in events if isinstance(e.get("serialNo"), int)]
		last_serial = max(serials) if serials else state.get("last_serial_no")
		save_state(
			state_path,
			{
				"device_id": identity["device_id"],
				"last_serial_no": last_serial,
				"last_time": events[-1].get("time") or format_local_iso(now_local),
				"updated_at": format_local_iso(now_local),
			},
		)
	elif totals["errors"] > 0:
		for res in totals["results"]:
			if res.get("status") == "error":
				print(f"  ERROR: {res.get('error')}", file=sys.stderr)
		return 1

	return 0


def main() -> int:
	default_cfg = Path(__file__).with_name("hikvision_sync.json")
	parser = argparse.ArgumentParser(description="Sync Fingerspot Vivo / Hikvision ISAPI logs to Frappe HRMS.")
	parser.add_argument("--config", type=Path, default=default_cfg, help=f"Path to JSON config (default: {default_cfg})")
	parser.add_argument("--since", help="Manual backfill start ISO timestamp, e.g. 2026-12-16T00:00:00+07:00")
	parser.add_argument("--dry-run", action="store_true", help="Pull and display valid events without posting to HRMS")
	parser.add_argument("--loop", action="store_true", help="Run continuously every poll_seconds")
	parser.add_argument("--export-users", type=Path, help="Export all device users to a CSV file and exit")
	args = parser.parse_args()

	cfg = load_config(args.config)

	if args.export_users:
		opener = build_device_opener(cfg["device_url"], cfg["device_user"], cfg["device_pass"])
		count = export_users_csv(opener, cfg["device_url"], args.export_users)
		print(f"Exported {count} device users to {args.export_users}")
		return 0

	if not args.loop:
		return run_sync_once(cfg, since=args.since, dry_run=args.dry_run)

	while True:
		try:
			run_sync_once(cfg, dry_run=args.dry_run)
		except urllib.error.HTTPError as exc:
			body = exc.read().decode("utf-8", errors="replace")
			print(f"HTTP {exc.code}: {body[:400]}", file=sys.stderr)
		except Exception as exc:
			print(f"Sync failed: {exc}", file=sys.stderr)
		time.sleep(max(10, cfg["poll_seconds"]))


if __name__ == "__main__":
	raise SystemExit(main())
