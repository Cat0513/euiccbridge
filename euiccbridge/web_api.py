import logging
import os
import secrets
import dataclasses
from typing import Optional

from .core.config import add_sms_allowlist_number, list_sms_allowlist, load_config, remove_sms_allowlist_number
from .core.data import diagnose_data_connection, test_interface_connectivity
from .core.device import get_device_status, resolve_device_config
from .core.device_topology import discover_devices
from .core.doctor import run_doctor
from .core.esim import esim_delete, esim_disable, esim_download, esim_enable, esim_info, esim_list, esim_switch
from .core.modem import cfun_reset
from .core.security import SafetyError
from .core.sms import list_sms, send_sms, sms_sync

logger = logging.getLogger("euiccbridge.web_api")


def create_app(config_path: Optional[str] = None, api_key: Optional[str] = None):
    try:
        from fastapi import Depends, FastAPI, Header, Request
        from fastapi.exceptions import HTTPException as FastAPIHTTPException
        from fastapi.exceptions import RequestValidationError
        from fastapi.responses import JSONResponse
        from pydantic import BaseModel
    except ImportError as exc:
        raise SystemExit("Install with `pip install '.[web]'` to run the web API") from exc

    if api_key is None:
        api_key = os.environ.get("EUICCBRIDGE_API_KEY")
    if not api_key:
        # This API can send SMS and delete eSIM profiles -- a missing key
        # must never degrade to "open API". Refusing to start means a
        # misconfiguration degrades to exactly today's behavior (no web
        # API at all), never to an unauthenticated one.
        raise SystemExit("EUICCBRIDGE_API_KEY is not set -- refusing to start the web API without an auth key")

    app = FastAPI(title="EuiccBridge API")
    base_config = load_config(config_path)

    def _resolved(device: str = ""):
        # Resolves fresh per call (not cached on the server) so a device
        # unplugged/replugged between calls, or a different `device` label
        # per call, is always picked up -- same selection logic and same
        # "raise instead of silently guessing when ambiguous" behavior as
        # the CLI's --device flag and the MCP server's _resolved().
        return resolve_device_config(base_config, device or None)

    def require_api_key(authorization: str = Header(default="")) -> None:
        prefix = "Bearer "
        token = authorization[len(prefix):] if authorization.startswith(prefix) else ""
        if not token or not secrets.compare_digest(token, api_key):
            # A distinct exception type (not SafetyError) so auth failures
            # map to 401 unambiguously, without string-matching messages to
            # tell them apart from other safety violations.
            raise FastAPIHTTPException(status_code=401, detail="missing or invalid API key")

    def envelope(status_code: int, message: str, error_type: str = "error"):
        return JSONResponse(status_code=status_code, content={"ok": False, "error": message, "error_type": error_type})

    @app.exception_handler(FastAPIHTTPException)
    def _http_exception_handler(request: Request, exc: FastAPIHTTPException):
        return envelope(exc.status_code, str(exc.detail), "http")

    @app.exception_handler(RequestValidationError)
    def _validation_error_handler(request: Request, exc: RequestValidationError):
        # Malformed/missing request body fields -- distinct from
        # FastAPIHTTPException in Starlette's exception hierarchy, so it
        # needs its own handler to get the same envelope treatment.
        return envelope(422, str(exc), "validation")

    @app.exception_handler(SafetyError)
    def _safety_error_handler(request: Request, exc: SafetyError):
        # Every other safety violation: missing confirm, non-allowlisted
        # number, ambiguous/busy device.
        return envelope(403, str(exc), "safety")

    @app.exception_handler(ValueError)
    def _value_error_handler(request: Request, exc: ValueError):
        return envelope(400, str(exc), "invalid")

    @app.exception_handler(Exception)
    def _unhandled_error_handler(request: Request, exc: Exception):
        # Deliberately generic message -- do not leak internals/tracebacks
        # to a network-facing response; the full exception is logged.
        logger.exception("unhandled error in web API")
        return envelope(500, "internal error", "internal")

    class SmsSendBody(BaseModel):
        number: str
        text: str
        confirm: bool = False

    class AllowlistBody(BaseModel):
        number: str

    class EsimIccidBody(BaseModel):
        iccid: str
        confirm: bool = False

    class EsimDeleteBody(BaseModel):
        iccid: str
        confirm: bool = False
        force: bool = False

    class EsimDownloadBody(BaseModel):
        activation_code: str
        confirm: bool = False

    class ConnectivityTestBody(BaseModel):
        interface: str
        url: str = "https://ifconfig.me"

    class ModemCfunBody(BaseModel):
        confirm: bool = False

    @app.get("/api/health")
    def health() -> dict:
        return {"ok": True, "service": "euiccbridge"}

    @app.get("/api/devices", dependencies=[Depends(require_api_key)])
    def api_list_devices() -> dict:
        return {"ok": True, "devices": discover_devices()}

    @app.get("/api/doctor", dependencies=[Depends(require_api_key)])
    def api_doctor(device: str = "") -> dict:
        # Base config, not resolved -- run_doctor resolves internally and
        # reports ambiguity as a check result instead of raising (mirrors
        # mcp_server.py's doctor_tool).
        return run_doctor(base_config, device=device or None)

    @app.get("/api/device/status", dependencies=[Depends(require_api_key)])
    def api_device_status(device: str = "", reveal: bool = False) -> dict:
        return get_device_status(_resolved(device), redact=not reveal)

    @app.get("/api/data/diagnose", dependencies=[Depends(require_api_key)])
    def api_data_diagnose(device: str = "", apn: str = "") -> dict:
        return diagnose_data_connection(_resolved(device), apn or None)

    @app.post("/api/data/test-connectivity", dependencies=[Depends(require_api_key)])
    def api_test_connectivity(body: ConnectivityTestBody) -> dict:
        return test_interface_connectivity(body.interface, body.url)

    @app.get("/api/esim/info", dependencies=[Depends(require_api_key)])
    def api_esim_info(device: str = "", reveal: bool = False) -> dict:
        return esim_info(_resolved(device), reveal=reveal)

    @app.get("/api/esim/profiles", dependencies=[Depends(require_api_key)])
    def api_esim_profiles(device: str = "", reveal: bool = False) -> dict:
        return esim_list(_resolved(device), reveal=reveal)

    @app.post("/api/esim/download", dependencies=[Depends(require_api_key)])
    def api_esim_download(body: EsimDownloadBody, device: str = "") -> dict:
        # Synchronous -- can take several minutes for a real profile
        # download. The nginx WebUI proxy and any other reverse proxy in
        # front of this must raise its read timeout accordingly (see
        # webui/nginx.conf). `on_progress` (core.esim._run_lpac_streaming)
        # is the seam for a future SSE streaming endpoint; not built here.
        return esim_download(body.activation_code, _resolved(device), confirm=body.confirm)

    @app.post("/api/esim/enable", dependencies=[Depends(require_api_key)])
    def api_esim_enable(body: EsimIccidBody, device: str = "") -> dict:
        return esim_enable(body.iccid, _resolved(device), confirm=body.confirm)

    @app.post("/api/esim/disable", dependencies=[Depends(require_api_key)])
    def api_esim_disable(body: EsimIccidBody, device: str = "") -> dict:
        return esim_disable(body.iccid, _resolved(device), confirm=body.confirm)

    @app.post("/api/esim/switch", dependencies=[Depends(require_api_key)])
    def api_esim_switch(body: EsimIccidBody, device: str = "") -> dict:
        return esim_switch(body.iccid, _resolved(device), confirm=body.confirm)

    @app.post("/api/esim/delete", dependencies=[Depends(require_api_key)])
    def api_esim_delete(body: EsimDeleteBody, device: str = "") -> dict:
        return esim_delete(body.iccid, _resolved(device), confirm=body.confirm, force=body.force)

    @app.get("/api/sms", dependencies=[Depends(require_api_key)])
    def api_list_sms(device: str = "", sync: bool = False, reveal: bool = False, since_id: Optional[int] = None) -> dict:
        # Default is local-store only so list/UI never contending with eSIM on
        # the modem. Pass sync=true or POST /api/sms/sync for an on-demand pull.
        if not sync:
            # A local-store read must not probe or lock modem hardware.
            config = dataclasses.replace(base_config, device_label=device) if device else base_config
            return list_sms(config, sync=False, reveal=reveal, since_id=since_id)
        return list_sms(_resolved(device), sync=True, reveal=reveal, since_id=since_id)

    @app.post("/api/sms/sync", dependencies=[Depends(require_api_key)])
    def api_sms_sync(device: str = "") -> dict:
        # skip_if_busy: never block an in-flight eSIM transaction; UI can retry.
        return sms_sync(_resolved(device), skip_if_busy=True)

    @app.post("/api/sms/send", dependencies=[Depends(require_api_key)])
    def api_send_sms(body: SmsSendBody, device: str = "") -> dict:
        return send_sms(body.number, body.text, _resolved(device), confirm=body.confirm)

    @app.get("/api/sms/allowlist", dependencies=[Depends(require_api_key)])
    def api_list_allowlist() -> dict:
        return list_sms_allowlist()

    @app.post("/api/sms/allowlist/add", dependencies=[Depends(require_api_key)])
    def api_add_allowlist(body: AllowlistBody) -> dict:
        return add_sms_allowlist_number(body.number)

    @app.post("/api/sms/allowlist/remove", dependencies=[Depends(require_api_key)])
    def api_remove_allowlist(body: AllowlistBody) -> dict:
        return remove_sms_allowlist_number(body.number)

    @app.post("/api/modem/cfun-reset", dependencies=[Depends(require_api_key)])
    def api_modem_cfun_reset(body: ModemCfunBody, device: str = "") -> dict:
        # Manual recovery only -- never auto-invoked by eSIM failure paths.
        # Soft-resets radio (AT+CFUN 0→1); causes a temporary cellular drop.
        return cfun_reset(_resolved(device), confirm=body.confirm)

    return app


def main() -> None:
    try:
        import uvicorn
    except ImportError as exc:
        raise SystemExit("Install with `pip install '.[web]'` to run the web API") from exc

    config_path = os.environ.get("EUICCBRIDGE_CONFIG")
    # Fixed, not user-configurable: this is the port uvicorn binds to
    # *inside* the container, which compose.yaml's port mapping and
    # webui/nginx.conf's proxy_pass both hardcode to 8000. EUICCBRIDGE_WEB_PORT
    # (.env) only controls the *host-side* published port in compose.yaml
    # -- reading it here too would make uvicorn bind to a different port
    # than nginx/compose expect, breaking the proxy silently.
    port = 8000
    host = os.environ.get("EUICCBRIDGE_WEB_HOST", "0.0.0.0")

    app = create_app(config_path)
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
