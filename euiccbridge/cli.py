from __future__ import annotations

import argparse
import dataclasses
import json
import sys

from .core.config import add_sms_allowlist_number, list_sms_allowlist, load_config, remove_sms_allowlist_number
from .core.data import diagnose_data_connection, test_interface_connectivity
from .core.device import get_device_status, resolve_device_config
from .core.device_topology import discover_devices
from .core.doctor import run_doctor
from .core.esim import esim_delete, esim_disable, esim_download, esim_enable, esim_info, esim_list, esim_switch
from .core.modem import cfun_reset
from .core.security import SafetyError
from .core.sms import list_sms, send_sms, sms_sync


def print_result(result: dict, as_json: bool) -> int:
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if result.get("ok", True) else 1


def _print_lpac_progress_line(line: str) -> None:
    try:
        obj = json.loads(line)
    except ValueError:
        print(f"[lpac] {line}", file=sys.stderr)
        return
    payload = obj.get("payload", {})
    print(f"[lpac] {obj.get('type', '?')}: {payload.get('message', '')} {payload.get('data', '')}".rstrip(), file=sys.stderr)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="euiccbridge")
    parser.add_argument("--config", help="Path to config.json")
    parser.add_argument(
        "--device", help="Select which physical device to target when more than one is attached (see `device list`)"
    )
    sub = parser.add_subparsers(dest="area", required=True)

    doctor = sub.add_parser("doctor")
    doctor.add_argument("--json", action="store_true")

    device = sub.add_parser("device")
    device_sub = device.add_subparsers(dest="command", required=True)
    device_sub.add_parser("list").add_argument("--json", action="store_true")
    device_status = device_sub.add_parser("status")
    device_status.add_argument("--json", action="store_true")
    device_status.add_argument("--no-redact", action="store_true")

    esim = sub.add_parser("esim")
    esim_sub = esim.add_subparsers(dest="command", required=True)
    for name in ["info", "list"]:
        p = esim_sub.add_parser(name)
        p.add_argument("--json", action="store_true")
        p.add_argument("--reveal", action="store_true", help="show unmasked EID/ICCID instead of redacted output")
    download = esim_sub.add_parser("download")
    download.add_argument("--activation-code-stdin", action="store_true", required=True)
    download.add_argument("--confirm", action="store_true")
    download.add_argument("--json", action="store_true")
    download.add_argument("-v", "--verbose", action="store_true", help="print each lpac progress line to stderr as it happens")
    for name in ["enable", "disable", "delete", "switch"]:
        p = esim_sub.add_parser(name)
        p.add_argument("--iccid", required=True)
        p.add_argument("--confirm", action="store_true")
        p.add_argument("--json", action="store_true")
        if name == "delete":
            p.add_argument("--force", action="store_true")

    sms = sub.add_parser("sms")
    sms_sub = sms.add_subparsers(dest="command", required=True)
    sms_list = sms_sub.add_parser("list")
    sms_list.add_argument("--json", action="store_true")
    sms_list.add_argument("--no-sync", action="store_true", help="read the local store only, skip pulling new messages off the modem")
    sms_list.add_argument("--reveal", action="store_true", help="show unmasked numbers and SMS text instead of redacted output")
    sms_list.add_argument("--since-id", type=int, default=None, help="only return messages with id greater than this (oldest-first, for cursor-based polling)")
    sms_sync_parser = sms_sub.add_parser("sync")
    sms_sync_parser.add_argument("--json", action="store_true")
    sms_sync_parser.add_argument(
        "--skip-if-busy",
        action="store_true",
        help="background mode: report a retryable skip instead of waiting for a device lock",
    )
    sms_allowlist = sms_sub.add_parser("allowlist")
    sms_allowlist_sub = sms_allowlist.add_subparsers(dest="allowlist_command", required=True)
    sms_allowlist_sub.add_parser("list").add_argument("--json", action="store_true")
    for name in ["add", "remove"]:
        p = sms_allowlist_sub.add_parser(name)
        p.add_argument("--number", required=True)
        p.add_argument("--json", action="store_true")
    sms_send = sms_sub.add_parser("send")
    sms_send.add_argument("--to", required=True)
    sms_send.add_argument("--text", required=True)
    sms_send.add_argument("--confirm", action="store_true")
    sms_send.add_argument("--json", action="store_true")

    data = sub.add_parser("data")
    data_sub = data.add_subparsers(dest="command", required=True)
    diag = data_sub.add_parser("diagnose")
    diag.add_argument("--apn")
    diag.add_argument("--json", action="store_true")
    test = data_sub.add_parser("test")
    test.add_argument("--interface", required=True)
    test.add_argument("--url", default="https://ifconfig.me")
    test.add_argument("--json", action="store_true")

    modem = sub.add_parser("modem", help="modem recovery helpers (manual only)")
    modem_sub = modem.add_subparsers(dest="command", required=True)
    cfun = modem_sub.add_parser(
        "cfun-reset",
        help="AT+CFUN=0 then AT+CFUN=1 soft radio reset (temporary cellular drop; user-initiated only)",
    )
    cfun.add_argument("--confirm", action="store_true")
    cfun.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    config = load_config(args.config)
    try:
        if args.area == "doctor":
            return print_result(run_doctor(config, device=args.device), args.json)
        if args.area == "device" and args.command == "list":
            return print_result({"ok": True, "devices": discover_devices()}, args.json)
        if args.area == "sms" and args.command == "list" and args.no_sync:
            # Local-store reads must not resolve/probe modem hardware. This
            # path is used by sms_notify and must remain independent of AT,
            # QMI, and the device lock.
            if args.device:
                config = dataclasses.replace(config, device_label=args.device)
            return print_result(list_sms(config, sync=False, reveal=args.reveal, since_id=args.since_id), args.json)
        config = resolve_device_config(config, args.device)
        if args.area == "device" and args.command == "status":
            return print_result(get_device_status(config, redact=not args.no_redact), args.json)
        if args.area == "esim":
            if args.command == "info":
                return print_result(esim_info(config, reveal=args.reveal), args.json)
            if args.command == "list":
                return print_result(esim_list(config, reveal=args.reveal), args.json)
            if args.command == "download":
                print("Paste activation code (LPA:1$...) and press Enter:", file=sys.stderr)
                activation_code = sys.stdin.readline().strip()
                on_progress = _print_lpac_progress_line if args.verbose else None
                return print_result(
                    esim_download(activation_code, config, confirm=args.confirm, on_progress=on_progress), args.json
                )
            if args.command == "enable":
                return print_result(esim_enable(args.iccid, config, confirm=args.confirm), args.json)
            if args.command == "disable":
                return print_result(esim_disable(args.iccid, config, confirm=args.confirm), args.json)
            if args.command == "switch":
                return print_result(esim_switch(args.iccid, config, confirm=args.confirm), args.json)
            if args.command == "delete":
                return print_result(esim_delete(args.iccid, config, confirm=args.confirm, force=args.force), args.json)
        if args.area == "sms":
            if args.command == "list":
                return print_result(list_sms(config, sync=not args.no_sync, reveal=args.reveal, since_id=args.since_id), args.json)
            if args.command == "sync":
                return print_result(sms_sync(config, skip_if_busy=args.skip_if_busy), args.json)
            if args.command == "allowlist":
                if args.allowlist_command == "list":
                    return print_result(list_sms_allowlist(args.config), args.json)
                if args.allowlist_command == "add":
                    return print_result(add_sms_allowlist_number(args.number, args.config), args.json)
                if args.allowlist_command == "remove":
                    return print_result(remove_sms_allowlist_number(args.number, args.config), args.json)
            if args.command == "send":
                return print_result(send_sms(args.to, args.text, config, confirm=args.confirm), args.json)
        if args.area == "data":
            if args.command == "diagnose":
                return print_result(diagnose_data_connection(config, args.apn), args.json)
            if args.command == "test":
                return print_result(test_interface_connectivity(args.interface, args.url), args.json)
        if args.area == "modem":
            if args.command == "cfun-reset":
                return print_result(cfun_reset(config, confirm=args.confirm), args.json)
    except SafetyError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    parser.error("unhandled command")
    return 2
