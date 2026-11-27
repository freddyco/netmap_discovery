"""Pruebas offline de detección del tipo de SFP (sin equipos reales)."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from drivers.base import classify_sfp
from drivers.cisco import parse_inventory_transceivers, CiscoDriver
from drivers.huawei import parse_transceiver, HuaweiDriver
from drivers.juniper import parse_xcvrs, JuniperDriver

for txt, exp in [("GLC-SX-MMD", "SX"), ("1000BaseSX SFP", "SX"), ("GLC-LH-SMD", "LX"), ("GLC-LX-SM-RGD", "LX"),
                 ("SFP-10G-LR", "LR"), ("SFP-10G-SR", "SR"), ("GLC-T", "TX"), ("GLC-TE", "TX"),
                 ("1000_BASE_SX_SFP", "SX"), ("10G_BASE_LR_SFP", "LR"), ("1000BASE-T SFP", "TX"),
                 ("SFP+-10G-SR", "SR"), ("SFP-SX", "SX"), ("SFP-GE-LX-SM1310", "LX"), ("", None), ("No transceiver", None)]:
    got = classify_sfp(txt)
    assert got == exp, (txt, got, exp)

INV = '''NAME: "Switch 1", DESCR: "Cisco Catalyst C9200L-24P-4G"
PID: C9200L-24P-4G     , VID: V01  , SN: JAE123

NAME: "GigabitEthernet1/1/1", DESCR: "1000BaseSX SFP"
PID: GLC-SX-MMD        , VID: V01  , SN: FNS123

NAME: "TenGigabitEthernet1/1/3", DESCR: "SFP-10GBase-LR"
PID: SFP-10G-LR        , VID: V02  , SN: ABC456
'''
inv = parse_inventory_transceivers(INV)
assert inv["GigabitEthernet1/1/1"] == {"type": "SX", "model": "GLC-SX-MMD"}, inv
assert inv["TenGigabitEthernet1/1/3"]["type"] == "LR", inv
assert len(inv) == 2

class C:                       # conexión falsa
    def __init__(self, out): self.out = out
    def send_command(self, cmd, **kw): return self.out

d = CiscoDriver()
assert d.get_port_sfp(C(INV), "Gi1/1/1")["type"] == "SX"
assert d.get_port_sfp(C(INV), "Te1/1/3")["type"] == "LR"
assert d.get_port_sfp(C(INV), "Gi1/0/5") is None          # puerto fijo

assert parse_transceiver("Transceiver Type  :1000_BASE_LX_SFP\nWaveLength(nm) :1310") == {"type": "LX", "model": "1000_BASE_LX_SFP"}
assert parse_transceiver("Error: The transceiver does not exist.") is None

HW = '''Hardware inventory information:
Item              Version Part number    Serial number     Description
FPC 0             REV 22  750-026468     CW0123456789      EX2200-24T-4G
  PIC 0           REV 22  BUILTIN        BUILTIN           24x 10/100/1000 Base-T
  PIC 1           REV 22  BUILTIN        BUILTIN           4x GE SFP
    Xcvr 0        REV 01  740-011613     PCS1234           SFP-SX
    Xcvr 2        REV 01  740-021308     ABC123            SFP-LX
'''
x = parse_xcvrs(HW)
assert x == {"0/1/0": {"type": "SX", "model": "SFP-SX"}, "0/1/2": {"type": "LX", "model": "SFP-LX"}}, x
j = JuniperDriver()
assert j.get_port_sfp(C(HW), "ge-0/1/2")["type"] == "LX"
assert j.get_port_sfp(C(HW), "ge-0/0/5") is None
assert j.get_port_sfp(C(HW), "ge-0/1/2.0")["type"] == "LX"
print("TODAS LAS PRUEBAS DE SFP OK")

# --- Huawei: equipo sin módulos (comando vacío) y comando con error ---
class HWE:
    def __init__(self, out): self.out, self.cmds = out, []
    def send_command(self, cmd, **kw):
        self.cmds.append(cmd); return self.out
e = HWE("")
assert HuaweiDriver().get_port_sfp(e, "GE1/0/23") is None and HuaweiDriver().get_port_sfp(e, "GE1/0/24") is None
assert e.cmds == ["display interface transceiver"], e.cmds          # sin comandos de respaldo equivocados
e2 = HWE("                  ^\nError: Unrecognized command found at '^' position.")
assert HuaweiDriver().get_port_sfp(e2, "GE1/0/23") is None and e2.cmds == ["display interface transceiver"]

# --- Huawei: 'display interface transceiver' (salida real del usuario) ---
from drivers.huawei import parse_transceiver_all
REAL = """
 10GE1/0/3 transceiver information:
-------------------------------------------------------------------
 Common information:
   Transceiver Type                      :1000BASE_T
   Connector Type                        :RJ45
   Vendor Part Number                    :SFP-GE-T
 Alarm information:

 10GE1/0/4 transceiver information:
-------------------------------------------------------------------
 Common information:
   Transceiver Type                      :1000BASE_LX10
   Connector Type                        :LC
   Vendor Part Number                    :SFP1G-LX-31
 Alarm information:
    Non-Huawei-certified transceiver
"""
a = parse_transceiver_all(REAL)
assert a == {"10GE1/0/3": {"type": "TX", "model": "SFP-GE-T"}, "10GE1/0/4": {"type": "LX", "model": "SFP1G-LX-31"}}, a
class HW3:
    def __init__(self): self.n = 0
    def send_command(self, cmd, **kw):
        self.n += 1
        assert cmd == "display interface transceiver", cmd
        return REAL
h3 = HW3()
d = HuaweiDriver()
assert d.get_port_sfp(h3, "10GE1/0/4")["type"] == "LX"
assert d.get_port_sfp(h3, "10GE1/0/3")["type"] == "TX"
assert d.get_port_sfp(h3, "10GE1/0/9") is None
print("HUAWEI BULK OK")

# --- Huawei: puertos GE y 10GE en la misma salida; un solo aviso por equipo ---
MIX = """ 10GE1/0/4 transceiver information:
 Common information:
   Transceiver Type                      :1000BASE_T
   Vendor Part Number                    :SFP-GB-GE-T
   Ordering Name                         :

 GigabitEthernet1/0/23 transceiver information:
 Common information:
   Transceiver Type                      :1000BASE_SX
   Vendor Part Number                    :SFP-GE-SX
<SW-D1.lab>"""
dm = HuaweiDriver()
cm = C(MIX)
assert dm.get_port_sfp(cm, "GE1/0/23")["type"] == "SX"
assert dm.get_port_sfp(cm, "10GE1/0/4")["type"] == "TX"
assert dm.get_port_sfp(cm, "GE1/0/24") is None
print("HUAWEI MIX OK")


def test_join_sfp_por_puerto():
    import app
    items = [{"type": "LX", "model": "SFP-10G-LR"}, None, {"type": "SX", "model": "GLC-SX-MMD"}]
    assert app._join_sfp(items, "type") == "LX, -, SX"
    assert app._join_sfp(items, "model") == "SFP-10G-LR, -, GLC-SX-MMD"
    assert app._join_sfp([None, None], "type") is None
    assert app._join_sfp(None, "type") is None
    print("join_sfp por puerto OK")


if __name__ == "__main__":
    test_join_sfp_por_puerto()
