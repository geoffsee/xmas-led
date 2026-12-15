# Pi ↔ Art-Net controller over Ethernet

## Layout (recommended)

Isolate the pixel controller on a dedicated Ethernet link so show traffic stays off your main Wi‑Fi:

```
[You] --WiFi--> home LAN --> [Pi wlan0]   ← SSH / primary uplink
                                  |
                               [Pi eth0 10.42.0.1/24]
                               DHCP server (NetworkManager "shared") + NAT via wlan0
                                  |
                            Ethernet cable (direct)
                                  |
                            [Art-Net controller via DHCP]
```

| Interface | Address | Role |
|-----------|---------|------|
| `wlan0` | DHCP on your home Wi‑Fi | SSH / management / default route |
| `eth0` | `10.42.0.1/24` (`ipv4.method shared`) | DHCP server for the controller; NAT out wlan0 |
| Controller | DHCP on `10.42.0.0/24` | Pixel engine |

`10.42.0.0/24` is NetworkManager’s default for `ipv4.method shared` — not a requirement of this project. You can use any private subnet you prefer.

Example NM connection name: `ledmx-share`. Until you pin a lease, you can target the subnet broadcast (e.g. `10.42.0.255`) or set `target_ip` once the controller’s lease appears.

## Hookup

1. Join the Pi to your Wi‑Fi so you can SSH (`pi@xmas-led.local`).
2. Ethernet **Pi ↔ controller** only (not into your main switch), unless you intentionally put the controller on the LAN.
3. Power the controller; it should take a lease from the Pi’s shared `eth0`.

## Verify

```bash
ssh pi@xmas-led.local
ip -br addr
nmcli device show eth0
ip neigh show dev eth0
journalctl -u xmas-led -f
```

Put the leased controller address into `config.json` → `target_ip`.
