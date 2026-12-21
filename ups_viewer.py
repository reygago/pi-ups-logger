#!/usr/bin/env python3
import csv
import glob
import json
import os
from datetime import datetime, timedelta
from http.server import HTTPServer, BaseHTTPRequestHandler
from math import ceil, isfinite
from urllib.parse import urlparse, parse_qs

LOG_DIR = os.path.expanduser("~/ups_logs")
GAP_SECONDS = 10
CHART_POINT_TARGET = 3000
REPORT_PATH = os.path.join(LOG_DIR, "ups_report.json")  # written daily by ups_daily_report.py
CHART_JS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "chart.umd.js")  # Chart.js 4.4.9, served locally

HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>TS Shara UPS Voltage Monitor</title>
    <script src="/chart.umd.js" defer></script>
    <style>
        body { font-family: system-ui, sans-serif; background: #121212; color: #eee; margin: 20px; }
        .header { display: flex; flex-wrap: wrap; gap: 15px; align-items: center; margin-bottom: 15px; }
        select, button { padding: 8px 12px; font-size: 15px; background: #222; color: #fff; border: 1px solid #444; border-radius: 6px; cursor: pointer; }
        .stats { display: flex; flex-wrap: wrap; gap: 16px 24px; background: #1e1e1e; padding: 12px 18px; border-radius: 8px; margin-bottom: 15px; font-size: 14px; }
        .stat-box span { display: block; font-size: 18px; font-weight: bold; color: #4dabf7; }
        .chart-box { position: relative; background: #1e1e1e; padding: 15px; border-radius: 8px; height: 65vh; min-height: 260px; }
        .stats[hidden], .chart-box[hidden] { display: none; }
        #status:empty { display: none; }
        .log-check { margin: -5px 0 15px; font-size: 14px; color: #aaa; }
        .log-check[hidden] { display: none; }
        .log-check .warn { color: #fcc419; }
        .history { background: #1e1e1e; padding: 15px 18px; border-radius: 8px; margin-top: 15px; }
        .history h3 { margin: 0 0 4px; }
        .history p { margin: 0 0 12px; color: #aaa; font-size: 13px; }
        .table-wrap { overflow-x: auto; }
        .toggle { display: inline-block; margin-bottom: 10px; font-size: 14px; cursor: pointer; }
        table { border-collapse: collapse; width: 100%; font-size: 14px; font-variant-numeric: tabular-nums; }
        th, td { padding: 6px 10px; text-align: right; white-space: nowrap; border-bottom: 1px solid #2c2c2c; }
        th:first-child, td:first-child, th:nth-child(2), td:nth-child(2) { text-align: left; }
        th { color: #aaa; font-weight: normal; }
        td.warn { color: #ff6b6b; font-weight: bold; }
        td.ok { color: #51cf66; }
    </style>
</head>
<body>
    <div class="header">
        <h2 style="margin:0;">TS Shara UPS Monitor</h2>
        <select id="fileSelect" aria-label="Log date" disabled></select>
        <button id="refresh" type="button">Refresh</button>
    </div>
    <div class="stats" id="stats" hidden>
        <div class="stat-box">Min Input<span id="minInput"></span></div>
        <div class="stat-box">Max Input<span id="maxInput"></span></div>
        <div class="stat-box">Avg Input<span id="avgInput"></span></div>
        <div class="stat-box">Battery Events (OB)<span id="batteryEvents"></span></div>
        <div class="stat-box">Min Battery Charge<span id="minCharge"></span></div>
    </div>
    <p id="logCheck" class="log-check" hidden></p>
    <p id="status" role="status">Loading UPS logs…</p>
    <div id="chartBox" class="chart-box" hidden>
        <canvas id="voltageChart" role="img" aria-label="UPS input and output voltage and battery charge over time"></canvas>
    </div>
    <section class="history" aria-labelledby="historyTitle">
        <h3 id="historyTitle">Discharge history (all logs)</h3>
        <p id="historyNote">Loading…</p>
        <label class="toggle"><input type="checkbox" id="showHighInput"> Show switchovers caused by high input voltage</label>
        <div class="table-wrap">
            <table id="historyTable" hidden>
                <thead><tr>
                    <th>Start</th><th>Cause</th><th>Duration</th><th>Started full</th><th>Avg load</th>
                    <th>Battery V (before → end)</th><th>Lowest charge</th><th>Sag at switch</th>
                    <th>Drop rate</th><th id="shutdownHeader">Time to shutdown V</th>
                </tr></thead>
                <tbody></tbody>
            </table>
        </div>
    </section>

    <script>
        const fileSelect = document.getElementById('fileSelect');
        const stats = document.getElementById('stats');
        const statusMessage = document.getElementById('status');
        const chartBox = document.getElementById('chartBox');
        let chart = null;
        let activeRequest = null;

        async function fetchJson(url, signal) {
            const response = await fetch(url, { signal, cache: 'no-store' });
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            return response.json();
        }

        async function loadDashboard(refreshFiles = false) {
            activeRequest?.abort();
            const request = new AbortController();
            activeRequest = request;
            statusMessage.textContent = 'Loading UPS logs…';
            stats.hidden = true;
            chart?.destroy();
            chart = null;
            chartBox.hidden = true;

            try {
                if (refreshFiles) {
                    const previousFile = fileSelect.value;
                    const files = await fetchJson('/api/files', request.signal);
                    if (request.signal.aborted) return;
                    fileSelect.replaceChildren(...files.map(file =>
                        new Option(file.slice(4, -4), file)
                    ));
                    if (files.includes(previousFile)) fileSelect.value = previousFile;
                    fileSelect.disabled = files.length === 0;
                }

                const file = fileSelect.value;
                if (!file) {
                    statusMessage.textContent = 'No UPS logs are available yet.';
                    return;
                }

                const data = await fetchJson('/api/data?file=' + encodeURIComponent(file), request.signal);
                if (request.signal.aborted) return;
                const formatVoltage = value => value === null ? '—' : `${value.toFixed(1)} V`;
                document.getElementById('minInput').textContent = formatVoltage(data.min_in);
                document.getElementById('maxInput').textContent = formatVoltage(data.max_in);
                document.getElementById('avgInput').textContent = formatVoltage(data.avg_in);
                const batteryEvents = document.getElementById('batteryEvents');
                batteryEvents.textContent = data.ob_count;
                batteryEvents.style.color = data.ob_count > 0 ? '#ff6b6b' : '#51cf66';
                const minCharge = document.getElementById('minCharge');
                minCharge.textContent = data.min_charge === null ? '—' : `${data.min_charge.toFixed(0)} %`;
                minCharge.style.color = data.min_charge === null ? '' : data.min_charge < 100 ? '#fcc419' : '#51cf66';
                stats.hidden = false;

                if (![data.in_v, data.out_v, data.charge].some(values => values.some(value => value !== null))) {
                    statusMessage.textContent = 'No UPS readings for this date.';
                    return;
                }
                if (typeof Chart !== 'function') {
                    statusMessage.textContent = 'The chart library could not load. Reload the page to try again.';
                    return;
                }

                chartBox.hidden = false;
                drawChart(data);
                statusMessage.textContent = '';
            } catch (error) {
                if (request.signal.aborted) return;
                chartBox.hidden = true;
                statusMessage.textContent = 'Could not load the UPS dashboard. Try Refresh.';
                console.error(error);
            }
        }

        function drawChart(data) {
            const timeOfDay = seconds => new Date(seconds * 1000).toISOString().slice(11, 19);
            const points = values => data.elapsed.map((x, index) => ({ x, y: values[index] }));
            const limit = data.elapsed.map(x => ({ x, y: 140 }));
            if (limit.length === 1) limit.push({ x: limit[0].x + 1, y: 140 });
            const isolatedPoint = ({ dataset, dataIndex }) =>
                dataset.data[dataIndex - 1]?.y == null && dataset.data[dataIndex + 1]?.y == null ? 2 : 0;

            chart = new Chart(document.getElementById('voltageChart'), {
                type: 'line',
                data: {
                    datasets: [
                        { label: 'Input voltage', data: points(data.in_v), borderColor: '#4dabf7', pointRadius: isolatedPoint },
                        { label: 'Output voltage', data: points(data.out_v), borderColor: '#51cf66', pointRadius: isolatedPoint },
                        { label: 'Battery charge', data: points(data.charge), borderColor: '#fcc419', pointRadius: isolatedPoint, yAxisID: 'charge' },
                        { label: '140 V limit', data: limit, borderColor: '#ff8787', borderDash: [6, 4], pointRadius: 0 }
                    ]
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    animation: false,
                    parsing: false,
                    spanGaps: false,
                    elements: { line: { borderWidth: 1.5 } },
                    interaction: { mode: 'index', intersect: false, axis: 'x' },
                    scales: {
                        x: { type: 'linear', ticks: { color: '#aaa', maxTicksLimit: 10, callback: timeOfDay }, grid: { color: '#2c2c2c' } },
                        y: { title: { display: true, text: 'Voltage (V)', color: '#aaa' }, ticks: { color: '#aaa' }, grid: { color: '#2c2c2c' } },
                        charge: { position: 'right', min: 0, max: 100, title: { display: true, text: 'Battery charge (%)', color: '#aaa' }, ticks: { color: '#aaa' }, grid: { drawOnChartArea: false } }
                    },
                    plugins: {
                        legend: { labels: { color: '#eee' } },
                        tooltip: {
                            filter: item => item.datasetIndex < 3 && item.parsed.y !== null,
                            callbacks: {
                                title: items => items.length ? timeOfDay(items[0].parsed.x) : '',
                                label: item => item.dataset.yAxisID === 'charge'
                                    ? `${item.dataset.label}: ${item.parsed.y.toFixed(0)} %`
                                    : `${item.dataset.label}: ${item.parsed.y.toFixed(1)} V`
                            }
                        }
                    }
                }
            });
        }
        let historyData = null;
        const formatDuration = seconds => {
            if (seconds === null) return '—';
            const m = Math.round(seconds / 60);
            return m >= 60 ? `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, '0')} min` : `${m} min`;
        };

        async function loadHistory() {
            try {
                historyData = await fetchJson('/api/report');
            } catch (error) {
                historyData = null;
                document.getElementById('historyTable').hidden = true;
                document.getElementById('historyNote').textContent = 'Could not load the discharge history. Try Refresh.';
                console.error(error);
            }
            renderLogCheck();
            if (historyData) renderHistory();
        }

        function renderLogCheck() {
            const line = document.getElementById('logCheck');
            const file = fileSelect.value;
            if (!historyData || !file) { line.hidden = true; return; }
            const day = file.slice(4, -4);
            const check = historyData.days?.[day];
            line.replaceChildren();
            if (!check) {
                line.textContent = historyData.missing
                    ? 'Log check: the daily report has not run yet.'
                    : 'Log check: this day is checked by the daily report after midnight.';
            } else {
                const gapText = check.gaps
                    ? `${check.gaps} gap${check.gaps === 1 ? '' : 's'} (longest ${formatDuration(check.longest_gap)} at ${check.longest_gap_at.slice(11, 16)})`
                    : 'no gaps';
                line.append(`Log check: ${check.rows.toLocaleString()} rows · ${check.coverage} % of the day logged · ${gapText} · `);
                const result = document.createElement('span');
                result.textContent = check.issues.length ? check.issues.join(', ') : 'no problems found';
                if (check.issues.length) result.className = 'warn';
                line.append(result);
            }
            line.hidden = false;
        }

        function renderHistory() {
            const note = document.getElementById('historyNote');
            const table = document.getElementById('historyTable');
            {
                const data = historyData;
                if (data.missing) {
                    table.hidden = true;
                    note.textContent = 'No discharge history yet: the daily report (ups_daily_report.py) has not run.';
                    return;
                }
                const showHighInput = document.getElementById('showHighInput').checked;
                const events = data.events.filter(event => showHighInput || event.cause !== 'High input voltage');
                const hiddenCount = data.events.length - events.length;
                const minutes = formatDuration;
                const volts = value => value === null ? '—' : value.toFixed(1);
                const cell = (text, className) => {
                    const td = document.createElement('td');
                    td.textContent = text;
                    if (className) td.className = className;
                    return td;
                };
                const limit = data.shutdown_voltage;
                document.getElementById('shutdownHeader').textContent = `Time to ${limit.toFixed(1)} V`;
                table.tBodies[0].replaceChildren(...events.map(event => {
                    const tr = document.createElement('tr');
                    const belowLimit = event.end_v !== null && event.end_v < limit;
                    tr.append(
                        cell(event.start.slice(0, 16) + (event.ongoing ? ' (still on battery at midnight)' : '')),
                        cell(event.cause),
                        cell(minutes(event.duration)),
                        cell(event.started_full === null ? '—' : event.started_full ? 'Yes' : 'No'),
                        cell(event.avg_load === null ? '—' : `${event.avg_load.toFixed(1)} %`),
                        cell(`${volts(event.before_v)} → ${volts(event.end_v)} V`, belowLimit ? 'warn' : ''),
                        cell(event.min_charge === null ? '—' : `${event.min_charge.toFixed(0)} %`),
                        cell(event.sag === null ? '—' : `${event.sag.toFixed(1)} V`),
                        cell(event.drop_rate === null ? '—' : `${event.drop_rate.toFixed(2)} V/h`),
                        cell(event.time_to_shutdown === null ? '—' : minutes(event.time_to_shutdown),
                             event.time_to_shutdown === null ? '' : 'ok')
                    );
                    return tr;
                }));
                table.hidden = events.length === 0;
                note.textContent = (events.length
                    ? `${events.length} times on battery for at least a minute`
                    : 'No times on battery for at least a minute')
                    + (hiddenCount ? `, plus ${hiddenCount} high-input switchovers (hidden)` : '')
                    + ` and ${data.short_count} shorter stretches. Compare runtimes only between rows that started full at a similar load. `
                    + `End voltages in red went below ${limit.toFixed(1)} V. Updated daily; last update ${data.generated}.`;
            }
        }

        document.getElementById('showHighInput').addEventListener('change', () => historyData && renderHistory());
        // Draw the chart first, then load the daily report.
        async function loadAll() {
            await loadDashboard(true);
            await loadHistory();
        }
        fileSelect.addEventListener('change', () => { renderLogCheck(); loadDashboard(); });
        document.getElementById('refresh').addEventListener('click', loadAll);
        window.addEventListener('DOMContentLoaded', loadAll);
    </script>
</body>
</html>"""


def parse_voltage(value):
    try:
        voltage = float(value)
    except (TypeError, ValueError):
        return None
    return voltage if isfinite(voltage) else None


def sample_for_chart(points):
    if len(points) <= CHART_POINT_TARGET:
        return points

    # Keep both sides of every gap, plus the endpoints and extrema of each bucket.
    keep = {0, len(points) - 1}
    for i in range(1, len(points)):
        if any((before is None) != (after is None)
               for before, after in zip(points[i - 1][1:], points[i][1:])):
            keep.update((i - 1, i))

    bucket_size = ceil(len(points) / (CHART_POINT_TARGET // 6))
    for start in range(0, len(points), bucket_size):
        indices = range(start, min(start + bucket_size, len(points)))
        keep.update((indices.start, indices.stop - 1))
        for column in (1, 2, 3):
            valid = [i for i in indices if points[i][column] is not None]
            if valid:
                keep.add(min(valid, key=lambda i: points[i][column]))
                keep.add(max(valid, key=lambda i: points[i][column]))
    return [points[i] for i in sorted(keep)]


def read_log(path):
    points = []
    input_readings = []
    charge_readings = []
    ob_count = 0
    on_battery = False
    midnight = None

    with open(path, newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            try:
                timestamp = datetime.fromisoformat(row.get("Timestamp") or "")
            except ValueError:
                continue
            if timestamp.tzinfo is not None:
                continue
            if midnight is None:
                midnight = timestamp.replace(hour=0, minute=0, second=0, microsecond=0)
            elapsed = (timestamp - midnight).total_seconds()

            flags = (row.get("Status") or "").split()
            if flags:
                now_on_battery = "OB" in flags
                if now_on_battery and not on_battery:
                    ob_count += 1
                on_battery = now_on_battery

            input_voltage = parse_voltage(row.get("Input_Voltage"))
            output_voltage = parse_voltage(row.get("Output_Voltage"))
            charge = parse_voltage(row.get("Battery_Charge"))
            if charge is not None:
                charge_readings.append(charge)
            if input_voltage is not None:
                input_readings.append(input_voltage)
            if points and elapsed - points[-1][0] > GAP_SECONDS:
                points.append(((points[-1][0] + elapsed) / 2, None, None, None))
            points.append((elapsed, input_voltage, output_voltage, charge))

    sampled = sample_for_chart(points)
    return {
        "labels": [(midnight + timedelta(seconds=point[0])).strftime("%H:%M:%S") for point in sampled],
        "elapsed": [point[0] for point in sampled],
        "in_v": [point[1] for point in sampled],
        "out_v": [point[2] for point in sampled],
        "charge": [point[3] for point in sampled],
        "min_in": round(min(input_readings), 1) if input_readings else None,
        "max_in": round(max(input_readings), 1) if input_readings else None,
        "avg_in": round(sum(input_readings) / len(input_readings), 1) if input_readings else None,
        "ob_count": ob_count,
        "min_charge": min(charge_readings) if charge_readings else None,
    }


class Handler(BaseHTTPRequestHandler):
    def send_json(self, data, status=200):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(json.dumps(data, allow_nan=False).encode())

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(HTML_PAGE.encode())
        elif parsed.path == "/chart.umd.js":
            try:
                with open(CHART_JS_PATH, "rb") as file:
                    body = file.read()
            except FileNotFoundError:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/javascript; charset=utf-8")
            self.send_header("Cache-Control", "max-age=86400")
            self.end_headers()
            self.wfile.write(body)
        elif parsed.path == "/api/files":
            files = sorted([os.path.basename(f) for f in glob.glob(os.path.join(LOG_DIR, "ups_*.csv"))], reverse=True)
            self.send_json(files)
        elif parsed.path == "/api/report":
            try:
                with open(REPORT_PATH, "rb") as file:
                    body = file.read()
            except FileNotFoundError:
                self.send_json({"missing": True})
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        elif parsed.path == "/api/data":
            qs = parse_qs(parsed.query)
            fname = os.path.basename(qs.get("file", [""])[0])
            if not fname.startswith("ups_") or not fname.endswith(".csv"):
                self.send_json({"error": "UPS log not found"}, 404)
                return
            try:
                data = read_log(os.path.join(LOG_DIR, fname))
            except FileNotFoundError:
                self.send_json({"error": "UPS log not found"}, 404)
                return
            self.send_json(data)
        else:
            self.send_error(404)

if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
