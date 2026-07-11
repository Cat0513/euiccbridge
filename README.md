# EuiccBridge

EuiccBridge is an open, local-first controller for eUICC/eSIM profiles, SIM SMS,
cellular modem status, and data diagnostics. It is intended to replace the most
sensitive parts of a closed binary modem manager with auditable orchestration on
top of existing open-source tools.

The project deliberately avoids reimplementing communication protocols. It
wraps and coordinates proven lower-level tools such as `lpac`, `ModemManager`,
`mmcli`, `libqmi/qmicli`, Linux networking tools, and AT commands.

## Goals

- Keep eSIM activation codes, Profile operations, SMS, and SIM identifiers under
  local, auditable control.
- Use a Linux VM or small Linux host as the hardware controller.
- Expose one shared core library through CLI first, then MCP, then optional Web
  API/WebUI.
- Make every dangerous operation explicit, confirmed, logged safely, and
  reversible where possible.

## Non-Goals

- Do not implement GSMA RSP, APDU, QMI, MBIM, IMS, ePDG, IPsec, or SIP stacks.
- Do not promise VoWiFi calling or SMS over WiFi Calling in v1.
- Do not reuse the closed VoHive Web UI bundle or binary.
- Do not build a multi-tenant/commercial traffic pool, IP-rotation-for-hire
  service, Bot platform, or VoWiFi outbound calling feature in v1. (A
  single-SIM, self-use SOCKS5/HTTP proxy bound to whichever cellular
  interface is currently active is a different, smaller thing — see
  Upcoming Tasks / Longer-term. The line being drawn is multi-tenant/pool vs.
  self-use, not "proxy vs. no proxy".)

## Architecture

```text
euiccbridge core library
  |-- CLI          first deliverable, machine-readable JSON
  |-- MCP server   AI/tooling entrypoint, same core library
  `-- Web API      later layer, same core library
```

The CLI is an entrypoint, not the business logic layer. Web API and MCP should
call the same Python core library directly rather than shelling out to CLI long
term.

Suggested modules:

- `core.device`: device discovery, AT command execution, modem status parsing.
- `core.esim`: `lpac` wrapper for eUICC/Profile operations.
- `core.sms`: `mmcli` or AT command wrapper for SMS.
- `core.data`: APN, registration, PDP, interface, and public-IP diagnostics.
- `core.security`: confirmation, masking, SMS allowlist, rate limits, audit.

## Relationship with EasyLPAC

EasyLPAC is a mature open-source `lpac` GUI frontend. EuiccBridge should use it
as a reference and optional manual fallback, not as a runtime dependency.

Useful parts to borrow from EasyLPAC:

- `lpac` discovery behavior: same directory, system `PATH`, then `/usr/bin/lpac`.
- Cross-platform packaging experience for future desktop tooling.
- eSIM operation flow and user-facing error handling.
- eUICC manufacturer/certificate/SAS display ideas.
- Profile notification handling: process notifications after operations by
  default, but expose a setting to disable it.
- PC/SC and card-reader troubleshooting messages.

EuiccBridge still calls `lpac` directly because it needs machine-readable CLI,
MCP, Web API, SMS, modem status, APN/PDP diagnosis, allowlists, audit, and
redaction. Those are service/controller concerns rather than GUI concerns.

## v1 Scope

v1 should support:

- Device discovery: AT port, QMI device, cellular interface, IMEI, ICCID, IMSI.
- Radio state: operator, PLMN, registration state, signal, LTE band, APN, PDP,
  interface IP.
- eSIM management: EID, Profile list, download, enable, disable, delete.
- SMS: list SMS, send SMS, allowlist, daily limit, safe audit.
- Data diagnosis: distinguish no registration, empty APN, inactive PDP, no
  interface IP, and public connectivity failure.
- CLI and MCP: both use the same core library and default to redacted output.

v1 must not promise:

- WiFi Calling SMS.
- VoWiFi outbound calls.
- IMS/ePDG/IPsec/SIP implementation.
- Full VoHive API compatibility.

## v1 CLI

The CLI must support JSON output so MCP, Web API, and scripts can consume the
same result shape.

```bash
python3 -m euiccbridge device status --json
python3 -m euiccbridge esim info --json
python3 -m euiccbridge esim list --json
python3 -m euiccbridge esim download --activation-code-stdin --confirm --json
python3 -m euiccbridge esim enable --iccid <iccid> --confirm --json
python3 -m euiccbridge esim disable --iccid <iccid> --confirm --json
python3 -m euiccbridge esim delete --iccid <iccid> --confirm --json
python3 -m euiccbridge sms sync --json
python3 -m euiccbridge sms list --json
python3 -m euiccbridge sms send --to <number> --text <text> --confirm --json
python3 -m euiccbridge data diagnose --apn <apn> --json
python3 -m euiccbridge data test --interface <iface> --json
```

## Safety Rules

- eSIM activation codes should be read from stdin or interactive input, not
  shell arguments.
- Activation codes must not be written to logs, audit files, tracebacks, or JSON
  responses.
- eSIM write operations must refuse to run while `vohive.service` is active.
- Profile deletion requires confirmation; deleting the enabled Profile should
  require an additional force flag.
- SMS sending requires explicit confirmation and an allowlisted recipient.
- EID, ICCID, IMSI, IMEI, phone numbers, activation codes, and SMS bodies are
  redacted by default.
- MCP dangerous tools must require `confirm: true`.
- v1 services should not listen on public interfaces.

## Compatibility

The first validated target is the current Debian VM with the DJI/Quectel
EC25/EG25-class module. The design should not be hardcoded to that one device.

Compatibility tiers:

- Tier 1: Quectel EC25/EG25/EC20-like AT + QMI modems.
- Tier 2: Other cellular modems exposing standard AT registration/SMS commands.
- Tier 3: `lpac`-supported eUICC readers, eSIM management only.

Not supported:

- Phone built-in eSIM interfaces.
- Native macOS/Windows USB modem management in v1.
- Generic VoWiFi calling/SMS.

## Roadmap

- v1: local CLI + MCP, device status, eSIM management, SMS, data diagnosis.
- v1.1: scheduled keepalive SMS with allowlist, limits, retries, and reports.
- v1.2: local Web API backed by the same core library.
- v1.3: lightweight WebUI for status, eSIM, SMS, and diagnostics.
- v2: multi-device management, labels, queues, and aggregation.
- v3: VoWiFi/IMS status diagnostics and log collection only.
- v4: advanced data routing and per-interface outbound testing.

## Verified Environment

Current validated hardware/software:

- Host: Mac + UTM.
- Controller: Debian 13 VM.
- Modem: DJI/Baiwang/Quectel EC25/EG25-class USB modem, USB ID `2c7c:0125`.
- eUICC: Eastcompeace eUICC with GSMA RSP2 Root CI1 certificate.
- Active Profile during validation: `giffgaff`, roaming on China Mobile.
- VoHive: stopped and disabled for EuiccBridge mainline development.

Validated Linux paths were auto-discovered by EuiccBridge:

- AT port: `/dev/ttyUSB2`
- QMI device: `/dev/cdc-wdm0`
- Cellular interface: `wwp0s3u3i4`

## Completed Tasks

Implemented and verified:

- Project plan and main documentation in this README.
- Python package skeleton with shared core library, CLI, and optional MCP facade.
- Safe command runner with timeout handling and redacted output.
- AT port discovery and status reading.
- QMI device discovery and status reading through `qmicli`.
- `lpac` installation on the Debian VM at `/opt/euiccbridge/bin/lpac`.
- `lpac` QMI backend validation with `LPAC_APDU=qmi`.
- Automatic discovery of AT/QMI/interface paths, so single-modem setups do not
  need to hardcode `/dev/ttyUSB2` or `/dev/cdc-wdm0`.
- eUICC read-only validation:
  - EID readable through `lpac chip info`.
  - Profile list readable through `lpac profile list`.
  - Profile states visible: one disabled travel-data Profile and one enabled
    `giffgaff` Profile.
- Device status validation:
  - ICCID/IMSI through AT.
  - registration state through AT.
  - operator, PLMN, LTE, PS attached, RSRP/RSRQ/SNR through QMI.
- Redaction:
  - EID, ICCID, IMSI, IMEI, activation codes, and other long numeric
    identifiers are masked in default output.
- Tests:
  - AT parsers.
  - QMI parsers.
  - QMI auto-discovery.
  - `lpac` command template handling.
  - redaction behavior.
- `lpac` JSON parsing:
  - `esim info` returns structured eUICC fields (`eid`, `root_ds`, `firmware`,
    `profile_version`, `svn`, `sas`, `free_nvram_bytes`, `free_volatile_bytes`,
    `installed_applications`) instead of a raw `stdout` string.
  - `esim list` returns structured `profiles` objects (`iccid`, `name`,
    `provider`, `state`, `class`); `name` prefers `profileNickname` and falls
    back to `profileName`.
  - Raw `lpac` output is only surfaced when the command fails or its output
    cannot be parsed, so failures stay debuggable without leaking raw eUICC
    data on the success path.
  - EID/ICCID masking is applied to the parsed fields directly, not via
    regex-on-raw-JSON.
  - Parser unit tests use the real captured Eastcompeace/giffgaff `lpac chip
    info` and `lpac profile list` JSON as fixtures.
- SMS backend decision and implementation:
  - Evaluated `ModemManager`/`mmcli` on the validated Debian VM: installed
    cleanly via apt, but `mmcli -L` reported "No modems were found" even
    though `lsusb`/udev saw the device (likely contention with the QMI/AT
    channels EuiccBridge already owns directly). VoHive's own docs
    (`dji-4g-vohive-mac-main/vohive-release-1.5.5/README.md`) independently
    confirm this shape of conflict: VoHive manages the modem itself via
    `qmi-proxy` and instructs disabling `ModemManager` rather than depending
    on it. Decision: **AT/PDU-direct only**, no `ModemManager` dependency.
    `ModemManager` was removed (`systemctl disable --now`) from the VM.
  - `core/gsm_pdu.py`: self-contained GSM 03.40/03.38 PDU codec. Outgoing is
    always UCS2 (one code path for ASCII and Chinese; long messages are
    auto-split into UDH-concatenated segments at 67 chars/segment). Incoming
    is decoded per the sender's actual DCS (UCS2 decode is exact; GSM 7-bit
    default alphabet decode is best-effort, flagged via an `alphabet` field).
    15 unit tests, including round-trips for numbers, UCS2, GSM7, timestamps,
    and multi-part concatenation.
  - `core/sms_store.py`: local SQLite store (`/var/lib/euiccbridge/sms.db`,
    path configurable via `sms_db_path`). Stores full (unmasked) number/text
    because that's what makes the store useful; redaction happens at the
    CLI/API output layer only, matching `esim`/`device status`. This file is
    the intended decoupling point — any future consumer (push notifier,
    WebUI, a simple query script) reads it directly and never needs to touch
    the serial port or understand AT/PDU.
  - `core/sms.py`: `sms_sync()` reads the modem in PDU mode
    (`AT+CMGF=0`, explicit `AT+CPMS="ME","ME","ME"`, `AT+CMGL=4`), reassembles
    multi-part messages (incomplete concatenated groups are left on the modem
    for the next sync rather than dropped), persists complete messages to the
    store, then deletes them off the modem with `AT+CMGD` so modem storage
    stays near-empty. `ME` was chosen over SIM (`SM`) storage because SIM slot
    counts are often very small (10-30 messages) and filling them silently
    drops new incoming SMS; `ME` capacity is much larger and the store+delete
    cycle keeps it from mattering much either way. `list_sms()` defaults to
    sync-then-read-the-store (`sync=False` / `--no-sync` for a pure store
    read). `send_sms()` builds PDU(s) via `gsm_pdu`, sends each segment
    through an interactive `AT+CMGS` (wait for `>` prompt, write PDU + Ctrl+Z,
    wait for `+CMGS:`), and records the result to the store. Daily send limit
    is now backed by a SQLite count instead of scanning the audit log.
  - CLI/MCP: added `sms sync` (both); `sms list` gained `--no-sync`
    (`sync_sms_tool`/`list_sms_tool(sync=...)` on the MCP side).
  - Real-hardware validation (read path only so far): `sms sync`/`sms list`
    run cleanly against the actual modem in PDU mode with an empty mailbox;
    `device status`/`esim info`/`esim list` re-verified unaffected by the PDU
    mode switch and the (since-removed) `ModemManager` detour.

Current verified commands:

```bash
python3 -m unittest discover -s tests
python3 -m euiccbridge device status --json
python3 -m euiccbridge esim info --json
python3 -m euiccbridge esim list --json
python3 -m euiccbridge sms sync --json
python3 -m euiccbridge sms list --json
```

## Current Task

The current task is real-hardware validation of `sms send` (the write path).
Everything up to this point (PDU build, segmentation, store, allowlist,
confirm, daily limit) is implemented and unit-tested, but has not been
exercised against the real modem — unlike `sms sync`/`sms list`, sending
transmits a real SMS with a real (roaming) carrier cost, so it needs explicit
user go-ahead on target number and content before each real run.

Acceptance criteria:

- `python3 -m euiccbridge sms send --to <number> --text <text> --confirm --json`
  returns `ok: true` with a modem-confirmed `+CMGS:`.
- Content arrives correctly on the receiving phone, for both a plain-ASCII
  test and a Chinese-text test (validates UCS2 round-trips through a real
  carrier, not just our own encode/decode).
- The sent message shows up in the local SQLite store with `direction: out`,
  `status: sent`.
- `vohive.service` and `ModemManager` remain inactive/disabled throughout;
  `device status`/`esim info` still work unaffected afterward.

Once this is verified, move on to the `doctor` command described below.

## Upcoming Tasks

Near-term:

- `doctor` command that checks whether the host is ready to run EuiccBridge,
  so setup problems are diagnosed before a user runs a write operation:
  - AT port availability (found, and readable/writable).
  - QMI availability (`/dev/cdc-wdm*` present, and responsive).
  - `qmicli` presence.
  - `lpac` presence at the configured `lpac_path`.
  - `lpac` APDU backend support (QMI backend responds).
  - Device permissions (current user can access the discovered AT/QMI paths,
    or root is required).
  - Acceptance: `python3 -m euiccbridge doctor --json` returns one
    structured result per check (pass/fail/warn + remediation hint), works
    with both auto-discovered and pinned config, non-zero exit if any check
    fails, no write operations triggered, unit tests cover missing `lpac`,
    missing QMI device, permission-denied AT port.
- Add a debug flag to `esim info`/`esim list` that can include the raw `lpac`
  payload for troubleshooting (structured parsing already omits it by
  default).
- Add install/dependency guidance:
  - Debian: `libqmi-utils`, `libpcsclite1`, `lpac`.
  - OpenWrt: `uqmi`/QMI kernel modules, plus a suitable `lpac` build.
- Add an `uqmi` backend for OpenWrt status reading.
- Add permission guidance for running as root versus adding the user to
  `dialout` or equivalent device groups.

SMS follow-ups (after real-hardware send is verified):

- Add scheduled keepalive SMS (v1.1 roadmap item).
- Optional GSM 7-bit *encode* path for outgoing SMS (currently UCS2-only by
  design; would extend single-segment length from 70 to 160 chars for
  pure-ASCII content, at the cost of a from-scratch 7-bit alphabet encoder
  that needs its own correctness bar).
- `+CMTI` unsolicited-notification handling for near-real-time incoming SMS,
  instead of poll-only `sms sync` (would matter for auto-reply/forwarding
  features; not needed for the current CLI-driven usage).

Self-use single-card proxy (deferred until after SMS/doctor/eSIM-write work):

- Scoped down from VoHive's multi-tenant "traffic pool" (per-device proxy
  instances, IP rotation, pool management for resale) to a single SOCKS5/HTTP
  proxy that always routes through whichever cellular interface
  `discover_cellular_interfaces()` currently reports as active — no
  per-profile config, no rotation logic, no instance lifecycle management. If
  the active eSIM Profile is switched, the proxy doesn't need to know or
  care; it just keeps pointing at "the current interface."
- Likely just a standard off-the-shelf SOCKS5/HTTP proxy (e.g. `microsocks`,
  `dante`) plus a policy-routing rule (`ip rule`/`ip route`) binding its
  egress to the active interface's gateway — probably a thin
  wrapper/doctor-style check rather than new core business logic.
- Traffic through this proxy consumes the active SIM's own data allowance
  (roaming rates apply if roaming) — this needs to be obvious in any
  eventual command output/docs, not just a README footnote.
- Explicitly NOT in scope here: multi-tenant access, IP-for-hire, any
  per-request IP rotation/pool selection. See the Non-Goals note above for
  where that line is drawn.

eSIM write operations:

- Validate `lpac` command templates against the installed `lpac` version.
- Test Profile enable/disable on non-critical test Profiles.
- Test Profile download only with a disposable eSIM activation code.
- Keep delete guarded by both `--confirm` and `--force`.
- Keep `auto_process_notifications` configurable and disabled during initial
  testing.

Interfaces:

- Harden MCP tools around the same core library.
- Add a local-only Web API after CLI outputs are stable.
- Add a lightweight WebUI only after Web API is stable.

Longer-term:

- Multi-device support.
- OpenWrt-first deployment profile.
- VoWiFi/IMS status diagnostics only, not WiFi Calling SMS or calls.
- Optional per-interface data routing diagnostics.

## Current Runtime Notes

- VoHive should remain stopped while testing EuiccBridge QMI/eUICC paths because
  both tools contend for the same QMI control channel.
- `lpac` is not vendored in this repository. On the current Debian VM it is
  installed at `/opt/euiccbridge/bin/lpac`.
- For the current single-modem Linux VM, the minimal config is enough:

```json
{
  "lpac_path": "/opt/euiccbridge/bin/lpac",
  "lpac_apdu": "qmi",
  "lpac_http": "curl",
  "auto_process_notifications": false
}
```

- Hardcoded device paths should only be used when multiple modems are present
  or auto-discovery selects the wrong device.

## Example Config

Create `euiccbridge.config.json` in this directory or
`/opt/euiccbridge/config.json` on the Linux controller.

Minimal single-modem config:

```json
{
  "lpac_path": "/opt/euiccbridge/bin/lpac",
  "lpac_apdu": "qmi",
  "lpac_http": "curl",
  "auto_process_notifications": false
}
```

Pinned config for multi-device or debugging:

```json
{
  "at_port": "/dev/ttyUSB2",
  "qmi_device": "/dev/cdc-wdm0",
  "interface": "wwp0s3u3i4",
  "lpac_path": "/opt/euiccbridge/bin/lpac",
  "lpac_apdu": "qmi",
  "lpac_http": "curl",
  "lpac_qmi_device": "/dev/cdc-wdm0",
  "lpac_at_device": "/dev/ttyUSB2",
  "sms_allowed_numbers": ["10086"],
  "sms_daily_limit": 5,
  "auto_process_notifications": true,
  "lpac_commands": {
    "info": ["chip", "info"],
    "list": ["profile", "list"],
    "download": ["profile", "download", "-a", "{activation_code}"],
    "enable": ["profile", "enable", "{iccid}"],
    "disable": ["profile", "disable", "{iccid}"],
    "delete": ["profile", "delete", "{iccid}"],
    "notifications": ["notification", "process"]
  }
}
```

The `lpac_commands` section exists because `lpac` command flags can vary by
build/distribution. Calibrate it on the target VM with `lpac --help` and
`lpac profile --help` before using write operations.
