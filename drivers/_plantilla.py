"""
PLANTILLA para un vendor nuevo (p. ej. Arista). Copia este archivo a drivers/arista.py,
renómbrala y completa los 4 métodos. Luego añade el driver en drivers/__init__.py:

    from .arista import AristaDriver
    DRIVERS = {d.name: d for d in (CiscoDriver(), HuaweiDriver(), JuniperDriver(), AristaDriver())}

Pasos recomendados: 1) guarda una salida real de cada comando en tests/, 2) escribe el parser
contra esa salida, 3) agrega una prueba. Usa --debug si el serial no aparece.
"""
from .base import Driver, classify_lldp, g, guess_vendor, prefix_norm  # noqa: F401


class PlantillaDriver(Driver):
    name = "arista"              # clave en el JSON y en --vendor
    netmiko_type = "arista_eos"  # device_type de Netmiko

    def norm_intf(self, name):
        return prefix_norm(name, [])   # abreviaturas propias: [("largo", "corto"), ...]

    def get_device_info(self, conn):
        # Arista: "show version" (modelo, serial, versión), hostname en el prompt
        raw = {"show version": conn.send_command("show version")}
        return {"hostname": None, "model": None, "serial_number": None, "software_version": None}, raw

    def get_neighbors(self, conn):
        # Arista: "show lldp neighbors detail"
        # Debe devolver la lista descrita en Driver.get_neighbors (protocol="lldp")
        return []

    def list_interfaces(self, conn):
        return []   # [(nombre, está_up)] para el menú de uplink
