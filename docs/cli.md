# PyArlo Command-Line Interface (CLI) Reference

PyArlo provides three standalone command-line tools:

1. **`pyaarlo`**: End-user automation tool for controlling lights, changing modes, querying media, and checking account status.
2. **`pyaarlo-monitor`**: Real-time event stream listener for observing device activities and state changes live.
3. **`pyaarlo-utils`**: Developer diagnostic utilities for dumping, anonymizing, and encrypting logs.

---

## Configuration & Environment Variables

All three tools share configuration settings. PyArlo resolves settings using the following hierarchy (highest precedence first):

1. **CLI flags** (e.g., `--username`, `--password`, `--backend`)
2. **Environment variables** (prefixed with `ARLO_`)
3. **JSON configuration file** (`~/.config/pyaarlo/config.json` on Linux)
4. **Built-in defaults**

### Configuration File Locations
PyArlo uses standard, OS-preferred directories:
- **Linux:** `~/.config/pyaarlo/config.json`
- **macOS:** `~/Library/Application Support/pyaarlo/config.json`
- **Windows:** `%LOCALAPPDATA%\pyaarlo\config.json`

Example `config.json`:
```json
{
  "username": "user@example.com",
  "password": "your-password",
  "tfa": "push",
  "backend": "mqtt"
}
```

### Environment Variables
| Variable | Description |
|---|---|
| `ARLO_USERNAME` | Arlo account username (email) |
| `ARLO_PASSWORD` | Arlo account password |
| `ARLO_TFA` | 2FA specification (e.g. `push`, `email:imap`, `email:console`, `sms`) |
| `ARLO_TFA_HOST` | IMAP server host for email 2FA (or `IMAP_HOST`) |
| `ARLO_TFA_USERNAME` | IMAP username (or `IMAP_USERNAME`) |
| `ARLO_TFA_PASSWORD` | IMAP app-password (or `IMAP_PASSWORD`) |
| `ARLO_BACKEND` | Event stream backend (`auto`, `mqtt`, `sse`) |
| `ARLO_INLINE_MODE` | Wait inline for commands (`true` / `false`) |
| `ARLO_START_BACKGROUND` | Start background event stream (`true` / `false`) |
| `ARLO_CACHE_DIR` | Custom directory for session and cache files |

---

## Checking SIP/WebRTC support

Run `pyaarlo capabilities --built-in AVD4001A i016` to compare Arlo's capability document with PyArlo's built-in model list. The calculated **SIP Streaming** value uses the advertised `Streaming.SIPStreaming` boolean or configuration object before consulting the built-in list. A non-empty configuration object indicates support. The built-in value is a fallback, not a live playback test.

## Common Options

These flags are available across `pyaarlo`, `pyaarlo-monitor`, and `pyaarlo-utils`:

- `-c, --config <path>`: Path to custom JSON configuration file.
- `-v, --verbose`: Increase verbosity (`-v` for INFO, `-vv` for DEBUG).
- `-u, --username <email>`: Arlo username override.
- `-p, --password <pass>`: Arlo password override.
- `--backend [auto|sse|mqtt]`: Select event stream protocol.
- `--inline / --no-inline`: Wait for operations to complete inline before returning.
- `--ignore-cache`: Bypass local cache and query Arlo servers directly.
- `--debug-report [file]`: Generate an anonymized, encrypted diagnostic report (default: `pyaarlo-debug-report.enc`) for safe issue reporting.

---

## 1. `pyaarlo`

### `pyaarlo login`
Authenticates with Arlo, verifies tokens, and updates the local device catalog.

```bash
# Check current authentication status and token expiry times without network calls
pyaarlo login --status

# Login or refresh session
pyaarlo login

# Force a full re-authentication with 2FA even if token is still valid
pyaarlo login --force

# Login using mobile push notification approval
pyaarlo login --push
# or
pyaarlo login --tfa push

# Login using automated IMAP email code retrieval
pyaarlo login --tfa email:imap --tfa-host imap.gmail.com --tfa-user user@gmail.com --tfa-pass "app-password"

# Login prompting for SMS code on terminal
pyaarlo login --tfa sms
```

### `pyaarlo tfa-factors`
Lists the 2FA factors - email addresses, phone numbers and phones running the Arlo app - configured on the account, with their ids.

```bash
pyaarlo tfa-factors

# Always use one exact factor, for example the second of two phones
pyaarlo login --push --factor-id 87654321-4321-4321-4321-ba0987654321
# or
export ARLO_TFA_FACTOR_ID="87654321-4321-4321-4321-ba0987654321"
```

### `pyaarlo cache`
Manages the local device and location cache stored under your OS cache directory (`~/.cache/pyaarlo/cache.json`).

```bash
# Display cache location, age, device counts, and status
pyaarlo cache show

# Populate or refresh the cache from Arlo
pyaarlo cache fill

# Clear the local cache file
pyaarlo cache clear
```

### `pyaarlo config`
Views, creates, updates, or directly sets configuration values in `config.json`.

```bash
# Display active configuration and file location (passwords masked)
pyaarlo config show

# Display configuration with passwords in plain text
pyaarlo config show --unmask

# Interactive questionnaire to create a new config file
pyaarlo config create

# Interactive wizard pre-filled with existing settings (press Enter to keep values)
pyaarlo config update

# Quickly set a specific configuration key
pyaarlo config set tfa push
pyaarlo config set backend sse
pyaarlo config set username user@example.com
```

### `pyaarlo light`
Controls Arlo smart lights and floodlights. Targets can be specified by friendly name (case-insensitive) or device ID, separated by spaces or commas.

```bash
# Turn on lights
pyaarlo light turn-on "Side Light"
pyaarlo light turn-on "Side Light" "Front Light"
pyaarlo light turn-on "Side Light, Front Light"

# Turn on with brightness (0-255)
pyaarlo light turn-on --brightness 128 "Side Light"

# Turn off lights
pyaarlo light turn-off "Side Light"

# Set brightness level directly
pyaarlo light brightness 200 "Side Light"
```

### `pyaarlo location`
Views and modifies location modes (e.g. Armed, Standby, Custom).

```bash
# List locations, cached active modes, and available modes
pyaarlo location list

# Live query of active mode (and per-device custom modes when in Custom Mode)
pyaarlo location get-mode --location "Home"
pyaarlo location get-mode --json

# Change location to a standard mode
pyaarlo location set-mode "armHome"
pyaarlo location set-mode "standby"
pyaarlo location set-mode "armAway" --location "Home"

# Switch location into Custom Mode
pyaarlo location set-mode "custom" --location "Home"
```

### `pyaarlo device`
Inspects and modifies modes for individual base stations, SmartHubs, or standalone Wi-Fi devices in Custom Mode.

```bash
# Query live device mode and available custom modes
pyaarlo device get-mode "Front Door Bell"
pyaarlo device get-mode "Front Base" --json

# Set mode on an individual device or SmartHub (requires Custom Mode to be active)
pyaarlo device set-mode "Front Door Bell" "Home"
pyaarlo device set-mode "Front Base" "armed"

# Target a SmartHub when specifying an attached child camera
pyaarlo device set-mode "Driveway Cam" "Home" --allow-hub
```
*Note:* In Arlo V3, cameras connected to a SmartHub share that SmartHub's active custom mode. Use `--allow-hub` or specify the SmartHub's name directly. Standalone Wi-Fi cameras and doorbells manage their own custom modes independently.

### `pyaarlo media`
Lists and downloads recordings from Arlo Cloud Storage.

```bash
# List recordings from the last 24 hours (compact view)
pyaarlo media list --days 1 --compact

# Filter recordings by camera
pyaarlo media list -c "Front Door Bell" --days 3

# Filter recordings by detected object (person, vehicle, animal, package, motion)
pyaarlo media list --object animal --compact

# Date range filtering
pyaarlo media list --date 2026-10-17
pyaarlo media list --from 2026-10-10 --to 2026-10-17

# Export recordings metadata as JSON lines
pyaarlo media list --json

# Download latest 5 videos to ./media
pyaarlo media download --limit 5 -o ./media

# Download thumbnails instead of full videos
pyaarlo media download -c "Front Door Bell" --thumbnails --limit 3
```

# Prune recordings older than 30 days (simulation / dry run)
pyaarlo media prune --dir ./media --days 30 --dry-run

# List all candidate files to be pruned
pyaarlo media prune --dir ./media --days 30 --list

# Prune recordings older than 30 days and confirm deletion automatically
pyaarlo media prune --dir ./media --days 30 -y

# Prune recordings for a specific camera only
pyaarlo media prune --dir ./media --days 14 -c "Front Door" -y
```

### `pyaarlo local-media`
Accesses and downloads recordings directly from SmartHub / Base Station local USB/microSD storage via mTLS (RATLS).

```bash
# Check local storage support, certificate status, and test mTLS connectivity
pyaarlo local-media status "Front Base"

# List local recordings stored on base station USB
pyaarlo local-media list --base "Front Base" --compact

# Filter local recordings by camera and date
pyaarlo local-media list -c "Front" --days 3

# Download local recordings directly over LAN to ./local_media
pyaarlo local-media download --base "Front Base" --limit 5 -o ./local_media

# Connect via public WAN IP instead of local LAN IP
pyaarlo local-media list --base "Front Base" --public
```

### `pyaarlo camera`
Interacts with cameras.

```bash
# Request a new snapshot from camera(s)
pyaarlo camera snapshot "Front Door Bell"

# Motorized cameras: move one step (default 0.05) or return home
pyaarlo camera ptz "Garden" right
pyaarlo camera ptz "Garden" up --distance 0.1
pyaarlo camera ptz "Garden" home

# Obtain live stream URL
pyaarlo camera stream "Driveway"

# Start live stream with local ffmpeg capture
pyaarlo camera stream "Driveway" --start-ffmpeg
```

### `pyaarlo camera record`
Starts a timed recording in the **Arlo cloud library**. FFmpeg must be on `PATH`;
it keeps the stream open without writing a local file.

```bash
pyaarlo camera record "Test 03" --duration 30
pyaarlo camera record "Test 03" --duration 30 --timezone America/New_York
pyaarlo --hass camera record "Test 03" --duration 30
```

The duration defaults to 30 seconds (allowed range: 1–1800). If Arlo does not
report a time zone for the camera, its base station, or its matched location,
the CLI uses `--timezone` or, in Home Assistant mode, the time zone saved in
`.storage/core.config`. If the
Home Assistant zone is only set in YAML, pass `--timezone` explicitly.

The command reports whether Arlo accepted start and stop, not whether the clip
was uploaded. Use `pyaarlo media list -c "Test 03"` to verify the clip and
`pyaarlo media download` to save it locally.

### `pyaarlo list`
Displays discovered devices, locations, or subsystems.

```bash
# List all devices and locations
pyaarlo list

# Filter by type with compact view
pyaarlo list lights --compact
pyaarlo list cameras --compact
pyaarlo list locations --compact
```

---

## 2. `pyaarlo-monitor`

Connects to Arlo's live event stream (MQTT or SSE) and streams incoming events (motion detection, doorbell rings, battery changes, mode updates) in real time.

```bash
# Stream live events (standard formatted view)
pyaarlo-monitor

# Compact single-line format
pyaarlo-monitor --compact

# Limit maximum line/value length (defaults to 80 chars in compact mode)
pyaarlo-monitor --compact -l 60

# Stream events as JSON lines
pyaarlo-monitor --json

# Filter by specific device(s)
pyaarlo-monitor --filter-device "Front Door Bell, Driveway"

# Filter by specific event attributes
pyaarlo-monitor --filter-event "motionDetected,battery,activeMode"

# Exclude noisy attributes
pyaarlo-monitor --exclude-event "signalStrength"

# Force SSE backend instead of MQTT
pyaarlo-monitor --sse
```

---

## 3. `pyaarlo-utils`

Low-level utilities for debugging, diagnostics, and issue reporting.

```bash
# Dump raw device dictionaries
pyaarlo-utils dump all
pyaarlo-utils dump lights

# Anonymize sensitive account IDs from stdin
cat arlo.log | pyaarlo-utils anonymize > arlo-clean.log

# Encrypt data using the PyArlo public key (safe for public issues)
cat arlo-clean.log | pyaarlo-utils encrypt > arlo-clean.log.enc

# Decrypt encrypted data (using private key)
cat arlo-clean.log.enc | pyaarlo-utils decrypt -K ./rsa.private
```
