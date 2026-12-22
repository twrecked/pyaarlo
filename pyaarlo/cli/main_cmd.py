from __future__ import annotations

import asyncio
import datetime
import os
import shutil
import signal
import sys
import time
from pathlib import Path
from typing import Any

import click

from .cache import clear_cache, fill_cache, load_cache, is_cache_stale
from .common import (
    CLIContext,
    clear_user_session,
    common_options,
    create_pyarlo,
    get_auth_status,
    print_auth_status,
    run_async_cli,
    setup_logging,
)
from .config import (
    get_default_cache_path,
    get_default_config_path,
    load_config,
    parse_tfa_spec,
    read_config_file,
    save_config_file,
)
from .recording import record_camera, recording_timezone
from .targets import parse_targets, resolve_devices, resolve_location
from .. import PyArlo
from ..base_station import ArloBaseStation
from ..constant import CAPTION_UPDATE_KEY, LAST_VIDEO_CREATED_KEY
from ..feed import FeedMetadataError
from ..media import (
    extract_base_dir_from_format,
    format_bytes,
    prune_media_files,
    scan_prunable_media,
)


@click.group()
@common_options
@click.pass_context
def cli(
    ctx: click.Context,
    config_path: str | None,
    hass: bool,
    hass_dir: str | None,
    verbose: int,
    username: str | None,
    password: str | None,
    backend: str | None,
    inline: bool | None,
    ignore_cache: bool,
    debug_report: str | None,
) -> None:
    """PyArlo command-line interface for device actions and automation."""
    setup_logging(verbose)
    ctx.obj = CLIContext(
        config_path=config_path,
        hass=hass,
        hass_dir=hass_dir,
        ignore_cache=ignore_cache,
        verbose=verbose,
        username=username,
        password=password,
        backend=backend,
        inline=inline,
        debug_report=debug_report,
    )


# -------------------------------------------------------------------------
# Login
# -------------------------------------------------------------------------
@cli.command()
@click.option("--status", is_flag=True, default=False, help="Display token timeouts and authentication status")
@click.option("--tfa", default=None, help="2FA delivery and entry spec (e.g. push, email:imap, email:console, sms)")
@click.option("--push", is_flag=True, default=False, help="Shortcut for --tfa push")
@click.option("--force", is_flag=True, default=False, help="Force full re-authentication even if session token is still valid")
@click.option("--tfa-host", default=None, help="IMAP server host for 2FA")
@click.option("--tfa-user", default=None, help="IMAP username for 2FA")
@click.option("--tfa-pass", default=None, help="IMAP password for 2FA")
@click.option("--factor-id", default=None, help="Use this exact 2FA factor (see 'pyaarlo tfa-factors')")
@click.pass_obj
def login(
    cli_ctx: CLIContext,
    status: bool,
    tfa: str | None,
    push: bool,
    force: bool,
    tfa_host: str | None,
    tfa_user: str | None,
    tfa_pass: str | None,
    factor_id: str | None,
) -> None:
    """Log in to Arlo, verify credentials, refresh cache, or check token status."""
    if status:
        auth_status = get_auth_status(cli_ctx.config)
        code = print_auth_status(auth_status)
        cache_file = cli_ctx.cache_path if cli_ctx.hass_dir else None
        cached = load_cache(cache_file)
        if cached:
            restricted = [
                d for d in cached.get("devices", [])
                if d.get("is_shared") and not d.get("has_access_rights", True)
            ]
            if restricted:
                names = ", ".join(d.get("name", d.get("id")) for d in restricted)
                click.echo(f"\n⚠️  Warning: {len(restricted)} shared device(s) lack 'Allow Access Rights' (userRole: GUEST).")
                click.echo("    Control features, capabilities, and streaming will be restricted.")
                click.echo(f"    Affected: {names}")
        cli_ctx.finish_debug_report()
        sys.exit(code)

    if push:
        cli_ctx.cli_overrides["tfa"] = "push"
    elif tfa:
        cli_ctx.cli_overrides["tfa"] = tfa.strip().lower()

    if tfa_host is not None:
        cli_ctx.cli_overrides["tfa_host"] = tfa_host
    if tfa_user is not None:
        cli_ctx.cli_overrides["tfa_username"] = tfa_user
    if tfa_pass is not None:
        cli_ctx.cli_overrides["tfa_password"] = tfa_pass
    if factor_id is not None:
        cli_ctx.cli_overrides["tfa_factor_id"] = factor_id

    if force:
        clear_user_session(cli_ctx.config)
        click.echo("Force flag set: previous session tokens cleared.")

    async def _login() -> int:
        click.echo(
            f"Authenticating with Arlo (2FA: {cli_ctx.config.get('tfa')})..."
        )
        arlo = await create_pyarlo(cli_ctx.config, wait_for_setup=True)
        try:
            cache_data = fill_cache(arlo)
            dev_count = len(cache_data.get("devices", []))
            loc_count = len(cache_data.get("locations", []))
            click.echo(f"Successfully authenticated as {cli_ctx.config.get('username')}.")
            click.echo(f"Discovered {dev_count} devices across {loc_count} locations.\n")

            auth_status = get_auth_status(cli_ctx.config)
            print_auth_status(auth_status)
            return 0
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _login())


@cli.command("tfa-factors")
@click.pass_obj
def tfa_factors(cli_ctx: CLIContext) -> None:
    """List the 2FA factors configured on the Arlo account.

    Pass the id of the one you want to 'login --factor-id', or set it as
    tfa_factor_id, to always use that exact factor.
    """

    async def _list() -> int:
        arlo = await create_pyarlo(cli_ctx.config, wait_for_setup=False, start_background=False)
        try:
            factors = await arlo.tfa_factors()
            if factors is None:
                click.echo("Error: unable to read the 2FA factor list.", err=True)
                return 1
            if not factors:
                click.echo("No 2FA factors configured.")
                return 0
            for factor in factors:
                name = factor.get("displayName") or factor.get("factorNickname") or "?"
                click.echo(f"{name}")
                click.echo(f"  factor-id: {factor.get('factorId')}")
                click.echo(f"  type:      {factor.get('factorType')}")
                click.echo(f"  role:      {factor.get('factorRole')}")
                click.echo(f"  nickname:  {factor.get('factorNickname')}")
            return 0
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _list())


# -------------------------------------------------------------------------
# Cache
# -------------------------------------------------------------------------
@cli.group()
def cache() -> None:
    """Manage local device and location cache."""
    pass


@cache.command("fill")
@click.pass_obj
def cache_fill(cli_ctx: CLIContext) -> None:
    """Populate or update local cache from Arlo."""
    async def _fill() -> int:
        click.echo("Querying Arlo for fresh device and location catalog...")
        cache_path = cli_ctx.cache_path if cli_ctx.hass_dir else get_default_cache_path()
        arlo = await create_pyarlo(cli_ctx.config, wait_for_setup=True)
        try:
            cache_data = fill_cache(arlo, cache_path)
            dev_count = len(cache_data.get("devices", []))
            loc_count = len(cache_data.get("locations", []))
            click.echo(f"Cache updated: {dev_count} devices, {loc_count} locations saved to {cache_path}")
            return 0
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _fill())


@cache.command("clear")
@click.pass_obj
def cache_clear(cli_ctx: CLIContext) -> None:
    """Remove local cache file."""
    path = cli_ctx.cache_path if cli_ctx.hass_dir else get_default_cache_path()
    if clear_cache(path):
        click.echo(f"Cache cleared: {path}")
    else:
        click.echo(f"No cache file existed at {path}")
    cli_ctx.finish_debug_report()
    sys.exit(0)


@cache.command("show")
@click.pass_obj
def cache_show(cli_ctx: CLIContext) -> None:
    """Display information about current cache."""
    cache_path = cli_ctx.cache_path if cli_ctx.hass_dir else get_default_cache_path()
    cached = load_cache(cache_path)
    if not cached:
        click.echo(f"No cache found at {cache_path}")
        cli_ctx.finish_debug_report()
        sys.exit(0)

    ts = cached.get("timestamp", 0)
    age_seconds = int(time.time() - ts) if ts else 0
    age_str = f"{age_seconds} seconds ago" if age_seconds < 120 else f"{age_seconds // 60} minutes ago"
    is_stale = is_cache_stale(cached)

    devices = cached.get("devices", [])
    locations = cached.get("locations", [])

    counts: dict[str, int] = {}
    for d in devices:
        t = d.get("type", "unknown")
        counts[t] = counts.get(t, 0) + 1

    click.echo(f"Cache Location: {cache_path}")
    click.echo(f"Last Updated:   {time.ctime(ts)} ({age_str}) {'[STALE]' if is_stale else '[VALID]'}")
    click.echo(f"Total Devices:  {len(devices)}")
    for t, cnt in sorted(counts.items()):
        click.echo(f"  - {t}: {cnt}")
    click.echo(f"Locations:      {len(locations)}")
    for loc in locations:
        click.echo(f"  - {loc.get('name')} (ID: {loc.get('id')}, Mode: {loc.get('mode')})")
    cli_ctx.finish_debug_report()
    sys.exit(0)


# -------------------------------------------------------------------------
# Config
# -------------------------------------------------------------------------
@cli.group("config")
def config_group() -> None:
    """View, create, update, or set configuration values."""
    pass


def _run_config_wizard(current: dict[str, Any] | None = None, is_update: bool = False) -> dict[str, Any]:
    current = current or {}
    new_cfg: dict[str, Any] = dict(current)

    click.echo("\n--- PyArlo Configuration Wizard ---")
    if is_update:
        click.echo("Press Enter to keep the current value shown in brackets.\n")
    else:
        click.echo("Please answer the following questions to create your configuration.\n")

    # 1. Username
    default_user = current.get("username", "")
    username = click.prompt(
        "Arlo username (email)",
        default=default_user if default_user else None,
    )
    new_cfg["username"] = username

    # 2. Password
    if is_update and current.get("password"):
        if click.confirm("Keep existing Arlo password?", default=True):
            new_cfg["password"] = current["password"]
        else:
            new_cfg["password"] = click.prompt("Enter new Arlo password", hide_input=True)
    else:
        new_cfg["password"] = click.prompt("Arlo password", hide_input=True)

    # 3. 2FA Delivery
    curr_tfa = current.get("tfa")
    if not curr_tfa:
        t_type = current.get("tfa_type", "push").lower()
        t_src = current.get("tfa_source", "push").lower()
        curr_tfa = "push" if t_type == "push" else ("sms" if t_type == "sms" else f"email:{t_src}")

    curr_tfa_type, curr_tfa_src = parse_tfa_spec(curr_tfa)

    click.echo("\nSelect 2FA delivery method:")
    click.echo("  push  - Arlo mobile app push notification (Recommended - no code entry needed)")
    click.echo("  email - Verification code sent to your email inbox")
    click.echo("  sms   - Verification code sent via text message (SMS)")
    tfa_type = click.prompt(
        "2FA delivery method",
        type=click.Choice(["push", "email", "sms"], case_sensitive=False),
        default=curr_tfa_type,
    ).lower()

    # Clean up legacy keys
    new_cfg.pop("tfa_type", None)
    new_cfg.pop("tfa_source", None)

    if tfa_type == "push":
        new_cfg["tfa"] = "push"
        new_cfg.pop("tfa_host", None)
        new_cfg.pop("tfa_username", None)
        new_cfg.pop("tfa_password", None)

    elif tfa_type == "sms":
        new_cfg["tfa"] = "sms"
        new_cfg.pop("tfa_host", None)
        new_cfg.pop("tfa_username", None)
        new_cfg.pop("tfa_password", None)

    elif tfa_type == "email":
        click.echo("\nHow should PyArlo retrieve the email verification code?")
        click.echo("  console - Prompt you interactively on the terminal to type the code")
        click.echo("  imap    - Connect to your email inbox automatically via IMAP")
        tfa_source = click.prompt(
            "Email code entry method",
            type=click.Choice(["console", "imap"], case_sensitive=False),
            default=curr_tfa_src if curr_tfa_type == "email" else "console",
        ).lower()

        new_cfg["tfa"] = f"email:{tfa_source}"

        if tfa_source == "imap":
            default_host = current.get("tfa_host")
            if not default_host:
                default_host = "imap.gmail.com" if "@gmail" in username.lower() else "imap.example.com"
            new_cfg["tfa_host"] = click.prompt("IMAP server host", default=default_host)

            default_imap_user = current.get("tfa_username", username)
            new_cfg["tfa_username"] = click.prompt("IMAP username", default=default_imap_user)

            if is_update and current.get("tfa_password"):
                if click.confirm("Keep existing IMAP password?", default=True):
                    new_cfg["tfa_password"] = current["tfa_password"]
                else:
                    new_cfg["tfa_password"] = click.prompt("Enter new IMAP password/app-password", hide_input=True)
            else:
                new_cfg["tfa_password"] = click.prompt("IMAP password or app-password", hide_input=True)
        else:
            new_cfg.pop("tfa_host", None)
            new_cfg.pop("tfa_username", None)
            new_cfg.pop("tfa_password", None)

    # 4. Backend
    curr_backend = current.get("backend", "auto").lower()
    if curr_backend not in ("auto", "mqtt", "sse"):
        curr_backend = "auto"
    new_cfg["backend"] = click.prompt(
        "\nEvent stream backend",
        type=click.Choice(["auto", "mqtt", "sse"], case_sensitive=False),
        default=curr_backend,
    ).lower()

    return new_cfg


def _show_config_impl(cli_ctx: CLIContext, unmask: bool) -> None:
    target_path = Path(cli_ctx.config_path) if cli_ctx.config_path else get_default_config_path()
    file_cfg = read_config_file(target_path)
    active_cfg = cli_ctx.config

    click.echo(f"Config File Path: {target_path}")
    click.echo(f"File Status:      {'Found' if target_path.is_file() else 'Not found'}\n")

    def _mask_val(key: str, val: Any) -> Any:
        if not unmask and key in ("password", "tfa_password") and val:
            return "********"
        return val

    if file_cfg:
        click.echo("Config File Contents:")
        for k, v in sorted(file_cfg.items()):
            click.echo(f"  {k}: {repr(_mask_val(k, v))}")
    else:
        click.echo("Config File Contents: (empty or missing)")

    click.echo("\nActive Resolved Configuration (including environment & defaults):")
    for k, v in sorted(active_cfg.items()):
        click.echo(f"  {k}: {repr(_mask_val(k, v))}")

    if not unmask and (active_cfg.get("password") or active_cfg.get("tfa_password")):
        click.echo("\n(Passwords are masked. Use 'pyaarlo config show --unmask' to display in plain text.)")

    cli_ctx.finish_debug_report()
    sys.exit(0)


@config_group.command("show")
@click.option("--unmask", is_flag=True, default=False, help="Display passwords in plain text instead of masking")
@click.pass_obj
def config_show(cli_ctx: CLIContext, unmask: bool) -> None:
    """Display current configuration and file path."""
    _show_config_impl(cli_ctx, unmask)


@config_group.command("dump")
@click.option("--unmask", is_flag=True, default=False, help="Display passwords in plain text instead of masking")
@click.pass_obj
def config_dump(cli_ctx: CLIContext, unmask: bool) -> None:
    """Alias for 'pyaarlo config show'."""
    _show_config_impl(cli_ctx, unmask)


@config_group.command("create")
@click.option("--force", is_flag=True, default=False, help="Overwrite existing configuration file without prompting")
@click.pass_obj
def config_create(cli_ctx: CLIContext, force: bool) -> None:
    """Interactive wizard to create a new configuration file."""
    target_path = Path(cli_ctx.config_path) if cli_ctx.config_path else get_default_config_path()
    if target_path.is_file() and not force:
        if not click.confirm(f"Configuration file already exists at {target_path}. Overwrite?", default=False):
            click.echo("Aborted. Use 'pyaarlo config update' to edit existing settings.")
            cli_ctx.finish_debug_report()
            sys.exit(0)

    new_cfg = _run_config_wizard(is_update=False)
    save_config_file(new_cfg, target_path)
    click.echo(f"\nConfiguration successfully saved to {target_path}!")

    if click.confirm("\nTest authentication with Arlo now?", default=True):
        click.echo("Connecting to Arlo to verify credentials...")

        async def _test() -> int:
            try:
                test_cfg = load_config(config_path=target_path)
                arlo = await create_pyarlo(test_cfg, wait_for_setup=False, start_background=False)
                try:
                    fill_cache(arlo)
                    click.echo("Authentication successful! Cache populated.")
                    return 0
                finally:
                    await arlo.stop(logout=False)
            except Exception as err:
                click.echo(f"Authentication failed: {err}", err=True)
                return 1

        run_async_cli(cli_ctx, _test())
    else:
        cli_ctx.finish_debug_report()
        sys.exit(0)


@config_group.command("update")
@click.pass_obj
def config_update(cli_ctx: CLIContext) -> None:
    """Interactive wizard to update existing configuration with defaults."""
    target_path = Path(cli_ctx.config_path) if cli_ctx.config_path else get_default_config_path()
    existing = read_config_file(target_path)
    if not existing:
        click.echo(f"No existing configuration found at {target_path}. Starting new configuration.\n")

    updated_cfg = _run_config_wizard(current=existing, is_update=bool(existing))
    save_config_file(updated_cfg, target_path)
    click.echo(f"\nConfiguration successfully updated at {target_path}!")

    if click.confirm("\nTest authentication with Arlo now?", default=True):
        click.echo("Connecting to Arlo to verify credentials...")

        async def _test() -> int:
            try:
                test_cfg = load_config(config_path=target_path)
                arlo = await create_pyarlo(test_cfg, wait_for_setup=False, start_background=False)
                try:
                    fill_cache(arlo)
                    click.echo("Authentication successful! Cache updated.")
                    return 0
                finally:
                    await arlo.stop(logout=False)
            except Exception as err:
                click.echo(f"Authentication failed: {err}", err=True)
                return 1

        run_async_cli(cli_ctx, _test())
    else:
        cli_ctx.finish_debug_report()
        sys.exit(0)


@config_group.command("set")
@click.argument("key")
@click.argument("value")
@click.pass_obj
def config_set(cli_ctx: CLIContext, key: str, value: str) -> None:
    """Set a single configuration key and value directly."""
    target_path = Path(cli_ctx.config_path) if cli_ctx.config_path else get_default_config_path()
    cfg_data = read_config_file(target_path)

    key_lower = key.strip().lower()

    if key_lower in ("tfa", "tfa_type"):
        t_type, t_source = parse_tfa_spec(value)
        normalized_tfa = value if ":" in value or value in ("push", "sms") else f"{t_type}:{t_source}"
        cfg_data["tfa"] = normalized_tfa
        cfg_data.pop("tfa_type", None)
        cfg_data.pop("tfa_source", None)
        click.echo(f"Set tfa='{normalized_tfa}'")
    else:
        # Convert booleans or numbers if applicable
        if value.lower() in ("true", "yes", "1"):
            cfg_data[key] = True
        elif value.lower() in ("false", "no", "0"):
            cfg_data[key] = False
        else:
            try:
                cfg_data[key] = int(value)
            except ValueError:
                try:
                    cfg_data[key] = float(value)
                except ValueError:
                    cfg_data[key] = value
        click.echo(f"Set {key}={repr(cfg_data[key])}")

    save_config_file(cfg_data, target_path)
    click.echo(f"Saved to {target_path}")
    cli_ctx.finish_debug_report()
    sys.exit(0)


# -------------------------------------------------------------------------
# Light
# -------------------------------------------------------------------------
@cli.group()
def light() -> None:
    """Control Arlo lights (turn on, turn off, set brightness)."""
    pass


def _exec_light_turn_on(cli_ctx: CLIContext, targets: tuple[str, ...], brightness: int | None) -> None:
    target_names = parse_targets(targets)
    if not target_names:
        click.echo("Error: Please specify at least one light name, ID, or 'all'.", err=True)
        sys.exit(1)

    async def _turn_on() -> int:
        use_cache = not cli_ctx.ignore_cache
        inline = bool(cli_ctx.config.get("inline_mode", False))
        arlo = await create_pyarlo(
            cli_ctx.config,
            wait_for_setup=inline,
            start_background=inline,
            refresh_devices=not use_cache,
        )
        try:
            if "all" in [t.lower() for t in target_names]:
                matched = list(arlo.lights)
                missing: list[str] = []
            else:
                matched, missing = resolve_devices(arlo.lights, target_names)
                if missing and use_cache:
                    await arlo._refresh_devices(force=True)
                    arlo._build_objects()
                    matched, missing = resolve_devices(arlo.lights, target_names)

            exit_code = 0
            for name in missing:
                click.echo(f"Error: Light '{name}' not found.", err=True)
                exit_code = 1

            for lt in matched:
                await lt.turn_on(brightness=brightness)
                bright_str = f" (brightness: {brightness})" if brightness is not None else ""
                click.echo(f"[{lt.name}] Turned ON{bright_str}")

            return exit_code
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _turn_on())


def _exec_light_turn_off(cli_ctx: CLIContext, targets: tuple[str, ...]) -> None:
    target_names = parse_targets(targets)
    if not target_names:
        click.echo("Error: Please specify at least one light name, ID, or 'all'.", err=True)
        sys.exit(1)

    async def _turn_off() -> int:
        use_cache = not cli_ctx.ignore_cache
        inline = bool(cli_ctx.config.get("inline_mode", False))
        arlo = await create_pyarlo(
            cli_ctx.config,
            wait_for_setup=inline,
            start_background=inline,
            refresh_devices=not use_cache,
        )
        try:
            if "all" in [t.lower() for t in target_names]:
                matched = list(arlo.lights)
                missing: list[str] = []
            else:
                matched, missing = resolve_devices(arlo.lights, target_names)
                if missing and use_cache:
                    await arlo._refresh_devices(force=True)
                    arlo._build_objects()
                    matched, missing = resolve_devices(arlo.lights, target_names)

            exit_code = 0
            for name in missing:
                click.echo(f"Error: Light '{name}' not found.", err=True)
                exit_code = 1

            for lt in matched:
                await lt.turn_off()
                click.echo(f"[{lt.name}] Turned OFF")

            return exit_code
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _turn_off())


@light.command("turn-on")
@click.argument("targets", nargs=-1, required=True)
@click.option("-b", "--brightness", type=int, default=None, help="Brightness level (0-255)")
@click.pass_obj
def light_turn_on(cli_ctx: CLIContext, targets: tuple[str, ...], brightness: int | None) -> None:
    """Turn on one or more lights by name or ID (or 'all')."""
    _exec_light_turn_on(cli_ctx, targets, brightness)


@light.command("turn-off")
@click.argument("targets", nargs=-1, required=True)
@click.pass_obj
def light_turn_off(cli_ctx: CLIContext, targets: tuple[str, ...]) -> None:
    """Turn off one or more lights by name or ID (or 'all')."""
    _exec_light_turn_off(cli_ctx, targets)


@light.command("on")
@click.argument("targets", nargs=-1, required=True)
@click.option("-b", "--brightness", type=int, default=None, help="Brightness level (0-255)")
@click.pass_obj
def light_on_alias(cli_ctx: CLIContext, targets: tuple[str, ...], brightness: int | None) -> None:
    """Turn on one or more lights (alias for turn-on)."""
    _exec_light_turn_on(cli_ctx, targets, brightness)


@light.command("off")
@click.argument("targets", nargs=-1, required=True)
@click.pass_obj
def light_off_alias(cli_ctx: CLIContext, targets: tuple[str, ...]) -> None:
    """Turn off one or more lights (alias for turn-off)."""
    _exec_light_turn_off(cli_ctx, targets)


@light.command("brightness")
@click.argument("level", type=int)
@click.argument("targets", nargs=-1, required=True)
@click.pass_obj
def light_brightness(cli_ctx: CLIContext, level: int, targets: tuple[str, ...]) -> None:
    """Set brightness level (0-255) for one or more lights."""
    target_names = parse_targets(targets)
    if not target_names:
        click.echo("Error: Please specify at least one light name or ID.", err=True)
        sys.exit(1)

    async def _set_brightness() -> int:
        use_cache = not cli_ctx.ignore_cache
        inline = bool(cli_ctx.config.get("inline_mode", False))
        arlo = await create_pyarlo(
            cli_ctx.config,
            wait_for_setup=inline,
            start_background=inline,
            refresh_devices=not use_cache,
        )
        try:
            if "all" in [t.lower() for t in target_names]:
                matched = list(arlo.lights)
                missing: list[str] = []
            else:
                matched, missing = resolve_devices(arlo.lights, target_names)
                if missing and use_cache:
                    await arlo._refresh_devices(force=True)
                    arlo._build_objects()
                    matched, missing = resolve_devices(arlo.lights, target_names)

            exit_code = 0
            for name in missing:
                click.echo(f"Error: Light '{name}' not found.", err=True)
                exit_code = 1

            for lt in matched:
                await lt.set_brightness(level)
                click.echo(f"[{lt.name}] Brightness set to {level}")

            return exit_code
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _set_brightness())


# -------------------------------------------------------------------------
# Siren
# -------------------------------------------------------------------------
@cli.group()
def siren() -> None:
    """Control Arlo sirens (turn on, turn off)."""
    pass


def _exec_siren_turn_on(cli_ctx: CLIContext, targets: tuple[str, ...], duration: int, volume: int) -> None:
    target_names = parse_targets(targets)
    if not target_names:
        click.echo("Error: Please specify at least one siren name, ID, or 'all'.", err=True)
        sys.exit(1)

    async def _turn_on() -> int:
        use_cache = not cli_ctx.ignore_cache
        inline = bool(cli_ctx.config.get("inline_mode", False))
        arlo = await create_pyarlo(
            cli_ctx.config,
            wait_for_setup=inline,
            start_background=inline,
            refresh_devices=not use_cache,
        )
        try:
            if "all" in [t.lower() for t in target_names]:
                matched = list(arlo.sirens)
                missing: list[str] = []
            else:
                matched, missing = resolve_devices(arlo.sirens, target_names)
                if missing and use_cache:
                    await arlo._refresh_devices(force=True)
                    arlo._build_objects()
                    matched, missing = resolve_devices(arlo.sirens, target_names)

            exit_code = 0
            for name in missing:
                click.echo(f"Error: Siren '{name}' not found.", err=True)
                exit_code = 1

            for s in matched:
                await s.turn_on(duration=duration, volume=volume)
                click.echo(f"[{s.name}] Turned ON (duration: {duration}s, volume: {volume})")

            return exit_code
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _turn_on())


def _exec_siren_turn_off(cli_ctx: CLIContext, targets: tuple[str, ...]) -> None:
    target_names = parse_targets(targets)
    if not target_names:
        click.echo("Error: Please specify at least one siren name, ID, or 'all'.", err=True)
        sys.exit(1)

    async def _turn_off() -> int:
        use_cache = not cli_ctx.ignore_cache
        inline = bool(cli_ctx.config.get("inline_mode", False))
        arlo = await create_pyarlo(
            cli_ctx.config,
            wait_for_setup=inline,
            start_background=inline,
            refresh_devices=not use_cache,
        )
        try:
            if "all" in [t.lower() for t in target_names]:
                matched = list(arlo.sirens)
                missing: list[str] = []
            else:
                matched, missing = resolve_devices(arlo.sirens, target_names)
                if missing and use_cache:
                    await arlo._refresh_devices(force=True)
                    arlo._build_objects()
                    matched, missing = resolve_devices(arlo.sirens, target_names)

            exit_code = 0
            for name in missing:
                click.echo(f"Error: Siren '{name}' not found.", err=True)
                exit_code = 1

            for s in matched:
                await s.turn_off()
                click.echo(f"[{s.name}] Turned OFF")

            return exit_code
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _turn_off())


@siren.command("turn-on")
@click.argument("targets", nargs=-1, required=True)
@click.option("-d", "--duration", type=int, default=300, help="Duration in seconds (default: 300)")
@click.option("-v", "--volume", type=int, default=8, help="Volume level (1-8, default: 8)")
@click.pass_obj
def siren_turn_on(cli_ctx: CLIContext, targets: tuple[str, ...], duration: int, volume: int) -> None:
    """Turn on one or more sirens by name or ID (or 'all')."""
    _exec_siren_turn_on(cli_ctx, targets, duration, volume)


@siren.command("turn-off")
@click.argument("targets", nargs=-1, required=True)
@click.pass_obj
def siren_turn_off(cli_ctx: CLIContext, targets: tuple[str, ...]) -> None:
    """Turn off one or more sirens by name or ID (or 'all')."""
    _exec_siren_turn_off(cli_ctx, targets)


@siren.command("on")
@click.argument("targets", nargs=-1, required=True)
@click.option("-d", "--duration", type=int, default=300, help="Duration in seconds (default: 300)")
@click.option("-v", "--volume", type=int, default=8, help="Volume level (1-8, default: 8)")
@click.pass_obj
def siren_on_alias(cli_ctx: CLIContext, targets: tuple[str, ...], duration: int, volume: int) -> None:
    """Turn on one or more sirens (alias for turn-on)."""
    _exec_siren_turn_on(cli_ctx, targets, duration, volume)


@siren.command("off")
@click.argument("targets", nargs=-1, required=True)
@click.pass_obj
def siren_off_alias(cli_ctx: CLIContext, targets: tuple[str, ...]) -> None:
    """Turn off one or more sirens (alias for turn-off)."""
    _exec_siren_turn_off(cli_ctx, targets)


# -------------------------------------------------------------------------
# Location
# -------------------------------------------------------------------------
@cli.group()
def location() -> None:
    """View and change location modes."""
    pass


@location.command("list")
@click.pass_obj
def location_list(cli_ctx: CLIContext) -> None:
    """List locations and their current/available modes."""
    async def _list() -> int:
        # Check cache if valid
        if not cli_ctx.ignore_cache:
            cached = load_cache()
            if cached and not is_cache_stale(cached) and cached.get("locations"):
                for loc in cached["locations"]:
                    modes = list(loc.get("available_modes", {}).keys())
                    click.echo(f"Location: {loc.get('name')} (ID: {loc.get('id')})")
                    click.echo(f"  Active Mode:     {loc.get('mode')}")
                    click.echo(f"  Available Modes: {', '.join(modes)}")
                return 0

        arlo = await create_pyarlo(cli_ctx.config, wait_for_setup=True)
        try:
            for loc in arlo.locations:
                modes = list(loc.available_modes_with_ids.keys())
                click.echo(f"Location: {loc.name} (ID: {loc.device_id})")
                click.echo(f"  Active Mode:     {loc.mode}")
                click.echo(f"  Available Modes: {', '.join(modes)}")
            fill_cache(arlo)
            return 0
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _list())


@location.command("get-mode")
@click.option("-l", "--location", "loc_target", default=None, help="Location name or ID (optional if only 1 location)")
@click.option("--json", "json_output", is_flag=True, default=False, help="Output in JSON format")
@click.pass_obj
def location_get_mode(cli_ctx: CLIContext, loc_target: str | None, json_output: bool) -> None:
    """Get the current live armed/disarmed mode for a location (and per-device modes in Custom Mode)."""
    async def _get_mode() -> int:
        inline = bool(cli_ctx.config.get("inline_mode", False))
        arlo = await create_pyarlo(
            cli_ctx.config,
            wait_for_setup=inline,
            start_background=inline,
            refresh_devices=True,
        )
        try:
            target_loc = resolve_location(arlo.locations, loc_target)
            if target_loc is None:
                if not arlo.locations:
                    click.echo("Error: No locations found on this Arlo account.", err=True)
                elif loc_target is None:
                    click.echo("Error: Multiple locations found. Please specify --location <name-or-id>.", err=True)
                else:
                    click.echo(f"Error: Location '{loc_target}' not found.", err=True)
                return 1

            # Fetch live activeMode
            await target_loc.update_mode()

            device_modes = target_loc.active_custom_modes
            if json_output:
                import json
                out_data = {
                    "location": target_loc.name,
                    "id": target_loc.device_id,
                    "mode": target_loc.mode,
                    "is_custom_mode": target_loc.is_custom_mode,
                    "devices": device_modes,
                }
                click.echo(json.dumps(out_data, indent=2))
                return 0

            click.echo(f"Location:    {target_loc.name} (ID: {target_loc.device_id})")
            click.echo(f"Active Mode: {target_loc.mode}")
            if target_loc.is_custom_mode:
                click.echo("Device Custom Modes:")
                for dev_id, dev_mode in device_modes.items():
                    base = next((b for b in arlo.base_stations if b.device_id == dev_id), None)
                    dev_name = base.name if base else dev_id
                    click.echo(f"  - {dev_name} ({dev_id}): {dev_mode}")
            return 0
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _get_mode())


@location.command("set-mode")
@click.argument("mode")
@click.option("-l", "--location", "loc_target", default=None, help="Location name or ID (optional if only 1 location)")
@click.pass_obj
def location_set_mode(cli_ctx: CLIContext, mode: str, loc_target: str | None) -> None:
    """Set the armed/disarmed mode for a location."""
    async def _set_mode() -> int:
        use_cache = not cli_ctx.ignore_cache
        inline = bool(cli_ctx.config.get("inline_mode", False))
        arlo = await create_pyarlo(
            cli_ctx.config,
            wait_for_setup=inline,
            start_background=inline,
            refresh_devices=not use_cache,
        )
        try:
            target_loc = resolve_location(arlo.locations, loc_target)
            if target_loc is None and use_cache:
                await arlo._refresh_locations(force=True)
                target_loc = resolve_location(arlo.locations, loc_target)

            if target_loc is None:
                if not arlo.locations:
                    click.echo("Error: No locations found on this Arlo account.", err=True)
                elif loc_target is None:
                    click.echo("Error: Multiple locations found. Please specify --location <name-or-id>.", err=True)
                else:
                    click.echo(f"Error: Location '{loc_target}' not found.", err=True)
                return 1

            click.echo(f"Setting mode '{mode}' on location '{target_loc.name}'...")
            await target_loc.set_mode(mode)
            click.echo(f"[{target_loc.name}] Mode changed to '{mode}' (Current: {target_loc.mode})")
            return 0
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _set_mode())


# -------------------------------------------------------------------------
# Device
# -------------------------------------------------------------------------
@cli.group()
def device() -> None:
    """View and change individual device or SmartHub modes."""
    pass


@device.command("get-mode")
@click.argument("device_target")
@click.option("-l", "--location", "loc_target", default=None, help="Location name or ID (optional if only 1 location)")
@click.option("--json", "json_output", is_flag=True, default=False, help="Output in JSON format")
@click.pass_obj
def device_get_mode(cli_ctx: CLIContext, device_target: str, loc_target: str | None, json_output: bool) -> None:
    """Get the current live mode for a device or SmartHub."""
    async def _get() -> int:
        inline = bool(cli_ctx.config.get("inline_mode", False))
        arlo = await create_pyarlo(
            cli_ctx.config,
            wait_for_setup=inline,
            start_background=inline,
            refresh_devices=True,
        )
        try:
            candidates: list[Any] = []
            candidates.extend(arlo.base_stations)
            candidates.extend(arlo.doorbells)
            candidates.extend(arlo.cameras)

            matched, missing = resolve_devices(candidates, [device_target])
            if not matched:
                click.echo(f"Error: Device '{device_target}' not found.", err=True)
                return 1

            dev = matched[0]
            is_base = isinstance(dev, ArloBaseStation) or getattr(dev, "device_type", "") == "basestation"
            parent_id = getattr(dev, "parent_id", None)
            dev_id = getattr(dev, "device_id", "")
            parent_hub = None
            if not is_base and parent_id and parent_id != dev_id:
                parent_hub = next((b for b in arlo.base_stations if b.device_id == parent_id), None)

            target_loc = None
            base_for_loc = dev if is_base else (parent_hub or getattr(dev, "base_station", None))
            if base_for_loc:
                base_dev_id = str(getattr(base_for_loc, "device_id", ""))
                for loc in arlo.locations:
                    device_ids = [str(gid) for gid in getattr(loc, "device_ids", [])]
                    if any(gid == base_dev_id or gid.endswith("_" + base_dev_id) for gid in device_ids):
                        target_loc = loc
                        break

            if target_loc is None:
                target_loc = resolve_location(arlo.locations, loc_target)

            if target_loc:
                await target_loc.update_mode()

            active_mode = getattr(dev, "mode", "unknown")
            custom_modes = target_loc.custom_modes_for_device(dev_id) if target_loc else {}
            if not custom_modes and parent_hub and target_loc:
                custom_modes = target_loc.custom_modes_for_device(parent_hub.device_id)

            if json_output:
                import json
                out = {
                    "name": dev.name,
                    "device_id": dev_id,
                    "device_type": getattr(dev, "device_type", "unknown"),
                    "mode": active_mode,
                    "parent_hub": parent_hub.name if parent_hub else None,
                    "parent_id": parent_id,
                    "location": target_loc.name if target_loc else None,
                    "location_mode": target_loc.mode if target_loc else None,
                    "available_custom_modes": custom_modes,
                }
                click.echo(json.dumps(out, indent=2))
                return 0

            click.echo(f"Device:        {dev.name} ({dev_id})")
            click.echo(f"Type:          {getattr(dev, 'device_type', 'unknown')}")
            if parent_hub:
                click.echo(f"Parent Hub:    {parent_hub.name} ({parent_hub.device_id})")
            if target_loc:
                click.echo(f"Location:      {target_loc.name} (Mode: {target_loc.mode})")
            click.echo(f"Active Mode:   {active_mode}")
            if custom_modes:
                click.echo("Custom Modes:")
                for c_name, c_uuid in custom_modes.items():
                    click.echo(f"  - {c_name} (UUID: {c_uuid})")
            return 0
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _get())


@device.command("set-mode")
@click.argument("device_target")
@click.argument("mode")
@click.option("-l", "--location", "loc_target", default=None, help="Location name or ID (optional if only 1 location)")
@click.option("--allow-hub", is_flag=True, default=False, help="Allow setting parent SmartHub mode when targeting an attached camera")
@click.option("--force", is_flag=True, default=False, help="Send mode change even if current mode already matches")
@click.pass_obj
def device_set_mode(
    cli_ctx: CLIContext,
    device_target: str,
    mode: str,
    loc_target: str | None,
    allow_hub: bool,
    force: bool,
) -> None:
    """Set the mode of an individual device or SmartHub in Custom Mode."""
    async def _set() -> int:
        inline = bool(cli_ctx.config.get("inline_mode", False))
        arlo = await create_pyarlo(
            cli_ctx.config,
            wait_for_setup=inline,
            start_background=inline,
            refresh_devices=True,
        )
        try:
            candidates: list[Any] = []
            candidates.extend(arlo.base_stations)
            candidates.extend(arlo.doorbells)
            candidates.extend(arlo.cameras)

            matched, missing = resolve_devices(candidates, [device_target])
            if not matched:
                click.echo(f"Error: Device '{device_target}' not found.", err=True)
                return 1

            dev = matched[0]
            is_base = isinstance(dev, ArloBaseStation) or getattr(dev, "device_type", "") == "basestation"
            dev_id = getattr(dev, "device_id", "")
            parent_id = getattr(dev, "parent_id", None)
            target_to_set = dev

            if not is_base and parent_id and parent_id != dev_id:
                parent_hub = next((b for b in arlo.base_stations if b.device_id == parent_id), None)
                if not allow_hub:
                    hub_name = parent_hub.name if parent_hub else parent_id
                    click.echo(
                        f"Notice: '{dev.name}' is attached to SmartHub '{hub_name}' ({parent_id}).\n"
                        "In Arlo V3, cameras on a SmartHub share the SmartHub's active custom mode.\n"
                        f"To set the SmartHub mode, target '{hub_name}' directly or pass '--allow-hub'.",
                        err=True,
                    )
                    return 1
                if parent_hub is not None:
                    target_to_set = parent_hub

            target_dev_id = getattr(target_to_set, "device_id", dev_id)

            target_loc = None
            target_dev_str = str(target_dev_id)
            for loc in arlo.locations:
                device_ids = [str(gid) for gid in getattr(loc, "device_ids", [])]
                if any(gid == target_dev_str or gid.endswith("_" + target_dev_str) for gid in device_ids):
                    target_loc = loc
                    break

            if target_loc is None:
                target_loc = resolve_location(arlo.locations, loc_target)

            if target_loc is None:
                click.echo(f"Error: No location found for device '{target_to_set.name}'.", err=True)
                return 1

            # Verify that the location is in Custom Mode live
            await target_loc.update_mode()
            if not target_loc.is_custom_mode:
                click.echo(
                    f"Error: Location '{target_loc.name}' is currently in standard mode '{target_loc.mode}'.\n"
                    "Individual device modes can only be changed when Custom Mode is active.\n"
                    "Switch to Custom Mode first with: pyaarlo location set-mode custom",
                    err=True,
                )
                return 1

            # Validate that the requested mode is a known custom mode for this device
            custom_modes = target_loc.custom_modes_for_device(target_dev_id)
            matched_custom = None
            for c_name in custom_modes:
                if c_name.lower() == mode.lower():
                    matched_custom = c_name
                    break

            if matched_custom is None:
                avail = ", ".join(custom_modes.keys()) if custom_modes else "none"
                click.echo(
                    f"Error: Mode '{mode}' is not a valid custom mode for '{target_to_set.name}'.\n"
                    f"Available custom modes: {avail}",
                    err=True,
                )
                return 1

            click.echo(f"Setting mode '{matched_custom}' on '{target_to_set.name}' ({target_dev_id}) in '{target_loc.name}'...")
            success = await target_loc.set_mode(matched_custom, force=force, device_id=target_dev_id)
            if not success:
                click.echo(f"Error: Failed to set mode '{mode}' on '{target_to_set.name}'.", err=True)
                return 1

            await target_loc.update_mode()
            updated_mode = target_loc.active_custom_mode(target_dev_id) or getattr(target_to_set, "mode", "unknown")
            click.echo(f"Success: [{target_to_set.name}] Mode changed to '{updated_mode}' (Location: {target_loc.mode})")
            return 0
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _set())


# -------------------------------------------------------------------------
# Camera
# -------------------------------------------------------------------------
@cli.group()
def camera() -> None:
    """Manage Arlo cameras (snapshot, stream)."""
    pass


@camera.command("ptz")
@click.argument("target")
@click.argument("direction", type=click.Choice(["left", "right", "up", "down", "home"]))
@click.option("--distance", default=0.05, type=click.FloatRange(0, 1, min_open=True))
@click.pass_obj
def camera_ptz(cli_ctx: CLIContext, target: str, direction: str, distance: float) -> None:
    """Move a camera one step or return it to its home position."""
    async def _move() -> int:
        arlo = await create_pyarlo(cli_ctx.config, wait_for_setup=True)
        try:
            matched, _ = resolve_devices(arlo.cameras, [target])
            if len(matched) != 1:
                raise click.ClickException("Specify exactly one camera by name or ID")
            cam = matched[0]
            if direction == "home":
                accepted = await cam.async_ptz_home()
            else:
                pan = {"left": -distance, "right": distance}.get(direction, 0.0)
                tilt = {"up": distance, "down": -distance}.get(direction, 0.0)
                accepted = await cam.async_ptz_relative_move(pan, tilt)
            if not accepted:
                raise click.ClickException("PTZ command failed")
            click.echo(f"[{cam.name}] PTZ command accepted")
            return 0
        except ValueError as err:
            raise click.ClickException(str(err)) from err
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _move())


@camera.command("snapshot")
@click.argument("targets", nargs=-1, required=True)
@click.pass_obj
def camera_snapshot(cli_ctx: CLIContext, targets: tuple[str, ...]) -> None:
    """Request a fresh snapshot from one or more cameras."""
    target_names = parse_targets(targets)
    if not target_names:
        click.echo("Error: Please specify at least one camera name or ID.", err=True)
        sys.exit(1)

    async def _snapshot() -> int:
        arlo = await create_pyarlo(cli_ctx.config, wait_for_setup=True)
        try:
            matched, missing = resolve_devices(arlo.cameras, target_names)

            exit_code = 0
            for name in missing:
                click.echo(f"Error: Camera '{name}' not found.", err=True)
                exit_code = 1

            for cam in matched:
                click.echo(f"[{cam.name}] Requesting snapshot...")
                success = await cam.request_snapshot()
                if success:
                    click.echo(f"[{cam.name}] Snapshot requested successfully.")
                else:
                    click.echo(f"[{cam.name}] Snapshot request returned false.")
                    exit_code = 1
            return exit_code
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _snapshot())


@camera.command("stream")
@click.argument("target")
@click.option("-f", "--start-ffmpeg", is_flag=True, default=False, help="Launch ffmpeg to capture stream to video_dir")
@click.pass_obj
def camera_stream(cli_ctx: CLIContext, target: str, start_ffmpeg: bool) -> None:
    """Get live stream URL for a camera."""
    async def _stream() -> int:
        arlo = await create_pyarlo(cli_ctx.config, wait_for_setup=True)
        try:
            matched, missing = resolve_devices(arlo.cameras, [target])
            if not matched:
                click.echo(f"Error: Camera '{target}' not found.", err=True)
                return 1

            cam = matched[0]
            click.echo(f"[{cam.name}] Requesting stream URL...")
            stream_url = await cam.get_stream()
            if not stream_url:
                click.echo(f"[{cam.name}] Failed to obtain stream URL.", err=True)
                return 1

            click.echo(f"Stream URL: {stream_url}")

            if start_ffmpeg:
                click.echo("Starting ffmpeg HLS capture in ./video_dir...")
                os.makedirs("video_dir", exist_ok=True)
                os.system(
                    f"ffmpeg -i '{stream_url}' -fflags flush_packets -max_delay 2 "
                    f"-flags -global_header -hls_time 2 -hls_list_size 3 -vcodec copy -y video_dir/video.m3u8"
                )

            return 0
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _stream())

@camera.command("record")
@click.argument("target")
@click.option("--duration", type=click.IntRange(1, 1800), default=30, show_default=True,
              help="Cloud recording length in seconds.")
@click.option("--timezone", help="Fallback IANA time zone, e.g. America/New_York.")
@click.pass_obj
def camera_record(cli_ctx: CLIContext, target: str, duration: int, timezone: str | None) -> None:
    """Record a camera to the Arlo cloud library (requires FFmpeg)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise click.ClickException("FFmpeg is required for camera record")
    zone = recording_timezone(timezone, cli_ctx.hass_dir)

    async def _record() -> int:
        arlo = await create_pyarlo(cli_ctx.config, wait_for_setup=True, start_background=True)
        try:
            matched, _ = resolve_devices(arlo.cameras, [target])
            if not matched:
                raise click.ClickException(f"Camera '{target}' not found")
            if len(matched) != 1:
                raise click.ClickException(f"Camera '{target}' is ambiguous; use its device ID")
            await record_camera(matched[0], ffmpeg, duration, zone)
            return 0
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _record())


@camera.command("sip-info")
@click.argument("target")
@click.pass_obj
def camera_sip_info(cli_ctx: CLIContext, target: str) -> None:
    """Display SIP signaling info and ICE servers for a camera."""
    async def _sip_info() -> int:
        arlo = await create_pyarlo(cli_ctx.config, wait_for_setup=True)
        try:
            matched, _ = resolve_devices(arlo.cameras, [target])
            if not matched:
                click.echo(f"Error: Camera '{target}' not found.", err=True)
                return 1

            cam = matched[0]
            click.echo(f"[{cam.name}] Fetching SIP info & ICE servers...")
            try:
                info = await cam.get_sip_info()
                click.echo(f"[{cam.name}] Model: {cam.model_id}, Interface Version: {cam.interface_version}")
                click.echo(f"[{cam.name}] SIP Streaming Supported: {cam.supports_sip_streaming}")
                click.echo(f"[{cam.name}] SIP Push-To-Talk Supported: {cam.supports_sip_push_to_talk}")
                click.echo(f"[{cam.name}] Full Duplex Talk Supported: {cam.has_full_duplex_push_to_talk}")
                ice_servers = info.get("ice_servers", [])
                click.echo(f"[{cam.name}] ICE servers returned: {len(ice_servers)}")
                for server in ice_servers:
                    click.echo(f"  urls: {server.get('urls')}")
                    if server.get("username"):
                        click.echo(f"  username: {server.get('username')}")
                return 0
            except Exception as e:
                click.echo(f"Error fetching SIP info: {e}", err=True)
                return 1
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _sip_info())


@camera.command("start-sip-stream")
@click.argument("target")
@click.option("--offer-file", type=click.Path(exists=True, dir_okay=False), required=True, help="Path to offer SDP file")
@click.option("--answer-file", type=click.Path(dir_okay=False), default=None, help="Optional path to save answer SDP file")
@click.pass_obj
def camera_start_sip_stream(cli_ctx: CLIContext, target: str, offer_file: str, answer_file: str | None) -> None:
    """Negotiate a live WebRTC stream via SIP signaling."""
    async def _start_sip() -> int:
        arlo = await create_pyarlo(cli_ctx.config, wait_for_setup=True)
        try:
            matched, _ = resolve_devices(arlo.cameras, [target])
            if not matched:
                click.echo(f"Error: Camera '{target}' not found.", err=True)
                return 1

            cam = matched[0]
            with open(offer_file, "r") as f:
                offer_sdp = f.read()

            click.echo(f"[{cam.name}] Getting SIP info...")
            await cam.get_sip_info()
            click.echo(f"[{cam.name}] Starting SIP stream negotiation...")
            answer_sdp = await cam.start_sip_stream(offer_sdp)
            click.echo(f"[{cam.name}] SIP stream established!")
            if answer_file:
                with open(answer_file, "w") as f:
                    f.write(answer_sdp)
                click.echo(f"[{cam.name}] Answer SDP written to {answer_file}")
            else:
                click.echo(f"[{cam.name}] Answer SDP:\n{answer_sdp}")

            click.echo(f"[{cam.name}] Stream is active. Press Ctrl+C to stop.")
            try:
                while True:
                    await asyncio.sleep(1)
            except (asyncio.CancelledError, KeyboardInterrupt):
                pass
            finally:
                click.echo(f"\n[{cam.name}] Stopping SIP stream...")
                await cam.stop_sip_stream()
                click.echo(f"[{cam.name}] Stream stopped.")
            return 0
        except Exception as e:
            click.echo(f"Error during SIP stream: {e}", err=True)
            return 1
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _start_sip())


# -------------------------------------------------------------------------
# Media
# -------------------------------------------------------------------------
@cli.group()
def media() -> None:
    """List and download recorded media."""
    pass


def _resolve_date_range(
    days: int | None,
    single_date: str | None,
    date_from: str | None,
    date_to: str | None,
) -> tuple[str, str]:
    now = datetime.datetime.now()
    if single_date:
        d = single_date.replace("-", "").strip()
        return d, d
    if date_from or date_to:
        d_from = date_from.replace("-", "").strip() if date_from else (now - datetime.timedelta(days=7)).strftime("%Y%m%d")
        d_to = date_to.replace("-", "").strip() if date_to else now.strftime("%Y%m%d")
        return d_from, d_to
    n_days = days if days is not None and days > 0 else 1
    d_from = (now - datetime.timedelta(days=n_days - 1)).strftime("%Y%m%d")
    d_to = now.strftime("%Y%m%d")
    return d_from, d_to


def _filter_videos(
    videos: list[Any],
    camera_filters: list[str],
    object_filter: str | None,
) -> list[Any]:
    results = []
    for vid in videos:
        # Camera filter
        if camera_filters:
            cam = getattr(vid, "camera", None)
            cam_name = getattr(cam, "name", "").lower()
            cam_id = getattr(cam, "device_id", "").lower()
            if not any(cf.lower() in (cam_name, cam_id) for cf in camera_filters):
                continue

        # Object filter
        if object_filter and object_filter.lower() != "all":
            obj_type = str(getattr(vid, "object_type", "") or "").lower()
            trigger = str(getattr(vid, "triggered_by", "") or "").lower()
            target_obj = object_filter.lower()
            if target_obj == "motion":
                if trigger != "motion" and not obj_type:
                    continue
            else:
                if target_obj not in (obj_type, trigger):
                    continue

        results.append(vid)

    # Sort newest first
    results.sort(key=lambda v: getattr(v, "created_at", 0), reverse=True)
    return results


@media.command("list")
@click.option("-c", "--camera", "cameras", default=None, help="Filter by camera name or device ID (comma-separated)")
@click.option("--days", type=int, default=1, help="Number of days back to search (default: 1)")
@click.option("--date", "single_date", default=None, help="Specific date to search (YYYY-MM-DD)")
@click.option("--from", "date_from", default=None, help="Start date (YYYY-MM-DD)")
@click.option("--to", "date_to", default=None, help="End date (YYYY-MM-DD)")
@click.option("--object", "object_type", default=None, help="Filter by detected object (person, vehicle, animal, package, motion)")
@click.option("--captions", is_flag=True, default=False, help="Include Arlo event captions")
@click.option("--compact", is_flag=True, default=False, help="Display one line per recording")
@click.option("--json", "json_output", is_flag=True, default=False, help="Display as JSON lines")
@click.pass_obj
def media_list(
    cli_ctx: CLIContext,
    cameras: str | None,
    days: int,
    single_date: str | None,
    date_from: str | None,
    date_to: str | None,
    object_type: str | None,
    captions: bool,
    compact: bool,
    json_output: bool,
) -> None:
    """List camera recordings with date and object filtering."""
    import json

    d_from, d_to = _resolve_date_range(days, single_date, date_from, date_to)
    cam_targets = parse_targets([cameras]) if cameras else []

    async def _run() -> int:
        use_cache = not cli_ctx.ignore_cache
        arlo = await create_pyarlo(
            cli_ctx.config,
            wait_for_setup=False,
            start_background=False,
            refresh_devices=not use_cache,
        )
        try:
            videos, _, _ = await arlo.ml._sync_library(d_from, d_to, [])
            if not videos:
                click.echo(f"No recordings found between {d_from} and {d_to}.")
                return 0

            filtered = _filter_videos(videos, cam_targets, object_type)
            if not filtered:
                click.echo(f"No recordings matching filters found between {d_from} and {d_to}.")
                return 0

            if captions:
                await arlo.feed.enrich_videos(filtered)

            for vid in filtered:
                cam = getattr(vid, "camera", None)
                cam_name = getattr(cam, "name", "unknown")
                cam_id = getattr(cam, "device_id", "unknown")
                obj_label = getattr(vid, "object_type", None) or getattr(vid, "triggered_by", None) or "recording"
                duration = getattr(vid, "media_duration_seconds", 0)
                dt = getattr(vid, "datetime", None)
                dt_str = dt.strftime("%Y-%m-%d %H:%M:%S") if dt else "unknown"
                vid_id = getattr(vid, "id", "")
                url = getattr(vid, "video_url", "")
                cap_text = getattr(vid, "caption", None)
                people = getattr(vid, "recognized_people", [])
                vehicles = getattr(vid, "recognized_vehicles", [])

                if json_output:
                    payload = {
                        "id": vid_id,
                        "timestamp": dt_str,
                        "camera": cam_name,
                        "camera_id": cam_id,
                        "object": obj_label,
                        "duration": duration,
                        "url": url,
                    }
                    if captions:
                        payload["caption"] = cap_text
                        payload["recognized_people"] = people
                        payload["recognized_vehicles"] = vehicles
                    click.echo(json.dumps(payload))
                elif compact:
                    caption_part = f' - "{cap_text}"' if (captions and cap_text) else ""
                    labels_parts = []
                    if captions and people:
                        labels_parts.append(f"people={', '.join(people)}")
                    if captions and vehicles:
                        labels_parts.append(f"vehicles={', '.join(vehicles)}")
                    labels_str = f" - {' '.join(labels_parts)}" if labels_parts else ""
                    click.echo(f"{dt_str} [{cam_name}] {obj_label} ({duration}s){caption_part}{labels_str} - id={vid_id}")
                else:
                    click.echo(f"[{dt_str}] {cam_name}: {obj_label} ({duration}s)")
                    if captions and cap_text:
                        click.echo(f"  Caption:  {cap_text}")
                    if captions and people:
                        click.echo(f"  People:   {', '.join(people)}")
                    if captions and vehicles:
                        click.echo(f"  Vehicles: {', '.join(vehicles)}")
                    click.echo(f"  ID:  {vid_id}")
                    click.echo(f"  URL: {url}")
            return 0
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _run())


@media.command("download")
@click.option("-c", "--camera", "cameras", default=None, help="Filter by camera name or device ID (comma-separated)")
@click.option("--days", type=int, default=1, help="Number of days back to search (default: 1)")
@click.option("--date", "single_date", default=None, help="Specific date to search (YYYY-MM-DD)")
@click.option("--from", "date_from", default=None, help="Start date (YYYY-MM-DD)")
@click.option("--to", "date_to", default=None, help="End date (YYYY-MM-DD)")
@click.option("--object", "object_type", default=None, help="Filter by detected object (person, vehicle, animal, package, motion)")
@click.option("-o", "--output-dir", default="./media", help="Destination folder for downloaded files (default: ./media)")
@click.option("--limit", type=int, default=None, help="Maximum number of files to download")
@click.option("--thumbnails", is_flag=True, default=False, help="Download thumbnail images instead of full videos")
@click.pass_obj
def media_download(
    cli_ctx: CLIContext,
    cameras: str | None,
    days: int,
    single_date: str | None,
    date_from: str | None,
    date_to: str | None,
    object_type: str | None,
    output_dir: str,
    limit: int | None,
    thumbnails: bool,
) -> None:
    """Download recordings or thumbnails to local disk."""
    d_from, d_to = _resolve_date_range(days, single_date, date_from, date_to)
    cam_targets = parse_targets([cameras]) if cameras else []

    async def _run() -> int:
        use_cache = not cli_ctx.ignore_cache
        arlo = await create_pyarlo(
            cli_ctx.config,
            wait_for_setup=False,
            start_background=False,
            refresh_devices=not use_cache,
        )
        try:
            videos, _, _ = await arlo.ml._sync_library(d_from, d_to, [])
            if not videos:
                click.echo(f"No recordings found between {d_from} and {d_to}.")
                return 0

            filtered = _filter_videos(videos, cam_targets, object_type)
            if not filtered:
                click.echo(f"No recordings matching filters found between {d_from} and {d_to}.")
                return 0

            if limit is not None and limit > 0:
                filtered = filtered[:limit]

            dest_dir = Path(output_dir)
            dest_dir.mkdir(parents=True, exist_ok=True)

            file_type = "thumbnail" if thumbnails else "video"
            click.echo(f"Downloading {len(filtered)} {file_type}(s) to {dest_dir}...")
            count = 0
            for vid in filtered:
                cam = getattr(vid, "camera", None)
                cam_name = getattr(cam, "name", "cam").replace(" ", "_").lower()
                dt = getattr(vid, "datetime", None)
                dt_str = dt.strftime("%Y%m%d_%H%M%S") if dt else f"id_{getattr(vid, 'id', '0')}"
                obj_label = getattr(vid, "object_type", None) or getattr(vid, "triggered_by", None) or "recording"
                ext = "jpg" if thumbnails else getattr(vid, "extension", "mp4")

                filename = str(dest_dir / f"{dt_str}_{cam_name}_{obj_label}.{ext}")

                if thumbnails:
                    ok = await vid.download_thumbnail(filename)
                else:
                    ok = await vid.download_video(filename)

                if ok:
                    click.echo(f"  [OK] {filename}")
                    count += 1
                else:
                    click.echo(f"  [FAILED] {filename}", err=True)

            click.echo(f"Successfully downloaded {count}/{len(filtered)} file(s).")
            return 0 if count == len(filtered) else 1
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _run())


@media.command("prune")
@click.option("--dir", "media_dir", default=None, help="Directory to prune (defaults to save_media_to directory or ./media)")
@click.option("--days", type=int, default=30, help="Retention period in days; files older than this will be pruned (default: 30)")
@click.option("--list", "show_list", is_flag=True, default=False, help="List all candidate files that meet the retention threshold")
@click.option("--dry-run", is_flag=True, default=False, help="Show files and total space that would be deleted without deleting anything")
@click.option("-y", "--yes", is_flag=True, default=False, help="Confirm deletion without prompting")
@click.option("-c", "--camera", "camera", default=None, help="Filter by camera name or device ID substring in file paths")
@click.option("--keep-empty-dirs", is_flag=True, default=False, help="Do not remove empty directories after deleting files")
@click.pass_obj
def media_prune(
    cli_ctx: CLIContext,
    media_dir: str | None,
    days: int,
    show_list: bool,
    dry_run: bool,
    yes: bool,
    camera: str | None,
    keep_empty_dirs: bool,
) -> None:
    """Prune locally downloaded recordings older than a specified number of days."""
    if days < 0:
        click.echo("Error: --days must be greater than or equal to 0.", err=True)
        sys.exit(1)

    target_dir = media_dir
    if not target_dir:
        save_fmt = cli_ctx.config.get("save_media_to", "")
        if save_fmt:
            target_dir = extract_base_dir_from_format(save_fmt)
        else:
            target_dir = "./media"

    resolved_path = Path(target_dir).expanduser().resolve()
    if not resolved_path.is_dir():
        click.echo(f"Media directory not found: {resolved_path}", err=True)
        sys.exit(1)

    click.echo(f"Scanning {resolved_path} for files older than {days} day(s)...")
    candidates = scan_prunable_media(
        resolved_path,
        retention_days=days,
        camera_filter=camera,
    )

    if not candidates:
        click.echo(f"No recordings older than {days} day(s) found in {resolved_path}.")
        return

    total_count = len(candidates)
    total_bytes = sum(c.size for c in candidates)
    formatted_total = format_bytes(total_bytes)

    if dry_run or show_list:
        display_limit = total_count if show_list else min(total_count, 50)
        for c in candidates[:display_limit]:
            try:
                rel = c.path.relative_to(resolved_path)
            except ValueError:
                rel = c.path
            dt_str = datetime.datetime.fromtimestamp(c.mtime).strftime("%Y-%m-%d %H:%M")
            click.echo(f"  [PRUNE] {rel} ({c.formatted_size}, {int(c.age_days)}d old, {dt_str})")

        if not show_list and total_count > display_limit:
            click.echo(f"  ... and {total_count - display_limit} more file(s). (Pass --list to see all files)")

    click.echo("")
    click.echo("Prune Summary:")
    click.echo(f"  Target Directory: {resolved_path}")
    click.echo(f"  Retention Cutoff: {days} day(s)")
    click.echo(f"  Candidate Files : {total_count:,}")
    click.echo(f"  Reclaimable     : {formatted_total}")

    if dry_run:
        click.echo("Dry run: No files were deleted.")
        return

    if not yes:
        if not click.confirm(f"Delete {total_count:,} file(s) ({formatted_total})?", default=False):
            click.echo("Aborted.")
            return

    click.echo("Pruning files...")
    deleted, freed, dirs = prune_media_files(
        candidates,
        remove_empty_dirs=not keep_empty_dirs,
        root_dir=resolved_path,
    )
    click.echo(f"Deleted {deleted:,} file(s) (freed {format_bytes(freed)}).")
    if not keep_empty_dirs:
        click.echo(f"Removed {dirs:,} empty directory(ies).")


# -------------------------------------------------------------------------
# Feed & Captions
# -------------------------------------------------------------------------
@cli.group()
def feed() -> None:
    """Access Arlo Feed items, recognition labels, and event captions."""
    pass


@feed.command("labels")
@click.option("--owner", default=None, help="Owner ID (defaults to primary account owner)")
@click.option("--json", "json_output", is_flag=True, default=False, help="Display as JSON")
@click.pass_obj
def feed_labels_cmd(cli_ctx: CLIContext, owner: str | None, json_output: bool) -> None:
    """List recognized people and vehicles from Arlo Feed."""
    import json

    async def _run() -> int:
        use_cache = not cli_ctx.ignore_cache
        arlo = await create_pyarlo(
            cli_ctx.config,
            wait_for_setup=False,
            start_background=False,
            refresh_devices=not use_cache,
        )
        try:
            if not owner:
                if arlo.cameras and getattr(arlo.cameras[0], "owner_id", None):
                    owner_id = arlo.cameras[0].owner_id
                else:
                    owner_id = getattr(arlo.be, "user_id", None)
            else:
                owner_id = owner
            if not owner_id:
                click.echo("Error: unable to determine account owner ID.", err=True)
                return 1

            known_faces: list[dict[str, Any]] = []
            known_vehicles: list[dict[str, Any]] = []
            unknown_faces: list[dict[str, Any]] = []
            unknown_vehicles: list[dict[str, Any]] = []

            # 1. Query location feed preferences (accessible to both primary and shared accounts)
            for loc in arlo.locations:
                try:
                    pref = await arlo.feed.feed_preference(owner_id, loc.device_id)
                    for f in pref.get("knownFaces", []):
                        if f not in known_faces:
                            known_faces.append(f)
                    for v in pref.get("knownVehicles", []):
                        if v not in known_vehicles:
                            known_vehicles.append(v)
                except Exception:
                    pass

            # 2. Query account labels if permitted
            try:
                raw_labels = await arlo.feed.labels(owner_id)
                for f in raw_labels.get("knownFaces", []):
                    if f not in known_faces:
                        known_faces.append(f)
                for v in raw_labels.get("knownVehicles", []):
                    if v not in known_vehicles:
                        known_vehicles.append(v)
                unknown_faces.extend(raw_labels.get("unknownFaces", []))
                unknown_vehicles.extend(raw_labels.get("unknownVehicles", []))
            except FeedMetadataError as err:
                if not known_faces and not known_vehicles:
                    if "not authorized" in str(err).lower() or err.http_status in (401, 403):
                        click.echo(
                            f"Account is not authorized to read recognition labels for owner {owner_id} "
                            "(shared/guest accounts typically do not have label permissions in Arlo).",
                            err=True,
                        )
                        return 1

            if json_output:
                combined = {
                    "knownFaces": known_faces,
                    "knownVehicles": known_vehicles,
                    "unknownFaces": unknown_faces,
                    "unknownVehicles": unknown_vehicles,
                }
                click.echo(json.dumps(combined, indent=2))
                return 0

            click.echo(f"Account Labels ({owner_id}):")
            click.echo(f"  Known People ({len(known_faces)}):")
            for f in known_faces:
                l_id = f.get("labelIds") or f.get("labelId")
                click.echo(f"    - {f.get('labelName', 'unnamed')} (ID: {l_id})")
            click.echo(f"  Known Vehicles ({len(known_vehicles)}):")
            for v in known_vehicles:
                l_id = v.get("labelIds") or v.get("labelId")
                click.echo(f"    - {v.get('labelName', 'unnamed')} (ID: {l_id})")
            if unknown_faces:
                click.echo(f"  Unknown Faces ({len(unknown_faces)}):")
                for u in unknown_faces:
                    click.echo(f"    - ID: {u.get('labelId')}")
            if unknown_vehicles:
                click.echo(f"  Unknown Vehicles ({len(unknown_vehicles)}):")
                for uv in unknown_vehicles:
                    click.echo(f"    - ID: {uv.get('labelId')}")
            return 0
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _run())


@feed.command("items")
@click.option("-c", "--camera", "camera_target", default=None, help="Filter by camera name or device ID")
@click.option("--date", default=None, help="Date in YYYYMMDD or YYYY-MM-DD (defaults to today)")
@click.option("--limit", type=int, default=50, help="Maximum items to return")
@click.option("--json", "json_output", is_flag=True, default=False, help="Display as JSON lines")
@click.pass_obj
def feed_items_cmd(
    cli_ctx: CLIContext,
    camera_target: str | None,
    date: str | None,
    limit: int,
    json_output: bool,
) -> None:
    """List raw Arlo Feed items for a specific date."""
    import json

    feed_date = date.replace("-", "").strip() if date else datetime.datetime.now().strftime("%Y%m%d")

    async def _run() -> int:
        use_cache = not cli_ctx.ignore_cache
        arlo = await create_pyarlo(
            cli_ctx.config,
            wait_for_setup=False,
            start_background=False,
            refresh_devices=not use_cache,
        )
        try:
            device_id = None
            owner_id = getattr(arlo.be, "user_id", None)
            if camera_target:
                cam = next(
                    (c for c in arlo.cameras if camera_target.lower() in (c.name.lower(), c.device_id.lower())),
                    None,
                )
                if not cam:
                    click.echo(f"Camera '{camera_target}' not found.", err=True)
                    return 1
                device_id = cam.device_id
                owner_id = cam.owner_id or cam.user_id or owner_id

            if not owner_id and arlo.cameras:
                owner_id = arlo.cameras[0].owner_id or arlo.cameras[0].user_id
            if not owner_id:
                click.echo("Error: unable to determine account owner ID.", err=True)
                return 1

            location_id = arlo.locations[0].device_id if arlo.locations else "default"
            items = await arlo.feed.items(
                owner_id=owner_id,
                location_id=location_id,
                from_date=feed_date,
                limit=limit,
                device_id=device_id,
            )
            if not items:
                click.echo(f"No feed items found for {feed_date}.")
                return 0

            for it in items:
                if json_output:
                    click.echo(json.dumps(it))
                else:
                    item_id = it.get("feedId", "")
                    created = it.get("utcCreatedDate", "")
                    c_id = it.get("deviceId", "")
                    harlem = it.get("harlem", [])
                    caption = harlem[0].get("shortCaption") if harlem and isinstance(harlem[0], dict) else None
                    click.echo(f"[{created}] Device: {c_id} FeedID: {item_id}")
                    if caption:
                        click.echo(f"  Caption: {caption}")
            return 0
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _run())


@feed.command("captions")
@click.option("-c", "--camera", "camera_target", default=None, help="Filter by camera name or device ID")
@click.option("--days", type=int, default=1, help="Number of days back to search")
@click.option("-f", "--follow", is_flag=True, default=False, help="Follow live recordings and stream caption updates")
@click.option("--json", "json_output", is_flag=True, default=False, help="Display as JSON")
@click.pass_obj
def feed_captions_cmd(
    cli_ctx: CLIContext,
    camera_target: str | None,
    days: int,
    follow: bool,
    json_output: bool,
) -> None:
    """Show event captions and recognition for recent recordings."""
    import json

    d_from, d_to = _resolve_date_range(days, None, None, None)

    async def _run() -> int:
        if follow:
            sys.stderr.write("Connecting to Arlo and watching for new recordings...\n")
            arlo = await create_pyarlo(cli_ctx.config, wait_for_setup=True, start_background=True)
            stop_event = asyncio.Event()

            loop = asyncio.get_running_loop()
            for sig in (signal.SIGINT, signal.SIGTERM):
                try:
                    loop.add_signal_handler(sig, stop_event.set)
                except (NotImplementedError, RuntimeError):
                    pass

            arlo.feed.enable_captions(True)

            cameras_to_watch = arlo.cameras
            if camera_target:
                cameras_to_watch = [
                    c for c in arlo.cameras
                    if camera_target.lower() in (c.name.lower(), c.device_id.lower())
                ]
                if not cameras_to_watch:
                    click.echo(f"Camera '{camera_target}' not found.", err=True)
                    await arlo.stop(logout=False)
                    return 1

            initial_created: dict[str, str] = {
                cam.device_id: str(cam.attribute(LAST_VIDEO_CREATED_KEY) or "")
                for cam in cameras_to_watch
            }
            recording_times: dict[tuple[str, str], float] = {}

            def _on_new_recording(cam: Any, attr: str, created: Any) -> None:
                created_str = str(created)
                if created_str == initial_created.get(cam.device_id):
                    return
                if len(recording_times) > 50:
                    cutoff = time.monotonic() - 600
                    for k, t in list(recording_times.items()):
                        if t < cutoff:
                            recording_times.pop(k, None)
                recording_times[(cam.device_id, created_str)] = time.monotonic()
                now_str = datetime.datetime.now().strftime("%H:%M:%S")
                if json_output:
                    click.echo(json.dumps({
                        "event": "recording_detected",
                        "camera": cam.name,
                        "camera_id": cam.device_id,
                        "created_at": created,
                        "timestamp": now_str,
                    }))
                else:
                    click.echo(f"[{now_str}] [{cam.name}] New recording detected (id: {created})")

            def _on_caption_update(cam: Any, attr: str, data: Any) -> None:
                now_str = datetime.datetime.now().strftime("%H:%M:%S")
                created_val = data.get("created")
                created_str = str(created_val) if created_val is not None else ""
                start_mono = recording_times.get((cam.device_id, created_str), time.monotonic())
                elapsed = int(time.monotonic() - start_mono)
                cap = data.get("caption")
                people = data.get("people", [])
                vehicles = data.get("vehicles", [])
                is_update = data.get("update", False)
                prefix = "Update" if is_update else "Caption"

                if json_output:
                    click.echo(json.dumps({
                        "event": "caption_update",
                        "camera": cam.name,
                        "camera_id": cam.device_id,
                        "created_at": created_val,
                        "caption": cap,
                        "people": people,
                        "vehicles": vehicles,
                        "update": is_update,
                        "elapsed_s": elapsed,
                        "timestamp": now_str,
                    }))
                else:
                    parts = []
                    if cap:
                        parts.append(f'{prefix}: "{cap}"')
                    if people:
                        parts.append(f'People: {", ".join(people)}')
                    if vehicles:
                        parts.append(f'Vehicles: {", ".join(vehicles)}')
                    desc = " | ".join(parts) if parts else "(no caption or recognized labels)"
                    click.echo(f"[{now_str}] [{cam.name}] {desc} (+{elapsed}s)")

            for cam in cameras_to_watch:
                cam.add_attr_callback(LAST_VIDEO_CREATED_KEY, _on_new_recording)
                cam.add_attr_callback(CAPTION_UPDATE_KEY, _on_caption_update)

            sys.stderr.write(f"Monitoring captions for {len(cameras_to_watch)} camera(s). Press Ctrl+C to exit.\n")
            try:
                await stop_event.wait()
            except KeyboardInterrupt:
                pass
            finally:
                sys.stderr.write("\nDisconnecting...\n")
                await arlo.stop(logout=False)
            return 0

        use_cache = not cli_ctx.ignore_cache
        arlo = await create_pyarlo(
            cli_ctx.config,
            wait_for_setup=False,
            start_background=False,
            refresh_devices=not use_cache,
        )
        try:
            videos, _, _ = await arlo.ml._sync_library(d_from, d_to, [])
            if not videos:
                click.echo(f"No recordings found between {d_from} and {d_to}.")
                return 0

            if camera_target:
                videos = [
                    v for v in videos
                    if camera_target.lower() in (
                        getattr(v.camera, "name", "").lower(),
                        getattr(v.camera, "device_id", "").lower(),
                    )
                ]

            if not videos:
                click.echo(f"No matching recordings found between {d_from} and {d_to}.")
                return 0

            await arlo.feed.enrich_videos(videos)

            for v in videos:
                v_cam = getattr(v, "camera", None)
                cam_name = getattr(v_cam, "name", "unknown")
                cam_id = getattr(v_cam, "device_id", "unknown")
                dt = getattr(v, "datetime", None)
                dt_str = dt.strftime("%Y-%m-%d %H:%M:%S") if dt else "unknown"

                caption = getattr(v, "caption", None)
                people = getattr(v, "recognized_people", [])
                vehicles = getattr(v, "recognized_vehicles", [])

                if json_output:
                    res = {
                        "camera": cam_name,
                        "camera_id": cam_id,
                        "timestamp": dt_str,
                        "created_at": v.created_at,
                        "caption": caption,
                        "recognized_people": people,
                        "recognized_vehicles": vehicles,
                    }
                    click.echo(json.dumps(res))
                else:
                    click.echo(f"[{dt_str}] {cam_name}")
                    if caption:
                        click.echo(f"  Caption:  {caption}")
                    if people:
                        click.echo(f"  People:   {', '.join(people)}")
                    if vehicles:
                        click.echo(f"  Vehicles: {', '.join(vehicles)}")
                    if not caption and not people and not vehicles:
                        click.echo("  (no caption or recognized labels)")
            return 0
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _run())


# -------------------------------------------------------------------------
# Local Media (RATLS Direct Storage Access)
# -------------------------------------------------------------------------
@cli.group("local-media")
def local_media_group() -> None:
    """Access and download recordings directly from base station local storage via RATLS."""
    pass


def _find_ratls_base(arlo: PyArlo, base_target: str | None) -> Any:
    """Find candidate base station for RATLS operations."""
    if base_target:
        matched, _ = resolve_devices(arlo.base_stations, [base_target])
        if matched:
            return matched[0]
        return None

    candidates = [
        b for b in arlo.base_stations
        if getattr(b, "model_id", "").upper().startswith(("VMB4", "VMB5"))
    ]
    if len(candidates) == 1:
        return candidates[0]
    elif len(candidates) > 1:
        return candidates[0]
    elif arlo.base_stations:
        return arlo.base_stations[0]
    return None


async def _ensure_ratls_connected(arlo: PyArlo, base: Any, public: bool = False, force: bool = False) -> Any:
    """Connect to base station RATLS, reusing cached lease if available or opening port on demand."""
    from ..ratls import ArloRatls

    if not getattr(base, "ratls", None):
        base._ratls = ArloRatls(arlo._core, base, public=public)

    ratls = base.ratls
    assert ratls is not None

    if not force and await ratls.try_connect_cached():
        click.echo(f"Reusing active local storage lease on {base.name} (direct LAN access)...")
        return ratls

    # If no cached lease or verification failed, open port via cloud event stream
    click.echo(f"Opening local storage port on {base.name} via cloud event stream...")
    if not getattr(arlo._core.be, "stream_connected", False):
        await arlo._core.be.start()

    await ratls.open_port(force=True)
    return ratls


@local_media_group.command("status")
@click.argument("base_station", required=False, default=None)
@click.option("--public", is_flag=True, default=False, help="Test public WAN IP instead of local LAN IP")
@click.option("--force", is_flag=True, default=False, help="Force re-opening port even if cached lease is active")
@click.pass_obj
def local_media_status(cli_ctx: CLIContext, base_station: str | None, public: bool, force: bool) -> None:
    """Check base station local storage support, certificates, and mTLS connectivity."""
    async def _status() -> int:
        use_cache = not cli_ctx.ignore_cache
        arlo = await create_pyarlo(
            cli_ctx.config,
            wait_for_setup=False,
            start_background=False,
            refresh_devices=not use_cache,
        )
        try:
            base = _find_ratls_base(arlo, base_station)
            if not base:
                click.echo("Error: No suitable base station found for local storage.", err=True)
                return 1

            click.echo(f"Selected Base Station: {base.name} ({base.model_id}, {base.device_id})")
            ratls = await _ensure_ratls_connected(arlo, base, public=public, force=force)
            if not ratls:
                click.echo("Error: Failed to initialize RATLS.", err=True)
                return 1

            certs_path = ratls.security.device_certs_path(base.unique_id)
            click.echo(f"  Device ID:          {base.device_id}")
            click.echo(f"  Certificates:       Provisioned ({certs_path})")
            click.echo(f"  Local IP & Port:    {ratls.private_ip}:{ratls.port}")
            click.echo(f"  Public IP:          {ratls.public_ip}")
            click.echo(f"  mTLS Endpoint:      {ratls.url}")
            click.echo(f"  Connectivity:       OK (mTLS session established)")
            return 0
        except Exception as err:
            click.echo(f"Error establishing RATLS connection: {err}", err=True)
            return 1
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _status())


@local_media_group.command("list")
@click.option("-b", "--base", "base_station", default=None, help="Base station name or ID")
@click.option("-c", "--camera", "cameras", default=None, help="Filter by camera name or device ID (comma-separated)")
@click.option("--days", type=int, default=1, help="Number of days back to search (default: 1)")
@click.option("--date", "single_date", default=None, help="Specific date to search (YYYY-MM-DD)")
@click.option("--from", "date_from", default=None, help="Start date (YYYY-MM-DD)")
@click.option("--to", "date_to", default=None, help="End date (YYYY-MM-DD)")
@click.option("--public", is_flag=True, default=False, help="Connect via public WAN IP instead of local LAN IP")
@click.option("--compact", is_flag=True, default=False, help="Display one line per recording")
@click.option("--json", "json_output", is_flag=True, default=False, help="Display as JSON lines")
@click.pass_obj
def local_media_list(
    cli_ctx: CLIContext,
    base_station: str | None,
    cameras: str | None,
    days: int,
    single_date: str | None,
    date_from: str | None,
    date_to: str | None,
    public: bool,
    compact: bool,
    json_output: bool,
) -> None:
    """List recordings stored on base station USB / local storage."""
    import json

    d_from, d_to = _resolve_date_range(days, single_date, date_from, date_to)
    cam_targets = parse_targets([cameras]) if cameras else []

    async def _list() -> int:
        use_cache = not cli_ctx.ignore_cache
        arlo = await create_pyarlo(
            cli_ctx.config,
            wait_for_setup=False,
            start_background=False,
            refresh_devices=not use_cache,
        )
        try:
            base = _find_ratls_base(arlo, base_station)
            if not base:
                click.echo("Error: No suitable base station found for local storage.", err=True)
                return 1

            await _ensure_ratls_connected(arlo, base, public=public)
            await base.build_media_library()

            raw_videos = await base.ml._fetch_library(d_from, d_to)
            if not raw_videos:
                click.echo(f"No local recordings found between {d_from} and {d_to} on {base.name}.")
                return 0

            videos = []
            for item in raw_videos:
                cam = next((c for c in arlo.cameras if c.device_id == item.get("deviceId")), None)
                if cam:
                    videos.append(base.ml._create_video(item, cam))

            filtered = _filter_videos(videos, cam_targets, None)
            if not filtered:
                click.echo(f"No recordings matching filters found between {d_from} and {d_to}.")
                return 0

            for vid in filtered:
                cam = getattr(vid, "camera", None)
                cam_name = getattr(cam, "name", "unknown")
                cam_id = getattr(cam, "device_id", "unknown")
                obj_label = getattr(vid, "object_type", None) or getattr(vid, "triggered_by", None) or "recording"
                duration = getattr(vid, "media_duration_seconds", 0)
                dt = getattr(vid, "datetime", None)
                dt_str = dt.strftime("%Y-%m-%d %H:%M:%S") if dt else "unknown"
                vid_id = getattr(vid, "id", "")
                url = getattr(vid, "video_url", "")

                if json_output:
                    payload = {
                        "id": vid_id,
                        "timestamp": dt_str,
                        "camera": cam_name,
                        "camera_id": cam_id,
                        "object": obj_label,
                        "duration": duration,
                        "url": url,
                    }
                    click.echo(json.dumps(payload))
                elif compact:
                    click.echo(f"{dt_str} [{cam_name}] {obj_label} ({duration}s) - id={vid_id}")
                else:
                    click.echo(f"[{dt_str}] {cam_name}: {obj_label} ({duration}s)")
                    click.echo(f"  ID:       {vid_id}")
                    click.echo(f"  File/URL: {url}")
            return 0
        except Exception as err:
            click.echo(f"Error accessing local storage: {err}", err=True)
            return 1
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _list())


@local_media_group.command("download")
@click.option("-b", "--base", "base_station", default=None, help="Base station name or ID")
@click.option("-c", "--camera", "cameras", default=None, help="Filter by camera name or device ID (comma-separated)")
@click.option("--days", type=int, default=1, help="Number of days back to search (default: 1)")
@click.option("--date", "single_date", default=None, help="Specific date to search (YYYY-MM-DD)")
@click.option("--from", "date_from", default=None, help="Start date (YYYY-MM-DD)")
@click.option("--to", "date_to", default=None, help="End date (YYYY-MM-DD)")
@click.option("-o", "--output-dir", default="./local_media", help="Destination folder (default: ./local_media)")
@click.option("--limit", type=int, default=None, help="Maximum number of files to download")
@click.option("--public", is_flag=True, default=False, help="Connect via public WAN IP instead of local LAN IP")
@click.pass_obj
def local_media_download(
    cli_ctx: CLIContext,
    base_station: str | None,
    cameras: str | None,
    days: int,
    single_date: str | None,
    date_from: str | None,
    date_to: str | None,
    output_dir: str,
    limit: int | None,
    public: bool,
) -> None:
    """Download recordings directly from base station local storage over LAN."""
    d_from, d_to = _resolve_date_range(days, single_date, date_from, date_to)
    cam_targets = parse_targets([cameras]) if cameras else []

    async def _run() -> int:
        use_cache = not cli_ctx.ignore_cache
        arlo = await create_pyarlo(
            cli_ctx.config,
            wait_for_setup=False,
            start_background=False,
            refresh_devices=not use_cache,
        )
        try:
            base = _find_ratls_base(arlo, base_station)
            if not base:
                click.echo("Error: No suitable base station found for local storage.", err=True)
                return 1

            await _ensure_ratls_connected(arlo, base, public=public)
            await base.build_media_library()

            raw_videos = await base.ml._fetch_library(d_from, d_to)
            if not raw_videos:
                click.echo(f"No local recordings found between {d_from} and {d_to} on {base.name}.")
                return 0

            videos = []
            for item in raw_videos:
                cam = next((c for c in arlo.cameras if c.device_id == item.get("deviceId")), None)
                if cam:
                    videos.append(base.ml._create_video(item, cam))

            filtered = _filter_videos(videos, cam_targets, None)
            if not filtered:
                click.echo(f"No recordings matching filters found between {d_from} and {d_to}.")
                return 0

            if limit is not None and limit > 0:
                filtered = filtered[:limit]

            dest_dir = Path(output_dir)
            dest_dir.mkdir(parents=True, exist_ok=True)

            click.echo(f"Downloading {len(filtered)} local video(s) from {base.name} to {dest_dir}...")
            count = 0
            for vid in filtered:
                cam = getattr(vid, "camera", None)
                cam_name = getattr(cam, "name", "cam").replace(" ", "_").lower()
                dt = getattr(vid, "datetime", None)
                dt_str = dt.strftime("%Y%m%d_%H%M%S") if dt else f"id_{getattr(vid, 'id', '0')}"
                obj_label = getattr(vid, "object_type", None) or getattr(vid, "triggered_by", None) or "recording"
                ext = getattr(vid, "extension", "mp4")

                filename = str(dest_dir / f"{dt_str}_{cam_name}_{obj_label}.{ext}")

                ok = await vid.download_video(filename)
                if ok:
                    click.echo(f"  [OK] {filename}")
                    count += 1
                else:
                    click.echo(f"  [FAILED] {filename}", err=True)

            click.echo(f"Successfully downloaded {count}/{len(filtered)} file(s) from local storage.")
            return 0 if count == len(filtered) else 1
        except Exception as err:
            click.echo(f"Error downloading from local storage: {err}", err=True)
            return 1
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _run())


# -------------------------------------------------------------------------
# List
# -------------------------------------------------------------------------
@cli.command("list")
@click.argument("item", default="all", type=click.Choice(
    ["all", "devices", "cameras", "lights", "doorbells", "bases", "locations", "sensors", "sirens"],
    case_sensitive=False,
))
@click.option("-c", "--compact", is_flag=True, default=False, help="Display items in compact format")
@click.pass_obj
def list_cmd(cli_ctx: CLIContext, item: str, compact: bool) -> None:
    """List Arlo devices, locations, or subsystems."""
    async def _list() -> int:
        # Check cache if not ignoring cache
        cache_file = cli_ctx.cache_path if cli_ctx.hass_dir else None
        if not cli_ctx.ignore_cache:
            cached = load_cache(cache_file)
            if cached and not is_cache_stale(cached):
                _print_cached_list(cached, item, compact)
                return 0

        # Live query
        arlo = await create_pyarlo(cli_ctx.config, wait_for_setup=True)
        try:
            cache_data = fill_cache(arlo, cache_file)
            _print_cached_list(cache_data, item, compact)
            return 0
        finally:
            await arlo.stop(logout=False)

    def _print_cached_list(data: dict[str, Any], item_type: str, is_compact: bool) -> None:
        devices = data.get("devices", [])
        locations = data.get("locations", [])

        type_map = {
            "bases": ["base_station"],
            "cameras": ["camera"],
            "lights": ["light"],
            "doorbells": ["doorbell"],
            "sensors": ["sensor"],
            "sirens": ["siren"],
            "devices": ["camera", "light", "doorbell", "sensor", "base_station", "siren"],
            "all": ["camera", "light", "doorbell", "sensor", "base_station", "siren"],
        }

        if item_type in type_map:
            filtered = [d for d in devices if d.get("type") in type_map[item_type]]
            for d in filtered:
                is_shared = d.get("is_shared", False)
                has_access = d.get("has_access_rights", True)
                user_role = d.get("user_role")

                if is_shared:
                    role_str = str(user_role or "GUEST").upper()
                    if not has_access:
                        access_str = f"Shared ({role_str} - Restricted: No Access Rights ⚠️)"
                    else:
                        access_str = f"Shared ({role_str})"
                else:
                    access_str = "Owner"

                if is_compact:
                    access_compact = f", Access: {user_role or 'GUEST'} ⚠️" if (is_shared and not has_access) else ""
                    click.echo(f"[{d.get('type')}] {d.get('name')} (ID: {d.get('id')}, SN: {d.get('serial_number')}{access_compact})")
                else:
                    click.echo(f"{d.get('name')}:")
                    click.echo(f"  Type:          {d.get('type')}")
                    click.echo(f"  Device ID:     {d.get('id')}")
                    click.echo(f"  Model:         {d.get('model_id')}")
                    interface = d.get("interface_version")
                    click.echo(f"  Interface:     {interface if interface is not None else '—'}")
                    click.echo(f"  Serial Number: {d.get('serial_number')}")
                    click.echo(f"  Access:        {access_str}")

        if item_type in ("all", "locations"):
            for loc in locations:
                if is_compact:
                    click.echo(f"[location] {loc.get('name')} (ID: {loc.get('id')}, Mode: {loc.get('mode')})")
                else:
                    click.echo(f"Location {loc.get('name')}:")
                    click.echo(f"  ID:              {loc.get('id')}")
                    click.echo(f"  Mode:            {loc.get('mode')}")
                    modes = list(loc.get("available_modes", {}).keys())
                    click.echo(f"  Available Modes: {', '.join(modes)}")

    run_async_cli(cli_ctx, _list())


@cli.command("capabilities")
@click.argument("target_or_model")
@click.argument("version", required=False, default=None)
@click.option(
    "--built-in",
    "--static",
    "built_in",
    is_flag=True,
    default=False,
    help="Show built-in/static fallback values alongside calculated values.",
)
@click.pass_obj
def capabilities_cmd(cli_ctx: CLIContext, target_or_model: str, version: str | None, built_in: bool) -> None:
    """Inspect device capability document from Arlo by camera name or model+version."""
    async def _capabilities() -> int:
        arlo = await create_pyarlo(cli_ctx.config, wait_for_setup=True)
        try:
            import json
            from ..capabilities import (
                get_capabilities,
                dynamic_camera_supports,
                eval_doc_motion_detection,
                eval_doc_audio_detection,
                eval_doc_siren,
                eval_doc_spotlight,
                eval_doc_floodlight,
                eval_doc_battery,
                resolve_sip_streaming,
                eval_doc_sip_push_to_talk,
                eval_doc_full_duplex_talk,
                eval_doc_temperature,
                eval_doc_humidity,
                eval_doc_air_quality,
                eval_doc_nightlight,
                static_camera_supports,
            )
            from ..constant import (
                MOTION_DETECTED_KEY,
                PAN_KEY,
                TILT_KEY,
                AUDIO_DETECTED_KEY,
                SIREN_STATE_KEY,
                SPOTLIGHT_KEY,
                FLOODLIGHT_KEY,
                BATTERY_KEY,
                SIP_STREAMING_KEY,
                SIP_PUSH_TO_TALK_KEY,
                TEMPERATURE_KEY,
                HUMIDITY_KEY,
                AIR_QUALITY_KEY,
                NIGHTLIGHT_KEY,
            )
            matched, _ = resolve_devices(arlo.all_devices, [target_or_model])
            if matched:
                dev = matched[0]
                model = dev.model_id or target_or_model
                doc_version = version or str(dev.interface_version or "i001")
                device_type = getattr(dev, "device_type", "camera")
                click.echo(f"Resolved device '{dev.name}': model={model}, version={doc_version}")
            else:
                model = target_or_model
                doc_version = version or "i001"
                device_type = "camera"

            click.echo(f"Fetching capabilities for model={model}, version={doc_version}...")
            doc = await get_capabilities(arlo._core, model, doc_version)
            if not doc:
                click.echo("No capability document returned from cloud.")
            else:
                click.echo(json.dumps(doc, indent=2))

            click.echo(f"\nCalculated capabilities:")
            items = [
                ("Pan", bool(dynamic_camera_supports(doc, PAN_KEY)), False),
                ("Tilt", bool(dynamic_camera_supports(doc, TILT_KEY)), False),
                ("Motion Detection", eval_doc_motion_detection(doc) if doc else static_camera_supports(model, MOTION_DETECTED_KEY, device_type), static_camera_supports(model, MOTION_DETECTED_KEY, device_type)),
                ("Audio Detection", eval_doc_audio_detection(doc) if doc else static_camera_supports(model, AUDIO_DETECTED_KEY, device_type), static_camera_supports(model, AUDIO_DETECTED_KEY, device_type)),
                ("Siren", eval_doc_siren(doc) if doc else static_camera_supports(model, SIREN_STATE_KEY, device_type), static_camera_supports(model, SIREN_STATE_KEY, device_type)),
                ("Spotlight", eval_doc_spotlight(doc) if doc else static_camera_supports(model, SPOTLIGHT_KEY, device_type), static_camera_supports(model, SPOTLIGHT_KEY, device_type)),
                ("Floodlight", eval_doc_floodlight(doc) if doc else static_camera_supports(model, FLOODLIGHT_KEY, device_type), static_camera_supports(model, FLOODLIGHT_KEY, device_type)),
                ("Battery", eval_doc_battery(doc) if doc else static_camera_supports(model, BATTERY_KEY, device_type), static_camera_supports(model, BATTERY_KEY, device_type)),
                (
                    "SIP Streaming",
                    resolve_sip_streaming(doc, model),
                    static_camera_supports(model, SIP_STREAMING_KEY, device_type),
                ),
                ("SIP Push-To-Talk", eval_doc_sip_push_to_talk(doc) if doc else static_camera_supports(model, SIP_PUSH_TO_TALK_KEY, device_type), static_camera_supports(model, SIP_PUSH_TO_TALK_KEY, device_type)),
                ("Full Duplex Talk", eval_doc_full_duplex_talk(doc) if doc else False, False),
            ]
            if (doc and eval_doc_temperature(doc)) or static_camera_supports(model, TEMPERATURE_KEY, device_type):
                items.append(("Temperature", eval_doc_temperature(doc) if doc else static_camera_supports(model, TEMPERATURE_KEY, device_type), static_camera_supports(model, TEMPERATURE_KEY, device_type)))
            if (doc and eval_doc_humidity(doc)) or static_camera_supports(model, HUMIDITY_KEY, device_type):
                items.append(("Humidity", eval_doc_humidity(doc) if doc else static_camera_supports(model, HUMIDITY_KEY, device_type), static_camera_supports(model, HUMIDITY_KEY, device_type)))
            if (doc and eval_doc_air_quality(doc)) or static_camera_supports(model, AIR_QUALITY_KEY, device_type):
                items.append(("Air Quality", eval_doc_air_quality(doc) if doc else static_camera_supports(model, AIR_QUALITY_KEY, device_type), static_camera_supports(model, AIR_QUALITY_KEY, device_type)))
            if (doc and eval_doc_nightlight(doc)) or static_camera_supports(model, NIGHTLIGHT_KEY, device_type):
                items.append(("Nightlight", eval_doc_nightlight(doc) if doc else static_camera_supports(model, NIGHTLIGHT_KEY, device_type), static_camera_supports(model, NIGHTLIGHT_KEY, device_type)))

            for label, calc_val, static_val in items:
                suffix = f" [built-in: {static_val}]" if built_in else ""
                click.echo(f"  {label}: {calc_val}{suffix}")
            return 0
        finally:
            await arlo.stop(logout=False)

    run_async_cli(cli_ctx, _capabilities())

def main() -> None:
    cli()


if __name__ == "__main__":
    main()
