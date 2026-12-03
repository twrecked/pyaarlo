# PyArlo v0.9.0-beta.7 — Release Notes

## V3 Custom Modes

- **Per-Device Control:** Fixed an issue where changing the mode of one base station in an account with multiple base stations/SmartHubs in the same location would mutate the first base sharing the same custom mode name (fixes [#235](https://github.com/twrecked/pyaarlo/issues/235), with credit to [@robertoash](https://github.com/robertoash) for [#236](https://github.com/twrecked/pyaarlo/pull/236)).
- **Distinct State Tracking:** Location mode and individual device modes are now tracked separately. When in Custom Mode, `location.mode` reports `custom` (`location.is_custom_mode is True`), while each SmartHub or standalone Wi-Fi gateway device reports its own active custom mode in `device.mode`.
- **Mode Name Normalization:** Internal Arlo sentinels (`__DEFAULT_ARMED__`, `__DEFAULT_DISARMED__`) are normalized to canonical user-friendly names (`armed`, `disarmed`) across stored state and CLI displays.
- **Safe Mode Boundaries:** Base stations with custom modes can set location-wide standard modes (`armAway`, `armHome`, `standby`), but strictly refuse unknown custom mode names to prevent borrowing another device's mode.
- **Stream Event Lifecycle & Noise Immunity:** Full `automation/activeMode` event snapshots are parsed in real time, and spurious `states` noise packets reporting `activeMode: "unknown"` are ignored so local state remains stable.

## CLI

- `pyaarlo location get-mode`: Query live active location and device modes directly from Arlo (supports `--json`).
- `pyaarlo device get-mode <TARGET>`: Query the live mode, parent SmartHub (if attached), and available custom modes for a device (supports `--json`).
- `pyaarlo device set-mode <TARGET> <MODE>`: Safely set a device's custom mode when Custom Mode is active. Cameras paired to a SmartHub share the SmartHub's active custom mode; pass `--allow-hub` or specify the SmartHub's name directly.

```bash
# Live query of active mode and device states
pyaarlo location get-mode --location "Home"
pyaarlo device get-mode "Front Door Bell"

# Switch into Custom Mode and set device modes
pyaarlo location set-mode "custom"
pyaarlo device set-mode "Front Door Bell" "Home"
pyaarlo device set-mode "Front Base" "armed"
```

See [docs/cli.md](docs/cli.md) and [docs/api.md](docs/api.md) for full usage instructions and examples.
