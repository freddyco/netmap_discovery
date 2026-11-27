"""Exploración en paralelo (--threads): mismo resultado que la secuencial, más rápida y sin visitar un equipo dos veces."""
import contextlib
import io
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app  # noqa: E402
from credentials import Credential, CredentialManager  # noqa: E402
from test_discovery import cdp  # noqa: E402
from test_auth_rounds import AP_VER, SW_VER  # noqa: E402

N = 12
DELAY = 0.15
NET, CDP = {}, {}
root_cdp = ""
for i in range(1, N + 1):
    sw, ap = f"10.1.{i}.1", f"10.2.{i}.1"
    NET[sw] = SW_VER.format(host=f"S{i}", model="C9200L-24P-4G", sn=f"SNS{i}")
    NET[ap] = AP_VER.format(sn=f"SNAP{i}")
    root_cdp += cdp(f"S{i}.dom", sw, "cisco C9200L-24P-4G", "Switch IGMP", f"Gi1/0/{i}", "Gi1/0/48")
    CDP[sw] = (cdp("ROOT.dom", "10.0.0.1", "cisco WS-C2960X-24PS-L", "Switch IGMP", "Gi1/0/48", f"Gi1/0/{i}")
               + cdp(f"AP{i}", ap, "cisco C9120AXI-A", "Trans-Bridge", "Gi1/0/5", "Gi0")
               + cdp("SHARED.dom", "10.3.0.1", "cisco C9200L-24P-4G", "Switch IGMP", "Gi1/0/6", f"Gi1/0/{i}"))   # todos ven al mismo equipo
NET["10.0.0.1"] = SW_VER.format(host="ROOT", model="WS-C2960X-24PS-L", sn="SNROOT")
NET["10.3.0.1"] = SW_VER.format(host="SHARED", model="C9200L-24P-4G", sn="SNSHARED")
CDP["10.0.0.1"] = root_cdp
connects = {}
live = {"now": 0, "max": 0}
mx = threading.Lock()


class Fake:
    def __init__(self, ip): self.ip = ip
    def send_command(self, cmd, **k):
        time.sleep(DELAY)
        if cmd == "show version": return NET[self.ip]
        if cmd == "show cdp neighbors detail": return CDP.get(self.ip, "")
        return ""
    def disconnect(self):
        with mx: live["now"] -= 1


def connector(ip, cred, drv, timeout):
    with mx:
        connects[ip] = connects.get(ip, 0) + 1
        live["now"] += 1
        live["max"] = max(live["max"], live["now"])
    return Fake(ip)


def run(threads):
    connects.clear(); live.update(now=0, max=0)
    mgr = CredentialManager([Credential("cli", "u", "P1")], connector=connector, detector=lambda *a: None)
    ctx = {"creds": mgr, "max_depth": 3, "threads": threads, "lock": threading.RLock(),
           "sem": threading.BoundedSemaphore(threads) if threads > 1 else None, "ap_cache": {}, "vendor_cache": {},
           "visited_ips": set(), "visited_names": set(), "uplinks": [], "debug": False, "include_unknown": False, "deferred": []}
    root = {"management_ip": "10.0.0.1", "vendor": "cisco"}
    t0 = time.time()
    with contextlib.redirect_stderr(io.StringIO()):
        app.explore_switch(root, ctx, 0, is_root=True)
    return root, time.time() - t0


def count(node, key, out):
    out[node.get(key)] = out.get(node.get(key), 0) + 1
    for n in node.get("neighbors", []):
        count(n["neighbor_device"], key, out)
    return out


def test_parallel_matches_sequential_and_is_faster():
    seq, t_seq = run(1)
    par, t_par = run(6)
    serials = lambda r: sorted(k for k in count(r, "serial_number", {}) if k)
    assert serials(seq) == serials(par) and len(serials(par)) >= 2 * N + 1, (serials(par),)
    # el equipo compartido por los 12 switches se explora y aparece UNA sola vez, en ambos modos
    assert count(par, "serial_number", {}).get("SNSHARED") == 1 and count(seq, "serial_number", {}).get("SNSHARED") == 1
    assert connects["10.3.0.1"] == 1, connects["10.3.0.1"]
    assert all(v == 1 for v in connects.values()), connects            # nadie se conecta dos veces
    assert live["max"] <= 6, live                                      # respeta el tope de conexiones simultáneas
    assert t_par < t_seq / 2, (t_seq, t_par)
    print(f"PARALELO OK: secuencial {t_seq:.1f}s -> 6 hilos {t_par:.1f}s (conexiones simultáneas máx. {live['max']})")


def test_retry_rounds_run_in_parallel():
    """7 APs rechazan la 1.ª clave: el reintento con la nueva clave se hace a la vez, no uno por uno."""
    from netmiko.exceptions import NetmikoAuthenticationException
    aps = [f"10.2.{i}.1" for i in range(1, 8)]

    def conn(ip, cred, drv, timeout):
        time.sleep(DELAY)
        if ip in aps and cred.password != "P2":
            raise NetmikoAuthenticationException("rechazada")
        return Fake(ip)

    def run_retry(threads):
        mgr = CredentialManager([Credential("cli", "u", "P1")], connector=conn, detector=lambda *a: None)
        ctx = {"creds": mgr, "max_depth": 3, "threads": threads, "lock": threading.RLock(),
               "sem": threading.BoundedSemaphore(threads) if threads > 1 else None, "ap_cache": {}, "vendor_cache": {},
               "visited_ips": set(), "visited_names": set(), "uplinks": [], "debug": False, "include_unknown": False, "deferred": []}
        root = {"management_ip": "10.0.0.1", "vendor": "cisco"}
        with contextlib.redirect_stderr(io.StringIO()):
            app.explore_switch(root, ctx, 0, is_root=True)
            t0 = time.time()
            app.resolve_auth_failures(ctx, lambda role, number, mx, devs, user: ("u", "P2"))
        return root, time.time() - t0

    root_s, t_s = run_retry(1)
    root_p, t_p = run_retry(8)
    got = lambda r: sorted(k for k in count(r, "serial_number", {}) if k and k.startswith("SNAP"))
    assert got(root_s) == got(root_p) and len(got(root_p)) == N, (got(root_s), got(root_p))
    assert t_p < t_s / 2, (t_s, t_p)
    print(f"REINTENTOS EN PARALELO OK: {t_s:.1f}s -> {t_p:.1f}s")


def test_cancel_stops_quickly():
    """Cancelar (flag o Ctrl+C) corta la exploración en segundos: sin sesiones nuevas y sin esperar a toda la cola."""
    import _thread
    app.CANCEL.clear()
    threading.Timer(0.5, app.CANCEL.set).start()
    root, t = run(2)                                   # sin cancelar tardaría ~10 s con 2 hilos
    assert t < 3, t
    notes = [n for n in [root] + [x["neighbor_device"] for x in root.get("neighbors", [])] if n.get("note") == "cancelado por el usuario"]
    assert notes, "los equipos sin explorar deben quedar marcados"
    app.CANCEL.clear()
    # Ctrl+C mientras el hilo principal espera a los hijos
    threading.Timer(0.5, _thread.interrupt_main).start()
    t0 = time.time()
    try:
        run(2)
        raise AssertionError("debía interrumpirse")
    except KeyboardInterrupt:
        assert time.time() - t0 < 3, time.time() - t0
    finally:
        app.CANCEL.clear()
    print("CANCELACION OK")


if __name__ == "__main__":
    test_cancel_stops_quickly()
    test_parallel_matches_sequential_and_is_faster()
    test_retry_rounds_run_in_parallel()
