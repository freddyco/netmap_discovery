"""Juniper EX2200 (Junos 12.3): parsers, reconocimiento como switch y exploración en red mixta Cisco <-> Juniper."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app  # noqa: E402
from credentials import Credential, CredentialManager  # noqa: E402
from drivers import DRIVERS, juniper  # noqa: E402
from drivers.base import classify_lldp, guess_vendor, model_from_description  # noqa: E402
from drivers.cisco import parse_lldp_detail as cisco_lldp_parse  # noqa: E402
from test_discovery import cdp, cisco_lldp  # noqa: E402

EX_DESC = "Juniper Networks, Inc. ex2200-24t-4g , version 12.3R12.4 Build date: 2014-09-09 08:28:14 UTC "

SHOW_VERSION = """fpc0:
--------------------------------------------------------------------------
Hostname: EX2200-LAB
Model: ex2200-24t-4g
JUNOS Base OS boot [12.3R12.4]
JUNOS Base OS Software Suite [12.3R12.4]
JUNOS Kernel Software Suite [12.3R12.4]
"""
CHASSIS = """Hardware inventory:
Item             Version  Part number  Serial number     Description
Chassis                                CW0123456789      EX2200-24T-4G
Routing Engine 0 REV 22   750-026468   CW0123456789      EX2200-24T-4G
FPC 0            REV 22   750-026468   CW0123456789      EX2200-24T-4G
  CPU                     BUILTIN      BUILTIN           FPC CPU
  PIC 0          REV 22   BUILTIN      BUILTIN           24x 10/100/1000 Base-T
"""
LLDP_TABLE = """Local Interface    Parent Interface    Chassis Id          Port info          System Name
ge-0/0/1           -                   00:11:22:33:44:55   Gi1/0/6            ROOT
ge-0/0/2           -                   aa:bb:cc:dd:ee:01   ge-0/0/5           EX2200-B
ge-0/0/3           -                   aa:bb:cc:dd:ee:02   Gi0                AP-CISCO2
"""


def detail(local, chassis, port_id, port_desc, name, desc, caps, ip):
    return f"""LLDP Neighbor Information:
Local Information:
Index: 1  Time to live: 120  Time mark: Fri Oct 23 12:00:00 2026  Age: 5 secs
Local Interface    : {local}
Parent Interface   : -
Local Port ID      : 530
Neighbor Information:
Chassis type       : Mac address
Chassis ID         : {chassis}
Port type          : Locally assigned
Port ID            : {port_id}
Port description   : {port_desc}
System name        : {name}

System Description : {desc}

System capabilities
    Supported: Bridge Router
    Enabled  : {caps}

Management address
    Address Type       : ipv4(1)
    Address            : {ip}
    Interface Number   : 33
"""


def test_parsers():
    v = juniper.parse_show_version(SHOW_VERSION)
    assert v == {"hostname": "EX2200-LAB", "model": "EX2200-24T-4G", "software_version": "12.3R12.4"}, v
    assert juniper.parse_show_version("Hostname: x\nModel: ex4300-48t\nJunos: 21.4R3-S2.1\n")["software_version"] == "21.4R3-S2.1"
    assert juniper.parse_chassis_hardware(CHASSIS) == {"serial_number": "CW0123456789", "model": "EX2200-24T-4G"}
    t = juniper.parse_lldp_table(LLDP_TABLE)
    assert [(r["local"], r["port"], r["name"]) for r in t] == [("ge-0/0/1", "Gi1/0/6", "ROOT"), ("ge-0/0/2", "ge-0/0/5", "EX2200-B"),
                                                              ("ge-0/0/3", "Gi0", "AP-CISCO2")], t
    d = juniper.parse_lldp_detail(detail("ge-0/0/2", "aa:bb", "530", "ge-0/0/5", "EX2200-B", EX_DESC, "Bridge Router", "10.0.7.3"))
    assert d["management_ip"] == "10.0.7.3" and d["capabilities"] == "Bridge Router" and d["port_description"] == "ge-0/0/5"
    assert d["description"].startswith("Juniper Networks, Inc. ex2200-24t-4g")
    iface = "Interface               Admin Link Proto    Local                 Remote\nge-0/0/0                up    up\nge-0/0/0.0              up    up   eth-switch\nge-0/0/1                up    down\nae0                     up    down\nvlan                    up    up\n"
    assert juniper.parse_interfaces_terse(iface) == [("ge-0/0/0", True), ("ge-0/0/1", False), ("ae0", False)]
    drv = juniper.JuniperDriver()
    assert drv.norm_intf("ge-0/0/2.0") == drv.norm_intf("GE-0/0/2") == "ge-0/0/2"


def test_ex2200_recognized_as_switch_from_other_vendors():
    assert "juniper" in DRIVERS and guess_vendor(EX_DESC) == "juniper"
    assert model_from_description(EX_DESC) == "EX2200-24T-4G"
    for caps in ("bridge,router", "B,R", "bridge", "S", "station only", None):      # incluso sin capacidad 'bridge'
        assert classify_lldp(caps, EX_DESC) == "switch", caps
    assert classify_lldp("B", "Juniper Networks, Inc. srx300 , version 15.1X49") == "switch"   # (por la capacidad)
    assert classify_lldp("R", "Juniper Networks, Inc. srx300 , version 15.1X49") == "unknown"  # un firewall no es switch
    # visto desde un Cisco por LLDP
    raw = cisco_lldp("Gi1/0/6", "EX-A", "10.0.7.2", EX_DESC, "B,R", "530").replace("Port Description: x", "Port Description: ge-0/0/2")
    n = cisco_lldp_parse(raw)[0]["neighbor_device"]
    assert (n["device_type"], n["vendor"], n["model"], n["port_id"]) == ("switch", "juniper", "EX2200-24T-4G", "ge-0/0/2"), n


# ---------- red mixta: Cisco raíz -> EX2200 -> EX2200 / AP Cisco ----------
NET = {
    "10.0.0.1": {"show version": "Cisco IOS Software, Version 15.2(7)E9\nROOT uptime is 3 weeks\nModel number : WS-C2960X-24PS-L\nSystem serial number : FCWROOT\n",
                 "show cdp neighbors detail": "",
                 "show lldp neighbors detail": (cisco_lldp("Gi1/0/6", "EX-A", "10.0.7.2", EX_DESC, "B,R", "ge-0/0/1")
                                                + cisco_lldp("Gi1/0/7", "EX-C", "10.0.7.4", EX_DESC, "S", "ge-0/0/9"))},
    "10.0.7.2": {"show version": SHOW_VERSION, "show chassis hardware": CHASSIS, "show lldp neighbors": LLDP_TABLE,
                 "show lldp neighbors interface ge-0/0/1": detail("ge-0/0/1", "00:11:22:33:44:55", "Gi1/0/6", "Gi1/0/6", "ROOT", "Cisco IOS Software, C2960X", "Bridge Router", "10.0.0.1"),
                 "show lldp neighbors interface ge-0/0/2": detail("ge-0/0/2", "aa:bb:cc:dd:ee:01", "530", "ge-0/0/5", "EX2200-B", EX_DESC, "Bridge Router", "10.0.7.3"),
                 "show lldp neighbors interface ge-0/0/3": detail("ge-0/0/3", "aa:bb:cc:dd:ee:02", "Gi0", "Gi0", "AP-CISCO2", "Cisco AP Software, (ap1g6a), C9120AXI, RELEASE SOFTWARE", "Bridge", "10.0.9.9")},
    "10.0.7.3": {"show version": SHOW_VERSION.replace("EX2200-LAB", "EX2200-B"), "show chassis hardware": CHASSIS.replace("CW0123456789", "CW0999999999"),
                 "show lldp neighbors": ""},
    "10.0.7.4": {"show version": SHOW_VERSION.replace("EX2200-LAB", "EX-C"), "show chassis hardware": CHASSIS.replace("CW0123456789", "CW0888888888"),
                 "show lldp neighbors": ""},
    "10.0.9.9": {"show version": "Cisco AP Software, (ap1g6a)\nProduct/Model Number : C9120AXI-A\nTop Assembly Serial Number : FJC2511ABCD\n"},
}


class Fake:
    def __init__(self, ip): self.ip = ip
    def send_command(self, cmd, **k): return NET[self.ip].get(cmd, "")
    def find_prompt(self): return "x>"
    def disconnect(self): pass


def test_cisco_root_explores_juniper_ex2200_and_its_neighbors():
    mgr = CredentialManager([Credential("t", "u", "p")], connector=lambda ip, c, d, t: Fake(ip), detector=lambda *a: None)
    ctx = {"creds": mgr, "max_depth": 2, "ap_cache": {}, "vendor_cache": {}, "visited_ips": set(), "visited_names": set(),
           "uplinks": [], "debug": False, "include_unknown": False, "deferred": []}
    root = {"management_ip": "10.0.0.1", "vendor": "cisco"}
    app.explore_switch(root, ctx, 0, is_root=True)
    by = {n["neighbor_device"]["hostname"]: n["neighbor_device"] for n in root["neighbors"]}
    assert set(by) == {"EX2200-LAB", "EX-C"}, set(by)
    a = by["EX2200-LAB"]
    assert (a["device_type"], a["vendor"], a["model"], a["serial_number"], a["software_version"]) == \
           ("switch", "juniper", "EX2200-24T-4G", "CW0123456789", "12.3R12.4"), a
    assert by["EX-C"]["device_type"] == "switch" and by["EX-C"]["serial_number"] == "CW0888888888"   # capacidad 'S', switch por descripción
    kids = {k["neighbor_device"].get("hostname") or k["neighbor_device"]["device_id"]: k["neighbor_device"] for k in a["neighbors"]}
    assert set(kids) == {"EX2200-B", "AP-CISCO2"}, set(kids)             # el padre (ROOT) no vuelve a aparecer
    assert kids["EX2200-B"]["serial_number"] == "CW0999999999" and kids["EX2200-B"]["vendor"] == "juniper"
    ap = kids["AP-CISCO2"]
    assert (ap["device_type"], ap["serial_number"], ap["model"]) == ("ap", "FJC2511ABCD", "C9120AXI-A"), ap


def test_juniper_as_root_with_uplink():
    mgr = CredentialManager([Credential("t", "u", "p")], connector=lambda ip, c, d, t: Fake(ip), detector=lambda *a: None)
    ctx = {"creds": mgr, "max_depth": 2, "ap_cache": {}, "vendor_cache": {}, "visited_ips": set(), "visited_names": set(),
           "uplinks": ["ge-0/0/1"], "debug": False, "include_unknown": False, "deferred": []}
    root = {"management_ip": "10.0.7.2", "vendor": "juniper"}
    app.explore_switch(root, ctx, 0, is_root=True)
    assert (root["vendor"], root["model"], root["serial_number"]) == ("juniper", "EX2200-24T-4G", "CW0123456789")
    names = [n["neighbor_device"].get("hostname") or n["neighbor_device"]["device_id"] for n in root["neighbors"]]
    assert names == ["EX2200-B", "AP-CISCO2"], names                     # ROOT (uplink ge-0/0/1) descartado


# ---------- vecino que NO anuncia IP de gestión: no se completa por ARP/DNS, se avisa ----------
def test_missing_mgmt_ip_is_reported_with_hint():
    import contextlib
    import io
    saved = NET["10.0.0.1"]
    raw = cisco_lldp("Gi1/0/6", "EX-A", "0.0.0.0", EX_DESC, "B,R", "ge-0/0/1").replace("Management Addresses:\n    IP: 0.0.0.0\n", "")
    NET["10.0.0.1"] = dict(saved, **{"show lldp neighbors detail": raw})
    try:
        mgr = CredentialManager([Credential("t", "u", "p")], connector=lambda ip, c, d, tmo: Fake(ip), detector=lambda *a: None)
        ctx = {"creds": mgr, "max_depth": 2, "ap_cache": {}, "vendor_cache": {}, "visited_ips": set(), "visited_names": set(),
               "uplinks": [], "debug": False, "include_unknown": False, "deferred": []}
        root = {"management_ip": "10.0.0.1", "vendor": "cisco"}
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            app.explore_switch(root, ctx, 0, is_root=True)
    finally:
        NET["10.0.0.1"] = saved
    ex = root["neighbors"][0]["neighbor_device"]
    assert ex["management_ip"] is None and "sin IP de gestión" in ex["note"] and "management_ip_source" not in ex, ex
    assert "no anuncia IP de gestión" in err.getvalue() and "set protocols lldp management-address" in err.getvalue()


# ---------- S1 (Cisco) -> S2 (Juniper, sin CDP) -> S3 (Cisco): S3 NO debe colgar de S1 ----------
def _cisco_ver(host, sn):
    return f"Cisco IOS XE Software, Version 17.06.05\n{host} uptime is 3 weeks\nModel Number : C9200L-24P-4G\nSystem Serial Number : {sn}\n"


CHAIN = {
    "10.0.1.1": {"show version": _cisco_ver("S1", "SNS1"),
                 # Junos no habla CDP: reenvía el CDP de S3, que S1 ve en el MISMO puerto (Gi1/0/3) donde ve a S2 por LLDP
                 "show cdp neighbors detail": cdp("S3.dom", "10.0.3.1", "cisco C9200L-24P-4G", "Router Switch IGMP", "GigabitEthernet1/0/3", "GigabitEthernet1/0/48")
                                              + cdp("AP9", "10.0.9.9", "cisco C9120AXI-A", "Trans-Bridge", "GigabitEthernet1/0/9", "GigabitEthernet0"),
                 "show lldp neighbors detail": cisco_lldp("Gi1/0/3", "S2", "10.0.7.2", EX_DESC, "B,R", "ge-0/0/1")},
    "10.0.7.2": {"show version": SHOW_VERSION.replace("EX2200-LAB", "S2"), "show chassis hardware": CHASSIS,
                 "show lldp neighbors": ("Local Interface    Parent Interface    Chassis Id          Port info          System Name\n"
                                         "ge-0/0/1           -                   00:11:22:33:44:55   Gi1/0/3            S1\n"
                                         "ge-0/0/2           -                   aa:bb:cc:dd:ee:09   Gi1/0/48           S3\n"),
                 "show lldp neighbors interface ge-0/0/1": detail("ge-0/0/1", "00:11:22:33:44:55", "Gi1/0/3", "Gi1/0/3", "S1", "Cisco IOS Software, Catalyst", "Bridge Router", "10.0.1.1"),
                 "show lldp neighbors interface ge-0/0/2": detail("ge-0/0/2", "aa:bb:cc:dd:ee:09", "Gi1/0/48", "Gi1/0/48", "S3", "Cisco IOS Software, Catalyst", "Bridge Router", "10.0.3.1")},
    "10.0.3.1": {"show version": _cisco_ver("S3", "SNS3"),
                 # S3 ve a S1 por CDP (reenviado por S2) y a S2 por LLDP, en su puerto de subida
                 "show cdp neighbors detail": cdp("S1.dom", "10.0.1.1", "cisco C9200L-24P-4G", "Router Switch IGMP", "GigabitEthernet1/0/48", "GigabitEthernet1/0/3"),
                 "show lldp neighbors detail": cisco_lldp("Gi1/0/48", "S2", "10.0.7.2", EX_DESC, "B,R", "ge-0/0/2")},
    "10.0.9.9": {"show version": "Cisco AP Software, (ap1g6a)\nProduct/Model Number : C9120AXI-A\nTop Assembly Serial Number : FJC2511ABCD\n"},
}


def test_cdp_neighbor_behind_juniper_is_not_direct_neighbor():
    import contextlib
    import io

    class F(Fake):
        def send_command(self, cmd, **k): return CHAIN[self.ip].get(cmd, "")
    mgr = CredentialManager([Credential("t", "u", "p")], connector=lambda ip, c, d, tmo: F(ip), detector=lambda *a: None)
    ctx = {"creds": mgr, "max_depth": 3, "ap_cache": {}, "vendor_cache": {}, "visited_ips": set(), "visited_names": set(),
           "uplinks": [], "debug": False, "include_unknown": False, "deferred": []}
    root = {"management_ip": "10.0.1.1", "vendor": "cisco"}
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        app.explore_switch(root, ctx, 0, is_root=True)
    names = lambda n: [x["neighbor_device"].get("hostname") or x["neighbor_device"]["device_id"] for x in n["neighbors"]]
    assert sorted(names(root)) == ["AP9", "S2"], names(root)                        # S3 ya no cuelga de S1; el AP (otro puerto) sí
    s2 = [x["neighbor_device"] for x in root["neighbors"] if x["neighbor_device"].get("hostname") == "S2"][0]
    assert (s2["vendor"], s2["device_type"]) == ("juniper", "switch")
    assert names(s2) == ["S3"], names(s2)                                   # S3 bajo S2 (y S1, el padre, no vuelve)
    s3 = s2["neighbors"][0]["neighbor_device"]
    assert (s3["vendor"], s3["serial_number"]) == ("cisco", "SNS3"), s3
    assert s3["neighbors"] == [], s3["neighbors"]                          # S3 no vuelve a listar a S1 ni a S2
    out = err.getvalue()
    assert "se prioriza LLDP" not in out and "Con LLDP veo (10.0.7.2)(Gi1/0/3)[S2]" in out, out


def _chain_ctx(connector, max_depth=3):
    mgr = CredentialManager([Credential("t", "u", "P1")], connector=connector, detector=lambda *a: None)
    return {"creds": mgr, "max_depth": max_depth, "ap_cache": {}, "vendor_cache": {}, "visited_ips": set(), "visited_names": set(),
            "uplinks": [], "debug": False, "include_unknown": False, "deferred": []}


class _ChainFake(Fake):
    s2_without_ip = True

    def send_command(self, cmd, **k):
        out = CHAIN[self.ip].get(cmd, "")
        if self.ip == "10.0.1.1" and cmd == "show lldp neighbors detail" and self.s2_without_ip:
            out = out.replace("Management Addresses:\n    IP: 10.0.7.2\n", "")     # S2 no anuncia su IP de gestión
        return out


def _names(node):
    return [x["neighbor_device"].get("hostname") or x["neighbor_device"]["device_id"] for x in node["neighbors"]]


def test_s2_without_mgmt_ip_s3_is_hung_under_s2():
    import contextlib
    import io
    ctx = _chain_ctx(lambda ip, c, d, tmo: _ChainFake(ip))
    root = {"management_ip": "10.0.1.1", "vendor": "cisco"}
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        app.explore_switch(root, ctx, 0, is_root=True)
        app.finish_discovery(ctx, None)
    assert sorted(_names(root)) == ["AP9", "S2"], _names(root)            # S3 NO cuelga de S1
    conf = {(x["neighbor_device"].get("hostname") or x["neighbor_device"]["device_id"]): (x["discovered_by"], x["location_confirmed"]) for x in root["neighbors"]}
    assert conf == {"S2": ("lldp", True), "AP9": ("cdp", False)}, conf   # S2 confirmado por LLDP; el AP solo por CDP
    s2 = [x["neighbor_device"] for x in root["neighbors"] if x["neighbor_device"]["device_id"] == "S2"][0]
    assert s2["management_ip"] is None and "sin IP" in s2["note"], s2
    assert s2["neighbors_source"].startswith("inferido"), s2
    assert _names(s2) == ["S3"], _names(s2)
    s3 = s2["neighbors"][0]["neighbor_device"]
    assert (s3["hostname"], s3["serial_number"], s3["vendor"]) == ("S3", "SNS3", "cisco"), s3      # S3 sí se explora
    assert (s2["neighbors"][0]["discovered_by"], s2["neighbors"][0]["location_confirmed"]) == ("cdp", False)  # inferido
    assert "se cuelgan de él s3" in err.getvalue(), err.getvalue()


def test_s2_explored_normally_has_no_inferred_children():
    ctx = _chain_ctx(lambda ip, c, d, tmo: type("F", (_ChainFake,), {"s2_without_ip": False})(ip))
    root = {"management_ip": "10.0.1.1", "vendor": "cisco"}
    import contextlib
    import io
    with contextlib.redirect_stderr(io.StringIO()):
        app.explore_switch(root, ctx, 0, is_root=True)
        app.finish_discovery(ctx, None)
    s2 = [x["neighbor_device"] for x in root["neighbors"] if x["neighbor_device"].get("hostname") == "S2"][0]
    assert "neighbors_source" not in s2 and _names(s2) == ["S3"], s2        # lo descubre el propio S2 (LLDP), sin duplicar


def test_s2_rejects_password_then_recovers_or_not():
    import contextlib
    import io
    from netmiko.exceptions import NetmikoAuthenticationException

    def make(valid_pw):
        def connector(ip, cred, d, tmo):
            if ip == "10.0.7.2" and cred.password != valid_pw:
                raise NetmikoAuthenticationException("Authentication to device failed.")
            return type("F", (_ChainFake,), {"s2_without_ip": False})(ip)
        return connector
    for pw, expect_inferred in (("SEGUNDA-X", False), ("NUNCA", True)):
        ctx = _chain_ctx(make(pw))
        root = {"management_ip": "10.0.1.1", "vendor": "cisco"}
        asked = []
        ask = lambda role, number, mt, devs, user, _a=asked: (_a.append(number), "SEGUNDA-X")[1]
        with contextlib.redirect_stderr(io.StringIO()):
            app.explore_switch(root, ctx, 0, is_root=True)
            app.finish_discovery(ctx, ask)
        s2 = [x["neighbor_device"] for x in root["neighbors"] if x["neighbor_device"].get("hostname") == "S2"
              or x["neighbor_device"].get("device_id") == "S2"][0]
        assert sorted(_names(root)) == ["AP9", "S2"], _names(root)            # S3 nunca cuelga de S1
        assert _names(s2) == ["S3"], (pw, s2)
        assert ("neighbors_source" in s2) == expect_inferred, (pw, s2)


def test_warns_when_lldp_is_disabled_on_cisco():
    import contextlib
    import io

    class F(Fake):
        def send_command(self, cmd, **k):
            if cmd == "show lldp neighbors detail":
                return "% LLDP is not enabled\n"
            return CHAIN[self.ip].get(cmd, "")
    mgr = CredentialManager([Credential("t", "u", "p")], connector=lambda ip, c, d, tmo: F(ip), detector=lambda *a: None)
    ctx = {"creds": mgr, "max_depth": 3, "ap_cache": {}, "vendor_cache": {}, "visited_ips": set(), "visited_names": set(),
           "uplinks": [], "debug": False, "include_unknown": False, "deferred": []}
    root = {"management_ip": "10.0.1.1", "vendor": "cisco"}
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        app.explore_switch(root, ctx, 0, is_root=True)
    assert "LLDP no está activo" in err.getvalue() and "lldp run" in err.getvalue(), err.getvalue()


def test_cdp_on_same_port_without_lldp_neighbor_is_kept():
    from drivers.cisco import CiscoDriver, parse_cdp_detail
    found = parse_cdp_detail(cdp("A", "10.1.1.1", "cisco C9200L-24P-4G", "Switch", "Gi1/0/1", "Gi1/0/1")
                             + cdp("B", "10.1.1.2", "cisco C9200L-24P-4G", "Switch", "Gi1/0/1", "Gi1/0/2"))
    kept, dropped = app.drop_transparent_neighbors(found, CiscoDriver())
    assert len(kept) == 2 and dropped == []                                 # sin vecino LLDP en el puerto no se toca nada


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("OK ", name)
    print("\nTODAS LAS PRUEBAS DE JUNIPER OK")

# --- Junos 12.3: 'Management Info' + LLDP-MED (salida real EX2200) ---
from drivers.juniper import parse_lldp_detail as _pld
REAL_DETAIL = """LLDP Neighbor Information:
Local Information:
Local Interface    : ge-0/0/3.0
Parent Interface   : ae1.0

Neighbour Information:
Port type          : Interface name
Port ID            : Gi1/0/23
Port description   : SW-C3.lab
System name        : SW-C1.lab.example.net

System Description : Cisco IOS Software, C2960X Software (C2960X-UNIVERSALK9-M), Version 15.2(7)E9, RELEASE SOFTWARE (fc1)
                     Technical Support: http://www.cisco.com/techsupport

System capabilities
        Supported  : Bridge Router
        Enabled    : Bridge

Management Info
        Type              : IPv4
        Address           : 10.203.43.34
        Port ID           : 0
Media endpoint class: Network Connectivity

MED Hardware revision : WS-C2960X-24PS-L (APM86XXX):L0
MED Model name        : WS-C2960X-24PS-L
"""
_d = _pld(REAL_DETAIL)
assert _d["management_ip"] == "10.203.43.34" and _d["med_model"] == "WS-C2960X-24PS-L" and _d["capabilities"] == "Bridge", _d
print("JUNIPER MED OK")
assert _d["system_name"] == "SW-C1.lab.example.net", _d
print("JUNIPER NAME OK")


def test_juniper_uplink_port_is_taken_from_its_own_lldp_table():
    import contextlib
    import io
    bad = dict(CHAIN["10.0.1.1"])
    bad["show lldp neighbors detail"] = cisco_lldp("Gi1/0/3", "S2", "10.0.7.2", EX_DESC, "B,R", "ge-0/0/9")   # el padre ve un puerto erróneo
    net = dict(CHAIN)
    net["10.0.1.1"] = bad

    class F(Fake):
        def send_command(self, cmd, **k): return net[self.ip].get(cmd, "")
    ctx = _chain_ctx(lambda ip, c, d, tmo: F(ip))
    root = {"management_ip": "10.0.1.1", "vendor": "cisco"}
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        app.explore_switch(root, ctx, 0, is_root=True)
    s2 = [x["neighbor_device"] for x in root["neighbors"] if x["neighbor_device"].get("hostname") == "S2"][0]
    assert s2["port_id"] == "ge-0/0/1", s2["port_id"]                      # el de la tabla de S2 donde aparece S1
    assert "uplink hacia" in err.getvalue() and "ge-0/0/9 -> ge-0/0/1" in err.getvalue()
    assert "S1" not in _names(s2), _names(s2)                              # el padre no reaparece como hijo
    root2 = {"management_ip": "10.0.1.1", "vendor": "cisco"}
    app.strip_private(root)
    assert "_parent_name" not in s2


test_juniper_uplink_port_is_taken_from_its_own_lldp_table()
print("JUNIPER UPLINK OK")


def test_etherchannel_uplink_lists_physical_ports_in_both_ends():
    import contextlib
    import io
    net = dict(CHAIN)
    net["10.0.1.1"] = dict(CHAIN["10.0.1.1"])
    # S1 ve a S2 por DOS puertos físicos (Gi1/0/3 y Gi1/0/4), cada uno con su puerto remoto
    net["10.0.1.1"]["show lldp neighbors detail"] = (
        cisco_lldp("Gi1/0/3", "S2", "10.0.7.2", EX_DESC, "B,R", "ge-0/0/1") + cisco_lldp("Gi1/0/4", "S2", "10.0.7.2", EX_DESC, "B,R", "ge-0/0/2"))
    net["10.0.1.1"]["show cdp neighbors detail"] = ""
    net["10.0.7.2"] = dict(CHAIN["10.0.7.2"])
    # S2 (Juniper) ve a S1 por ge-0/0/2 y ge-0/0/1 (orden invertido a propósito); el 'Parent Interface' ae1 no se usa
    net["10.0.7.2"]["show lldp neighbors"] = ("Local Interface    Parent Interface    Chassis Id          Port info          System Name\n"
                                              "ge-0/0/2           ae1.0               00:11:22:33:44:55   Gi1/0/4            S1\n"
                                              "ge-0/0/1           ae1.0               00:11:22:33:44:55   Gi1/0/3            S1\n")
    for ifc, rp in (("ge-0/0/1", "Gi1/0/3"), ("ge-0/0/2", "Gi1/0/4")):
        net["10.0.7.2"][f"show lldp neighbors interface {ifc}"] = detail(ifc, "00:11:22:33:44:55", rp, rp, "S1", "Cisco IOS Software, Catalyst", "Bridge Router", "10.0.1.1")

    class F(Fake):
        def send_command(self, cmd, **k): return net[self.ip].get(cmd, "")
    ctx = _chain_ctx(lambda ip, c, d, tmo: F(ip))
    root = {"management_ip": "10.0.1.1", "vendor": "cisco"}
    with contextlib.redirect_stderr(io.StringIO()):
        app.explore_switch(root, ctx, 0, is_root=True)
    app.strip_private(root)
    n = [x for x in root["neighbors"] if x["neighbor_device"].get("hostname") == "S2"][0]
    assert n["all_interfaces"] == ["Gi1/0/3", "Gi1/0/4"], n["all_interfaces"]
    d = n["neighbor_device"]
    assert d["all_port_ids"] == ["ge-0/0/1", "ge-0/0/2"], d.get("all_port_ids")     # alineado con las interfaces del padre
    assert d["port_id"] == "ge-0/0/1"
    assert not any(k.startswith("_") for k in d)


test_etherchannel_uplink_lists_physical_ports_in_both_ends()
print("ETHERCHANNEL JUNIPER OK")
