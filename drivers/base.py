"""Utilidades comunes y clase base para los drivers de cada vendor."""
import re


def g(pattern, text, flags=0):
    """Primer grupo de la primera coincidencia (sin espacios sobrantes), o None."""
    m = re.search(pattern, text or "", flags)
    return m.group(1).strip() if m else None


def short_name(device_id):
    """SW-X1.LAB.EXAMPLE.NET -> sw-x1 (evita que el dominio rompa las comparaciones)."""
    return (device_id or "").split(".")[0].strip().lower()


# Qué configurar en el vecino para que anuncie su IP de gestión por LLDP (solo lo verificado en la documentación).
MGMT_ADDRESS_HINTS = {"juniper": "En Junos: set protocols lldp management-address <IP>"}


_SFP_BASE_RE = re.compile(r"BASE-?(LRM|SX|LX|LH|LR|SR|ER|ZR|ZX|EX|BX\d*|TX|T)(?![A-Z])")
_SFP_TOKEN_RE = re.compile(r"(?<![A-Z0-9])(LRM|SX|LX|LH|LR|SR|ER|ZR|ZX|EX|BX\d*|TX|TE|T)(?![A-Z])")
_SFP_ALIASES = {"LH": "LX", "T": "TX", "TE": "TX"}


def poe_result(used, available, budget=None):
    """PoE del switch en vatios: used = consumo actual; available = potencia que AÚN queda libre (presupuesto - consumo);
    budget = potencia PoE total del switch ("Power Budget"; si no se da, used + available).
    None si no hay datos (el equipo no tiene PoE o no se pudo leer)."""
    if used is None or available is None:
        return None
    available = max(available, 0)
    return {"used_w": round(used, 1), "available_w": round(available, 1),
            "budget_w": round(budget if budget is not None else used + available, 1)}


def cached_command(conn, cmd, read_timeout=30):
    """Ejecuta 'cmd' una sola vez por conexión (se consulta una vez por puerto y la salida no cambia)."""
    cache = getattr(conn, "_cmd_cache", None)
    if cache is None:
        cache = {}
        try:
            conn._cmd_cache = cache
        except Exception:
            pass
    if cmd not in cache:
        cache[cmd] = conn.send_command(cmd, read_timeout=read_timeout)
    return cache[cmd]


def classify_sfp(*texts):
    """
    Tipo de transceptor a partir de PID, descripción o 'Transceiver Type' (p. ej. 'GLC-SX-MMD', '1000BaseSX SFP',
    'SFP-10G-LR', '1000_BASE_LX_SFP', 'GLC-T', 'SFP+-10G-SR'). Devuelve 'SX', 'LX' (incluye LH), 'LR', 'TX' (cobre), u otros
    reconocidos (SR, ER, ZR, ZX, EX, BX, LRM); None si el texto no permite saberlo.
    """
    text = " ".join(t for t in texts if t).upper().replace("_", "-")
    m = _SFP_BASE_RE.search(text.replace("BASE ", "BASE")) or _SFP_TOKEN_RE.search(text)
    if not m:
        return None
    kind = m.group(1)
    return _SFP_ALIASES.get(kind, kind)


def prefix_norm(name, table):
    """Abrevia el prefijo de una interfaz según 'table' [(largo, corto), ...] en minúsculas."""
    n = (name or "").strip().lower()
    for long_name, short in table:
        if n.startswith(long_name):
            return short + n[len(long_name):]
    return n


_VENDOR_HINTS = [("cisco", r"cisco"), ("huawei", r"huawei|\bvrp\b"), ("juniper", r"juniper|junos"),
                  ("fs", r"\bfs comware|\bfs\.com|comware.*\bfs\b")]


def guess_vendor(text):
    """Intenta deducir el vendor desde un 'System Description' de LLDP."""
    t = (text or "").lower()
    for vendor, pattern in _VENDOR_HINTS:
        if re.search(pattern, t):
            return vendor
    return None


# Pistas de que un vecino LLDP es un access point aunque solo anuncie la capacidad "bridge"
# (los APs Cisco vistos desde un switch Huawei suelen hacerlo).
AP_DESC_RE = re.compile(r"\bap software\b|access point|\bap\d[gG]\d|\bAIR-(?:C?AP|LAP)|\bC91\d\d|\bCW9\d{3}", re.I)

_MODEL_RES = [r"\b(AirEngine\d{4}[\w-]*)", r"\b(TSN\d{4}[\w-]*)", r"\b(S\d{4}-[\w-]+)", r"\b(AIR-[A-Z0-9-]+)", r"\b(C91\d\d[A-Z0-9-]*)", r"\b(CW9\d{3}[A-Z0-9-]*)",
              r"\b(WS-C[\w-]+)", r"\b(C9[2-6]\d{2}[A-Z0-9-]*)"]


# Juniper EX/QFX: "Juniper Networks, Inc. ex2200-24t-4g , version 12.3R12.4 ..."
SWITCH_DESC_RE = re.compile(r"juniper.*\b(?:ex|qfx)\d{3,4}", re.I)
_JUNIPER_MODEL_RE = re.compile(r"\b((?:ex|qfx)\d{3,4}[\w-]*)", re.I)


def model_from_description(description):
    """Modelo si aparece escrito en la descripción LLDP (S5735-L24P4XE-A-V2, C9120AXI, AIR-AP2802I, EX2200-24T-4G...)."""
    for pat in _MODEL_RES:
        m = re.search(pat, description or "")
        if m:
            return m.group(1).rstrip(",-")
    if re.search(r"juniper", description or "", re.I):
        m = _JUNIPER_MODEL_RE.search(description)
        if m:
            return m.group(1).upper().rstrip(",-")
    return None


def classify_lldp(capabilities, description=""):
    """Tipo de dispositivo según las capacidades LLDP ('B,R', 'bridge,router'...) y la descripción."""
    c = (capabilities or "").lower()
    token = lambda t: re.search(rf"(^|[,\s]){t}([,\s]|$)", c)
    if "wlan" in c or token("w") or AP_DESC_RE.search(description or ""):
        return "ap"
    if "bridge" in c or token("b") or SWITCH_DESC_RE.search(description or ""):
        return "switch"
    return "unknown"


# Vecinos LLDP que se DESCARTAN del resultado. Se busca (en minúsculas) en el nombre y la
# descripción del vecino. Agrega aquí tus marcas o modelos de teléfonos u otros equipos.
# (Para CDP en Cisco la lista equivalente está en drivers/cisco.py: EXCLUDED_PLATFORMS_PREFIXES)
EXCLUDED_LLDP_KEYWORDS = ["ip phone", "ipphone", "voip phone", "yealink", "polycom", "grandstream", "fanvil", "sip-t", "x4u-v2"]


def is_excluded_lldp(name, description, capabilities):
    """True si el vecino LLDP es un teléfono (por texto o por la capacidad 'telephone')."""
    text = f"{name or ''} {description or ''}".lower()
    if any(k in text for k in EXCLUDED_LLDP_KEYWORDS):
        return True
    c = (capabilities or "").lower()
    return "telephone" in c or bool(re.search(r"(^|[,\s])t([,\s]|$)", c))


class Driver:
    """
    Contrato que debe cumplir cada vendor. Para agregar uno nuevo (p. ej. Juniper):
    crea drivers/<vendor>.py con una subclase y regístrala en drivers/__init__.py.
    """
    name = "base"            # clave del vendor (aparece en el JSON)
    own_view_uplink = False  # True si el 'port_id' que anuncia este vendor a su padre no es fiable (Junos: ifIndex): el motor
                             # lo recalcula mirando los vecinos del propio equipo y buscando el nombre del switch padre
    netmiko_type = None      # device_type de Netmiko

    def norm_intf(self, name):
        """Nombre de interfaz comparable (abreviado, minúsculas)."""
        return (name or "").strip().lower()

    def get_device_info(self, conn):
        """-> (info, raw). info: hostname, model, serial_number, software_version.
        raw: {comando: salida} usado por --debug cuando falta el serial."""
        raise NotImplementedError

    def get_neighbors(self, conn):
        """-> lista de
        {"interface": <puerto local>, "protocol": "cdp"|"lldp",
         "neighbor_device": {"device_id", "management_ip", "platform", "port_id",
                             "device_type": "switch"|"ap"|"unknown", "vendor": str|None}}"""
        raise NotImplementedError

    def list_interfaces(self, conn):
        """-> [(nombre, está_up)] para el menú de uplink."""
        return []

    def get_poe(self, conn, raw=None):
        """PoE del switch (solo se pide para el raíz) -> {"used_w": W en uso, "available_w": W libres, "budget_w": W totales (Power Budget)} o None si no tiene PoE / no se pudo leer."""
        return None

    def get_poe_ports(self, conn, ports, raw=None):
        """Consumo PoE actual (W) por puerto, solo de los puertos pedidos -> {norm_intf(puerto): vatios}. {} si no hay datos."""
        return {}

    def get_port_sfp(self, conn, port, raw=None):
        """-> {"type": "SX"|"LX"|"LR"|"TX"|..., "model": texto} si en 'port' (de este equipo) hay un transceptor
        SFP; None si el puerto es fijo (cobre integrado) o no se pudo saber. 'raw' = salidas ya leídas por get_device_info."""
        return None

    def get_ap_serial(self, conn):
        """Serial de un AP (si el vendor lo soporta)."""
        return None

    def get_ap_info(self, conn, known_model=None):
        """-> {"serial_number", "model", "raw": {comando: salida}} de un AP."""
        return {"serial_number": self.get_ap_serial(conn), "model": None, "raw": {}}
