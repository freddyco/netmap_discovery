"""Pruebas sin red: topología simulada Cisco <-> Huawei. Ejecutar: python tests/test_discovery.py (o pytest)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import app  # noqa: E402
from drivers import huawei  # noqa: E402

# ---------------- salidas de ejemplo ----------------
CISCO_ROOT_VER = "Cisco IOS Software, C2960X, Version 15.2(7)E9, RELEASE\nROOT uptime is 3 weeks\nModel number : WS-C2960X-24PS-L\nSystem serial number : FCWROOT\n"
CISCO_S1_VER = "Cisco IOS XE Software, Version 17.06.05\nS1 uptime is 3 weeks\nModel Number : C9200L-24P-4G\nSystem Serial Number : JAE1111\n"


def cdp(did, ip, plat, caps, intf, port):
    return (f"-------------------------\nDevice ID: {did}\nEntry address(es):\n  IP address: {ip}\n"
            f"Platform: {plat},  Capabilities: {caps}\nInterface: {intf},  Port ID (outgoing port): {port}\n")


def cisco_lldp(intf, name, ip, desc, caps, port):
    return (f"------------------------------------------------\nLocal Intf: {intf}\nChassis id: 0011.2233.4455\nPort id: {port}\n"
            f"Port Description: x\nSystem Name: {name}\n\nSystem Description: \n{desc}\n\nTime remaining: 99 seconds\n"
            f"System Capabilities: {caps}\nEnabled Capabilities: {caps}\nManagement Addresses:\n    IP: {ip}\n")


HW_DESC = "Huawei Versatile Routing Platform Software\nVRP (R) software, Version 5.170 (S5735 V200R022C10SPC500)\nCopyright (C) 2000-2023 HUAWEI TECH CO., LTD."


def hw_lldp(local, name, ip, desc, caps, port):
    return (f"{local} has 1 neighbor(s):\n\nNeighbor index   :1\nChassis type     :MAC address\nChassis ID       :00e0-11fc-1710\n"
            f"Port ID type     :Interface name\nPort ID          :{port}\nPort description :-- \nSystem name      :{name}\n"
            f"System description :{desc}\nSystem capabilities supported :{caps}\nSystem capabilities enabled   :{caps}\n"
            f"Management address type  :ipv4\nManagement address       :{ip}\nPort VLAN ID(PVID) :1\nAggregation port ID :0\n\n")


def hw_ver(model):
    return ("Huawei Versatile Routing Platform Software\nVRP (R) software, Version 5.170 (S5735 V200R022C10SPC500)\n"
            f"Copyright (C) 2000-2023 HUAWEI TECH CO., LTD.\nHUAWEI {model} Routing Switch uptime is 0 week, 1 day, 2 hours, 3 minutes\n"
            "Software      Version   : VRP (R) Software, Version 5.170 (V200R022C10SPC500)\n")


ERR = "Error: Unrecognized command found at '^' position."
REAL_BOARD = "CloudEngine S5735-L-V2's Device status:\n--------------------------------------------------------------------------------\nSlot  Card   Type                           Online   Power Register     Alarm     Primary\n--------------------------------------------------------------------------------\n1     -      S5735-L24P4XE-A-V2             Present  On    Registered   Normal    Master\n--------------------------------------------------------------------------------\n"
JUNOS_DESC = "Juniper Networks, Inc. ex4300-48t, kernel JUNOS 21.4R3"

NET = {
    "10.0.0.1": {"prompt": "ROOT#", "cmds": {
        "show version": CISCO_ROOT_VER,
        "show cdp neighbors detail":
            cdp("CORE.dom", "10.0.0.254", "cisco C9500-24Y4C", "Router Switch IGMP", "TenGigabitEthernet1/1/1", "TenGigabitEthernet1/0/1")
            + cdp("S1.dom", "10.0.1.1", "cisco C9200L-24P-4G", "Router Switch IGMP", "GigabitEthernet1/0/1", "GigabitEthernet1/0/47"),
        "show lldp neighbors detail":
            cisco_lldp("Gi1/0/1", "S1", "10.0.1.1", "Cisco IOS Software", "B,R", "Gi1/0/47")                    # ya visto por CDP
            + cisco_lldp("Gi1/0/5", "HW1", "10.0.5.1", HW_DESC, "B,R", "GigabitEthernet0/0/1")                  # Huawei: solo LLDP
            + cisco_lldp("Gi1/0/6", "JN1", "10.0.7.1", JUNOS_DESC, "B,R", "ge-0/0/1")                           # vendor sin driver
            + cisco_lldp("Gi1/0/9", "SERVER01", "10.0.8.8", "Linux", "S", "eth0"),                              # ruido
    }},
    "10.0.1.1": {"prompt": "S1#", "cmds": {
        "show version": CISCO_S1_VER, "show cdp neighbors detail": "", "show lldp neighbors detail": ""}},
    "10.0.5.1": {"prompt": "<HW1>", "cmds": {
        "display version": hw_ver("S5735-L24P4XE-A-V2"),
        "display device esn": "ESN of slot 1: 4E2450000001\n",
        "display device board": REAL_BOARD,
        "display lldp neighbor":
            hw_lldp("GigabitEthernet0/0/1", "ROOT", "10.0.0.1", "Cisco IOS Software, C2960X", "bridge,router", "GigabitEthernet1/0/5")
            + hw_lldp("XGigabitEthernet0/0/3", "HW2", "10.0.5.2", HW_DESC, "bridge,router", "XGigabitEthernet0/0/1")
            + hw_lldp("GigabitEthernet0/0/10", "AP-HW", "10.0.9.9", "AirEngine", "WLAN access point", "GE0")
            + hw_lldp("GigabitEthernet0/0/13", "AP-CISCO", "10.0.9.20", "Cisco AP Software, (ap1g6a), C9120AXI, RELEASE SOFTWARE", "bridge", "GigabitEthernet0")
            + hw_lldp("GigabitEthernet0/0/11", "SEP001122", "10.0.6.1", "IP Phone", "bridge,telephone", "Port 1")
            + hw_lldp("GigabitEthernet0/0/12", "PHONE2", "10.0.6.2", "Desk unit", "telephone", "Port 1"),
        "display interface brief": "Interface  PHY  Protocol InUti OutUti inErrors outErrors\nGE0/0/1  up  up  0.01% 0.01% 0 0\nXGE0/0/3  down down 0% 0% 0 0\nVlanif1 up up -- -- 0 0\n"}},
    "10.0.9.20": {"prompt": "AP-CISCO#", "cmds": {"show version": (
        "Cisco AP Software, (ap1g6a), C9120AXI, RELEASE SOFTWARE\nAP Running Image     : 17.9.4.27\n"
        "Product/Model Number : C9120AXI-A\nTop Assembly Serial Number : FJC2511ABCD\n")}},
    "10.0.5.2": {"prompt": "<HW2>", "cmds": {
        "display version": hw_ver("S5735-L24P4XE-A-V2"),
        "display esn": ERR,   # modelo sin 'display esn' -> usa manufacture-info
        "display device manufacture-info": "Slot Sub  Serial-number          Manu-date\n0    -    2102310AAA00N8000123   2023-01-12\n",
        "display lldp neighbor": hw_lldp("XGigabitEthernet0/0/1", "HW1", "10.0.5.1", HW_DESC, "bridge,router", "XGigabitEthernet0/0/3")}},
}


class Fake:
    def __init__(self, ip): self.ip = ip
    def send_command(self, cmd, **k): return NET[self.ip]["cmds"].get(cmd, ERR)
    def find_prompt(self): return NET[self.ip]["prompt"]
    def disconnect(self): pass


def new_ctx(**kw):
    c = {"creds": make_mgr(), "max_depth": 2, "ap_cache": {}, "vendor_cache": {}, "visited_ips": set(),
         "visited_names": set(), "uplinks": [], "debug": False, "include_unknown": False}
    c.update(kw)
    return c


from credentials import Credential, CredentialManager  # noqa: E402


def _fake_connector(ip, cred, drv, timeout):
    if ip not in NET:
        raise ConnectionError("no route to host")
    return Fake(ip)


def make_mgr():
    return CredentialManager([Credential("t", "u", "p")], connector=_fake_connector, detector=lambda ip, c, t: None)


# ---------------- pruebas ----------------
def test_parsers_huawei():
    v = huawei.parse_display_version(hw_ver("S5735-L24P4XE-A-V2"))
    assert v == {"model": "S5735-L24P4XE-A-V2", "software_version": "V200R022C10SPC500"}, v
    assert huawei.hostname_from_prompt("<SW1>") == "SW1" and huawei.hostname_from_prompt("[~SW-2]") == "SW-2"
    assert huawei.parse_display_esn("ESN of slot 0: 2102000000AB\nESN of slot 1: 999") == "2102000000AB"
    assert huawei.parse_manufacture_info(NET["10.0.5.2"]["cmds"]["display device manufacture-info"]) == "2102310AAA00N8000123"
    n = huawei.parse_lldp_neighbors(NET["10.0.5.1"]["cmds"]["display lldp neighbor"])
    assert [x["neighbor_device"]["device_id"] for x in n] == ["ROOT", "HW2", "AP-HW", "AP-CISCO"], "teléfonos (IP Phone / telephone) descartados"
    assert n[1]["neighbor_device"]["management_ip"] == "10.0.5.2" and n[1]["neighbor_device"]["platform"] == "S5735"
    assert n[1]["neighbor_device"]["port_id"] == "XGigabitEthernet0/0/1" and n[1]["neighbor_device"]["device_type"] == "switch"
    assert n[2]["neighbor_device"]["device_type"] == "ap" and n[0]["neighbor_device"]["vendor"] == "cisco"
    brief = huawei.parse_interface_brief(NET["10.0.5.1"]["cmds"]["display interface brief"])
    assert brief == [("GE0/0/1", True), ("XGE0/0/3", False)], brief   # Vlanif excluido
    d = huawei.HuaweiDriver()
    assert d.norm_intf("XGigabitEthernet0/0/1") == d.norm_intf("XGE0/0/1") == "xge0/0/1"
    assert d.norm_intf("GigabitEthernet0/0/1") == d.norm_intf("GE0/0/1")


def test_huawei_model_sources():
    # 1) 'display version' sin la palabra 'Routing Switch'
    v = "VRP (R) software, Version 5.170 (S5735 V200R022C10SPC500)\nHUAWEI S5735-L24P4XE-A-V2 Switch uptime is 0 week, 0 day\n"
    assert huawei.parse_display_version(v)["model"] == "S5735-L24P4XE-A-V2"
    # 2) solo familia en 'display version' -> modelo completo vía 'display device'
    NET["10.0.5.3"] = {"prompt": "<HW3>", "cmds": {
        "display version": "VRP (R) software, Version 5.170 (S5735 V200R022C10SPC500)\n",
        "display device": "S5735-L24P4XE-A-V2's Device status:\nSlot Type Online Power Register Alarm Primary\n0 - Present PowerOn Registered Normal Master\n",
        "display esn": "ESN of slot 0: 2102ABCDEF\n"}}
    info, raw = huawei.HuaweiDriver().get_device_info(Fake("10.0.5.3"))
    assert info["model"] == "S5735-L24P4XE-A-V2" and "display device" in raw, info
    # 3) modelo anunciado por el propio LLDP ('Model name' o dentro de la descripción)
    blk = hw_lldp("GE0/0/1", "SWX", "10.0.5.9", HW_DESC, "bridge,router", "GE0/0/2").replace(
        "Port VLAN ID(PVID)", "Model name :S5735-L24P4XE-A-V2\nPort VLAN ID(PVID)")
    n = huawei.parse_lldp_neighbors(blk)[0]["neighbor_device"]
    assert n["model"] == "S5735-L24P4XE-A-V2" and n["platform"] == "S5735-L24P4XE-A-V2", n
    # 4) vecino sin explorar (límite de profundidad) conserva el modelo que anunció
    from drivers.cisco import parse_cdp_detail
    c = parse_cdp_detail(cdp("S1.dom", "10.0.1.1", "cisco C9200L-24P-4G", "Switch", "Gi1/0/1", "Gi1/0/2"))[0]["neighbor_device"]
    assert c["model"] == "C9200L-24P-4G"
    ctx = new_ctx(max_depth=0, uplinks=["Te1/1/1"])
    root = {"management_ip": "10.0.0.1", "vendor": "cisco"}
    app.explore_switch(root, ctx, 0, is_root=True)
    s1 = [x["neighbor_device"] for x in root["neighbors"] if x["neighbor_device"]["device_id"] == "S1.dom"][0]
    assert s1["explored"] is False and s1["model"] == "C9200L-24P-4G", s1


def test_huawei_real_outputs():
    """Salidas reales del S5735-L24P4XE-A-V2 entregadas por el usuario."""
    assert huawei.parse_device_board(REAL_BOARD) == {"model": "S5735-L24P4XE-A-V2", "slot": "1"}
    assert huawei.parse_display_esn("ESN of slot 1: 4E2450000001.") == "4E2450000001"   # sin el punto final
    # stack: el Slave aparece primero, debe ganar el Master
    stack = REAL_BOARD.replace("1     -      S5735-L24P4XE-A-V2             Present  On    Registered   Normal    Master",
                               "1     -      S5735-L24P4XE-A-V2             Present  On    Registered   Normal    Slave\\n"
                               "2     -      S5735-L48P4XE-A-V2             Present  On    Registered   Normal    Master".replace("\\n", "\n"))
    st = huawei.parse_device_board(stack)
    assert st == {"model": "S5735-L48P4XE-A-V2", "slot": "2"}, st
    assert huawei.parse_display_esn("ESN of slot 1: AAA111\nESN of slot 2: BBB222", st["slot"]) == "BBB222"
    info, raw = huawei.HuaweiDriver().get_device_info(Fake("10.0.5.1"))
    assert (info["model"], info["serial_number"]) == ("S5735-L24P4XE-A-V2", "4E2450000001")
    assert "display esn" not in raw, "si 'display device esn' funciona no debe probar los respaldos"


def test_ap_vs_switch_classification():
    from drivers.base import classify_lldp, model_from_description
    ap_descs = ["Cisco AP Software, (ap1g6a), C9120AXI, RELEASE SOFTWARE",
                "Cisco IOS Software, C3700 Software (AP3G2-K9W7-M), Version 15.3(3)JF",
                "Cisco Aironet AIR-AP2802I-A-K9 access point"]
    for d in ap_descs:
        assert classify_lldp("bridge", d) == "ap", d
    sw = "Cisco IOS Software [Cupertino], Catalyst L3 Switch Software (CAT9K_IOSXE), Version 17.9.4"
    assert classify_lldp("bridge,router", sw) == "switch"      # un switch Cisco NO se confunde con AP
    assert classify_lldp("bridge", HW_DESC) == "switch"
    assert model_from_description(ap_descs[0]) == "C9120AXI"
    assert model_from_description("Cisco AIR-AP2802I-A-K9 access point") == "AIR-AP2802I-A-K9"
    assert model_from_description(HW_DESC) is None              # solo familia -> el modelo se lee por SSH


def test_platform_removed_for_ap_and_juniper_switch_only():
    def walk(n, acc):
        for x in n.get("neighbors", []):
            acc.append(x["neighbor_device"])
            walk(x["neighbor_device"], acc)
        return acc

    def run(max_depth):
        ctx = new_ctx(uplinks=["Te1/1/1"], max_depth=max_depth)
        root = {"management_ip": "10.0.0.1", "vendor": "cisco"}
        app.explore_switch(root, ctx, 0, is_root=True)
        before = [dict(d) for d in walk(root, [])]      # copia: drop_redundant_platform modifica los originales
        app.drop_redundant_platform(root)
        return before, walk(root, [])

    before, after = run(2)
    assert any(d["device_type"] == "ap" and "platform" in d for d in before), "precondición: APs con platform"
    aps = [d for d in after if d["device_type"] == "ap"]
    assert aps and all("platform" not in d for d in aps), aps
    assert any(d.get("model") for d in aps), "el modelo del AP se conserva"
    jn1 = [d for d in after if d.get("device_id") == "JN1"][0]          # switch Juniper
    assert "platform" in [d for d in before if d.get("device_id") == "JN1"][0] and "platform" not in jn1, jn1
    _, shallow = run(0)                                                  # Cisco/Huawei conservan platform
    kept = {d["device_id"]: d for d in shallow}
    assert "platform" in kept["S1.dom"] and "platform" in kept["HW1"], kept
    assert "platform" not in kept["JN1"]


def test_huawei_yunshan_version():
    raw = "<SW-B1.lab>display version\nHuawei YunShan OS\nVersion 1.22.1.1 (S5700 V600R022C10SPC500)\nCopyright (C) 2021-2023 Huawei Technologies Co., Ltd.\nHUAWEI CloudEngine S5735-L-V2 uptime is 18 days, 22 hours, 52 minutes\nPatch Version: V600R022SPH180\n\nS5735-L24P4XE-A-V2(Master) 1 : uptime is  18 days, 22 hours, 51 minutes\n        StartupTime 2026/10/05   07:48:06\nMemory      Size    : 2048 M bytes\nS5735-L24P4XE-A-V2 version information:\n1.PCB       Version : ES5D2V30S037 VER A\n2.MAB       Version : 2\n3.Board     Type    : S5735-L24P4XE-A-V2\n4.BIOS      Version : 918\n<SW-B1.lab>\n"
    v = huawei.parse_display_version(raw)
    assert v["software_version"] == "V600R022C10SPC500", v      # salida real del usuario
    assert v["model"] == "S5735-L-V2", v
    old = "VRP (R) software, Version 5.170 (S5735 V200R022C10SPC500)\nHUAWEI S5735-S8P2X-IA200G1 Routing Switch uptime is 0 week\n"
    assert huawei.parse_display_version(old)["software_version"] == "V200R022C10SPC500"   # formato clásico intacto
    # integrado: el modelo exacto viene de 'display device board', la versión de 'display version'
    NET["10.0.5.4"] = {"prompt": "<AS3>", "cmds": {"display version": raw, "display device board": REAL_BOARD,
                                                  "display device esn": "ESN of slot 1: 4E2450000001\n"}}
    info, _ = huawei.HuaweiDriver().get_device_info(Fake("10.0.5.4"))
    assert (info["model"], info["software_version"], info["serial_number"]) == \
           ("S5735-L24P4XE-A-V2", "V600R022C10SPC500", "4E2450000001"), info


def test_discovered_by_and_location_confirmed():
    ctx = new_ctx(uplinks=["Te1/1/1"])
    root = {"management_ip": "10.0.0.1", "vendor": "cisco"}
    app.explore_switch(root, ctx, 0, is_root=True)
    by = {(n["neighbor_device"].get("hostname") or n["neighbor_device"]["device_id"]): n for n in root["neighbors"]}
    assert (by["S1"]["discovered_by"], by["S1"]["location_confirmed"]) == ("cdp+lldp", True), by["S1"]   # Cisco: CDP + LLDP, mismo puerto
    assert (by["HW1"]["discovered_by"], by["HW1"]["location_confirmed"]) == ("lldp", True)                 # Huawei: solo LLDP, directo
    # un vecino solo-CDP (sin LLDP en ese puerto) no queda confirmado
    NET["10.0.1.1"]["cmds"]["show cdp neighbors detail"] = cdp("X.dom", "10.0.1.9", "cisco C9200L-24P-4G", "Switch", "Gi1/0/9", "Gi1/0/1")
    try:
        ctx = new_ctx()
        r2 = {"management_ip": "10.0.1.1", "vendor": "cisco"}
        app.explore_switch(r2, ctx, 0, is_root=True)
    finally:
        NET["10.0.1.1"]["cmds"]["show cdp neighbors detail"] = ""
    assert len(r2["neighbors"]) == 1 and r2["neighbors"][0]["neighbor_device"]["device_id"] == "X.dom", r2["neighbors"]
    x = r2["neighbors"][0]
    assert (x["discovered_by"], x["location_confirmed"]) == ("cdp", False), x


def test_cdp_lldp_twin_matching_is_robust():
    from drivers.cisco import CiscoDriver
    import contextlib
    import io

    class F:
        def __init__(self, cdp_txt, lldp_txt): self.c, self.l = cdp_txt, lldp_txt
        def send_command(self, cmd, **k): return self.c if "cdp" in cmd else self.l
    d = CiscoDriver()
    c = cdp("S1.dom", "10.0.1.1", "cisco C9200L-24P-4G", "Router Switch IGMP", "GigabitEthernet1/0/1", "GigabitEthernet1/0/47")
    # a) distinto nombre y distinta IP, pero mismo puerto local y mismo puerto remoto (Cisco) -> mismo equipo
    r = d.get_neighbors(F(c, cisco_lldp("Gi1/0/1", "ALIAS", "10.99.99.1", "Cisco IOS Software, Catalyst", "B,R", "Gi1/0/47")))
    assert len(r) == 1 and r[0]["discovered_by"] == ["cdp", "lldp"], r
    # b) misma IP aunque cambie el nombre y el puerto remoto
    r = d.get_neighbors(F(c, cisco_lldp("Gi1/0/1", "OTRO", "10.0.1.1", "Cisco IOS Software, Catalyst", "B,R", "Po1")))
    assert len(r) == 1 and r[0]["discovered_by"] == ["cdp", "lldp"], r
    # c) vecino LLDP de otro vendor en el mismo puerto y mismo nombre de puerto remoto: NO es el Cisco reenviado por CDP
    r = d.get_neighbors(F(c, cisco_lldp("Gi1/0/1", "EX-A", "10.0.7.2", "Juniper Networks, Inc. ex2200-24t-4g , version 12.3R12.4", "B,R", "GigabitEthernet1/0/47")))
    assert sorted(x["discovered_by"] for x in r) == [["cdp"], ["lldp"]], r
    # d) sin pareja: se explica por qué (qué vio LLDP en ese puerto)
    d.get_neighbors(F(c, cisco_lldp("Gi1/0/1", "EX-A", "10.0.7.2", "Juniper Networks, Inc. ex2200-24t-4g", "B,R", "ge-0/0/1")))
    n, same_port, total = d.last_unmatched[0]
    assert n["neighbor_device"]["device_id"] == "S1.dom" and [x["neighbor_device"]["device_id"].lower() for x in same_port] == ["ex-a"] and total == 1, (same_port, total)
    d.get_neighbors(F(c, ""))
    assert d.last_unmatched[0][1] == [] and d.last_unmatched[0][2] == 0


def test_unmatched_cdp_neighbor_is_explained_and_debug_file_written():
    import contextlib
    import io
    import tempfile
    saved = dict(NET["10.0.0.1"]["cmds"])
    NET["10.0.0.1"]["cmds"]["show lldp neighbors detail"] = cisco_lldp("Gi1/0/1", "ZZZ", "10.55.55.5", "Cisco IOS Software, Catalyst", "B,R", "Gi1/0/9")
    old = os.getcwd()
    os.chdir(tempfile.mkdtemp())
    try:
        ctx = new_ctx(uplinks=["Te1/1/1"], debug=True)
        root = {"management_ip": "10.0.0.1", "vendor": "cisco"}
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            app.explore_switch(root, ctx, 0, is_root=True)
        dbg = open(app.out_path("debug_neighbors_10.0.0.1.txt"), encoding="utf-8").read()
    finally:
        os.chdir(old)
        NET["10.0.0.1"]["cmds"].clear()
        NET["10.0.0.1"]["cmds"].update(saved)
    assert "(Gi1/0/1)[S1.dom][C9200L-24P-4G] se ve con CDP pero no con LLDP" in err.getvalue() and "Con LLDP veo (10.55.55.5)(Gi1/0/1)[ZZZ]" in err.getvalue(), err.getvalue()
    assert "##### show cdp neighbors detail #####" in dbg and "##### show lldp neighbors detail #####" in dbg and "remoto=" in dbg


def test_cisco_lldp_merge():
    from drivers.cisco import CiscoDriver
    ns = CiscoDriver().get_neighbors(Fake("10.0.0.1"))
    names = [(n["neighbor_device"]["device_id"], n["protocol"]) for n in ns]
    assert ("S1.dom", "cdp") in names and ("S1", "lldp") not in names, "S1 viene de CDP, no se repite desde LLDP"
    assert ("HW1", "lldp") in names and ("JN1", "lldp") in names


def test_mixed_network():
    ctx = new_ctx(uplinks=["Te1/1/1"])
    root = {"management_ip": "10.0.0.1", "vendor": "cisco"}
    app.explore_switch(root, ctx, 0, is_root=True)
    by = {(n["neighbor_device"].get("hostname") or n["neighbor_device"]["device_id"]): n["neighbor_device"] for n in root["neighbors"]}
    assert set(by) == {"S1", "HW1", "JN1"}, set(by)             # sin CORE (uplink TenGig) ni SERVER01 (ruido LLDP)
    assert root["serial_number"] == "FCWROOT" and root["vendor"] == "cisco"
    assert by["S1"]["serial_number"] == "JAE1111" and by["S1"]["model"] == "C9200L-24P-4G"
    hw1 = by["HW1"]
    assert (hw1["vendor"], hw1["model"], hw1["serial_number"], hw1["hostname"]) == ("huawei", "S5735-L24P4XE-A-V2", "4E2450000001", "HW1")
    assert hw1["software_version"] == "V200R022C10SPC500"
    kids = {n["neighbor_device"].get("hostname") or n["neighbor_device"]["device_id"]: n["neighbor_device"] for n in hw1["neighbors"]}
    assert set(kids) == {"HW2", "AP-HW", "AP-CISCO"}, set(kids)             # ROOT (el padre) no vuelve a aparecer
    assert kids["HW2"]["serial_number"] == "2102310AAA00N8000123"   # vía manufacture-info
    assert kids["HW2"]["neighbors"] == [], "HW2 no debe volver a HW1 (padre)"
    assert "AP-HW" in kids and kids["AP-HW"]["device_type"] == "ap" and "note" in kids["AP-HW"]
    ap = kids["AP-CISCO"]   # AP Cisco visto por LLDP desde Huawei: solo anuncia 'bridge'
    assert ap["device_type"] == "ap" and ap["vendor"] == "cisco", ap
    assert ap["model"] == "C9120AXI-A" and ap["serial_number"] == "FJC2511ABCD", ap
    jn1 = by["JN1"]   # Juniper ahora tiene driver: se reconoce como switch y se intenta entrar (en la simulación no responde)
    assert (jn1["vendor"], jn1["device_type"], jn1.get("error")) == ("juniper", "switch", "SSH connection failed"), jn1
    unk = {"management_ip": "10.0.7.9", "vendor": "arista"}      # un vendor realmente sin driver
    app.explore_switch(unk, new_ctx(), 1)
    assert "sin driver" in unk["note"] and "arista" in unk["note"], unk


def test_huawei_as_root_with_uplink():
    ctx = new_ctx(uplinks=["GE0/0/1"])   # nombre corto en la CLI, largo en LLDP
    root = {"management_ip": "10.0.5.1", "vendor": "huawei"}
    app.explore_switch(root, ctx, 0, is_root=True)
    assert [n["neighbor_device"].get("hostname") or n["neighbor_device"]["device_id"] for n in root["neighbors"]] == ["HW2", "AP-HW", "AP-CISCO"]
    assert root["model"] == "S5735-L24P4XE-A-V2" and root["vendor"] == "huawei"



def test_port_sfp_type_end_to_end():
    inv = 'NAME: "GigabitEthernet1/0/47", DESCR: "1000BaseSX SFP"\nPID: GLC-SX-MMD        , VID: V01  , SN: FNS1\n'
    cmds = NET["10.0.1.1"]["cmds"]
    root_cmds = NET["10.0.0.1"]["cmds"]
    root_old = root_cmds.get("show inventory")
    root_cmds["show inventory"] = (root_old or "") + '\nNAME: "GigabitEthernet1/0/1", DESCR: "SFP-10GBase-LR"\nPID: SFP-10G-LR        , VID: V02  , SN: Z1\n'
    old = cmds.get("show inventory")
    cmds["show inventory"] = (old or "") + "\n" + inv
    try:
        ctx = new_ctx(uplinks=["Te1/1/1"])
        root = {"management_ip": "10.0.0.1", "vendor": "cisco"}
        app.explore_switch(root, ctx, 0, is_root=True)
    finally:
        if root_old is None: root_cmds.pop("show inventory", None)
        else: root_cmds["show inventory"] = root_old
        if old is None: cmds.pop("show inventory", None)
        else: cmds["show inventory"] = old
    sw = [n["neighbor_device"] for n in root["neighbors"] if n["neighbor_device"]["device_type"] == "switch"]
    s1 = [d for d in sw if d["port_id"] == "GigabitEthernet1/0/47"][0]
    assert s1["port_sfp_model"] == "GLC-SX-MMD" and "port_sfp_type" not in s1, s1
    assert [d for d in sw if d["port_id"] == "ge-0/0/1"][0]["port_sfp_model"] is None
    # lado origen: SFP en el puerto del switch raíz (Gi1/0/1 hacia S1)
    core = [n for n in root["neighbors"] if n["interface"] == "GigabitEthernet1/0/1"][0]
    assert (core["interface_sfp_type"], core["interface_sfp_model"]) == ("LR", "SFP-10G-LR"), core
    assert all("interface_sfp_type" in n for n in root["neighbors"] if n["neighbor_device"]["device_type"] == "switch")


def test_pick_uplinks_hides_port_channels():
    import builtins, contextlib, io
    ifs = [("Gi1/0/1", True), ("Po1", True), ("Port-channel2", False), ("Eth-Trunk1", True), ("ae0", True), ("BAGG1", True), ("Gi1/0/2", False)]
    old, out = builtins.input, io.StringIO()
    builtins.input = lambda p="": "2"
    try:
        with contextlib.redirect_stdout(out):
            chosen = app.pick_uplinks(ifs)
    finally:
        builtins.input = old
    txt = out.getvalue()
    assert chosen == ["Gi1/0/2"], chosen                       # la nº 2 de la lista visible (sin port-channel)
    for hidden in ("Po1", "Port-channel2", "Eth-Trunk1", "ae0", "BAGG1"):
        assert hidden not in txt, txt


def test_pick_uplinks_shows_lldp_neighbor_per_port():
    import builtins, contextlib, io
    ifs = [("Gi1/0/1", True), ("Gi1/0/2", False), ("Gi1/0/48", True), ("Po1", True)]
    found = [{"interface": "GigabitEthernet1/0/48", "protocol": "lldp", "discovered_by": "cdp+lldp",
              "neighbor_device": {"device_id": "AR1-CORE.dom", "model": "C9500-24Y4C"}},
             {"interface": "Gi1/0/1", "protocol": "cdp", "discovered_by": "cdp", "neighbor_device": {"device_id": "SOLO-CDP", "model": "X"}},
             {"interface": "Gi1/0/2", "protocol": "lldp", "neighbor_device": {"device_id": "SIN-MODELO"}}]
    norm = lambda x: x.lower().replace("gigabitethernet", "gi")
    old, out = builtins.input, io.StringIO()
    builtins.input = lambda p="": "3"
    try:
        with contextlib.redirect_stdout(out):
            chosen = app.pick_uplinks(ifs, app.lldp_by_port(found, norm), norm)
    finally:
        builtins.input = old
    txt = out.getvalue()
    assert chosen == ["Gi1/0/48"], chosen
    assert "LLDP: AR1-CORE.dom [C9500-24Y4C]" in txt and "LLDP: SIN-MODELO" in txt and "SOLO-CDP" not in txt, txt   # solo lo que ve LLDP
    print("MENU UPLINK CON LLDP OK")


def test_html_viewer_is_self_contained_and_escaped():
    import os as _os, tempfile, json as _json, re as _re
    ctx = new_ctx(uplinks=["Te1/1/1"])
    root = {"management_ip": "10.0.0.1", "vendor": "cisco"}
    app.explore_switch(root, ctx, 0, is_root=True)
    app.strip_private(root)
    root["note"] = "</script><b>x</b>"                               # un texto hostil no debe romper la página
    path = _os.path.join(tempfile.mkdtemp(), "t.html")
    app.write_html({"device_root": root, "collected_at": "2026-01-01"}, path)
    page = open(path, encoding="utf-8").read()
    m = _re.search(r'<script id="data" type="application/json">(.*?)</script>', page, _re.S)
    data = _json.loads(m.group(1).replace("<\\/", "</"))
    assert data["device_root"]["management_ip"] == "10.0.0.1" and data["device_root"]["note"] == "</script><b>x</b>"
    assert page.count("</script>") == 2 and "__DATA__" not in page
    external = [u for u in _re.findall(r"https?://[^\s'\"<>)]+", page) if u != "http://www.w3.org/2000/svg"]   # solo el namespace de SVG
    assert not external and "<link " not in page and " src=" not in page, external                       # sin recursos externos


def test_dedupe_keeps_all_physical_ports_of_both_ends():
    mkn = lambda ifc, rp: {"interface": ifc, "protocol": "cdp", "discovered_by": ["cdp"],
                           "neighbor_device": {"device_id": "S9.dom", "port_id": rp, "device_type": "switch"}}
    out = app.dedupe_neighbors([mkn("Gi1/0/23", "Gi1/0/1"), mkn("Gi1/0/24", "Gi1/0/2"), mkn("Gi1/0/23", "Gi1/0/1")])
    assert len(out) == 1 and out[0]["all_interfaces"] == ["Gi1/0/23", "Gi1/0/24"], out
    assert out[0]["neighbor_device"]["all_port_ids"] == ["Gi1/0/1", "Gi1/0/2"], out
    assert app.abbr_intf("GigabitEthernet1/0/4") == app.abbr_intf("Gi1/0/4") == "gi1/0/4"


def test_join_interfaces_final_json_format():
    tree = {"neighbors": [
        {"interface": "Gi1/0/23", "all_interfaces": ["Gi1/0/23", "Gi1/0/24"],
         "neighbor_device": {"device_id": "S9", "port_id": "Gi1/0/1", "all_port_ids": ["Gi1/0/1", "Gi1/0/2"],
                             "neighbors": [{"interface": "Gi1/0/5", "neighbor_device": {"device_id": "AP", "port_id": "Gi0"}}]}},
        {"interface": "Gi1/0/9", "neighbor_device": {"device_id": "S8", "port_id": "Gi1/0/3"}}]}
    app.join_interfaces(tree)
    a, b = tree["neighbors"]
    assert a["interface"] == "Gi1/0/23, Gi1/0/24" and a["neighbor_device"]["port_id"] == "Gi1/0/1, Gi1/0/2", a
    assert "all_interfaces" not in a and "all_port_ids" not in a["neighbor_device"]
    assert (b["interface"], b["neighbor_device"]["port_id"]) == ("Gi1/0/9", "Gi1/0/3")          # sin EtherChannel no cambia
    assert a["neighbor_device"]["neighbors"][0]["interface"] == "Gi1/0/5"                        # recorre todo el árbol


def test_interface_names_are_uniform_in_final_json():
    assert [app.short_intf(x) for x in ("GigabitEthernet1/0/23", "TenGigabitEthernet1/1/1", "XGigabitEthernet0/0/1", "Ten-GigabitEthernet1/0/10",
            "FortyGigabitEthernet1/1/1", "HundredGigE1/0/1", "FastEthernet0/1", "Gi1/0/23", "ge-0/0/1", "10GE1/0/4", "MultiGE0/0/0")] == \
           ["Gi1/0/23", "Te1/1/1", "XGE0/0/1", "XGE1/0/10", "Fo1/1/1", "Hu1/0/1", "Fa0/1", "Gi1/0/23", "ge-0/0/1", "10GE1/0/4", "MultiGE0/0/0"]
    tree = {"neighbors": [{"interface": "GigabitEthernet1/0/23", "all_interfaces": ["GigabitEthernet1/0/23", "GigabitEthernet1/0/24"],
                           "neighbor_device": {"device_id": "S", "port_id": "TenGigabitEthernet1/1/1",
                                               "all_port_ids": ["TenGigabitEthernet1/1/1", "TenGigabitEthernet1/1/2"],
                                               "neighbors": [{"interface": "GigabitEthernet1/0/5", "neighbor_device": {"device_id": "AP", "port_id": "GigabitEthernet0"}}]}}]}
    app.join_interfaces(tree)
    n = tree["neighbors"][0]
    assert n["interface"] == "Gi1/0/23, Gi1/0/24" and n["neighbor_device"]["port_id"] == "Te1/1/1, Te1/1/2", n
    assert n["neighbor_device"]["neighbors"][0]["interface"] == "Gi1/0/5" and n["neighbor_device"]["neighbors"][0]["neighbor_device"]["port_id"] == "Gi0"



if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("OK ", name)
    print("\nTODAS LAS PRUEBAS OK")


def test_lldp_ios_antiguo_sin_local_intf():
    """IOS antiguo: 'show lldp neighbors detail' no trae 'Local Intf'; el puerto sale de 'show lldp neighbors'."""
    from drivers.cisco import parse_lldp_detail, parse_lldp_table
    here = os.path.dirname(os.path.abspath(__file__))
    detail = open(os.path.join(here, "fixtures", "cisco_ios_antiguo_lldp_detail_sin_local_intf.txt"), encoding="utf-8").read()
    table = ("Capability codes:\n    (R) Router, (B) Bridge, (T) Telephone\n\n"
             "Device ID           Local Intf     Hold-time  Capability      Port ID\n"
             "SIP-T31G            Fa0/3          139        B,T             aabb.0011.3863\n"
             "SIP-T31G            Fa0/20         142        B,T             aabb.0011.412a\n"
             "AP-LAB-02     Fa0/2          108        B               Gi0\n"
             "SIP-T31G            Fa0/24         127        B,T             aabb.0011.45c1\n\n"
             "Total entries displayed: 4\n")
    assert [r["intf"] for r in parse_lldp_table(table)] == ["Fa0/3", "Fa0/20", "Fa0/2", "Fa0/24"]
    assert parse_lldp_detail(detail) == [], "sin tabla no hay puerto local: no se inventa"
    n = parse_lldp_detail(detail, parse_lldp_table(table))
    ap = [x for x in n if x["neighbor_device"]["device_id"] == "AP-LAB-02"]
    assert len(ap) == 1 and ap[0]["interface"] == "Fa0/2" and ap[0]["neighbor_device"]["management_ip"] == "10.201.0.109", n
    wrapped = "Device ID           Local Intf     Hold-time  Capability      Port ID\nSW-E1.LAB.EXAMPLE.NET\n                    Gi0/1          164        B,R             Gi1/0/22\n"
    assert parse_lldp_table(wrapped) == [{"dev": "SW-E1.LAB.EXAMPLE.NET", "intf": "Gi0/1", "port": "Gi1/0/22"}]
    print("LLDP IOS ANTIGUO OK")


if __name__ == "__main__":
    test_lldp_ios_antiguo_sin_local_intf()
