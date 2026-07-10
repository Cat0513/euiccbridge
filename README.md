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
- Do not build a proxy pool, commercial traffic pool, Bot platform, or VoWiFi
  outbound calling feature in v1.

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

Current verified commands:

```bash
python3 -m unittest discover -s tests
python3 -m euiccbridge device status --json
python3 -m euiccbridge esim info --json
python3 -m euiccbridge esim list --json
```

## Current Task

The current task is to convert `lpac` raw JSON output into EuiccBridge-native
structured JSON.

Today `esim info` and `esim list` work, but the `lpac` JSON is still returned
inside a redacted `stdout` string. The next implementation should parse it and
return stable fields such as:

```json
{
  "ok": true,
  "eid": "****************************3333",
  "root_ds": "lpa.ds.gsma.com",
  "firmware": "4.2.0",
  "sas": "ED-ZI-UP-0826",
  "profiles": [
    {
      "iccid": "***************2222",
      "name": "giffgaff",
      "provider": "giffgaff",
      "state": "enabled",
      "class": "operational"
    }
  ]
}
```

Acceptance criteria:

- `python3 -m euiccbridge esim info --json` returns parsed eUICC fields.
- `python3 -m euiccbridge esim list --json` returns parsed Profile objects.
- Raw `lpac` output is omitted by default.
- A future debug flag can expose raw output if needed.
- Existing redaction remains intact.
- Parser unit tests cover the current Eastcompeace/giffgaff output shape.

## Upcoming Tasks

Near-term:

- Parse and normalize `lpac` JSON output.
- Add a `doctor` command that checks:
  - AT port availability.
  - QMI availability.
  - `qmicli` presence.
  - `lpac` presence.
  - `lpac` APDU backend support.
  - device permissions.
- Add install/dependency guidance:
  - Debian: `libqmi-utils`, `libpcsclite1`, `lpac`.
  - OpenWrt: `uqmi`/QMI kernel modules, plus a suitable `lpac` build.
- Add an `uqmi` backend for OpenWrt status reading.
- Add permission guidance for running as root versus adding the user to
  `dialout` or equivalent device groups.

SMS/keepalive:

- Decide the SMS backend:
  - Prefer `ModemManager/mmcli` for Linux if it can be isolated cleanly.
  - Fall back to AT SMS only on devices where `AT+CMGF/CMGL/CMGS` works.
- Add SMS read parser.
- Add SMS send with allowlist and confirmation.
- Add scheduled keepalive SMS only after manual send is verified.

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
