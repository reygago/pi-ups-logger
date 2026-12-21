#!/usr/bin/env python3
"""Daily UPS log check and discharge history.

Run once a day (by ups-report.timer) shortly after midnight. Checks every
finished day's log that is not in the report yet, finds the times the UPS ran
on battery, and writes everything to ~/ups_logs/ups_report.json, which
ups_viewer.py serves without reading the logs itself. Then deletes daily logs
older than KEEP_MONTHS months; their log check and discharges stay in the report.

  ups_daily_report.py            check new finished days
  ups_daily_report.py --rebuild  check every remaining log again
"""
import csv
import glob
import json
import os
import sys
from datetime import date, datetime, timedelta
from math import isfinite

LOG_DIR = os.path.expanduser("~/ups_logs")
REPORT_PATH = os.path.join(LOG_DIR, "ups_report.json")
HEADER = ["Timestamp", "Status", "Input_Voltage", "Output_Voltage", "Battery_Charge",
          "Battery_Voltage", "Load_Percent", "Temp_C"]
NUMERIC_COLUMNS = HEADER[2:]

LOG_GAP_SECONDS = 10          # logger writes every ~2 s; a longer pause is a gap
SHUTDOWN_VOLTAGE = 23.0       # reference battery voltage: the viewer shows how long each outage took to reach it
FULL_BATTERY_VOLTAGE = 27.0   # battery voltage on mains when the battery is fully charged
DISCHARGE_MIN_SECONDS = 60    # shorter stretches on battery are only counted, not listed
DISCHARGE_GAP_SECONDS = 60    # a logging gap this long ends a discharge
SAG_WINDOW_SECONDS = 60       # time after switching to battery used to measure voltage sag
KEEP_MONTHS = 6               # daily logs older than this are deleted (after they are in the report)


def parse_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if isfinite(number) else None


def log_day(path):
    try:
        return date.fromisoformat(os.path.basename(path)[4:-4])
    except ValueError:
        return None


def process_file(path, day):
    """Validate one day's log and return (check, rows needed for discharge analysis)."""
    midnight = datetime.combine(day, datetime.min.time())
    day_end = midnight + timedelta(days=1)
    check = {"rows": 0, "valid_rows": 0, "bad_timestamp": 0, "missing_status": 0,
             "missing_values": 0, "wrong_day": 0, "out_of_order": 0, "header_ok": True,
             "gaps": 0, "longest_gap": 0, "longest_gap_at": None, "missing_seconds": 0,
             "first": None, "last": None}
    kept, previous, on_battery, last_time = [], None, False, None

    def add_gap(start, end):
        seconds = (end - start).total_seconds()
        if seconds <= LOG_GAP_SECONDS:
            return
        check["gaps"] += 1
        check["missing_seconds"] += seconds
        if seconds > check["longest_gap"]:
            check["longest_gap"] = seconds
            check["longest_gap_at"] = start.isoformat(sep=" ")

    with open(path, newline="", encoding="utf-8", errors="replace") as file:
        reader = csv.reader(file)
        header = next(reader, [])
        check["header_ok"] = header == HEADER
        column = {name: index for index, name in enumerate(header)}
        for raw in reader:
            if not raw:
                continue
            check["rows"] += 1
            field = lambda name: raw[column[name]].strip() if name in column and column[name] < len(raw) else ""
            try:
                timestamp = datetime.fromisoformat(field("Timestamp"))
                if timestamp.tzinfo is not None:
                    raise ValueError
            except ValueError:
                check["bad_timestamp"] += 1
                continue
            if not midnight <= timestamp < day_end:
                check["wrong_day"] += 1
                continue
            if last_time is not None and timestamp < last_time:
                check["out_of_order"] += 1
                continue
            flags = field("Status").split()
            values = {name: parse_number(field(name)) for name in NUMERIC_COLUMNS}
            problem = False
            if not flags:
                check["missing_status"] += 1
                problem = True
            if any(value is None for value in values.values()):
                check["missing_values"] += 1
                problem = True
            check["valid_rows"] += not problem

            add_gap(last_time or midnight, timestamp)
            last_time = timestamp
            check["first"] = check["first"] or timestamp.isoformat(sep=" ")
            check["last"] = timestamp.isoformat(sep=" ")

            row = (timestamp, flags, values["Input_Voltage"], values["Battery_Voltage"],
                   values["Battery_Charge"], values["Load_Percent"])
            row_on_battery = "OB" in flags if flags else on_battery
            if row_on_battery or on_battery:
                if previous is not None and not on_battery:
                    kept.append(previous)
                kept.append(row)
                previous = None
            else:
                previous = row
            on_battery = row_on_battery
    if previous is not None:
        kept.append(previous)
    add_gap(last_time or midnight, day_end)

    check["coverage"] = round(100 * (1 - check["missing_seconds"] / 86400), 2)
    issues = []
    if not check["header_ok"]:
        issues.append("unexpected header")
    for key, text in (("bad_timestamp", "rows with a bad timestamp"), ("wrong_day", "rows from another day"),
                      ("out_of_order", "rows out of order"), ("missing_status", "rows without a status"),
                      ("missing_values", "rows with missing readings")):
        if check[key]:
            issues.append(f"{check[key]} {text}")
    if check["coverage"] < 99:
        issues.append(f"only {check['coverage']} % of the day logged")
    check["issues"] = issues
    return check, kept


def summarize_discharge(event, end, ongoing):
    duration = (end - event["start"]).total_seconds()
    settled = event["settled"]
    drop_rate = None
    if settled and event["last_v"] is not None and duration >= 600:
        hours = (event["last_time"] - settled[0]).total_seconds() / 3600
        if hours > 0:
            drop_rate = round((settled[1] - event["last_v"]) / hours, 2)
    if event["outage_rows"] >= event["rows"] / 2:
        cause = "Power outage"
    elif event["high_rows"]:
        cause = "High input voltage"
    else:
        cause = "Other"
    before = event["before_v"]
    return {
        "start": event["start"].isoformat(sep=" "),
        "end": end.isoformat(sep=" "),
        "duration": duration,
        "ongoing": ongoing,
        "cause": cause,
        "started_full": None if before is None else before >= FULL_BATTERY_VOLTAGE,
        "before_v": before,
        "end_v": event["last_v"],
        "min_v": event["min_v"],
        "min_charge": event["min_charge"],
        "avg_load": round(sum(event["loads"]) / len(event["loads"]), 1) if event["loads"] else None,
        "sag": round(before - event["sag_min"], 1) if before is not None and event["sag_min"] is not None else None,
        "drop_rate": drop_rate,
        "time_to_shutdown": event["shutdown_time"],
    }


def find_discharges(rows):
    """Return (events at least DISCHARGE_MIN_SECONDS long, start times of shorter ones)."""
    events, short_starts = [], []
    current, previous_time, battery_on_mains = None, None, None

    def close(end, ongoing=False):
        summary = summarize_discharge(current, end, ongoing)
        if summary["duration"] >= DISCHARGE_MIN_SECONDS:
            events.append(summary)
        else:
            short_starts.append(summary["start"])

    for timestamp, flags, input_v, battery_v, charge, load in rows:
        if current and previous_time and (timestamp - previous_time).total_seconds() > DISCHARGE_GAP_SECONDS:
            close(current["last_time"])
            current = None
        previous_time = timestamp
        if not flags:
            continue
        if "OB" not in flags:
            if current:
                close(timestamp)
                current = None
            if battery_v is not None:
                battery_on_mains = battery_v
            continue

        if current is None:
            current = {"start": timestamp, "before_v": battery_on_mains, "rows": 0, "outage_rows": 0,
                       "high_rows": 0, "loads": [], "min_v": None, "min_charge": None, "last_v": None,
                       "sag_min": None, "settled": None, "shutdown_time": None}
        elapsed = (timestamp - current["start"]).total_seconds()
        current["rows"] += 1
        current["last_time"] = timestamp
        if input_v is not None:
            current["outage_rows"] += input_v < 50
            current["high_rows"] += input_v >= 140
        if load is not None:
            current["loads"].append(load)
        if charge is not None:
            current["min_charge"] = charge if current["min_charge"] is None else min(current["min_charge"], charge)
        if battery_v is not None:
            current["last_v"] = battery_v
            current["min_v"] = battery_v if current["min_v"] is None else min(current["min_v"], battery_v)
            if elapsed <= SAG_WINDOW_SECONDS:
                current["sag_min"] = battery_v if current["sag_min"] is None else min(current["sag_min"], battery_v)
            elif current["settled"] is None:
                current["settled"] = (timestamp, battery_v)
            if current["shutdown_time"] is None and battery_v <= SHUTDOWN_VOLTAGE:
                current["shutdown_time"] = elapsed
    if current:
        close(current["last_time"], ongoing=True)
    return events, short_starts


def load_report():
    try:
        with open(REPORT_PATH, encoding="utf-8") as file:
            report = json.load(file)
        if isinstance(report.get("days"), dict) and isinstance(report.get("events"), list):
            return report
    except (FileNotFoundError, ValueError):
        pass
    return None


def months_before(day, months):
    month_index = day.year * 12 + day.month - 1 - months
    year, month = divmod(month_index, 12)
    month += 1
    for day_of_month in range(day.day, 0, -1):
        try:
            return date(year, month, day_of_month)
        except ValueError:
            continue


def delete_old_logs(logs, report, today):
    """Delete logs older than KEEP_MONTHS months, but only days the report already has."""
    cutoff = months_before(today, KEEP_MONTHS)
    deleted = 0
    for day, path in sorted(logs.items()):
        if day >= cutoff or day.isoformat() not in report["days"]:
            continue
        try:
            os.remove(path)
        except FileNotFoundError:
            continue
        except OSError as error:
            print(f"Could not delete {path}: {error}", file=sys.stderr)
            continue
        deleted += 1
        print(f"Deleted {os.path.basename(path)} (older than {KEEP_MONTHS} months)")
    if deleted:
        print(f"{deleted} old log(s) deleted; logs from {cutoff} on are kept")


def main():
    rebuild = "--rebuild" in sys.argv[1:]
    today = date.today()
    logs = {}
    for path in glob.glob(os.path.join(LOG_DIR, "ups_*.csv")):
        day = log_day(path)
        if day is not None and day < today:
            logs[day] = path
    days = sorted(logs)

    report = load_report()
    if report is None or rebuild:
        old = report
        report = {"days": {}, "events": [], "short_starts": {}}
        if old and days:
            # Keep what the report knows about days whose logs were already deleted.
            first = days[0].isoformat()
            report["days"] = {day: check for day, check in old["days"].items() if day < first}
            report["events"] = [event for event in old["events"] if event["start"][:10] < first]
            report["short_starts"] = {day: count for day, count in old.get("short_starts", {}).items() if day < first}
        todo = days
    else:
        new = [day for day in days if day.isoformat() not in report["days"]]
        # Re-check the day before the first new day too, so a discharge that ran past midnight is joined up.
        earlier = [day for day in days if new and day < new[0]]
        todo = ([earlier[-1]] if earlier else []) + new

    if not todo:
        print("No new finished days to check.")
        delete_old_logs(logs, report, today)
        return

    rows = []
    for day in todo:
        check, kept = process_file(logs[day], day)
        report["days"][day.isoformat()] = check
        rows.extend(kept)
        print(f"{day}: {check['rows']} rows, {check['coverage']} % logged"
              + (f" ({'; '.join(check['issues'])})" if check["issues"] else ""))

    events, short_starts = find_discharges(rows)
    if todo:
        first = todo[0].isoformat()
        report["events"] = [event for event in report["events"] if event["start"][:10] < first]
        report["short_starts"] = {day: count for day, count in report["short_starts"].items() if day < first}
    report["events"] = sorted(report["events"] + events, key=lambda event: event["start"], reverse=True)
    for start in short_starts:
        report["short_starts"][start[:10]] = report["short_starts"].get(start[:10], 0) + 1
    report.update(generated=datetime.now().isoformat(sep=" ", timespec="seconds"),
                  shutdown_voltage=SHUTDOWN_VOLTAGE,
                  short_count=sum(report["short_starts"].values()))

    temporary = REPORT_PATH + ".tmp"
    with open(temporary, "w", encoding="utf-8") as file:
        json.dump(report, file, indent=1, allow_nan=False)
    os.replace(temporary, REPORT_PATH)
    print(f"{len(events)} discharges found in {len(todo)} day(s); report written to {REPORT_PATH}")
    delete_old_logs(logs, report, today)


if __name__ == "__main__":
    main()
