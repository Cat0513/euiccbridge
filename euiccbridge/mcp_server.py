from __future__ import annotations

from .core.config import add_sms_allowlist_number, list_sms_allowlist, load_config, remove_sms_allowlist_number
from .core.data import diagnose_data_connection
from .core.device import get_device_status, resolve_device_config
from .core.device_topology import discover_devices
from .core.doctor import run_doctor
from .core.esim import esim_delete, esim_disable, esim_download, esim_enable, esim_info, esim_list, esim_switch
from .core.sms import list_sms, send_sms, sms_sync


def main() -> None:
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError as exc:
        raise SystemExit("Install with `pip install '.[mcp]'` to run the MCP server") from exc

    mcp = FastMCP("EuiccBridge")
    base_config = load_config()

    def _resolved(device: str = ""):
        # Resolves fresh per call (not cached on the server) so a device
        # unplugged/replugged between calls, or a different `device` label
        # per call, is always picked up -- same selection logic and same
        # "raise instead of silently guessing when ambiguous" behavior as
        # the CLI's --device flag.
        return resolve_device_config(base_config, device or None)

    @mcp.tool()
    def list_devices_tool() -> dict:
        return {"ok": True, "devices": discover_devices()}

    @mcp.tool()
    def doctor_tool(device: str = "") -> dict:
        return run_doctor(base_config, device=device or None)

    @mcp.tool()
    def get_device_status_tool(device: str = "") -> dict:
        return get_device_status(_resolved(device))

    @mcp.tool()
    def get_data_diagnosis(apn: str = "", device: str = "") -> dict:
        return diagnose_data_connection(_resolved(device), apn or None)

    @mcp.tool()
    def get_euicc_info(reveal: bool = False, device: str = "") -> dict:
        return esim_info(_resolved(device), reveal=reveal)

    @mcp.tool()
    def list_esim_profiles(reveal: bool = False, device: str = "") -> dict:
        return esim_list(_resolved(device), reveal=reveal)

    @mcp.tool()
    def download_esim_profile(activation_code: str, confirm: bool = False, device: str = "") -> dict:
        return esim_download(activation_code, _resolved(device), confirm=confirm)

    @mcp.tool()
    def enable_esim_profile(iccid: str, confirm: bool = False, device: str = "") -> dict:
        return esim_enable(iccid, _resolved(device), confirm=confirm)

    @mcp.tool()
    def disable_esim_profile(iccid: str, confirm: bool = False, device: str = "") -> dict:
        return esim_disable(iccid, _resolved(device), confirm=confirm)

    @mcp.tool()
    def switch_esim_profile(iccid: str, confirm: bool = False, device: str = "") -> dict:
        return esim_switch(iccid, _resolved(device), confirm=confirm)

    @mcp.tool()
    def delete_esim_profile(iccid: str, confirm: bool = False, force: bool = False, device: str = "") -> dict:
        return esim_delete(iccid, _resolved(device), confirm=confirm, force=force)

    @mcp.tool()
    def list_sms_tool(sync: bool = True, reveal: bool = False, since_id: int | None = None, device: str = "") -> dict:
        return list_sms(_resolved(device), sync=sync, reveal=reveal, since_id=since_id)

    @mcp.tool()
    def sync_sms_tool(device: str = "") -> dict:
        return sms_sync(_resolved(device))

    @mcp.tool()
    def list_sms_allowlist_tool() -> dict:
        return list_sms_allowlist()

    @mcp.tool()
    def add_sms_allowlist_number_tool(number: str) -> dict:
        return add_sms_allowlist_number(number)

    @mcp.tool()
    def remove_sms_allowlist_number_tool(number: str) -> dict:
        return remove_sms_allowlist_number(number)

    @mcp.tool()
    def send_sms_tool(number: str, text: str, confirm: bool = False, device: str = "") -> dict:
        return send_sms(number, text, _resolved(device), confirm=confirm)

    mcp.run()


if __name__ == "__main__":
    main()

