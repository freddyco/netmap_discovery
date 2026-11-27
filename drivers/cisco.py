"""Driver Cisco (IOS / IOS-XE): CDP + LLDP."""
import re

from .base import (poe_result, Driver, classify_lldp, classify_sfp, cached_command, g, guess_vendor, is_excluded_lldp, model_from_description,
                   prefix_norm, short_name)

AP_PLATFORM_KEYWORDS = ["AIR-CAP", "AIR-AP", "AP-", "C91"]
# C9200/C9300/C9400/C9500/C9600 y los Catalyst clásicos (WS-C...)
SWITCH_PLATFORM_RE = re.compile(r"WS-C|C9[2-6]\d{2}", re.IGNORECASE)
EXCLUDED_PLATFORMS_PREFIXES = ["T21", "T27", "T31", "T23", "UC902G", "X30", "X3SG", "X4U", "ShareLink"]

_INTF_PREFIXES = [
    ("twentyfivegige", "twe"), ("tengigabitethernet", "te"), ("fortygigabitethernet", "fo"),
    ("gigabitethernet", "gi"), ("fastethernet", "fa"), ("port-channel", "po"),
]


# Se descarta si la plataforma CONTIENE alguno de estos textos (no importa en qué posición: "Yealink SIP-T58W", "SIP-T58W")
EXCLUDED_PLATFORMS_CONTAINS = ["SIP-T", "YEALINK"]


def is_excluded(platform):
    p = (platform or "").strip().upper()
    return (any(p.startswith(x.upper()) for x in EXCLUDED_PLATFORMS_PREFIXES)
            or any(x in p for x in EXCLUDED_PLATFORMS_CONTAINS))


def classify_cdp(platform, capabilities):
    plat = (platform or "").upper()
    if any(k in plat for k in AP_PLATFORM_KEYWORDS):
        return "ap"
    if SWITCH_PLATFORM_RE.search(plat):
        return "switch"
    caps = (capabilities or "").lower()  # respaldo: lo que anuncia el propio CDP
    if "trans-bridge" in caps:
        return "ap"
    if "switch" in caps:
        return "switch"
    return "unknown"


def parse_cdp_detail(raw):
    neighbors = []
    for part in re.split(r"\n(?=Device ID:)", raw or ""):
        did = g(r"Device ID:\s*(.+)", part)
        if not did:
            continue
        plat = g(r"Platform:\s*([^,\n]+)", part) or "Unknown"
        if is_excluded(plat):
            continue
        caps = g(r"Capabilities:\s*(.+)", part)
        port = (g(r"Port ID \(outgoing port\):\s*(.+)", part) or g(r"Port ID:\s*(.+)", part) or "Unknown")
        neighbors.append({
            "interface": g(r"Interface:\s*([^\s,]+)", part) or "Unknown",
            "protocol": "cdp",
            "neighbor_device": {
                "device_id": did,
                "management_ip": g(r"IP(?:v4)? [Aa]ddress:\s*([\d.]+)", part),
                "platform": plat,
                "model": re.sub(r"^cisco\s+", "", plat, flags=re.I) if plat != "Unknown" else None,
                "port_id": port,
                "device_type": classify_cdp(plat, caps),
                "vendor": "cisco",
            },
        })
    return neighbors


def _port_name(port_id, description):
    """Junos anuncia el Port ID como número (ifIndex) y el nombre real en la descripción del puerto."""
    if port_id and port_id.isdigit() and description and description not in ("-", "--"):
        return description
    return port_id or "Unknown"


def parse_lldp_table(raw):
    """'show lldp neighbors' (tabla): [{dev, intf, port}]. Soporta el Device ID largo que envuelve a la línea siguiente."""
    rows, pending = [], None
    for line in (raw or "").splitlines():
        t = line.split()
        if not t or line.startswith(("Capability codes", "Device ID", "Total entries")) or t[0].startswith(("(", "-")):
            pending = None if not t else pending
            continue
        if len(t) >= 4 and t[2].isdigit():
            rows.append({"dev": t[0], "intf": t[1], "port": t[-1]})
            pending = None
        elif len(t) == 1 and not line[0].isspace():
            pending = t[0]                      # Device ID largo: el resto de la fila va en la línea siguiente
        elif pending and line[0].isspace() and len(t) >= 3 and t[1].isdigit():
            rows.append({"dev": pending, "intf": t[0], "port": t[-1]})
            pending = None
    return rows


def parse_lldp_detail(raw, table=None):
    """'show lldp neighbors detail' de IOS / IOS-XE (necesita 'lldp run' en el switch).
    IOS antiguos no imprimen 'Local Intf' en el detalle: el puerto local se toma de 'show lldp neighbors' (table)
    cruzando por Port id (y por nombre cuando hay varios iguales)."""
    out, used = [], set()
    for blk in re.split(r"\n-{10,}\s*\n", "\n" + (raw or "")):
        intf = g(r"Local Intf:\s*(\S+)", blk)
        if not intf and table:
            pid = (g(r"Port id:\s*(.+)", blk) or "").strip().lower()
            ids = {(g(r"System Name:\s*(.+)", blk) or "").strip().lower(), (g(r"Chassis id:\s*(.+)", blk) or "").strip().lower()}
            cands = [(i, r) for i, r in enumerate(table) if i not in used and r["port"].lower() == pid]
            if len(cands) > 1:
                cands = [c for c in cands if c[1]["dev"].lower() in ids] or cands
            if cands:
                used.add(cands[0][0])
                intf = cands[0][1]["intf"]
        name = g(r"System Name:\s*(.+)", blk)
        if not intf or not name or name.lower().startswith("not advertised"):
            continue
        desc = " ".join((g(r"System Description:\s*(.*?)(?=\n(?:Time remaining|System Capabilities)\b)", blk, re.S) or "").split())
        caps = g(r"Enabled Capabilities:\s*(.+)", blk) or g(r"System Capabilities:\s*(.+)", blk)
        if is_excluded_lldp(name, desc, caps):
            continue
        model = model_from_description(desc)
        out.append({
            "interface": intf,
            "protocol": "lldp",
            "neighbor_device": {
                "device_id": name,
                "management_ip": g(r"Management Addresses:\s*\n?\s*IP(?:v4)?:\s*([\d.]+)", blk) or g(r"\bIP:\s*([\d.]+)", blk),
                "platform": model or desc[:80] or "Unknown",
                "model": model,  # solo si aparece en la descripción
                "port_id": _port_name(g(r"Port id:\s*(.+)", blk), g(r"Port Description:\s*(.+)", blk)),
                "device_type": classify_lldp(caps, desc),
                "vendor": guess_vendor(desc),
            },
        })
    return out


def parse_show_version(raw):
    """IOS clásico (15.x) e IOS-XE (3850, 9200, 9300...)."""
    f = re.IGNORECASE | re.MULTILINE
    return {
        "hostname": g(r"^(\S+)\s+uptime is", raw, re.MULTILINE),
        "model": g(r"^\s*Model number\s*:\s*(\S+)", raw, f) or g(r"[Cc]isco\s+(\S+)\s+\(", raw),
        "serial_number": (g(r"^\s*System serial number\s*:\s*(\S+)", raw, f)
                          or g(r"Processor board ID\s+(\S+)", raw, re.IGNORECASE)
                          or g(r"^\s*Motherboard serial number\s*:\s*(\S+)", raw, f)),
        "software_version": g(r"Version\s+([\w.()]+)", raw),
    }


def parse_ap_version(raw):
    """'show version' de un AP Cisco (AP OS: 'Product/Model Number' y 'Top Assembly Serial Number';
    Aironet IOS: 'cisco AIR-AP... (PowerPC)' y 'Processor board ID')."""
    f = re.IGNORECASE | re.MULTILINE
    return {
        "serial_number": (g(r"^\s*Top Assembly Serial Number\s*:\s*(\S+)", raw, f)
                          or g(r"^\s*System serial number\s*:\s*(\S+)", raw, f)
                          or g(r"Processor board ID\s+(\S+)", raw, re.IGNORECASE)),
        "model": (g(r"^\s*Product/Model Number\s*:\s*(\S+)", raw, f)
                  or g(r"^\s*Model number\s*:\s*(\S+)", raw, f)
                  or g(r"[Cc]isco\s+(\S+)\s+\(", raw)),
    }


def parse_inventory_transceivers(raw):
    """
    Transceptores de 'show inventory' (su NAME es el de la interfaz):
        NAME: "GigabitEthernet1/1/1", DESCR: "1000BaseSX SFP"
        PID: GLC-SX-MMD        , VID: V01  , SN: FNS123
    -> {nombre_interfaz: {"type": "SX", "model": "GLC-SX-MMD"}}
    """
    out = {}
    for m in re.finditer(r'NAME:\s*"([^"]+)",\s*DESCR:\s*"([^"]*)"\s*\n\s*PID:\s*([^\s,]*)', raw or ""):
        name, descr, pid = m.groups()
        if re.match(r"(?i)^(?:twe|te|fo|hu|gi|fa|eth)\w*[\d/]+$", name.replace(" ", "")):
            out[name] = {"type": classify_sfp(pid, descr) or "otro", "model": pid or descr}
    return out


def parse_show_inventory(raw):
    """Respaldo: PID y SN del primer elemento (chasis / stack) de 'show inventory'."""
    for block in re.split(r"\n\s*\n", raw or ""):
        sn = g(r"\bSN:\s*([A-Za-z0-9]+)", block)
        if sn:
            return {"serial_number": sn, "model": g(r"\bPID:\s*([^\s,]+)", block)}
    return {"serial_number": None, "model": None}


def parse_power_inline(raw):
    """Dos formatos de IOS/IOS-XE: 'Available:370.0(w)  Used:15.4(w)  Remaining:354.6(w)' (por switch) o la tabla
    'Module Available Used Remaining' con una fila por módulo/miembro. Suma todos los que aparezcan."""
    used = avail = remaining = 0.0
    found = False
    for m in re.finditer(r"Available:\s*([\d.]+)\s*\(w\)\s+Used:\s*([\d.]+)\s*\(w\)\s+Remaining:\s*([\d.]+)\s*\(w\)", raw or "", re.I):
        avail += float(m.group(1)); used += float(m.group(2)); remaining += float(m.group(3)); found = True
    if not found:
        for m in re.finditer(r"^\s*\d+\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s*$", raw or "", re.M):
            avail += float(m.group(1)); used += float(m.group(2)); remaining += float(m.group(3)); found = True
    return poe_result(used, remaining, avail) if found else None


def parse_power_inline_ports(raw, norm):
    """Filas 'Gi1/0/1  auto  on  15.4  AIR-AP... 4  30.0' (Interface Admin Oper Power(Watts) Device Class Max) -> {puerto: W}."""
    out = {}
    for m in re.finditer(r"^(\S+)\s+(?:auto|static|never|off)\s+\S+(?:[ -]\S+)?\s+([\d.]+)\s", raw or "", re.M | re.I):
        out[norm(m.group(1))] = float(m.group(2))
    return out


class CiscoDriver(Driver):
    name = "cisco"
    netmiko_type = "cisco_ios"
    uses_enable = True   # si la credencial trae enable secret, se entra a modo privilegiado

    def norm_intf(self, name):
        return prefix_norm(name, _INTF_PREFIXES)

    def get_device_info(self, conn):
        ver = conn.send_command("show version", read_timeout=30)
        raw, info = {"show version": ver}, parse_show_version(ver)
        if not info["serial_number"]:
            raw["show inventory"] = conn.send_command("show inventory", read_timeout=30)
            inv = parse_show_inventory(raw["show inventory"])
            info["serial_number"] = inv["serial_number"]
            info["model"] = info["model"] or inv["model"]
        return info, raw

    def _same_device(self, c, l):
        """¿La entrada CDP 'c' y la LLDP 'l' son el mismo equipo? Mismo puerto local y, además, mismo nombre,
        misma IP o (si el LLDP no es de otro vendor) mismo puerto remoto."""
        if self.norm_intf(c["interface"]) != self.norm_intf(l["interface"]):
            return False
        a, b = c["neighbor_device"], l["neighbor_device"]
        if short_name(a["device_id"]) == short_name(b["device_id"]):
            return True
        if a.get("management_ip") and a["management_ip"] == b.get("management_ip"):
            return True
        port_a, port_b = self.norm_intf(a.get("port_id", "")), self.norm_intf(b.get("port_id", ""))
        return (b.get("vendor") in (None, "cisco")             # un vecino Juniper/Huawei en LLDP no es el Cisco que reenvía CDP
                and port_a not in ("", "unknown") and port_a == port_b)

    def get_neighbors(self, conn):
        cdp_raw = conn.send_command("show cdp neighbors detail", read_timeout=30)
        cdp = parse_cdp_detail(cdp_raw)
        self.last_lldp_enabled, lldp_raw, table_raw = True, "", ""
        try:  # LLDP es opcional: puede estar apagado o no existir en IOS viejos
            lldp_raw = conn.send_command("show lldp neighbors detail", read_timeout=30)
            if re.search(r"not enabled|invalid input|incomplete command", lldp_raw or "", re.I):
                self.last_lldp_enabled = False      # sin 'lldp run' los vecinos Juniper/Huawei son invisibles
            if re.search(r"Chassis id:", lldp_raw or "") and not re.search(r"Local Intf:", lldp_raw or ""):
                table_raw = conn.send_command("show lldp neighbors", read_timeout=30)     # IOS antiguo: el detalle no trae el puerto local
            lldp = parse_lldp_detail(lldp_raw, parse_lldp_table(table_raw))
        except Exception:
            lldp, self.last_lldp_enabled = [], False
        self.last_raw = {"show cdp neighbors detail": cdp_raw, "show lldp neighbors detail": lldp_raw, **({"show lldp neighbors": table_raw} if table_raw else {})}
        self.last_unmatched, matched_lldp = [], set()
        for n in cdp:
            n["discovered_by"] = ["cdp"]
            twin = next((l for l in lldp if self._same_device(n, l)), None)
            if twin:
                n["discovered_by"].append("lldp")      # el mismo equipo, en el mismo puerto, visto también por LLDP
                matched_lldp.add(id(twin))
            elif n["neighbor_device"]["device_type"] in ("switch", "ap"):
                same_port = [l for l in lldp if self.norm_intf(l["interface"]) == self.norm_intf(n["interface"])]
                self.last_unmatched.append((n, same_port, len(lldp)))
        seen = {short_name(n["neighbor_device"]["device_id"]) for n in cdp}
        extra = [n for n in lldp if id(n) not in matched_lldp and short_name(n["neighbor_device"]["device_id"]) not in seen]
        for n in extra:
            n["discovered_by"] = ["lldp"]
        return cdp + extra            # de LLDP solo lo que CDP no vio (p. ej. switches Huawei/Juniper)

    def list_interfaces(self, conn):
        raw = conn.send_command("show ip interface brief", read_timeout=20)
        out = []
        for line in raw.splitlines():
            m = re.match(r"^(\S+)\s+(?:\d{1,3}(?:\.\d{1,3}){3}|unassigned)\s", line)
            if m and not m.group(1).lower().startswith(("vlan", "loopback", "tunnel")):
                out.append((m.group(1), bool(re.search(r"\bup\s+up\s*$", line))))
        return out

    def get_poe(self, conn, raw=None):
        """'show power inline' -> consumo y potencia libre (suma de los miembros del stack)."""
        out = cached_command(conn, "show power inline")      # el mismo comando sirve luego para el consumo por puerto: se ejecuta una vez
        if raw is not None:
            raw["show power inline"] = out
        return parse_power_inline(out)

    def get_poe_ports(self, conn, ports, raw=None):
        out = cached_command(conn, "show power inline")
        if raw is not None:
            raw["show power inline"] = out
        return parse_power_inline_ports(out, self.norm_intf)

    def get_port_sfp(self, conn, port, raw=None):
        inv = parse_inventory_transceivers(cached_command(conn, "show inventory"))
        want = self.norm_intf(port)
        return next((v for k, v in inv.items() if self.norm_intf(k) == want), None)

    def get_ap_info(self, conn, known_model=None):
        ver = conn.send_command("show version", read_timeout=20)
        info = parse_ap_version(ver)
        info["raw"] = {"show version": ver}
        return info
