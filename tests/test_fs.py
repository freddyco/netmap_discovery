"""Pruebas offline del driver FS (Comware 7)."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from drivers import DRIVERS, get_driver
from drivers.fs import (FSDriver, parse_display_version, parse_manuinfo, parse_lldp_verbose, parse_transceiver_all,
                        parse_interface_brief, hostname_from_prompt)

VER = """FS Comware Software, Version 7.1.070, Release 6618P08
Copyright (c) 2009-2024 FS.COM Inc. All Rights Reserved.
FS TSN3220-10S-U uptime is 2 weeks, 5 days, 3 hours, 37 minutes
Slot 1:
TSN3220-10S-U with 1 Processor
BOARD TYPE:         TSN3220-10S-U
[SubSlot 0] 8GE+2SFP Plus
<SW-A1.lab>"""
MANU = """ Slot 1 CPU 0:
DEVICE_NAME          : TSN3220-10S-U
DEVICE_SERIAL_NUMBER : 219801A6CS0000Q00001
MAC_ADDRESS          : 649D-9955-1116
VENDOR_NAME          : FS
PRODUCT_ID           : LS-TSN3220-10S-U-FS
Power 1:
The operation is not supported on the specified power.
<SW-A1.lab>"""
v = parse_display_version(VER)
assert v == {"model": "TSN3220-10S-U", "software_version": "7.1.070, Release 6618P08"}, v
assert parse_manuinfo(MANU) == {"serial_number": "219801A6CS0000Q00001", "model": "TSN3220-10S-U"}
assert hostname_from_prompt("<SW-A1.lab>") == "SW-A1.lab"

class C:
    def __init__(self, m): self.m = m
    def find_prompt(self): return "<SW-A1.lab>"
    def send_command(self, cmd, **kw): return self.m.get(cmd, "")
info, raw = FSDriver().get_device_info(C({"display version": VER, "display device manuinfo": MANU}))
assert info == {"model": "TSN3220-10S-U", "software_version": "7.1.070, Release 6618P08",
                "hostname": "SW-A1.lab", "serial_number": "219801A6CS0000Q00001"}, info

LLDP = """LLDP neighbor-information of port 9[Ten-GigabitEthernet1/0/9]:
LLDP agent nearest-bridge:
  LLDP neighbor index : 1
  Chassis type        : MAC address
  Chassis ID          : 649d-9955-2222
  Port ID type        : Interface name
  Port ID             : Ten-GigabitEthernet1/0/10
  Port description    : uplink
  System name         : SW-A2.lab
  System description  : FS Comware Software, Version 7.1.070, Release 6618P08
                        FS TSN3220-10S-U
  System capabilities supported : Bridge,Router
  System capabilities enabled   : Bridge
  Management address type : IPv4
  Management address  : 10.203.1.2
"""
n = parse_lldp_verbose(LLDP)
assert len(n) == 1, n
d = n[0]["neighbor_device"]
assert n[0]["interface"] == "Ten-GigabitEthernet1/0/9"
assert (d["device_id"], d["management_ip"], d["model"], d["device_type"], d["vendor"], d["port_id"]) == \
       ("SW-A2.lab", "10.203.1.2", "TSN3220-10S-U", "switch", "fs", "Ten-GigabitEthernet1/0/10"), d

TR = """GigabitEthernet1/0/3 transceiver information:
  Transceiver Type              : 1000_BASE_T_SFP
  Ordering Name                 : SFP-GE-T
Ten-GigabitEthernet1/0/10 transceiver information:
  Transceiver Type              : 10G_BASE_LR_SFP
  Ordering Name                 : SFP-XG-LX-SM1310
"""
t = parse_transceiver_all(TR)
assert t["GigabitEthernet1/0/3"] == {"type": "TX", "model": "SFP-GE-T"} and t["Ten-GigabitEthernet1/0/10"]["type"] == "LR", t
drv = FSDriver()
c = C({"display transceiver interface": TR})
assert drv.get_port_sfp(c, "XGE1/0/10")["type"] == "LR" and drv.get_port_sfp(c, "GE1/0/3")["type"] == "TX"
assert drv.get_port_sfp(c, "GE1/0/1") is None
assert drv.norm_intf("Ten-GigabitEthernet1/0/10") == drv.norm_intf("XGE1/0/10")

assert parse_interface_brief("GE1/0/1  UP  1G(a)  F(a)  A  1\nXGE1/0/9  DOWN  auto  A  A  1\nBAGG1 UP 2G") == \
       [("GE1/0/1", True), ("XGE1/0/9", False), ("BAGG1", True)]
assert "fs" in DRIVERS and get_driver("fs").netmiko_type == "hp_comware"
REAL_AP = """LLDP neighbor-information of port 1[GigabitEthernet1/0/1]:
LLDP agent nearest-bridge:
 LLDP neighbor index : 1
 Chassis ID          : 7c39-8585-a750
 Port ID type        : Interface name
 Port ID             : MultiGE0/0/0
 Port description    : HUAWEI, AP Series, MultiGE0/0/0 Interface
 System name         : AP-LAB-01
 System description  :
   Huawei AP AirEngine6760R-51
   Huawei Versatile Routing Platform Software
   VRP (R) software, Version 5.170 (AirEngine6760R-51 V200R022C00SPC100)
   Copyright (C) 2011-2020 Huawei Technologies Co.,Ltd

 System capabilities supported : WlanAccessPoint
 System capabilities enabled   : WlanAccessPoint
 Management address type           : IPv4
 Management address                : 10.200.1.6
 Management address interface type : IfIndex
"""
ap = parse_lldp_verbose(REAL_AP)[0]["neighbor_device"]
assert (ap["model"], ap["vendor"], ap["device_type"], ap["management_ip"]) == ("AirEngine6760R-51", "huawei", "ap", "10.200.1.6"), ap
print("TODAS LAS PRUEBAS DE FS OK")

# --- AP Huawei: serial con 'display esn' ---
from drivers.huawei import HuaweiDriver as _HW, parse_display_esn
assert parse_display_esn(" ESN of device: 6R2480000002\n<AP-LAB-01>") == "6R2480000002"
class _AP:
    def send_command(self, cmd, **kw):
        return {"display esn": " ESN of device: 6R2480000002\n<AP-LAB-01>",
                "display version": "Huawei AP AirEngine6760R-51\nVRP (R) software, Version 5.170 (AirEngine6760R-51 V200R022C00SPC100)"}.get(cmd, "")
_i = _HW().get_ap_info(_AP())
assert (_i["serial_number"], _i["model"]) == ("6R2480000002", "AirEngine6760R-51"), _i
print("AP HUAWEI OK")

# --- AP Huawei nuevo (AirEngine6776-57T): 'display devm all' ---
from drivers.huawei import parse_devm_all
DEVM = """display devm all
{
  "physical-entitys": {
    "physical-entity": [
      {
        "class": "mpuModule",
        "position": "0",
        "serial-number": "215000000000GQ0000001",
        "name": "AirEngine6776-57T",
        "entity-description": "Wireless LAN Equipment,AirEngine6776-57T,AirEngine6776-57T(11be indoor,2+2+4 tri bands,smart antenna,USB,BLE),AirEngine6776-57T,RJ45*2,11be,tri bands",
        "alias": "NA",
        "software-version": "V600R023C10SPC200B751",
        "esn": "215000000000GQ0000001"
      }
    ]
  },
  "ports": {"port": [{"position": "GE0/0/0"}]}
}
<AP1>"""
d = parse_devm_all(DEVM)
assert d == {"serial_number": "215000000000GQ0000001", "model": "AirEngine6776-57T", "software_version": "V600R023C10SPC200B751"}, d
assert parse_devm_all(DEVM[:420])["serial_number"] == "215000000000GQ0000001"      # JSON cortado: respaldo con regex
class _AP2:
    def send_command(self, cmd, **kw):
        return DEVM if cmd == "display devm all" else "Error: Unrecognized command found at '^' position."
_i = _HW().get_ap_info(_AP2())
assert (_i["serial_number"], _i["model"]) == ("215000000000GQ0000001", "AirEngine6776-57T"), _i
from drivers.base import model_from_description
assert model_from_description("Huawei AP AirEngine6776-57T") == "AirEngine6776-57T"
print("AP HUAWEI DEVM OK")

# --- Optimización: el 2.º AP del mismo modelo no prueba comandos que ya se sabe que no sirven, ni ejecuta 'display version' ---
class _Rec:
    def __init__(self): self.cmds = []
    def send_command(self, cmd, **kw):
        self.cmds.append(cmd)
        return DEVM if cmd == "display devm all" else "Error: Unrecognized command found at '^' position."
_HW._ap_strategy.clear()
_a, _b = _Rec(), _Rec()
_HW().get_ap_info(_a, known_model="HUAWEI AirEngine6776-57T")
assert _a.cmds == ["display esn", "display device esn", "display devm all"], _a.cmds     # el primero aprende
_i = _HW().get_ap_info(_b, known_model="HUAWEI AirEngine6776-57T")
assert _b.cmds == ["display devm all"] and _i["serial_number"] == "215000000000GQ0000001", _b.cmds   # el segundo: 1 comando
print("AP HUAWEI OPTIMIZADO OK")

# --- Huawei 'display interface brief': cualquier puerto físico, sin virtuales ni subinterfaces ---
from drivers.huawei import parse_interface_brief as _pib
_brief = """Interface                   PHY     Protocol  InUti OutUti   inErrors  outErrors
Eth-Trunk1                  up      up        0.01%  0.01%          0         0
GE0/0/2                     *down   down         0%     0%          0         0
GE0/0/24(l)                 down    down         0%     0%          0         0
XGE0/0/1(10G)               up      up           0%     0%          0         0
10GE1/0/4                   up      up           0%     0%          0         0
MultiGE0/0/1                down    down         0%     0%          0         0
Vlanif1                     up      up           --     --          0         0
LoopBack0                   up      up(s)        --     --          0         0
GE0/0/1.100                 up      up           0%     0%          0         0
"""
assert _pib(_brief) == [("Eth-Trunk1", True), ("GE0/0/2", False), ("GE0/0/24", False), ("XGE0/0/1", True),
                        ("10GE1/0/4", True), ("MultiGE0/0/1", False)], _pib(_brief)
print("HUAWEI INTERFACE BRIEF OK")

# --- list_interfaces une 'brief' (incompleto en algunas versiones) con 'description' ---
class _Brf:
    OUT = {"display interface brief": "Interface PHY Protocol InUti OutUti inErrors outErrors\nGE0/0/1 up up 0% 0% 0 0\nXGE0/0/1 up up 0% 0% 0 0\n",
           "display interface description": "Interface PHY Protocol Description\nGE0/0/1 up up uplink\nGE0/0/2 down down \nGE0/0/10 down down \nXGE0/0/1 up up \nXGE0/0/2 *down down \nVlanif1 up up x\n"}
    def send_command(self, cmd, **kw): return self.OUT[cmd]
assert _HW().list_interfaces(_Brf()) == [("GE0/0/1", True), ("GE0/0/2", False), ("GE0/0/10", False), ("XGE0/0/1", True), ("XGE0/0/2", False)], _HW().list_interfaces(_Brf())
print("HUAWEI LISTA COMPLETA OK")
