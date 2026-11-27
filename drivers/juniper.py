"""Driver Juniper Junos (EX2200 y otros EX/QFX): solo LLDP (Junos no usa CDP)."""
import re

from .base import poe_result, Driver, classify_lldp, classify_sfp, cached_command, g, guess_vendor, is_excluded_lldp, model_from_description


def _strip_unit(name):
    """ge-0/0/4.0 -> ge-0/0/4 (unidad lógica)."""
    return re.sub(r"\.\d+$", "", (name or "").strip())


def _port_name(port_id, description):
    """Junos anuncia el Port ID como número (ifIndex) y el nombre real en la descripción del puerto."""
    if port_id and port_id.isdigit() and description and description not in ("-", "--"):
        return description
    return port_id or "Unknown"


def parse_show_version(raw):
    """
    fpc0:
    Hostname: EX2200-LAB
    Model: ex2200-24t-4g
    JUNOS Base OS boot [12.3R12.4]          (Junos 15+ añade 'Junos: 15.1R7.9')
    """
    version = (g(r"^\s*Junos:\s*(\S+)", raw, re.M)
               or g(r"JUNOS Base OS boot\s*\[([^\]]+)\]", raw)
               or g(r"JUNOS [^\[\n]*\[([^\]]+)\]", raw))
    model = g(r"^\s*Model:\s*(\S+)", raw, re.M)
    return {"hostname": g(r"^\s*Hostname:\s*(\S+)", raw, re.M),
            "model": model.upper() if model else None, "software_version": version}


def parse_chassis_hardware(raw):
    """
    Item             Version  Part number  Serial number     Description
    Chassis                                CW0123456789      EX2200-24T-4G
    Routing Engine 0 REV 22   750-026468   CW0123456789      EX2200-24T-4G
    Las columnas se separan por 2+ espacios; serial = penúltima, descripción = última.
    """
    for prefix in ("Chassis", "Routing Engine 0", "FPC 0"):
        for line in (raw or "").splitlines():
            if line.startswith(prefix):
                parts = re.split(r"\s{2,}", line.strip())
                if len(parts) >= 3 and parts[-2] not in ("BUILTIN", "-"):
                    return {"serial_number": parts[-2], "model": parts[-1].upper()}
    return {"serial_number": None, "model": None}


def parse_lldp_table(raw):
    """Tabla de 'show lldp neighbors'; las columnas se cortan según la posición del encabezado."""
    lines = (raw or "").splitlines()
    for i, line in enumerate(lines):
        if "Local Interface" in line and "System Name" in line:
            cols = [line.index(t) for t in ("Local Interface", "Parent Interface", "Chassis Id", "Port info", "System Name")
                    if t in line]
            if len(cols) < 5:
                return []
            rows = []
            for row in lines[i + 1:]:
                if not row.strip():
                    continue
                cells = [row[a:b].strip() for a, b in zip(cols, cols[1:] + [None])]
                rows.append({"local": _strip_unit(cells[0]), "chassis_id": cells[2], "port": cells[3], "name": cells[4]})
            return rows
    return []


def parse_lldp_detail(raw):
    """'show lldp neighbors interface <if>': descripción, capacidades, IP de gestión y descripción del puerto."""
    caps = g(r"[Cc]apabilities.*?Enabled\s*:\s*(.+)", raw, re.S)
    return {
        "description": g(r"System [Dd]escription\s*:\s*(.+)", raw) or "",
        "capabilities": (caps or "").splitlines()[0].strip() if caps else None,
        # Junos 12.3 imprime 'Management Info' (Type: IPv4 / Address: x.x.x.x); otras versiones 'Management address'
        "management_ip": g(r"Management (?:address|Info).*?\bAddress\s*:\s*(\d{1,3}(?:\.\d{1,3}){3})", raw, re.S | re.I),
        "system_name": g(r"^\s*System name\s*:\s*(\S.*?)\s*$", raw, re.M),
        "med_model": g(r"^\s*MED Model name\s*:\s*(\S.*?)\s*$", raw, re.M),
        "port_id": g(r"^\s*Port ID\s*:\s*(.+)$", raw, re.M),
        "port_description": g(r"^\s*Port description\s*:\s*(.+)$", raw, re.M),
    }


def parse_xcvrs(raw):
    """
    Transceptores de 'show chassis hardware' (líneas 'Xcvr N' bajo su 'PIC' y su 'FPC'):
        FPC 0            REV 22   750-026468   CW0123456789      EX2200-24T-4G
          PIC 1          REV 22   BUILTIN      BUILTIN           4x GE SFP
            Xcvr 0       REV 01   740-011613   PCS1234           SFP-SX
    -> {"0/1/0": {"type": "SX", "model": "SFP-SX"}}   (clave fpc/pic/puerto)
    """
    out, fpc, pic = {}, None, None
    for line in (raw or "").splitlines():
        m = re.match(r"^\s*FPC (\d+)\b", line)
        if m:
            fpc, pic = m.group(1), None
            continue
        m = re.match(r"^\s*PIC (\d+)\b", line)
        if m:
            pic = m.group(1)
            continue
        m = re.match(r"^\s*Xcvr (\d+)\b(.*)$", line)
        if m and fpc is not None and pic is not None:
            parts = re.split(r"\s{2,}", m.group(2).strip())
            desc = parts[-1] if len(parts) > 1 else ""
            if desc:
                out[f"{fpc}/{pic}/{m.group(1)}"] = {"type": classify_sfp(desc) or "otro", "model": desc}
    return out


def parse_interfaces_terse(raw):
    """'show interfaces terse' -> [(nombre, up)] solo puertos físicos y ae (sin unidades lógicas)."""
    out = []
    for line in (raw or "").splitlines():
        m = re.match(r"^((?:ge|xe|et|fe)-\d+/\d+/\d+|ae\d+)\s+(\S+)\s+(\S+)", line)
        if m:
            out.append((m.group(1), m.group(2) == "up" and m.group(3) == "up"))
    return out


def parse_poe_controller(raw):
    """Filas '<índice>  <máximo>W  <consumo>W  ...' (EX con PoE). Sin filas = el equipo no tiene PoE."""
    rows = re.findall(r"^\s*\d+\s+([\d.]+)\s*W\s+([\d.]+)\s*W", raw or "", re.M)
    if not rows:
        return None
    mx, used = sum(float(a) for a, _ in rows), sum(float(b) for _, b in rows)
    return poe_result(used, mx - used, mx)


def parse_poe_interface_junos(raw, norm):
    """'Interface Admin Oper Max-power Priority Power Class': 'ge-0/0/1  Enabled  ON  15.4W  Low  7.2W  3' -> {puerto: Power}."""
    out = {}
    for m in re.finditer(r"^\s*(\S+)\s+(?:Enabled|Disabled)\s+\S+\s+[\d.]+\s*W\s+\S+\s+([\d.]+)\s*W", raw or "", re.M | re.I):
        out[norm(m.group(1))] = float(m.group(2))
    return out


class JuniperDriver(Driver):
    name = "juniper"
    own_view_uplink = True
    netmiko_type = "juniper_junos"

    def norm_intf(self, name):
        return _strip_unit(name).lower()

    def get_device_info(self, conn):
        ver = conn.send_command("show version", read_timeout=30)
        hw = conn.send_command("show chassis hardware", read_timeout=30)
        info, chassis = parse_show_version(ver), parse_chassis_hardware(hw)
        info["serial_number"] = chassis["serial_number"]
        info["model"] = chassis["model"] or info["model"]
        return info, {"show version": ver, "show chassis hardware": hw}

    def get_neighbors(self, conn):
        # En Junos 12.3 (EX2200) 'show lldp neighbors detail' no existe (llegó en 19.1): se consulta
        # la tabla y luego el detalle de cada interfaz con vecino.
        out = []
        for row in parse_lldp_table(conn.send_command("show lldp neighbors", read_timeout=60)):
            d = parse_lldp_detail(conn.send_command(f"show lldp neighbors interface {row['local']}", read_timeout=30))
            # El nombre del detalle ('System name') es fiable; la columna de la tabla puede venir cortada o con texto de más
            name = d.get("system_name") or (row["name"] if row["name"] not in ("", "-") else row["chassis_id"])
            desc, caps = d["description"], d["capabilities"]
            if is_excluded_lldp(name, desc, caps):
                continue
            model = d.get("med_model") or model_from_description(desc)     # LLDP-MED trae el modelo exacto
            out.append({
                "interface": row["local"],
                "protocol": "lldp",
                "neighbor_device": {
                    "device_id": name,
                    "management_ip": d["management_ip"],
                    "platform": model or desc[:80] or "Unknown",
                    "model": model,
                    "port_id": _port_name(d["port_id"] or row["port"], d["port_description"] or row["port"]),
                    "device_type": classify_lldp(caps, desc),
                    "vendor": guess_vendor(desc),
                },
            })
        return out

    def get_poe(self, conn, raw=None):
        """'show poe controller': por controlador 'Maximum power' y 'Power consumption' en W. Libre = máximo - consumo."""
        out = conn.send_command("show poe controller", read_timeout=30)
        if raw is not None:
            raw["show poe controller"] = out
        return parse_poe_controller(out)

    def get_poe_ports(self, conn, ports, raw=None):
        out = conn.send_command("show poe interface", read_timeout=30)
        if raw is not None:
            raw["show poe interface"] = out
        return parse_poe_interface_junos(out, self.norm_intf)

    def get_port_sfp(self, conn, port, raw=None):
        m = re.match(r"^(?:ge|xe|et|fe)-(\d+)/(\d+)/(\d+)", (port or "").strip().lower())
        if not m:
            return None
        hw = (raw or {}).get("show chassis hardware") or cached_command(conn, "show chassis hardware")
        return parse_xcvrs(hw).get("/".join(m.groups()))

    def list_interfaces(self, conn):
        return parse_interfaces_terse(conn.send_command("show interfaces terse", read_timeout=60))
