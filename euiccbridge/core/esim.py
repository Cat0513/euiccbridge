from __future__ import annotations

import json
import os
import subprocess
from typing import Any, Callable, Optional, Sequence

from .config import Config
from .device import find_responsive_at_port
from .device_jobs import run_for_config
from .device_lock import device_lock, lock_key_for_config
from .qmi import discover_working_qmi_device
from .recovery import annotate_if_failed
from .runner import CommandResult, run_command
from .security import SafetyError, audit_event, mask_identifier, require_confirm

# lpac operations (profile download especially) can legitimately run for
# a while; the lock-wait timeout needs to be at least as generous as the
# subprocess timeout below it, otherwise a concurrent caller gives up
# waiting on a lock that was about to be released by a normal, successful
# operation.
_LPAC_LOCK_TIMEOUT = 185.0


DEFAULT_LPAC_COMMANDS = {
    "info": ["chip", "info"],
    "list": ["profile", "list"],
    "download": ["profile", "download", "-a", "{activation_code}"],
    "enable": ["profile", "enable", "{iccid}"],
    "disable": ["profile", "disable", "{iccid}"],
    "delete": ["profile", "delete", "{iccid}"],
    "notifications": ["notification", "process"],
}


def _ensure_vohive_not_active() -> None:
    result = run_command(["systemctl", "is-active", "vohive"], timeout=5)
    if result.stdout.strip() == "active":
        raise SafetyError("vohive.service is active; stop it before eSIM write operations")


def _lpac_env(config: Config) -> dict:
    env = os.environ.copy()
    env["LPAC_APDU"] = config.lpac_apdu
    env["LPAC_HTTP"] = config.lpac_http
    # Only resolve a QMI device when the QMI backend actually needs one.
    # discover_working_qmi_device() probes via qmicli, which on the
    # qmi_wwan_q driver leaks a CID every call (release hangs) -- doing that
    # under lpac_apdu="at" would defeat the whole point of AT-only mode
    # (see docs/TROUBLESHOOTING.md). AT device is always resolved: it's the
    # backend for lpac_apdu="at" and harmless (stateless) otherwise.
    if config.lpac_apdu == "qmi":
        qmi_device = config.lpac_qmi_device or discover_working_qmi_device(config)
        if qmi_device:
            env["LPAC_APDU_QMI_DEVICE"] = qmi_device
    at_device = config.lpac_at_device or find_responsive_at_port(config)
    if at_device:
        env["LPAC_APDU_AT_DEVICE"] = at_device
    return env


def _run_lpac(config: Config, args: Sequence[str], *, input_text: Optional[str] = None) -> CommandResult:
    with device_lock(lock_key_for_config(config), timeout=_LPAC_LOCK_TIMEOUT):
        return _run_lpac_unlocked(config, args, input_text=input_text)


def _run_lpac_unlocked(config: Config, args: Sequence[str], *, input_text: Optional[str] = None) -> CommandResult:
    """Run LPAC while the caller owns the device transaction lock."""
    return run_command([config.lpac_path, *args], input_text=input_text, timeout=180, env=_lpac_env(config))


def _run_lpac_streaming(
    config: Config,
    args: Sequence[str],
    *,
    input_text: Optional[str] = None,
    on_line: Optional[Callable[[str], None]] = None,
    timeout: int = 180,
) -> CommandResult:
    """Like _run_lpac, but calls on_line(line) as each stdout line arrives
    instead of only returning output after the process exits. lpac emits one
    JSON object per line (progress updates, then a final result), so this
    lets a caller show real-time progress for long-running operations like
    profile download. stderr is merged into stdout to avoid a two-pipe
    deadlock; lpac's actual errors show up as JSON lines on stdout anyway."""
    with device_lock(lock_key_for_config(config), timeout=_LPAC_LOCK_TIMEOUT):
        return _run_lpac_streaming_unlocked(config, args, input_text=input_text, on_line=on_line, timeout=timeout)


def _run_lpac_streaming_unlocked(
    config: Config,
    args: Sequence[str],
    *,
    input_text: Optional[str] = None,
    on_line: Optional[Callable[[str], None]] = None,
    timeout: int = 180,
) -> CommandResult:
    full_args = [config.lpac_path, *args]
    try:
        proc = subprocess.Popen(
            full_args,
            stdin=subprocess.PIPE if input_text is not None else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=_lpac_env(config),
        )
    except FileNotFoundError as exc:
        return CommandResult(args=full_args, returncode=127, stdout="", stderr=str(exc))

    if input_text is not None:
        proc.stdin.write(input_text)
        proc.stdin.close()

    lines = []
    for line in proc.stdout:
        line = line.rstrip("\n")
        lines.append(line)
        if on_line:
            on_line(line)

    try:
        proc.wait(timeout=timeout)
        timed_out = False
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        timed_out = True

    return CommandResult(
        args=full_args,
        returncode=proc.returncode if not timed_out else 124,
        stdout="\n".join(lines) + ("\n" if lines else ""),
        stderr="",
        timed_out=timed_out,
    )


def _lpac(config: Config, args: Sequence[str], *, input_text: Optional[str] = None) -> dict:
    return _run_lpac(config, args, input_text=input_text).to_dict(redact=True)


def _lpac_unlocked(config: Config, args: Sequence[str], *, input_text: Optional[str] = None) -> dict:
    return _run_lpac_unlocked(config, args, input_text=input_text).to_dict(redact=True)


def _iter_lpac_json_objects(stdout: str):
    """lpac prints one JSON object per line; ignore any non-JSON noise."""
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            yield json.loads(line)
        except ValueError:
            continue


def _last_lpac_payload(stdout: str) -> Optional[dict]:
    """Return the payload of the last `{"type": "lpa", ...}` line.

    lpac can emit progress/notification lines before the final result, so the
    last matching line is the authoritative one.
    """
    payload = None
    for obj in _iter_lpac_json_objects(stdout):
        if isinstance(obj, dict) and obj.get("type") == "lpa" and "payload" in obj:
            payload = obj["payload"]
    return payload


def _parse_chip_info(data: dict, *, reveal: bool = False) -> dict:
    euicc_info2 = data.get("EUICCInfo2") or {}
    card_resource = euicc_info2.get("extCardResource") or {}
    addresses = data.get("EuiccConfiguredAddresses") or {}
    eid = data.get("eidValue")
    return {
        "eid": eid if reveal else mask_identifier(eid),
        "root_ds": addresses.get("rootDsAddress"),
        "firmware": euicc_info2.get("euiccFirmwareVer"),
        "profile_version": euicc_info2.get("profileVersion"),
        "svn": euicc_info2.get("svn"),
        "sas": euicc_info2.get("sasAcreditationNumber"),
        "free_nvram_bytes": card_resource.get("freeNonVolatileMemory"),
        "free_volatile_bytes": card_resource.get("freeVolatileMemory"),
        "installed_applications": card_resource.get("installedApplication"),
    }


def _parse_profile(entry: dict, *, reveal: bool = False) -> dict:
    nickname = entry.get("profileNickname")
    iccid = entry.get("iccid")
    return {
        "iccid": iccid if reveal else mask_identifier(iccid),
        "name": nickname if nickname else entry.get("profileName"),
        "provider": entry.get("serviceProviderName"),
        "state": entry.get("profileState"),
        "class": entry.get("profileClass"),
    }


def _parse_profile_list(data: Any, *, reveal: bool = False) -> list:
    if not isinstance(data, list):
        return []
    return [_parse_profile(item, reveal=reveal) for item in data if isinstance(item, dict)]


def _structured_or_fallback(result: CommandResult, data_type: type) -> tuple:
    """Return (payload_data, fallback_dict_or_None).

    If lpac failed, or its output could not be parsed into the expected
    shape, fall back to the previous redacted raw-stdout representation so
    callers still see something actionable.
    """
    if not result.ok:
        return None, result.to_dict(redact=True)
    payload = _last_lpac_payload(result.stdout)
    data = payload.get("data") if payload else None
    if payload is None or payload.get("code") != 0 or not isinstance(data, data_type):
        fallback = result.to_dict(redact=True)
        fallback["ok"] = False
        if payload is not None:
            fallback["lpac_message"] = payload.get("message")
        return None, fallback
    return data, None


def _lpac_args(config: Config, action: str, **values: str) -> Sequence[str]:
    template = config.lpac_commands.get(action) or DEFAULT_LPAC_COMMANDS[action]
    args = []
    for item in template:
        rendered = item
        for key, value in values.items():
            rendered = rendered.replace("{" + key + "}", value)
        args.append(rendered)
    return args


def _process_notifications_if_enabled(config: Config) -> Optional[dict]:
    if not config.auto_process_notifications:
        return None
    return _lpac(config, _lpac_args(config, "notifications"))


def _process_notifications_unlocked(config: Config) -> Optional[dict]:
    if not config.auto_process_notifications:
        return None
    return _lpac_unlocked(config, _lpac_args(config, "notifications"))


def esim_info(config: Optional[Config] = None, *, reveal: bool = False) -> dict:
    config = config or Config()

    def _body() -> dict:
        result = _run_lpac(config, _lpac_args(config, "info"))
        data, fallback = _structured_or_fallback(result, dict)
        if fallback is not None:
            return annotate_if_failed(fallback, device_label=config.device_label)
        if reveal:
            audit_event("esim.info", "revealed", {}, config.audit_path)
        parsed = _parse_chip_info(data, reveal=reveal)
        parsed["ok"] = True
        return parsed

    return run_for_config(
        config, _body, job_name="esim.info", timeout=_LPAC_LOCK_TIMEOUT, flock_timeout=_LPAC_LOCK_TIMEOUT
    )


def esim_list(config: Optional[Config] = None, *, reveal: bool = False) -> dict:
    config = config or Config()

    def _body() -> dict:
        result = _run_lpac(config, _lpac_args(config, "list"))
        data, fallback = _structured_or_fallback(result, list)
        if fallback is not None:
            return annotate_if_failed(fallback, device_label=config.device_label)
        if reveal:
            audit_event("esim.list", "revealed", {"count": len(data)}, config.audit_path)
        return {"ok": True, "profiles": _parse_profile_list(data, reveal=reveal)}

    return run_for_config(
        config, _body, job_name="esim.list", timeout=_LPAC_LOCK_TIMEOUT, flock_timeout=_LPAC_LOCK_TIMEOUT
    )


def _list_profiles_raw(config: Config) -> Optional[list]:
    """Like esim_list, but returns unmasked lpac profile dicts for internal
    use (e.g. esim_switch needs the real ICCID of whichever Profile is
    currently enabled, which the public/masked esim_list can't provide)."""
    result = _run_lpac(config, _lpac_args(config, "list"))
    data, fallback = _structured_or_fallback(result, list)
    if fallback is not None:
        return None
    return [item for item in data if isinstance(item, dict)]


def _list_profiles_raw_unlocked(config: Config) -> Optional[list]:
    result = _run_lpac_unlocked(config, _lpac_args(config, "list"))
    data, fallback = _structured_or_fallback(result, list)
    if fallback is not None:
        return None
    return [item for item in data if isinstance(item, dict)]


def _enable_profile_with_compatibility(config: Config, profile: dict) -> tuple[dict, list]:
    """Enable a profile using the interoperable LPAC identifier variants.

    Some removable eUICCs reject one ES10c encoding with the unhelpful
    ``unknown`` response while accepting another. LPAC documents ICCID/AID
    identifiers and refresh flags 1/0 as the compatibility matrix.
    """
    iccid = profile["iccid"]
    aid = profile.get("isdpAid")
    attempts = [(iccid, None, "iccid")]
    if aid:
        attempts.append((aid, None, "aid"))
    attempts.append((iccid, "0", "iccid_refresh_0"))
    if aid:
        attempts.append((aid, "0", "aid_refresh_0"))

    results = []
    for identifier, refresh_flag, method in attempts:
        args = list(_lpac_args(config, "enable", iccid=identifier))
        if refresh_flag is not None:
            args.append(refresh_flag)
        result = _lpac(config, args)
        results.append({"method": method, "result": result})
        if result.get("ok"):
            return result, results

        # A non-generic error (for example a malformed/unknown profile) is
        # actionable and must not be hidden behind alternative encodings.
        stdout = result.get("stdout", "")
        if '"message":"es10c_enable_profile"' not in stdout or '"data":"unknown"' not in stdout:
            break

    return results[-1]["result"], results


def esim_switch(iccid: str, config: Optional[Config] = None, *, confirm: bool = False) -> dict:
    """Enable a target Profile and verify the eUICC-selected active Profile.

    The ES10c enable operation owns the profile transition. Explicitly
    disabling the current profile first is not portable: some eUICCs reject
    disabling the active profile with a generic ``unknown`` error, while
    accepting a direct enable of the target and performing the transition
    atomically.
    """
    require_confirm(confirm, "eSIM switch")
    _ensure_vohive_not_active()
    config = config or Config()

    def _body() -> dict:
        # One eUICC transaction under the device job (P3 queue + flock).
        profiles = _list_profiles_raw(config)
        if profiles is None:
            return annotate_if_failed(
                {"ok": False, "error": "could not read current profile list"},
                device_label=config.device_label,
            )

        target = next((p for p in profiles if p.get("iccid") == iccid), None)
        if target is None:
            return {"ok": False, "error": f"iccid {mask_identifier(iccid)} not found on this eUICC"}

        if target.get("profileState") == "enabled":
            return {
                "ok": True,
                "disabled": None,
                "enabled": mask_identifier(iccid),
                "note": "already enabled",
                "verified": True,
            }

        enable_result, enable_attempts = _enable_profile_with_compatibility(config, target)
        enable_result = annotate_if_failed(enable_result, device_label=config.device_label)
        notification_result = _process_notifications_if_enabled(config) if enable_result.get("ok") else None
        verified_profiles = _list_profiles_raw(config) if enable_result.get("ok") else None
        verified = any(
            p.get("iccid") == iccid and p.get("profileState") == "enabled" for p in (verified_profiles or [])
        )
        previous = next((p for p in profiles if p.get("profileState") == "enabled"), None)
        transitioned = bool(enable_result.get("ok")) and verified

        out = {
            "ok": transitioned,
            "disabled": mask_identifier(previous["iccid"])
            if transitioned and previous and previous.get("iccid") != iccid
            else None,
            "previously_enabled": mask_identifier(previous["iccid"]) if previous else None,
            "enabled": mask_identifier(iccid) if enable_result.get("ok") else None,
            "verified": verified,
            "state_unchanged": not transitioned,
            "notification_result": notification_result,
            "enable_result": enable_result,
            "enable_attempts": enable_attempts,
        }
        if not transitioned:
            out = annotate_if_failed(out, device_label=config.device_label)
            # Prefer enable_result recovery if the outer envelope had no stderr blob
            if not out.get("recovery") and isinstance(enable_result, dict) and enable_result.get("recovery"):
                out["recovery"] = enable_result["recovery"]
                out["error_type"] = enable_result.get("error_type") or out.get("error_type")
        return out

    return run_for_config(
        config, _body, job_name="esim.switch", timeout=_LPAC_LOCK_TIMEOUT, flock_timeout=_LPAC_LOCK_TIMEOUT
    )


def esim_download(
    activation_code: str,
    config: Optional[Config] = None,
    *,
    confirm: bool = False,
    on_progress: Optional[Callable[[str], None]] = None,
) -> dict:
    require_confirm(confirm, "eSIM download")
    _ensure_vohive_not_active()
    config = config or Config()
    args = _lpac_args(config, "download", activation_code=activation_code)

    def _body() -> dict:
        if on_progress:
            result = _run_lpac_streaming(config, args, on_line=on_progress).to_dict(redact=True)
        else:
            result = _lpac(config, args)
        result["notification_result"] = _process_notifications_if_enabled(config)
        result["activation_code"] = "REDACTED"
        return annotate_if_failed(result, device_label=config.device_label)

    return run_for_config(
        config, _body, job_name="esim.download", timeout=_LPAC_LOCK_TIMEOUT, flock_timeout=_LPAC_LOCK_TIMEOUT
    )


def esim_enable(iccid: str, config: Optional[Config] = None, *, confirm: bool = False) -> dict:
    require_confirm(confirm, "eSIM enable")
    _ensure_vohive_not_active()
    config = config or Config()

    def _body() -> dict:
        result = _lpac(config, _lpac_args(config, "enable", iccid=iccid))
        result["notification_result"] = _process_notifications_if_enabled(config)
        return annotate_if_failed(result, device_label=config.device_label)

    return run_for_config(
        config, _body, job_name="esim.enable", timeout=_LPAC_LOCK_TIMEOUT, flock_timeout=_LPAC_LOCK_TIMEOUT
    )


def esim_disable(iccid: str, config: Optional[Config] = None, *, confirm: bool = False) -> dict:
    require_confirm(confirm, "eSIM disable")
    _ensure_vohive_not_active()
    config = config or Config()

    def _body() -> dict:
        result = _lpac(config, _lpac_args(config, "disable", iccid=iccid))
        result["notification_result"] = _process_notifications_if_enabled(config)
        return annotate_if_failed(result, device_label=config.device_label)

    return run_for_config(
        config, _body, job_name="esim.disable", timeout=_LPAC_LOCK_TIMEOUT, flock_timeout=_LPAC_LOCK_TIMEOUT
    )


def esim_delete(iccid: str, config: Optional[Config] = None, *, confirm: bool = False, force: bool = False) -> dict:
    require_confirm(confirm, "eSIM delete")
    if not force:
        raise SafetyError("eSIM delete requires --force in addition to --confirm")
    _ensure_vohive_not_active()
    config = config or Config()

    def _body() -> dict:
        result = _lpac(config, _lpac_args(config, "delete", iccid=iccid))
        result["notification_result"] = _process_notifications_if_enabled(config)
        return annotate_if_failed(result, device_label=config.device_label)

    return run_for_config(
        config, _body, job_name="esim.delete", timeout=_LPAC_LOCK_TIMEOUT, flock_timeout=_LPAC_LOCK_TIMEOUT
    )
