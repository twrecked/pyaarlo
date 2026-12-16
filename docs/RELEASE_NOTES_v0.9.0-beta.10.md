# PyArlo v0.9.0-beta.10 — Release Notes

## Pan and tilt controls

PyArlo can now move a motorized camera one step at a time or return it to its saved home position. It checks the camera's capability document for each axis independently ([#247](https://github.com/twrecked/pyaarlo/pull/247)).

Use the camera name or device ID in place of `Garden`. The default step is `0.05`.

```bash
pyaarlo camera ptz "Garden" right
pyaarlo camera ptz "Garden" up --distance 0.1
pyaarlo camera ptz "Garden" home
```

The Python API exposes `async_ptz_relative_move(pan, tilt)` and `async_ptz_home()`. Positive offsets move right and up. A successful response means Arlo accepted the command. If you're testing a VMC3083A, please report whether the camera moves in each direction and returns home in [hass-aarlo#1209](https://github.com/twrecked/hass-aarlo/issues/1209).

## Fixes

- **V3 custom modes:** An empty mode name could cause an armed device to appear disarmed. PyArlo now gives explicit `armed` and `disarmed` IDs priority when reading and setting modes and repairs conflicting cached mappings ([#248](https://github.com/twrecked/pyaarlo/pull/248), [hass-aarlo#1210](https://github.com/twrecked/hass-aarlo/issues/1210)).
- **Offline base stations:** The first `2059 Device is offline` response to a periodic ping still produces a warning. Repeated responses are logged at debug level until the base station recovers ([#246](https://github.com/twrecked/pyaarlo/pull/246)).
