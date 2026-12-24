# Optional FM USB recovery for Raspberry Pi 4 Model B

Use this only on a dedicated Pi with the VIA 2109:3431 hub, an RTL2838
(0bda:2838) on a fixed USB 2 bus port and system storage on SD. The kernel
must expose the eight USB 2 and USB 3 port disable files in sysfs. No Python
packages are needed. The timer runs separately from the web UI as root.

**The Pi switches power to all external USB ports together.** Keep the
receiver plugged in. Do not connect other USB equipment while recovery is
running. One optional idle USB disk is supported. It must have a single
partition mounted under /mnt by UUID in /etc/fstab. Avoid using the disk
for active workloads. It will be unavailable for at least 35 seconds.
Do not enable this on systems with USB networking, USB boot or other
USB peripherals.

## Install

With the receiver working, use `lsusb -t` and the serial files under
`/sys/bus/usb/devices/1-1.*/serial` to identify the port and serial.
Create a root-owned `/etc/xmas-fm-watchdog.conf` using your own values.

```ini
FM_PORT=1-1.1
FM_SERIAL=REPLACE_ME
# Omit all three disk settings if no disk is present.
# DISK_PORT=1-1.2
# DISK_UUID=ABCD-1234
# DISK_MOUNT=/mnt/radio
```

From the repository root run

```sh
sudo sh radio_sync/watchdog/install.sh
systemctl list-timers xmas-fm-watchdog.timer
sudo cat /run/xmas-fm-watchdog.json
journalctl -u xmas-fm-watchdog.service -n 20
```

Check for `"armed": true`. The timer checks once a minute after it sees the
correct receiver. It waits for at least two minutes of failed enumeration
(missing device with USB port state `default`). An unplugged receiver,
weak signal, audio playback error or stream outage alone won't trigger it.
A receiver that never enumerated after boot needs manual attention.

The watchdog refuses unexpected devices and disk layouts. A busy disk
blocks recovery. It uses normal unmount, disables USB for 35 seconds, then
reenables ports and remounts the disk via fstab. It retries unfinished
cleanup on the next tick. Attempts are spaced at least 30 minutes apart,
with at most two per rolling 24 hours of uptime. Reboot clears this history.
Repeated failures warrant checking the Pi supply, USB connections and tuner.

To disable, run `sudo systemctl disable --now xmas-fm-watchdog.timer`.
Let any running service finish and verify the disk is mounted. Disable the
timer and wait for recovery to finish before changing the USB layout.
