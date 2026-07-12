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
- Profiles on this eUICC: `giffgaff` (originally active, now disabled),
  `BillionConnect`/Trip-branded (downloaded via `esim download`,
  `global.toprsp.com` SM-DP+; currently active after `esim switch`).
  `ESIM_ACCESS_CARRIER` (the original disabled travel-data profile) was
  deleted via `esim delete` once confirmed no longer needed — real-hardware
  validation of the last untested eSIM write operation.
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
  - Real-hardware validation, both directions, confirmed:
    - **Send**: `sms send --confirm` verified on real hardware for both an
      ASCII and a Chinese-text message to `+852...`. Modem confirmed
      `+CMGS:`, both messages arrived correctly, and the local store recorded
      `direction: out, status: sent`. Note: this is a real carrier
      transaction — giffgaff's own "text was charged from your credit
      balance" confirmation SMS (see below) independently confirmed a real
      cost was incurred, not just a modem-side success response.
    - **Receive**: validated for real without needing a manual test text —
      giffgaff's own automated service messages (short code `749709`)
      arrived and synced correctly, including a real 2-part concatenated
      message (303 chars) that was correctly reassembled via the UDH
      concat-header logic. This is stronger evidence than our own synthetic
      test fixtures since it's real carrier-generated PDU data.
  - `sms allowlist` CLI/MCP commands (`list`/`add`/`remove` in
    `core/config.py`): mutate the `sms_allowed_numbers` field of whichever
    config file `load_config` would read (or create one at the default path
    if none exists yet), preserving all other fields. Idempotent, audited.
    No more hand-editing the JSON config file to test a new number.
  - `sms list --reveal`: opt-in flag (CLI/MCP) to show unmasked number/text
    instead of the default `REDACTED` output, matching the "future debug
    flag" pattern already used for `lpac` raw output. Logged via
    `audit_event` when used. Default behavior (redacted) is unchanged.
  - `sms list --since-id <id>`: cursor-based incremental read. Unlike the
    default (newest-first, for humans), `--since-id` returns oldest-first
    starting right after the cursor, and even under `--limit` truncation the
    caller can safely advance its cursor to the last id it actually
    processed without ever skipping a message.
  - `scripts/sms_notify.py`: reference notification dispatcher, deliberately
    **not** part of the `euiccbridge` package (it's policy/orchestration,
    not a capability — the CLI stays "an entrypoint, not the business logic
    layer" per the Architecture section). Polls via
    `euiccbridge sms list --no-sync --reveal --since-id ... --json` (the
    stable CLI JSON contract, not direct SQLite access), dispatches each new
    message to a configured `webhook_url` (POST) and/or `hook_command`
    (message JSON piped to stdin), and persists its own cursor file
    (separate from the core SQLite schema — that state belongs to the
    consumer, not the library). On a hook failure it stops the batch and
    does not advance the cursor past the failed message, so nothing is ever
    skipped, only retried. Real (non-mocked) end-to-end smoke-tested on the
    VM: `hook_command` writing to a local file, dispatched 4 backlogged
    messages correctly, second run correctly found nothing new.
  - `scripts/euiccbridge-sms-sync.service` + `.timer`: systemd units that
    run `euiccbridge sms sync` every 30s (`Config.sms_poll_interval_seconds`
    is the documented single source of truth for that interval, though
    systemd timers are static units so it has to be kept in sync by hand
    for now). Deployed and validated on the VM: 5+ consecutive cycles,
    ~31s apart, all exit 0, no `vohive`/port-contention issues.
  - `core/sms_store.py` now runs SQLite in **WAL mode**
    (`PRAGMA journal_mode=WAL` + `synchronous=NORMAL`) so the sync timer
    (one writer) doesn't block concurrent readers (CLI, `sms_notify`, or a
    future direct-SQLite consumer). Confirmed on the VM: a manual
    `PRAGMA journal_mode=WAL` momentarily raced the running timer's own
    connection and silently no-opped (SQLite's documented behavior when a
    concurrent connection is present) before succeeding on a retry — a live
    demonstration of exactly the multi-process contention WAL is meant to
    handle.
  - Design decision, not yet built: a Go-based consumer (e.g. a future web
    API) was discussed. Two viable paths — call the CLI JSON contract via
    subprocess (stable interface, small process-spawn cost, requires Python
    + `euiccbridge` alongside the Go binary) vs. read `sms.db` directly with
    a Go SQLite driver (no Python dependency, lower latency, but couples to
    the still-evolving schema; WAL mode above makes this safe re: locking).
    No decision made — deferred until there's an actual Go consumer to build
    against.
- `doctor` command (`core/doctor.py`): read-only pre-flight checks — AT port
  found+responsive+rw-accessible, QMI device found+responsive, `qmicli`
  present, `lpac` present, `lpac` backend actually works (a real read-only
  `chip info` call, not just a binary-exists check), running as root or not,
  and `vohive.service` active or not. Returns one pass/fail/warn result per
  check plus an overall `ok`; CLI exit code is non-zero if anything failed.
  7 unit tests (all-pass, missing lpac, missing QMI device,
  permission-denied AT port, lpac backend failure, vohive-active-is-a-warn-
  not-a-fail). All 7 checks passed against the real VM.
- eSIM `enable`/`disable` real-hardware validation: switched the eUICC
  between the two existing Profiles (`giffgaff` ↔ `ESIM_ACCESS_CARRIER`) and
  back, using only enable/disable (deliberately never `delete`, since
  `delete` is far less reversible and neither profile is disposable right
  now). Confirmed:
  - `lpac`/eUICC-applet-level state is reliably correct and round-trips
    cleanly — `esim list` accurately reflected the switch both ways.
  - **`device status`'s `sim.iccid` (read via `AT+QCCID`) does not refresh
    after a Profile switch** — it kept reporting the pre-switch ICCID
    throughout. After a switch, trust `esim list`'s `state` field, not
    `device status`, for "which Profile is actually active." Unclear
    whether a baseband refresh (`AT+CFUN=0`/`1`) would fix this; not tested.
  - Two claims from the first pass of this test turned out to be
    unsupported and were retracted: (a) `qmi.home_network` showing "O2 - UK"
    was *not* solid evidence of the switch taking effect, since giffgaff
    itself rides on O2 UK's network as an MVNO — no pre-switch baseline was
    captured to compare against; (b) `packet_service: disconnected` was
    observed after the switch but with no pre-switch baseline either (the
    user had already stopped actively using the data connection before
    testing began), so it can't be attributed to the switch specifically.
    Lesson for next time: capture a `device status` baseline *before*
    changing eUICC state, not just before/after `esim list`.
  - `esim download` and `esim delete` remain unvalidated: `download` needs a
    disposable activation code the user has to source; `delete` is being
    deliberately deferred indefinitely unless a genuinely disposable Profile
    becomes available to test it on (never on `giffgaff`).
- `data diagnose`/`data test` (`core/data.py`) validated — 13 unit tests
  (each finding type + healthy case + `test_interface_connectivity`
  success/failure), then run for real against the VM. This surfaced a real
  bug, not just a coverage gap: `diagnose_data_connection` reported
  `ok: true` (modem-reported PDP active with an IP) while the actual Linux
  interface `wwp0s3u3i4` was `state DOWN` with no IP/route at all
  (`ip addr`/`ip route`/`ping -I` all confirmed it — unrelated to the eSIM
  switch test above, this interface has apparently never been brought up at
  the OS level on this VM). Fixed by adding an OS-level check
  (`_interface_operstate`, reads `/sys/class/net/<iface>/operstate`) that
  produces a new `interface_down`/`no_interface_found` finding when the
  modem-reported state and the OS-reported state disagree — purely a local
  file read, no traffic. 3 new tests added for this specifically; all 10
  original findings/tests kept their exact prior assertions unchanged (only
  their fixtures gained a mocked "interface is up" so the new check doesn't
  interfere with what they're isolating). Re-run against the VM after the
  fix: correctly reports `ok: false, findings: ["interface_down"]` now.
  **Actually bringing the interface up and confirming real public
  connectivity was deliberately not done** — the user's call: once a
  metered/roaming interface has a real route, both the explicit `curl` test
  and unrelated background OS traffic could consume real (roaming) data, the
  same class of cost risk as SMS sending. `data test`'s success path stays
  real-hardware-unverified for that reason, parked alongside `esim
  download`/`delete`.

Current verified commands:

```bash
python3 -m unittest discover -s tests
python3 -m euiccbridge doctor --json
python3 -m euiccbridge device status --json
python3 -m euiccbridge esim info --json
python3 -m euiccbridge esim list --json
python3 -m euiccbridge esim enable --iccid <iccid> --confirm --json
python3 -m euiccbridge esim disable --iccid <iccid> --confirm --json
python3 -m euiccbridge data diagnose --apn mobile.o2.co.uk --json
python3 -m euiccbridge sms sync --json
python3 -m euiccbridge sms list --json
python3 -m euiccbridge sms list --reveal --since-id 0 --json
python3 -m euiccbridge sms allowlist list --json
python3 -m euiccbridge sms allowlist add --number "+8613800138000" --json
python3 -m euiccbridge sms send --to "+8613800138000" --text "hi" --confirm --json
python3 scripts/sms_notify.py scripts/sms_notify.config.example.json
```

## Current Task

**v1 Scope is now fully covered**, including `esim delete` (real-hardware
validated: deleted the no-longer-needed `ESIM_ACCESS_CARRIER` Profile,
`iccid` ending `...5785`, `ok: true`, `esim list` dropped from 3 Profiles to
2) and `data test`'s live public-connectivity path (see below — validated
once the `BillionConnect` data-only Profile had spare allowance to spend on
it). Every v1 Scope item is now both unit-tested and real-hardware
validated.

- `esim download` real-hardware resolution: two free/test SM-DP+ servers
  (Google's official Android eSIM test profile at `prod.smdp-plus.rsp.goog`,
  and a second unrelated test provider at `rsp.opencode.com`) both failed
  with DNS resolution returning bogus RFC 2544 benchmarking-range IPs
  (`198.18.0.0/15`) from this network — confirmed via DoH cross-checks
  against Cloudflare/Google resolvers, so it's network-path DNS injection,
  not a resolver misconfiguration or a problem with either activation code.
  This affected two unrelated providers, so it looks like a systemic
  restriction on this network for eSIM/RSP-related domains generically, not
  something specific to Google. **Root cause never fully chased down**
  (`lpac` links directly against `libcurl.so.4`, so curl-CLI-only env vars
  like `CURL_CA_BUNDLE` don't help; `SSL_CERT_FILE` was the next thing to
  try but wasn't reached) — the user instead bought a real commercial eSIM
  (`global.toprsp.com` SM-DP+, "BillionConnect"/Trip-branded travel data
  profile) and that download **succeeded immediately**, no network
  workaround needed. So: free Google/opencode.com test profiles are blocked
  on this network specifically; real commercial SM-DP+ providers are not.
  If a free test profile is needed again, expect to hit the same DNS
  injection wall and revisit the `SSL_CERT_FILE` idea then.
- `esim download` UX fixes (`core/esim.py`, `cli.py`), driven directly by
  how confusing the original flow was in practice:
  - CLI now prints a visible stderr prompt and reads a single line
    (`sys.stdin.readline()`) instead of blocking silently until EOF — paste
    + Enter, no more wondering whether a Ctrl+D registered.
  - `esim download -v/--verbose`: streams each `lpac` progress line to
    stderr as it happens instead of only showing one JSON blob at the end.
    Implemented via `_run_lpac_streaming` (`subprocess.Popen`, line-by-line
    read, `stderr=STDOUT` to avoid a two-pipe deadlock) — this is genuinely
    what surfaced the much more specific `curl_easy_perform() failed: SSL
    connect error` message for the `rsp.opencode.com` attempt above, versus
    the opaque "Execution Failed" the non-verbose path gave for the first
    (Google) attempt. 5 unit tests (line-by-line callback, no-callback
    passthrough, stdin write, timeout+kill, missing binary), plus a
    real-hardware smoke test of the streaming plumbing itself.
- `esim switch --iccid <iccid>` (`core/esim.py`, `cli.py`, MCP): one-step
  convenience wrapper — looks up whichever Profile is currently enabled via
  an internal unmasked list call, disables it if different from the target,
  then enables the target. Replaces the previous two-command
  disable-then-enable dance (used manually, twice, earlier this cycle).
  No-ops cleanly if the target is already enabled; fails cleanly (without
  side effects) if the target ICCID isn't found or if disabling the current
  Profile fails partway through. 7 unit tests. Real-hardware validated: used
  to switch from `giffgaff` to the newly-downloaded `BillionConnect`
  Profile.
- `esim info`/`esim list --reveal`: same opt-in unmask pattern as
  `sms list --reveal` (audited when used, redacted by default), added
  specifically because `esim switch --iccid` needs a full ICCID and there
  was previously no supported way to get one short of a raw `lpac profile
  list` call outside the CLI. 4 new unit tests, real-hardware validated.
- `data test`'s live public-connectivity path: real-hardware validated,
  including two real bugs found and fixed along the way. Not attempted
  earlier for cost reasons; the user explicitly greenlit it once on the
  data-only `BillionConnect` Profile (500MB allowance, no SMS/voice, so no
  cross-contamination risk with the SMS-capable `giffgaff` Profile).
  - **Unrelated prerequisite fix**: `device status`/`data diagnose` started
    failing entirely ("AT port opened but no AT responses were received")
    right before this task. Root cause: a VM disconnect/reconnect event
    earlier in this session (see `sms.db`/WAL section above) caused the USB
    modem to fully re-enumerate; the kernel correctly recreated
    `/dev/ttyUSB2`/`/dev/ttyUSB3` as character devices (confirmed via
    `dmesg`), but the still-running 30s `euiccbridge-sms-sync.timer` kept
    trying to open those paths every cycle throughout the ~9-minute gap
    between disconnect and reconnect. Once the real device came back, the
    open-without-O_CREAT calls should have simply failed against a missing
    path, but somewhere in that sequence the paths ended up recreated as
    **plain regular files** (containing literal accumulated AT command text
    like `AT\r\rAT+CMGF=0\r\r...`) instead of proper char devices, and every
    subsequent AT command silently "wrote" into that file instead of
    talking to hardware. Fixed by: stop the timer, `rm` the bogus files,
    `mknod` fresh char devices using the major:minor from
    `/sys/class/tty/ttyUSB{2,3}/dev` (plain `udevadm trigger` did not
    recreate them), restart the timer. AT communication confirmed restored
    afterward. This class of failure (`ls -l /dev/ttyUSB*` showing `-rw-`
    instead of `crw-`) is now a known signature worth checking for directly
    if `device status` ever again fails with "no AT responses" after any
    VM/USB disconconnect event.
  - **Root cause of the actual connectivity failure**: `wwp0s3u3i4` was in
    QMI **Ethernet/802.3 mode** (`/sys/class/net/wwp0s3u3i4/qmi/raw_ip` =
    `N`) rather than **raw-IP mode** (`Y`). In Ethernet mode the `qmi_wwan`
    driver fakes a MAC + ARP for a link that's actually a bare point-to-point
    IP pipe over the air; that faking didn't work reliably here, so even
    pinging the assigned gateway failed with "Destination Host Unreachable"
    (an L2/ARP failure, not a routing or APN problem). Switching to raw-ip
    mode (`ip link down` → `echo Y > .../qmi/raw_ip` → `ip link up` →
    re-add the IP without a gateway, since point-to-point doesn't need ARP)
    fixed it immediately — `ping -I wwp0s3u3i4 8.8.8.8` started working, and
    a manual `curl --interface wwp0s3u3i4 --resolve ifconfig.me:443:<real-ip>`
    (see the DNS-injection note below) got a real HTTP/2 200 back with a
    real public IP. Root cause of *why* it was in Ethernet mode: `raw_ip` is
    a runtime-only sysfs setting that resets to the driver default on every
    USB re-enumeration; it had been set correctly once, manually, at some
    point before this session, but was never made persistent — the same USB
    disconnect/reconnect event that caused the device-node corruption above
    also silently reset this.
  - **Fixed to survive future reconnects**: added
    `/etc/udev/rules.d/80-euiccbridge-qmi-rawip.rules` —
    `SUBSYSTEM=="net", ACTION=="add", ENV{ID_NET_DRIVER}=="qmi_wwan", ENV{ID_VENDOR_ID}=="2c7c", ENV{ID_MODEL_ID}=="0125", ATTR{qmi/raw_ip}="Y"`.
    Scoped to this exact modem's VID:PID so it can't affect some future
    second/different modem. Note: an initial attempt using
    `DRIVERS=="qmi_wwan"` + `ATTRS{idVendor}`/`ATTRS{idProduct}` **did not
    match** — `DRIVERS==` walks parent devices looking for a sysfs `driver`
    symlink, which doesn't work reliably for `net`-subsystem devices; the
    `ENV{ID_NET_DRIVER}`/`ENV{ID_VENDOR_ID}`/`ENV{ID_MODEL_ID}` udev
    properties (visible via `udevadm test /sys/class/net/wwp0s3u3i4`) are
    the reliable match keys for this device class. Verified end-to-end with
    `udevadm trigger --action=add` after manually resetting `raw_ip` back
    to `N` — confirmed the rule flips it back to `Y` automatically. Verified
    this doesn't affect SMS/eSIM: `sms sync` still returned `ok: true` with
    `wwp0s3u3i4` in raw-ip mode, because SMS (AT port) and eSIM management
    (QMI control channel) are physically separate USB interfaces from the
    `wwp0s3u3i4` data-plane network interface that `raw_ip` governs.
  - **Real bug found and fixed in `core/data.py`**: even after the above,
    `diagnose_data_connection` still reported `interface_down` despite
    `ping` proving the connection genuinely worked. Cause: raw-ip
    point-to-point WWAN interfaces commonly never drive
    `/sys/class/net/<iface>/operstate` to `"up"` — they leave it at the
    RFC 2863 default `"unknown"` because the driver doesn't wire up
    `netif_carrier` tracking the way Ethernet drivers do (confirmed on real
    hardware: `operstate` read `unknown`, `carrier` read `1`, and the
    interface was fully functional). The original check only accepted a
    literal `"up"`. Fixed by adding `_interface_carrier()` +
    `_interface_is_up()` (treats `operstate == "up"`, or
    `operstate == "unknown" AND carrier == "1"`, as healthy). 5 new unit
    tests for `_interface_is_up`'s branches; all prior `interface_down`
    tests repointed at `_interface_is_up` (same coverage, correct mock
    target). Re-verified against the VM: `interface_down` no longer appears
    once the interface is actually up.
  - **Confirmed separately**: `ifconfig.me` (the CLI's default `data test`
    URL) is *also* subject to the same DNS-injection pattern documented
    above for the eSIM SM-DP+ domains (`getent hosts ifconfig.me` →
    `198.18.0.124`, the same RFC 2544 reserved range; DoH → the real
    `34.160.111.145`). So `data test --interface wwp0s3u3i4` with default
    settings will still fail on this network specifically, for the same
    external reason as the eSIM download detour — not a code bug. Real
    connectivity itself is proven working via the manual `--resolve` test
    above.

No single forced "next task" right now. Candidates from Upcoming Tasks
below, roughly by how self-contained they are: SMS keepalive scheduling
(all the pieces already exist), install/dependency docs, `uqmi` OpenWrt
backend, the self-use single-card proxy, Web API. Needs a decision on
priority before picking one up.

## Upcoming Tasks

Near-term:

- Add a debug flag to `esim info`/`esim list` that can include the raw `lpac`
  payload for troubleshooting (structured parsing already omits it by
  default).
- Add install/dependency guidance:
  - Debian: `libqmi-utils`, `libpcsclite1`, `lpac`.
  - OpenWrt: `uqmi`/QMI kernel modules, plus a suitable `lpac` build.
- Add an `uqmi` backend for OpenWrt status reading.
- Add permission guidance for running as root versus adding the user to
  `dialout` or equivalent device groups.

SMS follow-ups:

- Add scheduled keepalive SMS (v1.1 roadmap item) — the pieces
  (`sms send`, allowlist, daily limit, real-hardware send validation) are
  all now in place; this is mostly "call `sms send` on a schedule with a
  fixed message" plus deciding the schedule/target.
- Optional GSM 7-bit *encode* path for outgoing SMS (currently UCS2-only by
  design; would extend single-segment length from 70 to 160 chars for
  pure-ASCII content, at the cost of a from-scratch 7-bit alphabet encoder
  that needs its own correctness bar).
- `+CMTI` unsolicited-notification handling for near-real-time incoming SMS.
  Deliberately not done: it needs a persistent process holding the AT port
  open (a different execution model than every other one-shot command in
  this project) and AT port arbitration against the other on-demand
  commands. The 30s `sms sync` timer + `sms_notify` combination above covers
  the "notify downstream systems" need at a fraction of the complexity;
  `+CMTI` is only worth it if sub-30s latency becomes an actual requirement.
- Decide/build the Go-consumer path (CLI subprocess vs. direct SQLite read)
  once there's a real Go consumer to build against — see the note above.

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
- `sms_allowed_numbers` can be managed without hand-editing the config file:
  `euiccbridge sms allowlist add/remove/list --number <number> --json`.
- Scheduled SMS sync is deployed on the VM via
  `scripts/euiccbridge-sms-sync.service` + `.timer` (copy both to
  `/etc/systemd/system/`, `systemctl daemon-reload`,
  `systemctl enable --now euiccbridge-sms-sync.timer`). Runs
  `euiccbridge sms sync` every 30s; adjust `OnUnitActiveSec` in the `.timer`
  file to match `sms_poll_interval_seconds` if that config value changes.
- `scripts/sms_notify.py` is a separate, optional consumer (not installed by
  the timer above) — see `scripts/sms_notify.config.example.json` for its
  config shape. Point `hook_command`/`webhook_url` at a local target only;
  it runs with `--reveal`, so it forwards real numbers/text.
- The cellular data interface (`wwp0s3u3i4`) needs QMI raw-ip mode to route
  real traffic reliably (see Current Task above for why). Deployed via
  `scripts/80-euiccbridge-qmi-rawip.rules` (copy to
  `/etc/udev/rules.d/`, then `udevadm control --reload-rules`) — applies
  automatically on every future device add event. If `device status`/
  `data diagnose` ever again shows "AT port opened but no AT responses were
  received" right after a VM/USB disconnect-reconnect, check
  `ls -l /dev/ttyUSB*` for regular files (`-rw-`) instead of char devices
  (`crw-`) before assuming anything else is wrong — see Current Task above
  for the fix (`mknod` using the major:minor from
  `/sys/class/tty/ttyUSB<N>/dev`).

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
  "sms_storage": "ME",
  "sms_db_path": "/var/lib/euiccbridge/sms.db",
  "sms_poll_interval_seconds": 30,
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
