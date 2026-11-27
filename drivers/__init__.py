"""Registro de drivers. Para agregar un vendor: crea drivers/<vendor>.py y añádelo a DRIVERS."""
import copy
import sys

from .cisco import CiscoDriver
from .fs import FSDriver
from .huawei import HuaweiDriver
from .juniper import JuniperDriver

DRIVERS = {d.name: d for d in (CiscoDriver(), HuaweiDriver(), JuniperDriver(), FSDriver())}


def get_driver(vendor):
    """Instancia NUEVA por llamada: los drivers guardan estado de la última lectura (last_raw, last_unmatched...) y se usan desde varios hilos."""
    d = DRIVERS.get((vendor or "").lower())
    return copy.copy(d) if d is not None else None


def detect_vendor(ip, username, password, timeout=10):
    """Autodetecta el vendor con SSHDetect de Netmiko. Devuelve la clave del driver o None."""
    from netmiko import SSHDetect  # import perezoso: no hace falta para correr los tests
    try:
        guesser = SSHDetect(device_type="autodetect", host=ip, username=username,
                            password=password, timeout=timeout, conn_timeout=timeout,
                            use_keys=False, allow_agent=False)
        best = guesser.autodetect()
        guesser.connection.disconnect()
    except Exception as e:
        from netmiko.exceptions import NetmikoAuthenticationException
        from paramiko.ssh_exception import AuthenticationException
        if isinstance(e, (NetmikoAuthenticationException, AuthenticationException)):
            raise  # lo maneja CredentialManager (probar otra credencial)
        reason = str(e).strip().splitlines()[0] if str(e).strip() else ""
        print(f"[WARN] Autodetección de vendor en {ip} falló: {type(e).__name__}: {reason}", file=sys.stderr)
        return None
    if (best or "").startswith("hp_comware"):
        return "fs"          # único driver Comware disponible (FS); un H3C/HPE se leería igual pero saldría como vendor 'fs'
    for name in DRIVERS:
        if (best or "").startswith(name):
            return name
    if best:
        print(f"[WARN] {ip}: Netmiko detectó '{best}', que aún no tiene driver.", file=sys.stderr)
    return None
