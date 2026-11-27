"""Driver FS (FS.COM, Comware 7: TSN3220, S-series). CLI tipo Comware: 'display ...', prompt '<host>'."""
import re
import sys

from .base import (poe_result, Driver, classify_lldp, classify_sfp, cached_command, g, guess_vendor, is_excluded_lldp, model_from_description,
                   prefix_norm)

_INTF_PREFIXES = [
    ("hundredgige", "hge"), ("twenty-fivegige", "twe"), ("fortygige", "fge"), ("ten-gigabitethernet", "xge"),
    ("gigabitethernet", "ge"), ("bridge-aggregation", "bagg"), ("route-aggregation", "ragg"),
]


def hostname_from_prompt(prompt):
    """'<SW-A1.lab>' o '[SW1]' -> 'SW-A1.lab'."""
    return re.sub(r"^[<\[]|[>\]]$", "", (prompt or "").strip()) or None


def parse_display_version(raw):
    """
    FS Comware Software, Version 7.1.070, Release 6618P08
    FS TSN3220-10S-U uptime is 2 weeks, 5 days, ...
    ...
    BOARD TYPE:         TSN3220-10S-U
    -> model TSN3220-10S-U, software_version '7.1.070, Release 6618P08'
    """
    raw = raw or ""
    version = g(r"Comware Software,\s*Version\s*(\S+?),\s*Release\s*(\S+)", raw)
    m = re.search(r"Comware Software,\s*Version\s*([\w.]+),\s*Release\s*(\w+)", raw)
    model = (g(r"^\s*BOARD TYPE\s*:\s*(\S+)", raw, re.M)
             or g(r"^\s*(?:FS\s+)?(\S+)\s+uptime is", raw, re.M))
    return {"model": model, "software_version": f"{m.group(1)}, Release {m.group(2)}" if m else None}


def parse_manuinfo(raw):
    """'display device manuinfo' -> serial (DEVICE_SERIAL_NUMBER del primer slot) y nombre del dispositivo."""
    return {"serial_number": g(r"^\s*DEVICE_SERIAL_NUMBER\s*:\s*(\S+)", raw, re.M),
            "model": g(r"^\s*DEVICE_NAME\s*:\s*(\S+)", raw, re.M)}


def _port_name(port_id, description):
    if port_id and port_id.isdigit() and description and description not in ("-", "--"):
        return description
    return port_id or "Unknown"


def parse_lldp_verbose(raw):
    """
    'display lldp neighbor-information verbose' (Comware 7):
        LLDP neighbor-information of port 1[GigabitEthernet1/0/1]:
        LLDP agent nearest-bridge:
          LLDP neighbor index : 1
          Chassis ID          : 0012-3456-789a
          Port ID             : GigabitEthernet1/0/2
          Port description    : ...
          System name         : SW2
          System description  : ...
          System capabilities supported : Bridge,Router
          System capabilities enabled   : Bridge
          Management address  : 10.0.0.2
    """
    out = []
    parts = re.split(r"^LLDP neighbor-information of port \d+\s*\[([^\]]+)\]\s*:?\s*$", raw or "", flags=re.M | re.I)
    for i in range(1, len(parts), 2):
        local, body = parts[i], parts[i + 1]
        for blk in re.split(r"(?=^\s*(?:LLDP )?[Nn]eighbor index\s*:)", body, flags=re.M):
            name = g(r"^\s*System name\s*:\s*(.+)$", blk, re.M)
            if not name:
                continue
            m = re.search(r"System description\s*:(.*?)(?=^\s*[A-Z][A-Za-z ()/&-]*\s*:|\Z)", blk, re.S | re.M)
            desc = " ".join(m.group(1).split()) if m else ""
            caps = (g(r"^\s*System capabilities enabled\s*:\s*(.+)$", blk, re.M)
                    or g(r"^\s*System capabilities supported\s*:\s*(.+)$", blk, re.M))
            if is_excluded_lldp(name, desc, caps):
                continue
            model = g(r"^\s*Model name\s*:\s*(.+)$", blk, re.M) or g(r"\b(TSN\d{4}[\w-]*)", desc) or model_from_description(desc)
            out.append({
                "interface": local,
                "protocol": "lldp",
                "neighbor_device": {
                    "device_id": name,
                    "management_ip": g(r"^\s*Management address\s*:\s*(\d{1,3}(?:\.\d{1,3}){3})", blk, re.M),
                    "platform": model or desc[:80] or "Unknown",
                    "model": model,
                    "port_id": _port_name(g(r"^\s*Port ID\s*:\s*(.+)$", blk, re.M),
                                          g(r"^\s*Port description\s*:\s*(.+)$", blk, re.M)),
                    "device_type": classify_lldp(caps, desc),
                    "vendor": guess_vendor(desc),
                },
            })
    return out


def parse_transceiver_all(raw):
    """
    'display transceiver interface' (Comware 7): bloques '<puerto> transceiver information:' con
    'Transceiver Type', 'Ordering Name' / 'Vendor Part Number'. -> {puerto: {"type", "model"}}
    """
    out = {}
    parts = re.split(r"(?m)^\s*(\S+)\s+transceiver information\s*:", raw or "", flags=re.I)
    for name, body in zip(parts[1::2], parts[2::2]):
        ttype = g(r"^[ \t]*Transceiver Type[ \t]*:[ \t]*(\S+)", body, re.M | re.I)
        model = (g(r"^[ \t]*Ordering Name[ \t]*:[ \t]*(\S+)", body, re.M | re.I)
                 or g(r"^[ \t]*Vendor Part Number[ \t]*:[ \t]*(\S+)", body, re.M | re.I))
        if ttype or model:
            out[name] = {"type": classify_sfp(ttype, model) or "otro", "model": model or ttype}
    return out


def parse_interface_brief(raw):
    """'display interface brief': 'GE1/0/1  UP  1G(a)  F(a)  A  1' -> [(nombre, up)] (físicos y BAGG)."""
    out = []
    for line in (raw or "").splitlines():
        m = re.match(r"^((?:GE|XGE|FGE|HGE|TWE|BAGG)\d\S*)\s+(UP|DOWN|ADM|Stby|\*?DOWN)\b", line.strip(), re.I)
        if m:
            out.append((m.group(1), m.group(2).upper() == "UP"))
    return out


def parse_poe_interface(raw):
    used = remaining = 0.0
    hits = re.findall(r"Used:\s*([\d.]+)\s*\(W\)\s*;\s*Remaining:\s*([\d.]+)\s*\(W\)", raw or "", re.I)
    for u, r in hits:
        used += float(u); remaining += float(r)
    return poe_result(used, remaining) if hits else None


def parse_poe_interface_power(raw, norm):
    """'Interface Current Peak Max PD Description' en W: filas 'GE1/0/1  15.0  15.3  30.0' -> {puerto: Current}."""
    out = {}
    for m in re.finditer(r"^\s*(\S+\d+/\d+/\d+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)", raw or "", re.M):
        out[norm(m.group(1))] = float(m.group(2))
    return out


class FSDriver(Driver):
    name = "fs"
    netmiko_type = "hp_comware"

    def norm_intf(self, name):
        return prefix_norm(name, _INTF_PREFIXES)

    def get_device_info(self, conn):
        ver = conn.send_command("display version", read_timeout=30)
        raw, info = {"display version": ver}, parse_display_version(ver)
        info["hostname"] = hostname_from_prompt(conn.find_prompt())
        raw["display device manuinfo"] = conn.send_command("display device manuinfo", read_timeout=30)
        manu = parse_manuinfo(raw["display device manuinfo"])
        info["serial_number"] = manu["serial_number"]
        info["model"] = info["model"] or manu["model"]
        return info, raw

    def get_neighbors(self, conn):
        return parse_lldp_verbose(conn.send_command("display lldp neighbor-information verbose", read_timeout=60))

    def get_poe(self, conn, raw=None):
        """Comware: 'display poe interface' termina con '--- On State Ports: N; Used: X(W); Remaining: Y(W) ---' (uno por chasis/miembro)."""
        out = conn.send_command("display poe interface", read_timeout=30)
        if raw is not None:
            raw["display poe interface"] = out
        return parse_poe_interface(out)

    def get_poe_ports(self, conn, ports, raw=None):
        out = conn.send_command("display poe interface power", read_timeout=30)
        if raw is not None:
            raw["display poe interface power"] = out
        return parse_poe_interface_power(out, self.norm_intf)

    def get_port_sfp(self, conn, port, raw=None):
        self.last_sfp_debug = getattr(self, "last_sfp_debug", [])
        out = cached_command(conn, "display transceiver interface", 60)
        if not any(c == "display transceiver interface" for c, _ in self.last_sfp_debug):
            self.last_sfp_debug.append(("display transceiver interface", out))
        bulk = parse_transceiver_all(out)
        want = self.norm_intf(port)
        if bulk:
            return next((v for k, v in bulk.items() if self.norm_intf(k) == want), None)
        if re.search(r"(?m)^\s*(%|\^|Error|Unrecognized)", out or "") or "Unrecognized" in (out or ""):
            print(f"[WARN] FS: 'display transceiver interface' no entregó datos en {port}; ejecuta con --debug "
                  "y revisa debug_sfp_<ip>.txt", file=sys.stderr)
        return None

    def list_interfaces(self, conn):
        return parse_interface_brief(conn.send_command("display interface brief", read_timeout=60))
