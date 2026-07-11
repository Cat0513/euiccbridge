from __future__ import annotations

from .core.config import add_sms_allowlist_number, list_sms_allowlist, load_config, remove_sms_allowlist_number
from .core.data import diagnose_data_connection
from .core.device import get_device_status
from .core.doctor import run_doctor
from .core.esim import esim_delete, esim_disable, esim_download, esim_enable, esim_info, esim_list, esim_switch
from .core.sms import list_sms, send_sms, sms_sync


def main() -> None:
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError as exc:
        raise SystemExit("Install with `pip install '.[mcp]'` to run the MCP server") from exc

    mcp = FastMCP("EuiccBridge")
    config = load_config()

    @mcp.tool()
    def doctor_tool() -> dict:
        return run_doctor(config)

    @mcp.tool()
    def get_device_status_tool() -> dict:
        return get_device_status(config)

    @mcp.tool()
    def get_data_diagnosis(apn: str = "") -> dict:
        return diagnose_data_connection(config, apn or None)

    @mcp.tool()
    def get_euicc_info(reveal: bool = False) -> dict:
        return esim_info(config, reveal=reveal)

    @mcp.tool()
    def list_esim_profiles(reveal: bool = False) -> dict:
        return esim_list(config, reveal=reveal)

    @mcp.tool()
    def download_esim_profile(activation_code: str, confirm: bool = False) -> dict:
        return esim_download(activation_code, config, confirm=confirm)

    @mcp.tool()
    def enable_esim_profile(iccid: str, confirm: bool = False) -> dict:
        return esim_enable(iccid, config, confirm=confirm)

    @mcp.tool()
    def disable_esim_profile(iccid: str, confirm: bool = False) -> dict:
        return esim_disable(iccid, config, confirm=confirm)

    @mcp.tool()
    def switch_esim_profile(iccid: str, confirm: bool = False) -> dict:
        return esim_switch(iccid, config, confirm=confirm)

    @mcp.tool()
    def delete_esim_profile(iccid: str, confirm: bool = False, force: bool = False) -> dict:
        return esim_delete(iccid, config, confirm=confirm, force=force)

    @mcp.tool()
    def list_sms_tool(sync: bool = True, reveal: bool = False, since_id: int | None = None) -> dict:
        return list_sms(config, sync=sync, reveal=reveal, since_id=since_id)

    @mcp.tool()
    def sync_sms_tool() -> dict:
        return sms_sync(config)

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
    def send_sms_tool(number: str, text: str, confirm: bool = False) -> dict:
        return send_sms(number, text, config, confirm=confirm)

    mcp.run()


if __name__ == "__main__":
    main()

