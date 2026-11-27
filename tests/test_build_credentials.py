"""Entrada de usuario/password por teclado (sin red, sin terminal real)."""
import contextlib
import io
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import app  # noqa: E402

ARGS = SimpleNamespace(creds_file=None)


def scripted(lines):
    """Devuelve (read, read_secret, log): responde en orden y registra los prompts mostrados."""
    log, it = [], iter(lines)

    def read(prompt=""):
        log.append(prompt)
        return next(it)
    return read, read, log


def test_prompts_only_user_and_password():
    read, secret, log = scripted(["netops", "SECRETO1", "", ""])    # Enter en usuario y password de los APs = los del switch
    creds = app.build_credentials(ARGS, True, read, secret, {})
    assert [(c.label, c.username, c.password, c.scope) for c in creds] == [("cli", "netops", "SECRETO1", "any")]
    assert log == ["Usuario SSH (switch raíz): ", "Password SSH (switch raíz) para 'netops': ", "Usuario access point (huawei) (Enter = 'netops'): ",
                   "Password access point (huawei) (Enter = la del switch): "], log
    assert "SECRETO1" not in repr(creds)


def test_access_point_credential_is_optional_and_scoped():
    read, secret, log = scripted(["netops", "SW-PW", "apadmin", "AP-PW"])
    sw, ap = app.build_credentials(ARGS, True, read, secret, {})
    assert (ap.label, ap.username, ap.password, ap.scope) == ("ap-huawei", "apadmin", "AP-PW", "ap:huawei") and "AP-PW" not in repr(ap)
    read, secret, _ = scripted(["netops", "SW-PW", "", "AP-PW"])    # usuario de AP vacío = el mismo del switch
    assert app.build_credentials(ARGS, True, read, secret, {})[1].username == "netops"


def test_empty_values_are_asked_again_and_give_up_after_three():
    read, secret, _ = scripted(["", "netops", "PW", "", ""])
    assert app.build_credentials(ARGS, True, read, secret, {})[0].username == "netops"
    read, secret, _ = scripted(["", "", ""])
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            app.build_credentials(ARGS, True, read, secret, {})
        raise AssertionError("debía terminar con error")
    except SystemExit as e:
        assert "No se ingresó" in str(e)


def test_eof_does_not_hang():
    def read(prompt=""):
        raise EOFError
    try:
        app.build_credentials(ARGS, True, read, read, {})
        raise AssertionError("debía terminar con error")
    except SystemExit:
        pass


def test_without_terminal_uses_environment_only():
    def boom(*a):
        raise AssertionError("no debe pedir nada por teclado sin terminal")
    env = {"NET_USER": "netops", "NET_PASSWORD": "ENV-PW", "NET_AP_USER": "apadmin", "NET_AP_PASSWORD": "ENV-AP", "NET_AP_ENABLE": "ENV-EN"}
    sw, ap = app.build_credentials(ARGS, False, boom, boom, env)
    assert (sw.username, sw.password) == ("netops", "ENV-PW") and (ap.username, ap.password, ap.secret) == ("apadmin", "ENV-AP", "ENV-EN")
    assert len(app.build_credentials(ARGS, False, boom, boom, {"NET_USER": "u", "NET_PASSWORD": "p"})) == 1
    try:
        app.build_credentials(ARGS, False, boom, boom, {"NET_USER": "u"})
        raise AssertionError("faltan variables: debía fallar")
    except SystemExit as e:
        assert "NET_USER" in str(e) and "--creds-file" in str(e)


def test_creds_file_skips_prompts():
    import tempfile
    p = os.path.join(tempfile.mkdtemp(), "c.yaml")
    open(p, "w").write("credentials:\n  - {label: a, username: u1, password: P1}\n")
    os.chmod(p, 0o600)

    def boom(*a):
        raise AssertionError("con --creds-file no se pide nada")
    creds = app.build_credentials(SimpleNamespace(creds_file=p), True, boom, boom, {})
    assert [c.label for c in creds] == ["a"]


def test_no_user_or_password_arguments_remain():
    import subprocess
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app.py")
    helptext = subprocess.run([sys.executable, script, "--help"], capture_output=True, text=True).stdout
    usage = helptext.split("Descubre")[0]
    assert usage.rstrip().endswith("[ip]"), usage                          # el único posicional es la IP
    assert "--ap-user" not in helptext and "--ap-enable" not in helptext
    r = subprocess.run([sys.executable, script, "10.0.0.1", "admin", "MiClave"], capture_output=True, text=True)
    assert r.returncode == 2 and "unrecognized arguments" in r.stderr, r.stderr   # ya no acepta user/password


def test_huawei_ap_credential_only_for_huawei_aps():
    from credentials import Credential, CredentialManager
    m = CredentialManager([Credential("cli", "u", "SW"), Credential("ap-huawei", "a", "AP", "", "ap:huawei")])
    first = lambda role, vendor: m._candidates("1.1.1.1", role, vendor)[0].label
    assert first("ap", "huawei") == "ap-huawei"       # AP Huawei: su credencial primero
    assert first("ap", "cisco") == "cli"              # AP Cisco: nunca prueba la de Huawei
    assert first("switch", "huawei") == "cli"         # switch Huawei: tampoco
    assert [c.label for c in m._candidates("1.1.1.1", "ap", "cisco")] == ["cli"]
    m.good_by_role["ap:cisco"] = "cli"                 # aprender con APs Cisco no cambia el orden para los Huawei
    assert first("ap", "huawei") == "ap-huawei"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("OK ", name)
    print("\nTODAS LAS PRUEBAS DE ENTRADA DE CREDENCIALES OK")
