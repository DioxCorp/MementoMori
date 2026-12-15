# Test Home Assistant

A local Home Assistant 2026.12.2 (time zone Europe/Madrid), isolated from production, to try MementoMori.
Never point it at real devices and never expose its port to the internet.

```bash
docker compose up -d          # http://<host>:8124
```

- `dev/config/` holds the instance's data and is git-ignored. Create a **test** user (never reuse a
  production password).
- `dev/usb/` is mounted at `/media/usb_sim`: use it as an extra destination (a USB stick stand-in).
- The copies folder `/config/mementomori` is private to root inside the container: use `docker cp` /
  `docker exec` to put or inspect copies there.
- Logs: `docker exec ha-mementomori-test tail -f /config/home-assistant.log`.

What was rehearsed here for 0.1.0b1 (2026-12-15), with a real 341-series / 1.1 M-row history:
restore into an empty HA (327 series identical value by value; the rest had no rows or changed type in the
original), full and daily copies, full taken when an old hour changed, weekly check catching a damaged
file, download link (signed, 401 without signature), performance report without private data, and
restore into an HA that already records (26,822 hours identical to the original, no hour going down).
