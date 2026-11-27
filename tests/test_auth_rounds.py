"""Flujo por rondas: listar TODOS los equipos con NetmikoAuthenticationException y luego pedir la 2.ª/3.ª contraseña."""
import contextlib
import io
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmiko.exceptions import NetmikoAuthenticationException  # noqa: E402

import app  # noqa: E402
from credentials import Credential, CredentialManager  # noqa: E402
from test_discovery import cdp  # noqa: E402

AP_VER = "Cisco AP Software, (ap1g6a)\nProduct/Model Number : C9120AXI-A\nTop Assembly Serial Number : {sn}\n"
SW_VER = "Cisco IOS XE Software, Version 17.6.5\n{host} uptime is 1 week\nModel Number : {model}\nSystem Serial Number : {sn}\n"

NET = {
    "10.0.0.1": SW_VER.format(host="ROOT", model="WS-C2960X-24PS-L", sn="SNROOT"),
    "10.0.1.1": SW_VER.format(host="S1", model="C9200L-24P-4G", sn="SNS1"),
    "10.0.2.1": SW_VER.format(host="S2", model="WS-C3850-24T", sn="SNS2"),
    "10.0.9.1": AP_VER.format(sn="SNAP1"), "10.0.9.2": AP_VER.format(sn="SNAP2"), "10.0.9.3": AP_VER.format(sn="SNAP3"),
}
CDP = {
    "10.0.0.1": (cdp("AP1", "10.0.9.1", "cisco C9120AXI-A", "Trans-Bridge", "Gi1/0/1", "Gi0")
                 + cdp("AP2", "10.0.9.2", "cisco C9120AXI-A", "Trans-Bridge", "Gi1/0/2", "Gi0")
                 + cdp("S1.dom", "10.0.1.1", "cisco C9200L-24P-4G", "Switch IGMP", "Gi1/0/3", "Gi1/0/48")),
    "10.0.1.1": (cdp("ROOT.dom", "10.0.0.1", "cisco WS-C2960X-24PS-L", "Switch IGMP", "Gi1/0/48", "Gi1/0/3")
                 + cdp("AP3", "10.0.9.3", "cisco C9120AXI-A", "Trans-Bridge", "Gi1/0/5", "Gi0")
                 + cdp("S2.dom", "10.0.2.1", "cisco WS-C3850-24T", "Switch IGMP", "Gi1/0/6", "Gi1/0/1")),
}


class Fake:
    def __init__(self, ip): self.ip = ip
    def send_command(self, cmd, **k):
        if cmd == "show version": return NET[self.ip]
        if cmd == "show cdp neighbors detail": return CDP.get(self.ip, "")
        return ""
    def disconnect(self): pass


def build(valid, creds=None):
    """valid: IP -> password aceptado. Devuelve (ctx, root)."""
    def connector(ip, cred, drv, timeout):
        if cred.password != valid[ip]:
            raise NetmikoAuthenticationException("Authentication to device failed.")
        return Fake(ip)
    mgr = CredentialManager(creds or [Credential("cli", "u", "P1")], connector=connector, detector=lambda *a: None)
    ctx = {"creds": mgr, "max_depth": 2, "ap_cache": {}, "vendor_cache": {}, "visited_ips": set(), "visited_names": set(),
           "uplinks": [], "debug": False, "include_unknown": False, "deferred": []}
    return ctx, {"management_ip": "10.0.0.1", "vendor": "cisco"}


def flatten(node, out=None):
    out = {} if out is None else out
    out[node.get("management_ip")] = node
    for n in node.get("neighbors", []):
        flatten(n["neighbor_device"], out)
    return out


def run(valid, answers, creds=None):
    ctx, root = build(valid, creds)
    asked, err = [], io.StringIO()

    def ask(role, number, max_tries, devices, username):
        asked.append({"role": role, "number": number, "ips": [d["ip"] for d in devices], "user": username,
                      "stderr_at_ask": err.getvalue()})
        return answers.pop(0) if answers else None

    with contextlib.redirect_stderr(err):
        app.explore_switch(root, ctx, 0, is_root=True)
        report = app.resolve_auth_failures(ctx, ask if answers is not None else None)
    return ctx, root, report, asked, err.getvalue()


VALID = {"10.0.0.1": "P1", "10.0.1.1": "P1", "10.0.2.1": "SEGUNDA-X", "10.0.9.1": "SEGUNDA-X", "10.0.9.2": "SEGUNDA-X", "10.0.9.3": "TERCERA-X"}


def test_lists_all_failures_before_asking_and_applies_shared_passwords():
    ctx, root, report, asked, err = run(VALID, ["SEGUNDA-X", "SEGUNDA-X", "TERCERA-X"])
    # 1) primero la lista completa de la ronda 1 (y cuántos son), recién después se pide la contraseña
    r1 = report["rounds"][0]
    assert r1["failed_count"] == 4 and {d["ip"] for d in r1["failed"]} == {"10.0.9.1", "10.0.9.2", "10.0.9.3", "10.0.2.1"}, r1
    assert "Ronda 1: 4 equipo(s) rechazaron la autenticación" in asked[0]["stderr_at_ask"]
    assert all(ip in asked[0]["stderr_at_ask"] for ip in ("10.0.9.1", "10.0.9.2", "10.0.9.3", "10.0.2.1"))
    # 2) una sola pregunta por rol y número, con los equipos afectados
    assert [(a["role"], a["number"], a["ips"]) for a in asked] == [
        ("ap", 2, ["10.0.9.1", "10.0.9.2", "10.0.9.3"]), ("switch", 2, ["10.0.2.1"]), ("ap", 3, ["10.0.9.3"])], asked
    assert report["rounds"][1]["failed_count"] == 1 and report["rounds"][1]["failed"][0]["ip"] == "10.0.9.3"
    assert report["unreachable"] == []
    # 3) todo quedó resuelto y el recorrido continuó bajo los equipos recuperados
    nodes = flatten(root)
    assert {nodes[ip]["serial_number"] for ip in ("10.0.9.1", "10.0.9.2", "10.0.9.3", "10.0.2.1")} == {"SNAP1", "SNAP2", "SNAP3", "SNS2"}
    assert nodes["10.0.9.1"]["auth_profile"] == "manual-ap-2" and nodes["10.0.9.3"]["auth_profile"] == "manual-ap-3"
    assert nodes["10.0.2.1"]["auth_profile"] == "manual-switch-2" and root["auth_profile"] == "cli"
    assert all("error" not in n for n in nodes.values())
    assert "SEGUNDA-X" not in err and "TERCERA-X" not in err                      # ninguna contraseña en pantalla/logs


def test_without_prompt_only_reports():
    ctx, root, report, asked, err = run(VALID, None)                # --no-prompt / sin terminal
    assert report["rounds"][0]["failed_count"] == 4 and len(report["unreachable"]) == 4 and not asked
    assert "[AUTH-FAIL] #4" in err and "Sin acceso por autenticación: 4 equipo(s)" in err
    nodes = flatten(root)
    assert nodes["10.0.9.1"]["error"] == "authentication failed" and nodes["10.0.9.1"]["serial_number"] is None


def test_enter_declines_and_stops():
    ctx, root, report, asked, err = run(VALID, [])                  # el usuario pulsa Enter en la primera pregunta
    assert len(asked) == 1 and len(report["unreachable"]) == 4 and len(report["rounds"]) == 1


def test_root_failure_is_retried_and_exploration_resumes():
    valid = {k: "SEGUNDA-X" for k in VALID}
    ctx, root, report, asked, err = run(valid, ["SEGUNDA-X", "SEGUNDA-X"])
    assert [r["failed"][0]["ip"] for r in report["rounds"][:1]] == ["10.0.0.1"] and report["rounds"][0]["failed_count"] == 1
    assert [(a["role"], a["number"]) for a in asked] == [("switch", 2), ("ap", 2)], asked
    nodes = flatten(root)
    assert root["serial_number"] == "SNROOT" and nodes["10.0.2.1"]["serial_number"] == "SNS2"
    assert report["unreachable"] == [] and all("error" not in n for n in nodes.values())


def test_device_that_accepts_nothing_stops_after_three_attempts():
    valid = dict(VALID, **{"10.0.9.3": "OTRA"})
    ctx, root, report, asked, err = run(valid, ["SEGUNDA-X", "SEGUNDA-X", "TERCERA-X"])
    assert [i["ip"] for i in report["unreachable"]] == ["10.0.9.3"], report["unreachable"]
    assert ctx["creds"].attempts_left("10.0.9.3") == 0 and len(asked) == 3     # nunca una 4.ª contraseña


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("OK ", name)
    print("\nTODAS LAS PRUEBAS DE RONDAS OK")


# --- el listado de fallos y el aviso del 2.º intento indican vendor y modelo ---
def _test_model_in_auth_listing():
    import contextlib, io
    ctx, root = build({"10.0.0.1": "P1"})
    err = io.StringIO()
    ctx.setdefault("deferred", []).append({"nd": {}, "kind": "ap", "model": "AirEngine6776-57T", "role": "ap", "ip": "10.200.6.12",
                                           "name": "AP-LAB-03", "vendor": "huawei", "via": "S1 Gi1/0/9"})
    ctx["deferred"].append({"nd": {}, "kind": "ap", "model": "C9120AXI", "role": "ap", "ip": "10.200.6.13",
                            "name": "AP2", "vendor": "cisco", "via": "S1 Gi1/0/10"})
    with contextlib.redirect_stderr(err):
        app.resolve_auth_failures(ctx, None)
        app.default_ask_password.__globals__["getpass"].getpass  # existe
        import builtins
        old_in, old_gp = builtins.input, app.getpass.getpass
        builtins.input, app.getpass.getpass = (lambda p="": ""), (lambda p="": "")
        try:
            app.default_ask_password("ap", 2, 3, [{"vendor": "huawei", "model": "AirEngine6776-57T"},
                                                  {"vendor": "huawei", "model": "AirEngine6776-57T"},
                                                  {"vendor": "cisco", "model": "C9120AXI"}], "admin")
        finally:
            builtins.input, app.getpass.getpass = old_in, old_gp
    out = err.getvalue()
    assert "Huawei AirEngine6776-57T" in out and "Cisco C9120AXI" in out, out
    assert "2 × Huawei AirEngine6776-57T, 1 × Cisco C9120AXI" in out.replace("1 × Cisco C9120AXI, 2", "") or \
           "1 × Cisco C9120AXI, 2 × Huawei AirEngine6776-57T" in out, out
_test_model_in_auth_listing()
print("MODELO EN AVISO DE AUTENTICACION OK")
