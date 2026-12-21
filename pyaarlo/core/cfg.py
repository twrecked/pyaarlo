import platform
import tempfile
import os
import re
import random

from typing import Any, cast, Literal
from urllib.parse import urlparse, ParseResult

from ..constant import (
    DEFAULT_AUTH_HOST,
    DEFAULT_HOST,
    DEFAULT_MEDIA_RETENTION_DAYS,
    DEFAULT_MQTT_PORT,
    DEFAULT_REMOTE_SNAPSHOT_TIMEOUT,
    ECDH_CURVES,
    MQTT_HOST,
    PRELOAD_DAYS,
    TFA_CONSOLE_SOURCE,
    TFA_DEFAULT_HOST,
    TFA_DELAY,
    TFA_EMAIL_TYPE,
    TFA_PUSH_SOURCE,
    TFA_PUSH_TIMEOUT,
    TFA_RETRIES,
    USER_AGENTS,
)
from .logger import ArloLogger


def parse_tfa_spec(spec: str) -> tuple[str, str]:
    """Parse a 2FA specification string into (tfa_type, tfa_source).

    Examples:
        "push" -> ("push", "push")
        "email:imap" -> ("email", "imap")
        "email:console" -> ("email", "console")
        "sms:console" -> ("sms", "console")
        "sms" -> ("sms", "console")
        "imap" -> ("email", "imap")
        "console" -> ("email", "console")
        "email" -> ("email", "console")
    """
    cleaned = spec.strip().lower()
    if ":" in cleaned:
        t_type, t_source = cleaned.split(":", 1)
        return t_type.strip(), t_source.strip()
    if cleaned == "push":
        return "push", "push"
    if cleaned == "sms":
        return "sms", "console"
    if cleaned == "imap":
        return "email", "imap"
    if cleaned in ("console", "email"):
        return "email", "console"
    return cleaned, "console"


class ArloCfg:
    """Helper class to get at Arlo configuration options.

    I got sick of adding in variables each time the config changed so I moved it all here. Config
    is passed in a kwarg and parsed out by the property methods.
    """


    def __init__(self, log: ArloLogger, **kwargs: Any):
        """The constructor.

        Args:
            kwargs (kwargs): Configuration options.
        """
        self._log: ArloLogger = log

        self._kw: dict[str, Any] = kwargs
        self._update_backend: bool = False
        self._storage_dir: str

        # Determine storage location, this is platform specific.
        strplatform = platform.system()
        termux_dir = "/data/data/com.termux/files/home"
        if strplatform == "Windows":
            self._storage_dir = os.path.join(tempfile.gettempdir(), ".aarlo")
        elif os.path.exists(termux_dir):
            self._storage_dir = cast(str, self._kw.get("storage_dir", os.path.join(termux_dir, ".aarlo")))
        else:
            self._storage_dir = cast(str, self._kw.get("storage_dir", "/tmp/.aarlo"))

        # Check for discouraged host and broker overrides
        if "host" in self._kw:
            self._log.warning(
                f"Custom 'host' configured ({self.host}). Overriding the default host is discouraged and can cause API request failures."
            )
        if "auth_host" in self._kw:
            self._log.warning(
                f"Custom 'auth_host' configured ({self.auth_host}). Overriding the default auth_host is discouraged and can cause authentication failures."
            )
        if "mqtt_host" in self._kw:
            self._log.warning(
                f"Custom 'mqtt_host' configured ({self.mqtt_host}). Hardcoding the MQTT host disables dynamic broker discovery and may break event streaming."
            )
        if "mqtt_port" in self._kw:
            self._log.warning(
                f"Custom 'mqtt_port' configured ({self.mqtt_port}). Hardcoding the MQTT port is discouraged."
            )

        self._debug("loaded")


    def _remove_scheme(self, host: str) -> str:
        bits = host.split("://")
        if len(bits) > 1:
            return bits[1]
        return host

    def _add_scheme(self, host: str, scheme: str = 'https') -> str:
        if "://" in host:
            return host
        return f"{scheme}://{host}"

    def _email_to_dir(self, email: str) -> str:
        return re.sub(r'[^0-9a-zA-Z]+', '_', email)

    def _user_storage_file(self, suffix: str) -> str:
        return f"{self.storage_dir}/{self._email_to_dir(self.username)}.{suffix}"

    def _debug(self, msg: str):
        self._log.debug(f"cfg: {msg}")

    @property
    def storage_dir(self) -> str:
        return self._storage_dir

    @property
    def name(self) -> str:
        return cast(str, self._kw.get("name", "aarlo"))

    @property
    def username(self) -> str:
        return cast(str, self._kw.get("username", "unknown"))

    @property
    def password(self) -> str:
        return cast(str, self._kw.get("password", "unknown"))

    @property
    def host(self) -> str:
        return self._add_scheme(cast(str, self._kw.get("host", DEFAULT_HOST)), "https")

    @property
    def auth_host(self) -> str:
        return self._add_scheme(cast(str, self._kw.get("auth_host", DEFAULT_AUTH_HOST)), "https")

    @property
    def mqtt_host(self) -> str:
        return self._remove_scheme(cast(str, self._kw.get("mqtt_host", MQTT_HOST)))

    @property
    def mqtt_port(self) -> int:
        return cast(int, self._kw.get("mqtt_port", DEFAULT_MQTT_PORT))

    def update_mqtt_from_url(self, url: str | ParseResult) -> None:
        if not url:
            return
        parsed = urlparse(cast(str, url)) if isinstance(url, str) else url
        if "mqtt_host" not in self._kw or self._kw.get("mqtt_host") in (None, "", MQTT_HOST):
            if parsed.hostname:
                self._kw["mqtt_host"] = parsed.hostname
        if "mqtt_port" not in self._kw or self._kw.get("mqtt_port") in (None, "", DEFAULT_MQTT_PORT):
            if parsed.port:
                self._kw["mqtt_port"] = parsed.port
            elif parsed.scheme in ("wss", "https"):
                self._kw["mqtt_port"] = 443
            elif parsed.scheme in ("ws", "http"):
                self._kw["mqtt_port"] = 80
        if "mqtt_transport" not in self._kw or self._kw.get("mqtt_transport") in (None, "", "tcp"):
            if parsed.scheme in ("wss", "ws"):
                self._kw["mqtt_transport"] = "websockets"
            elif parsed.scheme in ("mqtt", "mqtts", "tcp", "ssl"):
                self._kw["mqtt_transport"] = "tcp"
        if self.event_backend == "auto":
            self._kw["backend"] = "mqtt"

    def _get_int(self, key: str, default: int) -> int:
        val = self._kw.get(key, default)
        try:
            return int(val)
        except (ValueError, TypeError):
            return default

    def _get_bool(self, key: str, default: bool) -> bool:
        val = self._kw.get(key, default)
        if isinstance(val, str):
            return val.lower() in ("true", "yes", "1")
        return bool(val)

    @property
    def mqtt_hostname_check(self) -> bool:
        return self._get_bool("mqtt_hostname_check", True)

    @property
    def mqtt_transport(self) -> Literal["tcp", "websockets"]:
        return cast(Literal["tcp", "websockets"], self._kw.get("mqtt_transport", "websockets"))

    @property
    def dump(self) -> bool:
        return self._get_bool("dump", False)

    @property
    def max_days(self) -> int:
        return self._get_int("max_days", 365)

    @property
    def extra_device_states(self) -> list[str]:
        # Additional device `state` values to treat as valid, on top of the
        # built-in VALID_DEVICE_STATES. Lets users opt in to devices the legacy
        # API reports with states like "deactivated" (see issue #199). Accepts a
        # single string or a list; matching is case-insensitive.
        states = self._kw.get("extra_device_states", [])
        if isinstance(states, str):
            states = [states]
        return [str(s).lower() for s in states]

    @property
    def db_motion_time(self) -> int:
        return self._get_int("db_motion_time", 30)

    @property
    def db_ding_time(self) -> int:
        return self._get_int("db_ding_time", 10)

    @property
    def request_timeout(self) -> int:
        return self._get_int("request_timeout", 15)

    @property
    def stream_timeout(self) -> int:
        return self._get_int("stream_timeout", 0)

    @property
    def recent_time(self) -> int:
        return self._get_int("recent_time", 120)

    @property
    def last_format(self) -> str:
        return cast(str, self._kw.get("last_format", "%m-%d %H:%M"))

    @property
    def no_media_upload(self) -> bool:
        return self._get_bool("no_media_upload", False)

    @property
    def event_captions(self) -> bool:
        return self._get_bool("event_captions", False)

    @property
    def media_retry(self) -> list[int]:
        retries = cast(list[int], self._kw.get("media_retry", []))
        if not retries and self.no_media_upload:
            retries = [0, 5, 10]
        return retries

    @property
    def snapshot_checks(self) -> list[int]:
        return cast(list[int], self._kw.get("snapshot_checks", []))

    @property
    def user_agent(self) -> str:
        return cast(str, self._kw.get("user_agent", "arlo"))

    def user_agent_string(self, agent: str | None = None) -> str:
        """Map `agent` to a user agent string.

        `!real-string` will use the provided string as-is, used when passing user agent
        from a browser.

        `random` will provide a different user agent for each log in attempt.

        Passing in no agent will return the configured one.
        """
        if agent is None:
            agent = self.user_agent
        if agent.startswith("!"):
            self._debug(f"using user supplied user_agent {agent[:70]}")
            return agent[1:]
        agent = agent.lower()
        self._debug(f"looking for user_agent {agent}")
        if agent == "random":
            return self.user_agent_string(random.choice(list(USER_AGENTS.keys())))
        return USER_AGENTS.get(agent, USER_AGENTS["linux"])

    @property
    def http_backend(self) -> str:
        return cast(str, self._kw.get("http_backend", "curl_cffi"))

    @property
    def curl_cffi_impersonate(self) -> str:
        return cast(str, self._kw.get("curl_cffi_impersonate", "chrome131"))

    @property
    def mode_api(self) -> str:
        return cast(str, self._kw.get("mode_api", "auto"))

    @property
    def refresh_devices(self) -> bool:
        return self._get_bool("refresh_devices", True)

    @property
    def refresh_devices_every(self) -> int:
        return self._get_int("refresh_devices_every", 0) * 60 * 60

    @property
    def refresh_modes_every(self) -> int:
        return self._get_int("refresh_modes_every", 0) * 60

    @property
    def snapshot_timeout(self) -> int:
        return self._get_int("snapshot_timeout", 60)

    @property
    def remote_snapshot_timeout(self) -> float:
        return self._get_float("remote_snapshot_timeout", DEFAULT_REMOTE_SNAPSHOT_TIMEOUT)

    @property
    def verbose(self) -> bool:
        return self._get_bool("verbose_debug", False)

    @property
    def tfa(self) -> str:
        if "tfa" in self._kw and self._kw["tfa"]:
            return cast(str, self._kw["tfa"]).lower()
        if "tfa_type" in self._kw and self._kw["tfa_type"]:
            t_type = cast(str, self._kw["tfa_type"]).lower()
            if ":" in t_type or t_type in ("push", "sms"):
                return t_type
            source = cast(str, self._kw.get("tfa_source", "console")).lower()
            return f"{t_type}:{source}"
        return "email:console"

    @property
    def tfa_type(self) -> str:
        t_type, _ = parse_tfa_spec(self.tfa)
        # Only a PUSH factor can be approved from the phone, so `tfa_source:
        # push` on its own means a push factor whatever the default type is.
        if t_type == TFA_EMAIL_TYPE.lower() and self.tfa_source == TFA_PUSH_SOURCE:
            return TFA_PUSH_SOURCE
        return t_type

    @property
    def tfa_source(self) -> str:
        if "tfa_source" in self._kw and self._kw["tfa_source"]:
            return cast(str, self._kw["tfa_source"]).lower()
        _, t_source = parse_tfa_spec(self.tfa)
        return t_source

    @property
    def tfa_delay(self) -> int:
        return self._get_int("tfa_delay", TFA_DELAY)

    @property
    def tfa_retries(self) -> int:
        return self._get_int("tfa_retries", TFA_RETRIES)

    def _get_float(self, key: str, default: float) -> float:
        val = self._kw.get(key, default)
        try:
            return float(val)
        except (ValueError, TypeError):
            return default

    @property
    def tfa_push_poll(self) -> float:
        """Seconds between checks while waiting for a push to be approved."""
        poll = self._get_float("tfa_push_poll", self._get_float("tfa_delay", TFA_DELAY))
        return poll if poll > 0 else TFA_DELAY

    @property
    def tfa_push_timeout(self) -> float:
        """Seconds to wait for the user to approve the push on their phone.

        `tfa_retries` used to express this as a count of `tfa_delay` sized
        polls. It still wins when it was set explicitly, but its default only
        gave the user 25 seconds to reach for their phone.
        """
        if "tfa_push_timeout" in self._kw:
            return self._get_float("tfa_push_timeout", TFA_PUSH_TIMEOUT)
        if "tfa_retries" in self._kw:
            return self.tfa_retries * self.tfa_push_poll
        return TFA_PUSH_TIMEOUT

    @property
    def tfa_timeout(self) -> int:
        return self._get_int("tfa_timeout", 3)

    @property
    def tfa_total_timeout(self) -> int:
        return self._get_int("tfa_total_timeout", 60)

    @property
    def tfa_host(self) -> str:
        host: str = self._remove_scheme(cast(str, self._kw.get("tfa_host", TFA_DEFAULT_HOST)))
        return host.split(":")[0]

    def tfa_host_with_scheme(self, scheme: str = "https") -> str:
        host: str = self._add_scheme(cast(str, self._kw.get("tfa_host", TFA_DEFAULT_HOST)), scheme)
        return ":".join(host.split(":")[:2])

    @property
    def tfa_port(self) -> int:
        host = self._remove_scheme(cast(str, self._kw.get("tfa_host", TFA_DEFAULT_HOST)))
        bits = host.split(":")
        if len(bits) == 1:
            return 993
        return int(bits[1])

    @property
    def tfa_username(self) -> str:
        u = self._kw.get("tfa_username", None)
        if u is None:
            u = self.username
        return cast(str, u)

    @property
    def tfa_password(self) -> str:
        p = self._kw.get("tfa_password", None)
        if p is None:
            p = self.password
        return cast(str, p)

    @property
    def tfa_nickname(self) -> str:
        return cast(str, self._kw.get("tfa_nickname", self.tfa_username))

    @property
    def tfa_factor_id(self) -> str | None:
        """Send the 2FA request to this exact factor, ignoring type and nickname.

        `PyArlo.tfa_factors()` or `pyaarlo tfa-factors` list the ids.
        """
        factor_id = self._kw.get("tfa_factor_id", None)
        return cast(str, factor_id) if factor_id else None

    @property
    def wait_for_initial_setup(self) -> bool:
        return self._get_bool("wait_for_initial_setup", True)

    @property
    def save_state(self) -> bool:
        return self._get_bool("save_state", True)

    @property
    def state_file(self) -> str | None:
        if self.save_state:
            return self.storage_dir + "/" + self.name + ".pickle"
        return None

    @property
    def session_file(self) -> str:
        return self._user_storage_file('session')

    @property
    def save_session(self) -> bool:
        return cast(bool, self._kw.get("save_session", True))

    @property
    def cookies_file(self) -> str:
        return self._user_storage_file('cookies')

    @property
    def dump_file(self) -> str | None:
        if self.dump:
            return self.storage_dir + "/" + "packets.dump"
        return None

    @property
    def library_days(self) -> int:
        return cast(int, self._kw.get("library_days", PRELOAD_DAYS))

    @property
    def inline_mode(self) -> bool:
        if "synchronous_mode" in self._kw:
            self._log.warning(
                "'synchronous_mode' is deprecated and will be removed in a future release; use 'inline_mode' instead"
            )
            return cast(bool, self._kw.get("inline_mode", self._kw.get("synchronous_mode", False)))
        return cast(bool, self._kw.get("inline_mode", False))

    @property
    def synchronous_mode(self) -> bool:
        """Deprecated: use inline_mode instead."""
        return self.inline_mode

    @property
    def start_background(self) -> bool:
        return cast(bool, self._kw.get("start_background", True))

    @property
    def user_stream_delay(self) -> int:
        return cast(int, self._kw.get("user_stream_delay", 1))

    @property
    def serial_ids(self) -> bool:
        return cast(bool, self._kw.get("serial_ids", False))

    @property
    def stream_snapshot(self) -> bool:
        return cast(bool, self._kw.get("stream_snapshot", False))

    @property
    def stream_snapshot_stop(self) -> int:
        return cast(int, self._kw.get("stream_snapshot_stop", 10))

    @property
    def save_media_to(self) -> str:
        return cast(str, self._kw.get("save_media_to", ""))

    @property
    def media_retention_days(self) -> int:
        return cast(int, self._kw.get("media_retention_days", DEFAULT_MEDIA_RETENTION_DAYS))

    @property
    def no_unicode_squash(self) -> bool:
        return cast(bool, self._kw.get("no_unicode_squash", True))

    @property
    def event_backend(self) -> str:
        return cast(str, self._kw.get("backend", "auto"))

    @property
    def cipher_list(self) -> str:
        if self._kw.get("default_ciphers", False):
            return 'DEFAULT'
        return cast(str, self._kw.get("cipher_list", ""))

    @property
    def ecdh_curves(self) -> list[str]:
        curve = self._kw.get("ecdh_curve", None)
        curves = list(ECDH_CURVES)
        if curve in curves:
            # Moves user-selected curve to front of list
            curves.insert(0, curves.pop(curves.index(cast(str, curve))))
        return curves

    @property
    def send_source(self) -> bool:
        return cast(bool, self._kw.get("send_source", False))


    @property
    def sip_timeout(self) -> int:
        return self._get_int("sip_timeout", 5)

    @property
    def sip_keepalive(self) -> int:
        return self._get_int("sip_keepalive", 30)

    @property
    def sip_user_agent(self) -> str:
        return cast(str, self._kw.get("sip_user_agent", "SIP.js/0.21.1"))

    @property
    def sip_ws_port(self) -> int:
        return self._get_int("sip_ws_port", 7443)
