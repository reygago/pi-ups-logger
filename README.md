# pi-ups-logger

## Motivation

I bought a TS Shara UPS (no-break) to protect my computer from power cuts at home. Soon it
was beeping and switching to battery several times a day, even when the air fryer or the pool
pump was turned on. To find out what was going on, I connected the UPS's USB port to an old
Raspberry Pi 3 and started logging its readings.

The logs showed the problem was the mains itself: the voltage kept rising to around 140 V
and above, and each time the UPS switched to battery to protect the computer. With that data
I called the power company, which sent a crew the same day. They found the problem affects the
whole street. This repository is the monitor that came out of it, cleaned up so anyone can
build one. More in the [original post](https://lnkd.in/p/gX8aBEDq) (in Portuguese).

## What this is

Turn a Raspberry Pi into a small, always-on monitor for a UPS (no-break). The Pi reads the
UPS over USB every 2 seconds, keeps one CSV log per day, and serves a dashboard on your
local network with voltages, battery charge and a history of every time the UPS ran on
battery.

![Dashboard showing input and output voltage, battery charge and the discharge history](docs/dashboard.png)

Everything stays on the Pi: the logs, the dashboard and its chart library are all local,
and nothing is sent to any outside service.

It was built for a **TS Shara** UPS (Senoid line, Megatec protocol), but any UPS that
[NUT (Network UPS Tools)](https://networkupstools.org/) supports should work, with the NUT
configuration adjusted for it.

## Contents

- [What it does](#what-it-does)
- [What you need](#what-you-need)
- [1. Write Raspberry Pi OS to the SD card](#1-write-raspberry-pi-os-to-the-sd-card)
- [2. Start the Pi and connect to it](#2-start-the-pi-and-connect-to-it)
- [3. Install and configure NUT](#3-install-and-configure-nut)
- [4. Check the UPS with `upsc`](#4-check-the-ups-with-upsc)
- [5. Install the logger, dashboard and daily report](#5-install-the-logger-dashboard-and-daily-report)
- [6. Use the dashboard](#6-use-the-dashboard)
- [Files and data](#files-and-data)
- [Maintenance and troubleshooting](#maintenance-and-troubleshooting)
- [Notes about the battery readings](#notes-about-the-battery-readings)

## What it does

| Part | File | Runs as | What it does |
|---|---|---|---|
| Logger | `ups_logger.sh` | `ups-logger.service` | Asks NUT for the UPS status every 2 s and appends a line to `~/ups_logs/ups_YYYY-MM-DD.csv` |
| Dashboard | `ups_viewer.py` | `ups-viewer.service` | Web page on port 8080: chart of input/output voltage and battery charge per day, daily stats, log check, discharge history |
| Daily report | `ups_daily_report.py` | `ups-report.timer` (every day at 00:10) | Checks the previous day's log for gaps and bad rows, finds every period on battery, and saves the results to `~/ups_logs/ups_report.json` so the dashboard loads quickly. Then deletes daily logs older than 6 months |

Each CSV line has: `Timestamp, Status, Input_Voltage, Output_Voltage, Battery_Charge,
Battery_Voltage, Load_Percent, Temp_C`.

This project only **monitors**. It does not shut the Pi down when the battery runs low (see
[Notes about the battery readings](#notes-about-the-battery-readings)).

## What you need

| Item | Notes |
|---|---|
| Raspberry Pi | Developed on a Raspberry Pi 3 Model B; a Pi 4 or 5 also works. The software is light (under 100 MB of RAM) |
| Power supply for the Pi | The official one for your model. Plug it into a **UPS outlet**, so the Pi keeps running and logging during an outage |
| microSD card | 16 GB or more. Logs grow by about 2 MB a day (about 750 MB a year). A "high endurance" card copes better with constant writing |
| USB cable from the UPS to the Pi | The data cable that came with the UPS. The TS Shara used here shows up on the Pi as an *STMicroelectronics Virtual COM Port* (USB ID `0483:5740`) |
| Network | Ethernet cable or Wi-Fi, so you can reach the Pi from your computer |
| A computer with an SD card reader | To write the operating system onto the card |

## 1. Write Raspberry Pi OS to the SD card

You prepare the card on your own computer with **Raspberry Pi Imager**. It downloads the
Raspberry Pi OS image, writes it to the card, and sets up your user, remote access (SSH) and
Wi-Fi at the same time. After that you only need to put the card in the Pi and connect to it
over the network.

1. On your computer, download **Raspberry Pi Imager** from
   <https://www.raspberrypi.com/software/> and install it.
2. Insert the microSD card into your computer and open Raspberry Pi Imager.
3. Choose what to write:
   - **Device**: your Pi model (for example *Raspberry Pi 3*).
   - **Operating system**: *Raspberry Pi OS (other)* → **Raspberry Pi OS Lite (64-bit)**.
     Lite has no desktop, which is all this needs. Imager downloads the image for you.
   - **Storage**: your microSD card. Everything on it will be erased.
4. When Imager asks whether to **customise the OS settings**, say yes and fill in:
   - **Hostname**: for example `ups-pi`. You will reach the Pi as `ups-pi.local`.
   - **Username and password**: the account you will use to log in remotely.
   - **Wi-Fi** (only if the Pi will not use an Ethernet cable): network name, password and
     your country.
   - **Locale**: your time zone. Log times use the Pi's clock, so this matters.
   - **SSH** (on the *Services* or *Remote access* page): turn it on, so you can log in
     remotely. Choose password login, or add your public key if you use SSH keys.
5. Write the card. Wait until Imager has finished writing and verifying it, then eject it.

## 2. Start the Pi and connect to it

1. Put the microSD card in the Pi.
2. Connect the USB data cable from the UPS to one of the Pi's USB ports.
3. Connect the Ethernet cable, if you use one instead of Wi-Fi.
4. Plug the Pi's power supply into a UPS outlet. The Pi starts up; the first boot takes a
   few minutes while it applies the settings from Imager.
5. From your computer, log in with the hostname and username you chose:

   ```bash
   ssh your-user@ups-pi.local
   ```

   If `ups-pi.local` is not found, look up the Pi's IP address in your router's list of
   connected devices and use `ssh your-user@192.168.x.y` instead.
6. Bring the system up to date:

   ```bash
   sudo apt update && sudo apt full-upgrade -y
   sudo reboot
   ```

## 3. Install and configure NUT

NUT talks to the UPS and makes its readings available through the `upsc` command.

1. Install NUT and git:

   ```bash
   sudo apt install -y nut git
   ```

2. Check that the Pi sees the UPS:

   ```bash
   lsusb
   ls -l /dev/serial/by-id/
   ```

   For the TS Shara, `lsusb` shows `0483:5740 STMicroelectronics Virtual COM Port`, and
   `/dev/serial/by-id/` has a link like
   `usb-STMicroelectronics_STM32_Virtual_ComPort_00000000001A-if00 -> ../../ttyACM0`.
   Note that name; the number in it may differ on your UPS.

3. Get this repository onto the Pi:

   ```bash
   cd ~
   git clone https://github.com/reygago/pi-ups-logger.git
   cd pi-ups-logger
   ```

   (Or copy the folder from your computer with `scp -r pi-ups-logger your-user@ups-pi.local:~`.)

4. Install the two NUT configuration files from the `nut/` folder:

   ```bash
   sudo cp nut/nut.conf nut/ups.conf /etc/nut/
   sudo nano /etc/nut/ups.conf
   ```

   In `ups.conf`, set `port =` to the `/dev/serial/by-id/...` path from step 2. The
   section name, `[tsshara]`, is the name you use with `upsc`. For a different UPS, see the
   [NUT hardware list](https://networkupstools.org/stable-hcl.html) for its driver.

5. Start the NUT driver and server:

   ```bash
   sudo systemctl restart nut-driver-enumerator.service nut-server.service
   ```

6. NUT's shutdown monitor (`nut-monitor`) is not used here, since this project does not
   shut the Pi down. Turn it off so it does not show up as failed:

   ```bash
   sudo systemctl disable --now nut-monitor.service
   ```

## 4. Check the UPS with `upsc`

Before installing the logger, make sure NUT can read the UPS. These commands work for any
user and change nothing on the UPS.

```bash
upsc -l                                  # list the UPSes NUT knows about: tsshara
upsc tsshara@localhost                   # every value the UPS reports
upsc tsshara@localhost ups.status        # one value: OL = on mains, OB = on battery
upscmd -l tsshara@localhost              # commands the UPS accepts (only lists them)
```

The line `Init SSL without certificate database` that `upsc` prints is harmless.

Example output from a TS Shara (shortened):

```text
battery.charge: 100
battery.voltage: 27.2
battery.voltage.high: 26.00
battery.voltage.low: 20.80
battery.voltage.nominal: 24.0
device.model: Senoid  18
driver.name: nutdrv_qx
driver.parameter.protocol: megatec
input.frequency: 60.0
input.voltage: 136.0
output.voltage: 131.0
ups.load: 4
ups.status: OL
ups.temperature: 24.0
ups.type: offline / line interactive
```

The logger records these values:

| CSV column | NUT variable | Meaning |
|---|---|---|
| `Status` | `ups.status` | `OL` on mains, `OB` on battery, plus other flags |
| `Input_Voltage` | `input.voltage` | Mains voltage (V); near 0 during an outage |
| `Output_Voltage` | `output.voltage` | Voltage the UPS supplies to its outlets (V) |
| `Battery_Charge` | `battery.charge` | Battery charge (%), estimated from the battery voltage |
| `Battery_Voltage` | `battery.voltage` | Battery voltage (V); 24 V nominal on this UPS |
| `Load_Percent` | `ups.load` | Load on the UPS (% of its capacity) |
| `Temp_C` | `ups.temperature` | UPS temperature (°C) |

## 5. Install the logger, dashboard and daily report

From the repository folder, run the installer with `sudo` from your normal account:

```bash
cd ~/pi-ups-logger
sudo ./install.sh
```

It writes the four systemd units from the `systemd/` folder into `/etc/systemd/system/`,
fills in your username and the folder's path, then enables and starts them:

- `ups-logger.service` and `ups-viewer.service` run all the time and start at boot.
- `ups-report.timer` runs `ups-report.service` every day at 00:10. If the Pi was off at
  that time, it runs at the next boot.

Check that they are running:

```bash
systemctl status ups-logger ups-viewer --no-pager
systemctl list-timers ups-report.timer --no-pager
tail -n 3 ~/ups_logs/ups_$(date +%F).csv
```

The UPS name defaults to `tsshara@localhost`. If yours is different, add
`Environment=UPS=yourname@localhost` to the `[Service]` section of
`systemd/ups-logger.service` and run the installer again.

The discharge history starts empty: the first daily report runs after the first midnight.
To build it right away from the logs you already have:

```bash
python3 ~/pi-ups-logger/ups_daily_report.py --rebuild
```

## 6. Use the dashboard

Open <http://ups-pi.local:8080> in a browser on any device on the same network.

- **Date selector**: pick a day's log. **Refresh** reloads the list and the data.
- **Stats**: lowest, highest and average input voltage; how many times the UPS switched to
  battery; the lowest battery charge.
- **Log check**: for finished days, how much of the day was logged, gaps, and any bad rows.
  The date list only shows the last 6 months, the logs that are kept.
- **Chart**: input voltage (blue), output voltage (green) and battery charge (yellow, on the
  right axis). The dashed red line marks 140 V. Breaks in a line are periods with no
  readings.
- **Discharge history**: every time the UPS ran on battery for at least a minute, with its
  cause, duration, load, battery voltage before and at the end, lowest charge, voltage dip
  when it switched, how fast the voltage fell, and the time it took to reach 23.0 V. Short
  switchovers caused by high mains voltage are hidden unless you tick the checkbox.

The dashboard has no login. Anyone on your local network can view it, so don't forward
port 8080 to the internet.

## Files and data

```text
pi-ups-logger/
├── ups_logger.sh          logger
├── ups_viewer.py          dashboard (port 8080)
├── ups_daily_report.py    daily log check and discharge history
├── chart.umd.js           Chart.js 4.4.9 (MIT license), served by the dashboard
├── install.sh             installs and starts the services
├── LICENSE                MIT license
├── systemd/               service and timer units (templates used by install.sh)
├── nut/                   NUT configuration for the TS Shara
└── docs/dashboard.png     screenshot
```

Data written on the Pi, in `~/ups_logs/`:

- `ups_YYYY-MM-DD.csv`: one log per day, about 41,000 lines and 2 MB.
- `ups_report.json`: the log check and discharge history, rewritten every night.

The daily report deletes daily logs that are more than 6 months old, so the logs take at most
about 400 MB. It only deletes a day that is already in `ups_report.json`, and that day's log
check and discharges stay in the report, so the discharge history keeps going back further
than the logs. To keep logs for a different time, change `KEEP_MONTHS` at the top of
`ups_daily_report.py`.

## Maintenance and troubleshooting

| Problem | What to check |
|---|---|
| `upsc` says *Driver not connected* | Is the USB cable connected? Does `ls -l /dev/serial/by-id/` show the UPS? Does `port` in `/etc/nut/ups.conf` match? Then `sudo systemctl restart nut-driver-enumerator nut-server` |
| No new lines in the log | `journalctl -u ups-logger -n 20`: the logger reports when the UPS stops answering and when it recovers |
| Dashboard does not open | `systemctl status ups-viewer`, and that you use port 8080 and the right hostname or IP |
| Discharge history is empty | The report runs at 00:10; run `python3 ~/pi-ups-logger/ups_daily_report.py --rebuild` to build it now |
| Log check shows "rows out of order" | The Pi lost power and restarted. It has no hardware clock, so right after boot it briefly logs times that are a few minutes in the past, until it gets the time from the network. Those rows are skipped |

To update after changing the scripts: `git pull`, then
`sudo systemctl restart ups-logger ups-viewer`.

## Notes about the battery readings

- **Battery charge is an estimate.** Megatec UPSes do not measure the charge. NUT works it out
  from the battery voltage, between `battery.voltage.low` (0 %) and `battery.voltage.high`
  (100 %). Under load the voltage drops, so the charge falls to about 85 % within seconds of
  switching to battery, even with a full battery.
- **There is no battery health reading.** The best indicator is the discharge history:
  compare how long outages that started with a full battery, at a similar load, took to
  reach 23.0 V. If that time keeps getting shorter, the batteries are wearing out.
- **The UPS never reports "low battery".** This TS Shara does not raise NUT's `LB` flag, even
  with the battery below its minimum, so NUT's standard automatic shutdown would never fire.
  If you want automatic shutdown, configure NUT with `ignorelb` and a
  `battery.charge.low` limit (see `man ups.conf`). This project does not do it.
- **High mains voltage causes switchovers.** This UPS switches to battery for a few minutes when
  the mains reaches about 140 V. They appear in the history as *High input voltage*.

## Credits

This project was written together with AI assistants (Claude and ChatGPT).

## License

[MIT](LICENSE). `chart.umd.js` is [Chart.js](https://www.chartjs.org/), which has its own
MIT license, kept in the file's header.
