"""Pruebas del gestor de credenciales (sin red)."""
import contextlib
import io
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from netmiko.exceptions import NetmikoAuthenticationException  # noqa: E402

from credentials import Credential, CredentialManager, load_credentials_file  # noqa: E402
from drivers import get_driver  # noqa: E402

SW, AP, ANY = Credential("sw", "netops", "SW-SECRET", scope="switch"), Credential("ap", "apadmin", "AP-SECRET", "AP-ENABLE", "ap"), Credential("any", "admin", "ANY-SECRET")
VALID = {"10.0.9.4": "AP-SECRET", "10.0.0.1": "SW-SECRET", "10.0.9.1": "AP-SECRET", "10.0.9.2": "AP-SECRET", "10.0.9.3": "ANY-SECRET"}   # IP -> password aceptado


def make(creds, attempts, valid=None, **kw):
    valid = VALID if valid is None else valid

    def connector(ip, cred, drv, timeout):
        attempts.append((ip, cred.label))
        if ip not in valid:
            raise TimeoutError("timed out")
        if cred.password != valid[ip]:
            raise NetmikoAuthenticationException("Authentication failed.")
        return object()
    return CredentialManager(creds, connector=connector, **kw)


def quiet(fn, *a, **k):
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        res = fn(*a, **k)
    return res, err.getvalue()


def test_scope_and_order():
    m = make([ANY, SW, AP], [])
    assert [c.label for c in m._candidates("1.1.1.1", "ap")] == ["ap", "any"]       # específica del rol primero
    assert [c.label for c in m._candidates("1.1.1.1", "switch")] == ["sw", "any"]   # 'ap' nunca se prueba en switches


def test_ap_uses_its_own_credential_and_remembers():
    att = []
    m = make([ANY, SW, AP], att)
    drv = get_driver("cisco")
    assert quiet(m.connect, "10.0.9.1", drv, "ap")[0] is not None
    assert quiet(m.connect, "10.0.9.2", drv, "ap")[0] is not None
    assert att == [("10.0.9.1", "ap"), ("10.0.9.2", "ap")], att     # 1 intento por AP: ni se probó 'any'
    assert m.good_by_ip["10.0.9.1"] == "ap" and m.good_by_role["ap"] == "ap"


def test_fallback_on_auth_error_and_sticky():
    att = []
    m = make([ANY, AP], att)
    drv = get_driver("cisco")
    assert quiet(m.connect, "10.0.9.3", drv, "ap")[0] is not None          # AP con la clave 'any': prueba ap -> any
    assert att == [("10.0.9.3", "ap"), ("10.0.9.3", "any")], att
    assert "ap" in m.failed["10.0.9.3"]
    att.clear()
    assert quiet(m.connect, "10.0.9.3", drv, "ap")[0] is not None          # misma IP: directo a la buena
    assert att == [("10.0.9.3", "any")], att


def test_max_tries_is_total_per_device():
    att = []
    wrong = [Credential(f"w{i}", "u", f"bad{i}") for i in range(6)]
    m = make(wrong, att, max_tries=3)
    res, err = quiet(m.connect, "10.0.0.1", get_driver("cisco"), "switch")
    assert res is None and len(att) == 3 and m.last_failure == "auth", att        # tope: no se prueban las 6
    assert m.attempts_left("10.0.0.1") == 0
    res, _ = quiet(m.connect, "10.0.0.1", get_driver("cisco"), "switch")          # nueva ronda: el equipo ya agotó sus 3 intentos
    assert res is None and len(att) == 3, att


def test_non_auth_error_stops_immediately():
    att = []
    m = make([ANY, SW, AP], att)
    res, err = quiet(m.connect, "10.9.9.9", get_driver("cisco"), "switch")   # timeout: otra clave no ayuda
    assert res is None and len(att) == 1, att
    assert "TimeoutError" in err and not m.failed


def test_no_password_leaks():
    att = []
    m = make([SW, AP, ANY], att)
    _, err = quiet(m.connect, "10.0.9.1", get_driver("cisco"), "switch")      # fallan credenciales -> se escribe a stderr
    for s in ("SW-SECRET", "AP-SECRET", "AP-ENABLE", "ANY-SECRET"):
        assert s not in err and s not in repr(SW) + repr(AP) + repr(ANY), s


def test_credentials_file():
    d = tempfile.mkdtemp()
    p = os.path.join(d, "creds.yaml")
    open(p, "w").write("credentials:\n  - {label: a, username: u1, password: P1, scope: switch}\n"
                       "  - {label: b, username: u2, password_env: TEST_PW_B, secret_env: TEST_EN_B, scope: ap}\n")
    os.chmod(p, 0o644)
    try:
        load_credentials_file(p)
        raise AssertionError("debía rechazar un archivo legible por otros")
    except SystemExit as e:
        assert "chmod 600" in str(e)
    os.chmod(p, 0o600)
    os.environ.update(TEST_PW_B="PB", TEST_EN_B="EB")
    a, b = load_credentials_file(p)
    assert (a.password, a.scope) == ("P1", "switch") and (b.password, b.secret, b.scope) == ("PB", "EB", "ap")
    del os.environ["TEST_PW_B"]
    try:
        load_credentials_file(p)
        raise AssertionError("debía fallar si falta la variable de entorno")
    except SystemExit as e:
        assert "TEST_PW_B" in str(e)
    try:
        CredentialManager([Credential("x", "u", "p"), Credential("x", "v", "q")])
        raise AssertionError("etiquetas duplicadas")
    except ValueError:
        pass


def test_json_has_label_not_password():
    import test_discovery as t
    m = CredentialManager([Credential("aaa", "u", "TOP-SECRET")], connector=t._fake_connector, detector=lambda *a: None)
    ctx = t.new_ctx(creds=m, uplinks=["Te1/1/1"])
    root = {"management_ip": "10.0.0.1", "vendor": "cisco"}
    t.app.explore_switch(root, ctx, 0, is_root=True)
    out = json.dumps(root)
    assert "TOP-SECRET" not in out and root["auth_profile"] == "aaa", root.get("auth_profile")


# ---------------- contraseñas alternativas (extras) y motivo del fallo ----------------
def test_last_failure_kind():
    m = make([Credential("cli", "u", "WRONG")], [])
    quiet(m.connect, "10.0.9.1", get_driver("cisco"), "ap")
    assert m.last_failure == "auth"
    quiet(m.connect, "10.9.9.9", get_driver("cisco"), "ap")
    assert m.last_failure == "other"
    m2 = make([Credential("cli", "u", "AP-SECRET")], [])
    assert quiet(m2.connect, "10.0.9.1", get_driver("cisco"), "ap")[0] is not None and m2.last_failure is None


def test_extras_shared_and_tried_after_configured():
    att = []
    m = make([Credential("cli", "apadmin", "P1")], att, valid={"A": "P2", "B": "P2"})
    drv = get_driver("cisco")
    for ip in ("A", "B"):
        assert quiet(m.connect, ip, drv, "ap")[0] is None                         # ronda 1: solo la configurada
    assert att == [("A", "cli"), ("B", "cli")] and m.attempts_left("A") == 2
    cred = m.add_extra("ap", "P2")
    assert (cred.label, cred.username, cred.scope) == ("manual-ap-2", "apadmin", "ap")
    att.clear()
    for ip in ("A", "B"):
        assert quiet(m.connect, ip, drv, "ap")[0] is not None                     # la misma 2.ª para los dos
    assert att == [("A", "manual-ap-2"), ("B", "manual-ap-2")], att               # 'cli' ya fallado: no se repite
    assert m.extras_count("ap") == 1 and m.extras_count("switch") == 0           # extras por rol


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("OK ", name)
    print("\nTODAS LAS PRUEBAS DE CREDENCIALES OK")

# --- 2.º y 3.er intento piden usuario Y password ---
def _test_extra_user():
    import app, builtins, getpass as gp
    m = CredentialManager([Credential("cli", "admin", "P1")], max_tries=3) if "CredentialManager" in globals() else None
    if m is None:
        from credentials import CredentialManager as CM
        m = CM([Credential("cli", "admin", "P1")], max_tries=3)
    assert m.add_extra("ap", "P2", "otro").username == "otro"
    assert m.add_extra("ap", "P3").username == "admin"          # sin usuario: mantiene el base
    # prompt interactivo: usuario nuevo / Enter = mantener / password vacío = no más
    old_in, old_gp = builtins.input, gp.getpass
    try:
        builtins.input, gp.getpass = (lambda p="": "root"), (lambda p="": "pw")
        assert app.default_ask_password("ap", 2, 3, [{"ip": "1"}], "admin") == ("root", "pw")
        builtins.input = lambda p="": ""
        assert app.default_ask_password("ap", 2, 3, [{"ip": "1"}], "admin") == ("admin", "pw")
        gp.getpass = lambda p="": ""
        assert app.default_ask_password("ap", 2, 3, [{"ip": "1"}], "admin") is None
    finally:
        builtins.input, gp.getpass = old_in, old_gp
_test_extra_user()
print("USUARIO+PASSWORD EN REINTENTOS OK")


def test_transient_errors_are_retried_without_spending_password_attempts():
    from netmiko.exceptions import NetmikoTimeoutException
    calls = []

    def conn(ip, cred, drv, timeout):
        calls.append(1)
        if len(calls) < 3:
            raise NetmikoTimeoutException("banner")      # p. ej. WinError 10038 al leer el banner con muchas sesiones a la vez
        return "SESION"

    class D:
        name = "x"
    m = CredentialManager([Credential("a", "u", "p")], connector=conn, retry_delay=0.01)
    assert m.connect("1.1.1.1", D()) == "SESION" and len(calls) == 3 and m.last_failure is None
    assert m.attempts_left("1.1.1.1") == m.max_tries and not m.failed
    print("REINTENTOS PASAJEROS OK")


if __name__ == "__main__":
    test_transient_errors_are_retried_without_spending_password_attempts()
