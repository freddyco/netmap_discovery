"""Antenas P2P (NanoBeam): vendor ubiquiti, device_type antenna, sin SSH; lo que hay en su puerto cuelga de ellas."""
import contextlib
import io
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app  # noqa: E402
from credentials import Credential, CredentialManager  # noqa: E402
from test_discovery import cdp  # noqa: E402
from test_auth_rounds import SW_VER  # noqa: E402

NET = {"10.0.0.1": SW_VER.format(host="ROOT", model="C9200L-24P-4G", sn="SNROOT"),
       "10.0.0.16": SW_VER.format(host="FAR", model="WS-C2960X-24PS-L", sn="SNFAR")}
connected = []


from drivers.cisco import CiscoDriver  # noqa: E402
CiscoDriver.get_port_sfp = lambda self, conn, port, raw=None: {"type": "LX", "model": "GLC-LH-SMD"}   # el puerto hacia la antena usa SFP


def run(antennas):
    cdp_root = "".join(cdp(a, f"10.201.0.{150 + i}", "NanoBeam 5AC Gen2", "Trans-Bridge", "Gi0/1", "br0") for i, a in enumerate(antennas))
    cdp_root += cdp("FAR.dom", "10.0.0.16", "cisco WS-C2960X-24PS-L", "Switch IGMP", "Gi0/1", "Gi1/0/22")
    cmds = {"10.0.0.1": cdp_root}

    class Fake:
        def __init__(self, ip): self.ip = ip; connected.append(ip)
        def send_command(self, cmd, **k):
            if cmd == "show version": return NET[self.ip]
            if cmd == "show cdp neighbors detail": return cmds.get(self.ip, "")
            return ""
        def disconnect(self): pass

    del connected[:]
    mgr = CredentialManager([Credential("c", "u", "p")], connector=lambda ip, c, d, t: Fake(ip), detector=lambda *a: None)
    ctx = {"creds": mgr, "max_depth": 3, "ap_cache": {}, "vendor_cache": {}, "visited_ips": set(), "visited_names": set(),
           "uplinks": [], "debug": False, "include_unknown": False, "deferred": []}
    root = {"management_ip": "10.0.0.1", "vendor": "cisco"}
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        app.explore_switch(root, ctx, 0, is_root=True)
        app.drop_redundant_platform(root)
        app.strip_private(root)
        app.join_interfaces(root)
    return root, err.getvalue()


def test_one_antenna_hangs_the_switch_behind_it():
    root, err = run(["Ubq_Test.lab"])
    assert len(root["neighbors"]) == 1, [n["neighbor_device"]["device_id"] for n in root["neighbors"]]
    ant = root["neighbors"][0]["neighbor_device"]
    assert ant["device_type"] == "antenna" and ant["vendor"] == "ubiquiti" and ant["model"] == "NanoBeam 5AC Gen2" and "platform" not in ant, ant
    assert connected == ["10.0.0.1", "10.0.0.16"], connected          # al switch de atrás se entra; a la antena (10.201.0.150) NO
    assert root["neighbors"][0]["interface_sfp_type"] == "LX" and root["neighbors"][0]["interface_sfp_model"] == "GLC-LH-SMD", root["neighbors"][0]
    behind = ant["neighbors"][0]
    assert behind["interface"] is None and behind["interface_sfp_type"] is None, behind      # puerto de salida de la antena: no determinado
    far = ant["neighbors"][0]["neighbor_device"]
    assert far["port_id"] == "Gi1/0/22", far                                                   # puerto físico de entrada del switch de abajo se mantiene
    assert far["serial_number"] == "SNFAR" and far["device_type"] == "switch", far
    assert "antena P2P" in ant["neighbors_source"] and "AVISO" not in err and "AP 10.160" not in err, err
    print("ANTENA UNA OK")


def test_two_antennas_are_chained_before_the_switch():
    """Los dos extremos del enlace RF: padre -> antena -> antena -> switch (el orden entre antenas no importa)."""
    root, err = run(["Quito-MBA", "MBAP2-QUITO"])
    assert len(root["neighbors"]) == 1, [n["neighbor_device"]["device_id"] for n in root["neighbors"]]
    a1 = root["neighbors"][0]["neighbor_device"]
    assert a1["device_type"] == "antenna" and len(a1["neighbors"]) == 1, a1
    a2 = a1["neighbors"][0]["neighbor_device"]
    assert a2["device_type"] == "antenna" and a2["device_id"] != a1["device_id"] and a1["neighbors"][0]["interface"] is None, a2
    sw = a2["neighbors"][0]["neighbor_device"]
    assert sw["device_type"] == "switch" and sw["serial_number"] == "SNFAR" and "note" not in sw and a2["neighbors"][0]["interface"] is None, sw
    assert connected == ["10.0.0.1", "10.0.0.16"], connected      # ninguna antena se consulta por SSH
    print("ANTENAS ENCADENADAS OK")


if __name__ == "__main__":
    test_one_antenna_hangs_the_switch_behind_it()
    test_two_antennas_are_chained_before_the_switch()
