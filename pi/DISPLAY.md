# Waveshare 3.5inch RPi LCD (B)

Optional touchscreen. Manual config follows: https://www.waveshare.com/wiki/3.5inch_RPi_LCD_(B)_Manual_Configuration

Overlay: **`waveshare35b-v2`**. Pi 4 path uses **fbcp** to mirror the 480×320 HDMI framebuffer onto the SPI LCD.

## What’s typically configured on the Pi

- `/boot/firmware/overlays/waveshare35b-v2.dtbo`
- `/boot/firmware/config.txt`: `vc4-kms-v3d` disabled; SPI + `dtoverlay=waveshare35b-v2`; HDMI CVT 480×320 for fbcp
- `/usr/local/bin/fbcp` + `fbcp.service`
- Touch: `/usr/share/X11/xorg.conf.d/99-calibration.conf` (ADS7846)
- Console autologin (`raspi-config` B2) + X11 (`do_wayland W1`); `~/.bash_profile` starts `fbcp` + `startx` on tty1

Seat the HAT firmly on the 40‑pin header before power‑on.

## Verify after reboot

```bash
ssh pi@xmas-led.local
ls /dev/fb*
systemctl status fbcp
dmesg | grep -iE 'spi|ads7846|fb'
```

## If it looks wrong

| Symptom | Try |
|---------|-----|
| Blank but SSH works | Reseat HAT; `ls /dev/fb*`; `systemctl restart fbcp` |
| Wrong colors / sparkle | `dtoverlay=waveshare35b-v2,speed=14000000` in `config.txt` |
| Upside down | Change `display_rotate=` / overlay rotate options |
| Touch inverted | Recalibrate with `xinput_calibrator` |
