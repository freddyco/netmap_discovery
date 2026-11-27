import os, sys, io
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from unittest import mock
import app
from drivers.cisco import parse_power_inline
from drivers.huawei import parse_poe_information
from drivers.fs import parse_poe_interface
from drivers.juniper import parse_poe_controller

# Cisco formato nuevo (stack de 2) y tabla antigua
new = "Available:370.0(w)  Used:15.4(w)  Remaining:354.6(w)\nAvailable:370.0(w)  Used:100.0(w)  Remaining:270.0(w)\n"
assert parse_power_inline(new) == {"used_w": 115.4, "available_w": 624.6, "budget_w": 740.0}, parse_power_inline(new)
old = "Module   Available     Used     Remaining\n          (Watts)     (Watts)    (Watts)\n------   ---------   --------   ---------\n1           370.0      15.4       354.6\n"
assert parse_power_inline(old) == {"used_w": 15.4, "available_w": 354.6, "budget_w": 370.0}
assert parse_power_inline("% Invalid input") is None
# Huawei (mW)
hw = "Power Max Value(mW) : 370000\nPower Current Value(mW) : 45000\n"
assert parse_poe_information(hw) == {"used_w": 45.0, "available_w": 325.0, "budget_w": 370.0}
assert parse_poe_information("Error: unrecognized") is None
# Comware / FS
cw = "--- On State Ports: 3; Used: 25.5(W); Remaining: 344.5(W) ---"
assert parse_poe_interface(cw) == {"used_w": 25.5, "available_w": 344.5, "budget_w": 370.0}
assert parse_poe_interface("") is None
# Juniper
jn = "Controller  Maximum  Power  Guard  Management Status  Lldp\nindex       power    consumption  band\n0           740W     120W   0W    Class     AT_MODE  Enabled\n"
assert parse_poe_controller(jn) == {"used_w": 120.0, "available_w": 620.0, "budget_w": 740.0}
assert parse_poe_controller("") is None

# uplink obligatorio: Enter vacío / inválido -> vuelve a preguntar
ifs = [("Gi1/0/1", True), ("Gi1/0/2", False)]
with mock.patch("builtins.input", side_effect=["", "99", "zz", "Gi1/0/2"]):
    assert app.pick_uplinks(ifs) == ["Gi1/0/2"]
with mock.patch("builtins.input", side_effect=["", "1"]):
    assert app.pick_uplinks(ifs) == ["Gi1/0/1"]
with mock.patch("builtins.input", side_effect=EOFError):
    try:
        app.pick_uplinks(ifs); raise AssertionError("debía salir")
    except SystemExit:
        pass
print("POE Y UPLINK OBLIGATORIO OK")

# --- consumo por puerto (columna PoE de cada AP) ---
from drivers.cisco import parse_power_inline_ports
from drivers.huawei import parse_poe_power
from drivers.fs import parse_poe_interface_power
from drivers.juniper import parse_poe_interface_junos
from drivers import get_driver
cn = get_driver("cisco").norm_intf; hn = get_driver("huawei").norm_intf
ci = "Interface Admin  Oper       Power   Device              Class Max\n                                 (Watts)\n--------- ------ ---------- ------- ------------------- ----- ----\nGi1/0/1   auto   on         15.4    AIR-AP2802I-A-K9    4     30.0\nGi1/0/2   auto   off        0.0     n/a                 n/a   30.0\nGi1/0/3   auto   on         6.3     Ieee PD             2     30.0\n"
r = parse_power_inline_ports(ci, cn); assert r[cn("Gi1/0/1")] == 15.4 and r[cn("Gi1/0/2")] == 0.0 and r[cn("Gi1/0/3")] == 6.3, r
hw = "PortName      Class REFPW(mW) USMPW(mW) CURPW(mW) PKPW(mW) AVGPW(mW)\nGigabitEthernet1/0/1  4  30000  60000  12300  15000  12000\nGigabitEthernet1/0/2  0  0  60000  0  0  0\n"
r = parse_poe_power(hw, hn); assert r[hn("GE1/0/1")] == 12.3 and r[hn("GE1/0/2")] == 0.0, r
r = parse_poe_interface_power("Interface Current Peak Max PD Description\n          (W)  (W) (W)\nGE1/0/1  15.0  15.3  30.0\n", hn); assert r[hn("GE1/0/1")] == 15.0, r
jn = "Interface    Admin    Oper    Max-power  Priority  Power  Class\nge-0/0/1     Enabled  ON      15.4W      Low       7.2W   3\n"
assert list(parse_poe_interface_junos(jn, lambda x: x).values()) == [7.2]
print("POE POR PUERTO OK")

# --- extremo a extremo: un switch Huawei que NO es el raíz también trae PoE y consumo por AP ---
import test_discovery as td
td.NET["10.0.5.1"]["cmds"]["display poe information"] = "Slot 1 :\n  Power Max Value(mW)     : 370000\n  Power Current Value(mW) : 45000\n"
td.NET["10.0.5.1"]["cmds"]["display poe power slot 0"] = (
    "PortName  Class REFPW(mW) USMPW(mW) CURPW(mW) PKPW(mW) AVGPW(mW)\n"
    "GigabitEthernet0/0/10  4  30000  60000  12300  15000  12000\n"
    "GigabitEthernet0/0/13  0  0  60000  0  0  0\n")
ctx = td.new_ctx(max_depth=2, uplinks=["Te1/1/1"])
root = {"management_ip": "10.0.0.1", "vendor": "cisco"}
app.explore_switch(root, ctx, 0, is_root=True)
def find(nd, name):
    for x in nd.get("neighbors", []):
        d = x["neighbor_device"]
        if d.get("hostname") == name or d.get("device_id") == name:
            return x
        r = find(d, name)
        if r: return r
sw = find(root, "HW1")["neighbor_device"]
assert (sw["poe_budget_w"], sw["poe_used_w"], sw["poe_available_w"]) == (370.0, 45.0, 325.0), sw
aps = {x["neighbor_device"]["device_id"]: x.get("interface_poe_w") for x in sw["neighbors"] if x["neighbor_device"]["device_type"] == "ap"}
assert aps == {"AP-HW": "12.3", "AP-CISCO": "0"}, aps
print("POE EN SWITCHES HIJOS OK")

# --- menú de hilos ---
def _scripted(vals):
    it = iter(vals)
    return lambda prompt="": next(it)
assert app.pick_threads(_scripted([""])) == 8 and app.pick_threads(_scripted(["1"])) == 8 and app.pick_threads(_scripted(["2"])) == 16
assert app.pick_threads(_scripted(["9", "x", "2"])) == 16          # inválido: vuelve a preguntar
print("MENU HILOS OK")
