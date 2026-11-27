"""
Gestión de credenciales múltiples: segura y eficiente.

Seguridad
  * Los passwords nunca se imprimen, ni se escriben en el JSON ni en los archivos --debug
    (Credential oculta password y secret en repr()).
  * Fuentes recomendadas, en orden: prompt (getpass) > variable de entorno > archivo 0600.
  * El archivo de credenciales se rechaza si otros usuarios pueden leerlo (chmod 600).
  * No se prueban llaves SSH ni ssh-agent (use_keys/allow_agent=False): cada llave rechazada
    cuenta como intento fallido en el equipo y puede bloquear la cuenta.

Eficiencia
  * Por rol (switch / ap) se prueban primero las credenciales específicas de ese rol.
  * Se recuerda la credencial que funcionó por IP y por rol, y se prueba primero.
  * Solo se reintenta con otra credencial si el error es de AUTENTICACIÓN; un timeout o una
    ruta caída corta de inmediato (otra clave no lo arreglaría).
  * Una credencial rechazada en una IP no se repite en esa IP, y hay un tope de intentos
    por equipo (--max-auth-tries) para no disparar bloqueos de cuenta.
"""
import getpass
import logging
import random
import time
import os
import stat
import sys
import threading
from dataclasses import dataclass, field

from netmiko import ConnectHandler
from netmiko.exceptions import NetmikoAuthenticationException
from netmiko.exceptions import NetmikoTimeoutException
from paramiko.ssh_exception import AuthenticationException, SSHException

# Con muchas conexiones a la vez, paramiko puede fallar al leer el banner SSH (en Windows: WinError 10038) o el equipo tarda en responder.
# Son fallos pasajeros: se reintentan sin gastar un intento de contraseña. Sus trazas internas (logging de paramiko) se silencian.
TRANSIENT_ERRORS = (NetmikoTimeoutException, SSHException, EOFError)
logging.getLogger("paramiko").setLevel(logging.CRITICAL)

AUTH_ERRORS = (NetmikoAuthenticationException, AuthenticationException)
CONNECT_TIMEOUT_MIN = 20     # conn/auth/banner timeout mínimo (segundos): con equipos lentos o muchas sesiones, 10 s no alcanza
SCOPES = ("any", "switch", "ap")


@dataclass(frozen=True)
class Credential:
    label: str                                   # nombre para logs/JSON (nunca el password)
    username: str
    password: str = field(repr=False)
    secret: str = field(default="", repr=False)  # enable secret (opcional, típico en APs Cisco)
    scope: str = "any"                           # any | switch | ap | ap:<vendor> | switch:<vendor> (solo para equipos de ese vendor, p. ej. ap:huawei)


def _warn(msg):
    print(msg, file=sys.stderr)


def default_connector(ip, cred, driver, timeout):
    conn = ConnectHandler(device_type=driver.netmiko_type, host=ip, username=cred.username,
                          password=cred.password, secret=cred.secret, timeout=timeout,
                          conn_timeout=max(timeout, CONNECT_TIMEOUT_MIN), auth_timeout=max(timeout, CONNECT_TIMEOUT_MIN),
                          banner_timeout=max(timeout, CONNECT_TIMEOUT_MIN),
                          use_keys=False, allow_agent=False)
    if cred.secret and getattr(driver, "uses_enable", False):
        try:
            if not conn.check_enable_mode():
                conn.enable()
        except Exception as e:  # sigue sin enable: muchos 'show' funcionan en modo usuario
            _warn(f"[WARN] {ip}: no se pudo entrar a enable con '{cred.label}' ({type(e).__name__})")
    return conn


def default_detector(ip, cred, timeout):
    from drivers import detect_vendor  # import perezoso (evita ciclos)
    return detect_vendor(ip, cred.username, cred.password, timeout)


class CredentialManager:
    def __init__(self, creds, max_tries=3, timeout=10, connector=None, detector=None, transient_retries=2, retry_delay=2.0):
        labels = [c.label for c in creds]
        if len(set(labels)) != len(labels):
            raise ValueError(f"Las etiquetas de credenciales deben ser únicas: {labels}")
        for c in creds:
            if c.scope not in SCOPES and not (c.scope.startswith(("ap:", "switch:")) and c.scope.split(":", 1)[1]):
                raise ValueError(f"scope inválido '{c.scope}' en '{c.label}' (use {SCOPES})")
        self.creds, self.max_tries, self.timeout = list(creds), max_tries, timeout
        self.transient_retries, self.retry_delay = transient_retries, retry_delay
        self.connector = connector or default_connector
        self.detector = detector or default_detector
        self.extra = {}                   # rol -> [Credential] alternativas pedidas por pantalla (compartidas)
        self._tl = threading.local()      # last_failure es por hilo: varios equipos se exploran a la vez
        self.good_by_ip, self.good_by_role, self.failed = {}, {}, {}   # solo etiquetas

    @property
    def last_failure(self):
        """'auth' | 'other' | None: motivo del último connect/detect fallido (en este hilo)."""
        return getattr(self._tl, "last_failure", None)

    @property
    def last_error(self):
        """Excepción del último fallo no relacionado con credenciales (en este hilo), para explicarlo al usuario."""
        return getattr(self._tl, "last_error", None)

    @last_failure.setter
    def last_failure(self, value):
        self._tl.last_failure = value

    def _candidates(self, ip, role, vendor=None):
        """Credenciales aún no rechazadas en esta IP: primero las configuradas, al final las pedidas por pantalla.
        Una credencial con scope 'ap:huawei' solo se usa en APs de ese vendor y se prueba antes que las del rol."""
        failed = self.failed.get(ip, ())
        spec = f"{role}:{vendor}" if vendor else None
        usable = [c for c in self.creds if c.scope in ("any", role, spec) and c.label not in failed]
        usable.sort(key=lambda c: (c.scope != spec, c.scope != role))   # vendor+rol, luego rol, luego 'any' (orden estable)
        by_label = {c.label: c for c in usable}
        order = []
        for pref in (self.good_by_ip.get(ip), self.good_by_role.get(spec or role)):  # la que ya funcionó
            if pref in by_label and by_label[pref] not in order:
                order.append(by_label[pref])
        order += [c for c in usable if c not in order]
        extras = [c for c in self.extra.get(role, []) if c.label not in failed]
        if self.good_by_ip.get(ip) in {c.label for c in extras}:   # esta IP ya funcionó con una alternativa
            order = [c for c in extras if c.label == self.good_by_ip[ip]] + order
        return order + [c for c in extras if c not in order]

    def attempts_left(self, ip):
        """Intentos que aún le quedan a esta IP (tope total por equipo = max_tries)."""
        return self.max_tries - len(self.failed.get(ip, ()))

    def extras_count(self, role):
        return len(self.extra.get(role, []))

    def username_for(self, role):
        return next((c.username for c in self.creds if c.scope in ("any", role)), "")

    def add_extra(self, role, password, username=None):
        """Registra una credencial alternativa (2.ª, 3.ª) compartida por todos los equipos de ese rol.
        Si no se indica usuario, usa el de la credencial base."""
        base = next((c for c in self.creds if c.scope in ("any", role)), None)
        number = self.extras_count(role) + 2
        cred = Credential(f"manual-{role}-{number}", username or (base.username if base else ""), password,
                          base.secret if base else "", role)
        self.extra.setdefault(role, []).append(cred)
        return cred

    def _attempt(self, ip, role, action, what, vendor=None):
        """
        Prueba las credenciales configuradas y las alternativas ya registradas, sin repetir una ya
        rechazada en esta IP. Tope TOTAL de max_tries intentos por equipo. Solo se avanza ante errores
        de autenticación; deja el motivo en self.last_failure para que el motor encole el equipo.
        """
        self.last_failure = None
        tried = []
        while self.attempts_left(ip) > 0:
            candidates = self._candidates(ip, role, vendor)
            if not candidates:
                break
            cred = candidates[0]
            tried.append(cred.label)
            try:
                for attempt in range(self.transient_retries + 1):
                    try:
                        result = action(cred)
                        break
                    except TRANSIENT_ERRORS as e:
                        if isinstance(e, AUTH_ERRORS) or attempt >= self.transient_retries or "TCP connection to device failed" in str(e):   # host inalcanzable: reintentar solo demora
                            raise
                        _warn(f"[WARN] {what} {ip}: fallo pasajero ({type(e).__name__}), reintento {attempt + 1}/{self.transient_retries}")
                        time.sleep(self.retry_delay * (attempt + 1) + random.uniform(0, 1))
            except AUTH_ERRORS:
                self.failed.setdefault(ip, set()).add(cred.label)
                _warn(f"[WARN] {ip}: credencial '{cred.label}' rechazada (NetmikoAuthenticationException)")
                continue
            except Exception as e:  # timeout, ruta, algoritmos SSH...: otra clave no lo arregla
                reason = str(e).strip().splitlines()[0] if str(e).strip() else ""
                _warn(f"[WARN] {what} {ip} falló: {type(e).__name__}: {reason}")
                self.last_failure = "other"
                self._tl.last_error = e
                return None
            if result is not None:
                self.good_by_ip[ip] = self.good_by_role[role] = cred.label
                if vendor:
                    self.good_by_role[f"{role}:{vendor}"] = cred.label     # por vendor: aprender con APs Cisco no cambia el orden en los Huawei
            return result
        if self.failed.get(ip):
            self.last_failure = "auth"
        else:
            _warn(f"[WARN] {ip}: no hay credenciales aplicables para el rol '{role}'")
        return None

    def connect(self, ip, driver, role="switch"):
        """Conexión Netmiko autenticada, o None."""
        return self._attempt(ip, role, lambda c: self.connector(ip, c, driver, self.timeout),
                             f"SSH a ({driver.name})", vendor=driver.name)

    def detect(self, ip, role="switch"):
        """Vendor del equipo (clave de driver) o None."""
        return self._attempt(ip, role, lambda c: self.detector(ip, c, self.timeout), "Autodetección en")


def _secret_from(item, key, label, required):
    """Valor de item[key] | variable de entorno item[key_env] | prompt si item[key_prompt]."""
    if item.get(key):
        return str(item[key])
    if item.get(f"{key}_env"):
        val = os.environ.get(item[f"{key}_env"])
        if val:
            return val
        if required:
            raise SystemExit(f"[ERROR] La variable de entorno {item[f'{key}_env']} (credencial '{label}') no está definida.")
    if item.get(f"{key}_prompt"):
        return getpass.getpass(f"{key.capitalize()} para '{label}' ({item.get('username')}): ")
    if required:
        raise SystemExit(f"[ERROR] Credencial '{label}': define password, password_env o password_prompt: true.")
    return ""


def load_credentials_file(path):
    """YAML con una lista 'credentials' (ver credentials.example.yaml). Exige permisos 0600 en POSIX."""
    import yaml
    if os.name == "posix" and os.stat(path).st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise SystemExit(f"[ERROR] {path} es legible por otros usuarios. Ejecuta: chmod 600 {path}")
    with open(path, encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    creds = []
    for i, item in enumerate(data.get("credentials") or [], 1):
        label = item.get("label") or f"cred{i}"
        if not item.get("username"):
            raise SystemExit(f"[ERROR] Credencial '{label}' sin 'username'.")
        creds.append(Credential(label, item["username"], _secret_from(item, "password", label, True),
                                _secret_from(item, "secret", label, False), item.get("scope", "any")))
    return creds
