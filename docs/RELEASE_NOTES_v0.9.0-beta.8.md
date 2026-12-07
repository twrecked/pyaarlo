# PyArlo v0.9.0-beta.8 — Release Notes

## Device discovery and capabilities

- Load cloud capability documents before creating device objects, even with the event stream disabled. This restores discovery for devices and controls that depend on cloud capabilities when the cache is empty or expired, including the Arlo Chime 2 ([#239](https://github.com/twrecked/pyaarlo/issues/239), [#240](https://github.com/twrecked/pyaarlo/pull/240)).
- Refresh expired capability documents during periodic housekeeping in long-running sessions.
- Add built-in siren and spotlight detection for the Arlo Essential 3 XL (`VMC3082A`) when its cloud capability document is unavailable. Cloud capabilities still take precedence ([#241](https://github.com/twrecked/pyaarlo/issues/241)).

## Packaging

- Add `platformdirs>=3.0` to `requirements.txt` to match the package metadata.
