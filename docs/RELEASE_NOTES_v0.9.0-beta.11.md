# PyArlo v0.9.0-beta.11 — Release Notes

## Event Captions & Recognition

PyArlo now includes full support for Arlo Intelligence event captions, recognized people, and recognized vehicles ([#256](https://github.com/twrecked/pyaarlo/pull/256), [hass-aarlo#1215](https://github.com/twrecked/hass-aarlo/pull/1215)). Special thanks to Yuval Oren (@yuvaloren) for the initial implementation and research.

- **Push-Driven Real-Time Updates**: Captions and recognition labels are parsed directly from incoming `feedNotification` event stream packets as soon as Arlo Cloud emits them, minimizing latency and drastically cutting down API requests.
- **Label Resolution**: Automatically resolves recognized face and vehicle identifiers via location Feed preferences (compatible with shared accounts) with fallback to account-level labels.
- **Smart Capability Detection**: Automatically inspects camera subscription features (`has_ai_captions`, `has_vehicle_recognition`, `has_face_recognition`) to avoid querying metadata for cameras without active features.
- **Resilient Fallback**: A multi-stage background lookup mechanism queries the Feed metadata endpoint if a push packet is delayed or omitted, using bounded in-memory caching and negative caching.

## Backend Resilience & Rate Limiting

- **HTTP 429 Cooldown**: Dedicated rate-limit handling honors server `Retry-After` headers and applies exponential backoff, preventing request storms during temporary Cloudflare or Arlo Cloud throttling.
- **Disconnected Request Guard**: Prevents `NoneType` errors and suppresses unneeded tracebacks when requests are scheduled while the session connection is cycling or offline.
- **Scheduled Token Renewal**: Automatically renews expiring authentication tokens and re-establishes the event stream seamlessly without requiring re-authentication.

## CLI & Tooling Improvements

- **Feed Commands**: Added `pyaarlo feed captions`, `pyaarlo feed items`, and `pyaarlo feed labels`.
- **Live Following**: Use `pyaarlo feed captions --follow` to stream live recording detections and arriving captions in real time.
- **Binary Monitor Fix**: `pyaarlo-monitor --json` now properly serializes binary image thumbnails without raising a `TypeError`.
- **2FA Timeout**: PUSH 2FA approval timeout reduced to 120s to align with Arlo Cloud's challenge expiration window ([#254](https://github.com/twrecked/pyaarlo/pull/254)).
