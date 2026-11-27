"""Driver Huawei VRP (CloudEngine / S-series, p. ej. S5735-L24P4XE-A-V2): solo LLDP."""
import json
import re
import sys

from .base import (poe_result, Driver, classify_lldp, classify_sfp, cached_command, g, guess_vendor, is_excluded_lldp, model_from_description,
                   prefix_norm)

_INTF_PREFIXES = [
    ("100gigabitethernet", "100ge"), ("40gigabitethernet", "40ge"), ("25gigabitethernet", "25ge"),
    ("xgigabitethernet", "xge"), ("multigigabitethernet", "mge"), ("multige", "mge"),
    ("gigabitethernet", "ge"),
]


def hostname_from_prompt(prompt):
    """'<SW1>' o '[~SW1]' -> 'SW1'."""
    return re.sub(r"^[<\[][~*]*|[>\]]$", "", (prompt or "").strip()) or None


def parse_display_version(raw):
    """
    Dos formatos de 'display version':
      YunShan OS (S5735 V600):  "Version 1.22.1.1 (S5700 V600R022C10SPC500)"      -> "V600R022C10SPC500"
                                "HUAWEI CloudEngine S5735-L-V2 uptime is ..."
      VRP clásico (V200):       "VRP (R) software, Version 5.170 (S5735 V200R022C10)" -> "V200R022C10"
    """
    raw = raw or ""
    yunshan = re.search(r"^\s*Version\s+(\d[\w.]*)\s+\(([^)]+)\)", raw, re.M)          # línea sola, tras 'Huawei YunShan OS'
    first = re.search(r"VRP \(R\) software, Version\s+(\S+)\s+\((\S+)\s+(\S+)\)", raw, re.I)
    full = re.search(r"Software\s+Version\s*:\s*VRP \(R\) Software, Version\s+(\S+)\s+\(([^)]+)\)", raw, re.I)
    # solo el código de release (V600R022C10SPC500 / V200R022C10SPC500), sin el número de versión ni la familia
    sw = (yunshan.group(2).split()[-1] if yunshan
          else full.group(2).split()[-1] if full
          else first.group(3) if first else None)
    # modelo: 'HUAWEI [CloudEngine] <modelo> ... uptime is' (en YunShan el modelo exacto sale de 'display device board')
    model = (g(r"^\s*HUAWEI\s+(?:CloudEngine\s+)?(\S+)\s+.*?uptime is", raw, re.I | re.M)
             or g(r"^\s*Board\s+Type\s*:\s*(\S+)", raw, re.I | re.M)
             or (first.group(2) if first else None))  # último recurso: solo la familia (S5735)
    return {"model": model, "software_version": sw}


def parse_device_board(raw):
    """
    'display device board' (o 'display device'):
        CloudEngine S5735-L-V2's Device status:
        Slot  Card   Type                  Online   Power Register   Alarm   Primary
        1     -      S5735-L24P4XE-A-V2    Present  On    Registered Normal  Master
    -> {"model": "S5735-L24P4XE-A-V2", "slot": "1"}   (en stack, toma la fila Master)
    """
    rows = [(m.group(1), m.group(2), "master" in m.group(3).lower())
            for m in re.finditer(r"^\s*(\d+)\s+\S+\s+(\S+)\s+Present\b(.*)$", raw or "", re.M | re.I)]
    if rows:
        slot, model, _ = next((r for r in rows if r[2]), rows[0])
        return {"model": model, "slot": slot}
    # formato antiguo: la primera línea es "S5735-L24P4XE-A-V2's Device status:"
    return {"model": g(r"^\s*(\S+?)'s Device status", raw, re.M), "slot": None}


def parse_display_esn(raw, slot=None):
    """'ESN of slot 1: 4E2450000001'. En stack prefiere el slot indicado (Master); si no, el primero."""
    pairs = re.findall(r"ESN of slot\s*(\d+)\s*:\s*([A-Za-z0-9]+)", raw or "", re.I)
    for s_, esn in pairs:
        if slot is not None and s_ == str(slot):
            return esn
    if pairs:
        return pairs[0][1]
    return g(r"ESN of [^:\n]*:\s*([A-Za-z0-9]+)", raw)


def parse_devm_all(raw):
    """
    'display devm all' (APs nuevos, p. ej. AirEngine6776-57T): salida JSON con 'physical-entity' ->
    serial-number / esn, name, software-version. Si el JSON viene cortado o con ruido, se leen los campos con regex.
    -> {"serial_number", "model", "software_version"} (None en lo que falte)
    """
    raw = raw or ""
    ent = {}
    i, j = raw.find("{"), raw.rfind("}")
    if i != -1 and j > i:
        try:
            ents = json.loads(raw[i:j + 1]).get("physical-entitys", {}).get("physical-entity", [])
            ent = next((e for e in ents if e.get("class") == "mpuModule"), ents[0] if ents else {})
        except (ValueError, AttributeError):
            ent = {}
    pick = lambda key: ent.get(key) or g(rf'"{key}"\s*:\s*"([^"]+)"', raw)
    na = lambda v: None if (v or "").strip().upper() in ("", "NA", "N/A") else v
    return {"serial_number": na(pick("serial-number") or pick("esn")), "model": na(pick("name")),
            "software_version": na(pick("software-version"))}


def parse_manufacture_info(raw):
    """Respaldo 'display device manufacture-info':  Slot Sub Serial-number Manu-date."""
    return g(r"^\s*\d+\s+\S+\s+([A-Za-z0-9]{10,})(?:\s|$)", raw, re.M)


def _port_name(port_id, description):
    """Junos anuncia el Port ID como número (ifIndex) y el nombre real en la descripción del puerto."""
    if port_id and port_id.isdigit() and description and description not in ("-", "--"):
        return description
    return port_id or "Unknown"


def parse_lldp_neighbors(raw):
    """Salida de 'display lldp neighbor' (bloques '<intf> has N neighbor(s):')."""
    out = []
    parts = re.split(r"^(\S+) has \d+ neighbor\(s\):\s*$", raw or "", flags=re.M)
    for i in range(1, len(parts), 2):
        local, body = parts[i], parts[i + 1]
        for blk in re.split(r"(?=^\s*Neighbor index\s*:)", body, flags=re.M):
            name = g(r"^\s*System name\s*:\s*(.+)$", blk, re.M)
            if not name:
                continue
            m = re.search(r"System description\s*:(.*?)(?=^\s*[A-Z][A-Za-z ()/&-]*\s*:|\Z)", blk, re.S | re.M)
            desc = " ".join(m.group(1).split()) if m else ""
            caps = (g(r"^\s*System capabilities enabled\s*:\s*(.+)$", blk, re.M)
                    or g(r"^\s*System capabilities supported\s*:\s*(.+)$", blk, re.M))
            if is_excluded_lldp(name, desc, caps):  # teléfonos IP, etc. (ver EXCLUDED_LLDP_KEYWORDS)
                continue
            family = g(r"\((S\d{4}[\w-]*)\s+V\d+R\d+", desc)
            model = g(r"^\s*Model name\s*:\s*(.+)$", blk, re.M) or model_from_description(desc)
            model = None if (model or "").strip("- ") == "" else model   # '--' = no anunciado
            out.append({
                "interface": local,
                "protocol": "lldp",
                "neighbor_device": {
                    "device_id": name,
                    "management_ip": g(r"^\s*Management address\s*(?:value)?\s*:\s*([\d.]+)", blk, re.M),
                    "platform": model or family or desc[:80] or "Unknown",
                    "model": model,  # el modelo completo normalmente solo se obtiene entrando por SSH
                    "port_id": _port_name(g(r"^\s*Port ID\s*:\s*(.+)$", blk, re.M),
                                          g(r"^\s*Port description\s*:\s*(.+)$", blk, re.M)),
                    "device_type": classify_lldp(caps, desc),
                    "vendor": guess_vendor(desc),
                },
            })
    return out


def parse_transceiver(raw):
    """
    'display transceiver interface <puerto> verbose':
        Transceiver Type  :1000_BASE_SX_SFP   (o 10G_BASE_LR_SFP, 1000_BASE_T_SFP...)
        Vendor Part Number:SFP-GE-LX-SM1310   (respaldo)
    -> {"type": "SX", "model": "1000_BASE_SX_SFP"} o None si no hay transceptor (puerto fijo).
    """
    ttype = g(r"^\s*(?:Transceiver|Module|Optical Module)\s+Type\s*:\s*(\S+)", raw, re.M | re.I)
    part = g(r"^\s*Vendor\s+(?:Part\s+Number|PN)\s*:\s*(\S+)", raw, re.M | re.I)
    if not ttype and not part:
        return None
    return {"type": classify_sfp(ttype, part) or "otro", "model": ttype or part}


_HW_LONG = [("100GE", "100GE"), ("40GE", "40GE"), ("25GE", "25GE"), ("10GE", "10GE"), ("XGE", "XGigabitEthernet"),
            ("GE", "GigabitEthernet"), ("MEth", "MEth"), ("Eth", "Ethernet")]


def _huawei_port_names(port):
    """Variantes del nombre de puerto aceptadas por el CLI de Huawei: tal cual, forma larga y con espacio ('XGigabitEthernet 0/0/1')."""
    port = (port or "").strip()
    m = re.match(r"^([A-Za-z-]+?)\s*(\d+(?:/\d+)*)$", port)
    if not m:
        return [port]
    pfx, num = m.groups()
    longs = [lg for sh, lg in _HW_LONG if sh.lower() == pfx.lower()] or [pfx]
    names = [port]
    for lg in longs + [pfx]:
        for cand in (f"{lg}{num}", f"{lg} {num}"):
            if cand not in names:
                names.append(cand)
    return names


def parse_transceiver_all(raw):
    """
    'display interface transceiver' (todos los puertos con módulo):
        10GE1/0/4 transceiver information:
           Transceiver Type  :1000BASE_LX10
           Vendor Part Number:SFP1G-LX-31
    -> {"10GE1/0/4": {"type": "LX", "model": "SFP1G-LX-31"}}   (model = Vendor Part Number; si falta, el Transceiver Type)
    """
    out = {}
    parts = re.split(r"(?m)^[ \t]*(\S+)[ \t]+transceiver[ \t]+information\b[^\n]*", raw or "", flags=re.I)
    for name, body in zip(parts[1::2], parts[2::2]):
        res = parse_transceiver(body)
        if res:
            part = g(r"^\s*Vendor\s+(?:Part\s+Number|PN)\s*:\s*(\S+)", body, re.M | re.I)
            res["model"] = part or res["model"]
            out[name] = res
    return out


_VIRTUAL_INTF_RE = re.compile(r"^(?:vlanif|loopback|inloopback|null|tunnel|vbdif|virtual|cellular|nve|meth|mgmt|vtep|dcn)", re.I)


def parse_interface_brief(raw):
    """'display interface brief' -> [(nombre, up)]: cualquier puerto físico (GE, XGE, 10GE, 25GE, 40GE, 100GE, MultiGE, Ethernet...) y Eth-Trunk.
    Se acepta toda línea 'Nombre0/0/1  <PHY>  ...' cuyo estado sea up/down (con marcas * ^ y sufijos como (s) o (l));
    se descartan interfaces virtuales (Vlanif, LoopBack, NULL, Tunnel...) y subinterfaces. El sufijo '(10G)' del nombre se quita."""
    out, seen = [], set()
    for line in (raw or "").splitlines():
        t = line.split()
        if len(t) < 2:
            continue
        name = re.sub(r"\(\w+\)$", "", t[0])
        if _VIRTUAL_INTF_RE.match(name) or "." in name or not re.match(r"^\d*[A-Za-z][A-Za-z-]*\d*[A-Za-z]*\d*(?:/\d+)+$|^Eth-Trunk\d+$", name, re.I):
            continue
        status = re.match(r"^[*^]?(up|down)", t[1], re.I)
        if status and name not in seen:
            seen.add(name)
            out.append((name, status.group(1).lower() == "up" and not t[1].startswith(("*", "^"))))
    return out


def parse_poe_information(raw):
    """'display poe information': por slot 'Power Max Value(mW)' (máximo configurado) y 'Power Current Value(mW)' (consumo). Suma los slots."""
    maxs = [float(x) for x in re.findall(r"Power Max Value\s*\(mW\)\s*:\s*(\d+)", raw or "", re.I)]
    cur = [float(x) for x in re.findall(r"Power Current Value\s*\(mW\)\s*:\s*(\d+)", raw or "", re.I)]
    if not maxs or not cur:
        return None
    return poe_result(sum(cur) / 1000, (sum(maxs) - sum(cur)) / 1000, sum(maxs) / 1000)   # budget = Power Max Value


def parse_poe_power(raw, norm):
    """Tabla 'PortName Class REFPW(mW) USMPW(mW) CURPW(mW) PKPW(mW) AVGPW(mW)': CURPW (5ª columna, mW) -> {puerto: W}."""
    out = {}
    for m in re.finditer(r"^\s*(\S+\d+/\d+/\d+)\s+\d+\s+\d+\s+\d+\s+(\d+)\s+\d+\s+\d+\s*$", raw or "", re.M):
        out[norm(m.group(1))] = int(m.group(2)) / 1000
    return out


class HuaweiDriver(Driver):
    name = "huawei"
    netmiko_type = "huawei"

    def norm_intf(self, name):
        return prefix_norm(name, _INTF_PREFIXES)

    def get_device_info(self, conn):
        ver = conn.send_command("display version", read_timeout=30)
        raw, info = {"display version": ver}, parse_display_version(ver)
        info["hostname"] = hostname_from_prompt(conn.find_prompt())

        # Modelo: 'display device board' (columna Type) -> 'display device' -> 'display version'
        raw["display device board"] = conn.send_command("display device board", read_timeout=20)
        board = parse_device_board(raw["display device board"])
        if not board["model"]:
            raw["display device"] = conn.send_command("display device", read_timeout=20)
            board = parse_device_board(raw["display device"])
        info["model"] = board["model"] or info["model"]

        # Serial: 'display device esn' -> 'display esn' (VRP antiguo) -> 'display device manufacture-info'
        serial = None
        for cmd in ("display device esn", "display esn"):
            raw[cmd] = conn.send_command(cmd, read_timeout=20)
            serial = parse_display_esn(raw[cmd], board["slot"])
            if serial:
                break
        if not serial:
            raw["display device manufacture-info"] = conn.send_command("display device manufacture-info", read_timeout=20)
            serial = parse_manufacture_info(raw["display device manufacture-info"])
        info["serial_number"] = serial
        return info, raw

    def get_neighbors(self, conn):
        return parse_lldp_neighbors(conn.send_command("display lldp neighbor", read_timeout=60))

    def get_poe(self, conn, raw=None):
        """'display poe information' (valores en mW por slot): consumo actual y máximo configurado; libre = máximo - consumo."""
        out = conn.send_command("display poe information", read_timeout=30)
        if raw is not None:
            raw["display poe information"] = out
        return parse_poe_information(out)

    def get_poe_ports(self, conn, ports, raw=None):
        """'display poe power slot N' (CURPW en mW) para cada slot/miembro de stack al que pertenecen los puertos pedidos."""
        out = {}
        for slot in sorted({m.group(1) for p in ports for m in [re.search(r"(\d+)/\d+/\d+", p)] if m}):
            text = conn.send_command(f"display poe power slot {slot}", read_timeout=30)
            if raw is not None:
                raw[f"display poe power slot {slot}"] = text
            out.update(parse_poe_power(text, self.norm_intf))
        return out

    def get_port_sfp(self, conn, port, raw=None):
        """SFP de un puerto con 'display interface transceiver' (una vez por equipo). Un puerto sin bloque no tiene módulo;
        si el equipo no tiene ningún módulo, el comando responde vacío y todos los puertos quedan en None."""
        self.last_sfp_debug = getattr(self, "last_sfp_debug", [])
        out = cached_command(conn, "display interface transceiver", 60)
        if not any(c == "display interface transceiver" for c, _ in self.last_sfp_debug):
            self.last_sfp_debug.append(("display interface transceiver", out))
        bulk = parse_transceiver_all(out)
        if not bulk and re.search(r"(?m)^\s*(Error|\^)|Unrecognized", out or "") and not getattr(conn, "_sfp_warned", False):
            try:
                conn._sfp_warned = True
            except Exception:
                pass
            print("[WARN] Huawei: 'display interface transceiver' dio error en este equipo; no se informa SFP. "
                  "Revisa debug_sfp_<ip>.txt con --debug.", file=sys.stderr)
        want = self.norm_intf(port)
        return next((v for k, v in bulk.items() if self.norm_intf(k) == want), None)

    # Qué comando entregó el serial por modelo de AP (se aprende con el primer AP de cada modelo y evita probar los demás en el resto)
    _ap_strategy = {"AIRENGINE6776": "devm"}      # verificado con un AP real; el resto se aprende con el primer AP de cada familia

    def get_ap_info(self, conn, known_model=None):
        """AP Huawei: 'display esn' -> 'ESN of device: ...'; APs nuevos (AirEngine 67xx) 'display devm all' (JSON); respaldo manufacture-info.
        Con el modelo ya conocido (LLDP/CDP) se prueba primero el comando que funcionó con ese modelo y no se ejecuta 'display version'."""
        raw, serial, devm = {}, None, {}
        known = g(r"\b(AirEngine\d{4}[\w-]*)", known_model or "")
        key = (g(r"\b(AirEngine\d{4})", known_model or "") or "").upper()      # familia: AIRENGINE6776
        order = ["esn", "devm"]
        if self._ap_strategy.get(key) == "devm":
            order.reverse()
        for strat in order:
            if strat == "esn":
                for cmd in ("display esn", "display device esn"):
                    raw[cmd] = conn.send_command(cmd, read_timeout=20)
                    serial = parse_display_esn(raw[cmd])
                    if serial:
                        break
            else:
                raw["display devm all"] = conn.send_command("display devm all", read_timeout=30)
                devm = parse_devm_all(raw["display devm all"])
                serial = devm["serial_number"]
            if serial:
                if key:
                    self._ap_strategy[key] = strat
                break
        if not serial:
            raw["display device manufacture-info"] = conn.send_command("display device manufacture-info", read_timeout=20)
            serial = parse_manufacture_info(raw["display device manufacture-info"])
        model = devm.get("model") or known
        if not model:
            raw["display version"] = conn.send_command("display version", read_timeout=20)
            model = g(r"\b(AirEngine\d{4}[\w-]*)", raw["display version"])
        return {"serial_number": serial, "model": model, "raw": raw}

    def list_interfaces(self, conn):
        # Según la versión de VRP, 'display interface brief' no muestra todos los puertos: se une con 'display interface description',
        # que lista todos los puertos físicos con su estado (mismas columnas Interface / PHY / Protocol).
        found = []
        for cmd in ("display interface brief", "display interface description"):
            try:
                found += parse_interface_brief(conn.send_command(cmd, read_timeout=60))
            except Exception as e:
                print(f"[WARN] Huawei: no pude leer '{cmd}': {type(e).__name__}", file=sys.stderr)
        merged = {}
        for name, up in found:
            merged[name] = merged.get(name, False) or up
        order = {}
        for name in merged:
            order.setdefault(re.sub(r"[\d/]+$", "", name), len(order))             # tipos de puerto en el orden en que aparecen
        key = lambda n: (order[re.sub(r"[\d/]+$", "", n)], [int(x) for x in re.findall(r"\d+", re.sub(r"^\d*[A-Za-z-]+", "", n))])
        return [(n, merged[n]) for n in sorted(merged, key=key)]
