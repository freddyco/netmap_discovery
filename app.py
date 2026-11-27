#!/usr/bin/env python3
"""
Descubrimiento multivendor de vecinos (CDP/LLDP). Vendors soportados: Cisco, Huawei.

Uso:
    python app.py IP [--creds-file creds.yaml] [--max-auth-tries 3] [--no-prompt]
                  --vendor cisco|huawei|juniper|fs [--uplink Gi1/0/48 --uplink Gi1/0/47]
                  [--output salida.json] [--max-depth 10] [--include-unknown] [--debug]

Usuario y password se piden por teclado (el password no se muestra) y no van en la línea de comandos.
Sin terminal interactiva se leen de NET_USER / NET_PASSWORD (y NET_AP_USER / NET_AP_PASSWORD / NET_AP_ENABLE).
"""
import argparse
import getpass
import json
import os
import re
import sys
import time
import webbrowser
import contextlib
from netmiko.exceptions import NetmikoTimeoutException
import threading
from concurrent.futures import ThreadPoolExecutor, wait as futures_wait

from credentials import Credential, CredentialManager, load_credentials_file
from drivers import DRIVERS, get_driver
from drivers.base import MGMT_ADDRESS_HINTS, short_name

CANCEL = threading.Event()            # el usuario canceló (Ctrl+C o respuesta "c" al aviso de duración): nadie abre sesiones nuevas
INPUT_LOCK = threading.Lock()         # una sola pregunta por teclado a la vez (menús, contraseñas y aviso de duración)
WATCHDOG_AFTER = 180                  # segundos hasta preguntar si se sigue esperando (y cada tanto después)
_prompt_open = {"v": False}
THREAD_CHOICES = (8, 16)   # opciones del menú inicial (la primera es la predeterminada)
THREADS = THREAD_CHOICES[0]   # conexiones SSH simultáneas (más hilos = más rápido, pero más fallos de conexión pasajeros en Windows/equipos lentos; --threads 4 = más prudente)
MAX_DEPTH = 10  # niveles de switches explorados por debajo del root (root = 0)


def seen_by(n):
    """Protocolos que vieron a este vecino, como lista (por defecto, el de la entrada). Acepta 'cdp+lldp'."""
    v = n.get("discovered_by") or n.get("protocol")
    return v.split("+") if isinstance(v, str) else list(v)


# Antenas P2P (Ubiquiti): se listan como equipo pero NO se entra por SSH; lo que se ve en su mismo puerto está detrás de ellas.
ANTENNA_WORDS = ("nanobeam", "nanostation", "powerbeam", "litebeam", "airfiber")


def is_antenna(n):
    d = n["neighbor_device"]
    text = " ".join(str(d.get(k) or "") for k in ("platform", "model", "device_id")).lower()
    return any(w in text for w in ANTENNA_WORDS)


def tag_antennas(found):
    """Los vecinos que son antenas P2P pasan a device_type 'antenna' y vendor 'ubiquiti' (CDP los anuncia como Cisco/AP)."""
    for n in found:
        if is_antenna(n):
            n["neighbor_device"]["device_type"], n["neighbor_device"]["vendor"] = "antenna", "ubiquiti"
    return found


def hang_behind_antennas(found, behind_of, drv):
    """Lo que se ve en el MISMO puerto que antenas P2P está detrás de ellas. Con una antena: switch/AP cuelgan de ella. Con varias (los dos
    extremos del enlace RF): se encadenan en el orden en que aparecen (antena1 -> antena2 -> ... -> switch/AP); el orden entre antenas no importa.
    Solo la primera antena queda como vecino directo del puerto; el resto se cuelga mediante behind_of."""
    by_port = {}
    for n in found:
        by_port.setdefault(drv.norm_intf(n["interface"]), []).append(n)
    removed = []
    for items in by_port.values():
        ants = [n for n in items if n["neighbor_device"]["device_type"] == "antenna"]
        others = [n for n in items if n["neighbor_device"]["device_type"] in ("switch", "ap")]
        if not ants or not others and len(ants) < 2:
            continue
        key = lambda n: short_name(n["neighbor_device"]["device_id"])
        for i, ant in enumerate(ants):
            nxt = [ants[i + 1]] if i + 1 < len(ants) else others
            if nxt:
                behind_of.setdefault(key(ant), []).extend(nxt)
        removed += ants[1:] + others
    return [n for n in found if not any(n is r for r in removed)]


def compare_protocols(found, drv):
    """
    Compara lo descubierto por CDP con lo descubierto por LLDP, puerto por puerto.
    LLDP tiene prioridad: nunca se reenvía entre switches, así que un vecino LLDP switch/AP en un puerto es el
    vecino directo. CDP sí lo reenvían los switches que no lo hablan (Juniper, Huawei): los vecinos CDP de ese
    mismo puerto están detrás del vecino LLDP.
    Devuelve (vecinos_directos, descartados, filas, detras) con 'filas' = [(puerto, cdp, lldp, decisión)] y
    'detras' = {nombre_corto_del_vecino_directo: [vecinos CDP que hay detrás]}. Si en un puerto hay más de un
    vecino LLDP no se sabe detrás de cuál está cada CDP: no se toca nada.
    """
    by_port = {}
    for n in found:
        by_port.setdefault(drv.norm_intf(n["interface"]), []).append(n)
    kept, dropped, rows, behind = [], [], [], {}
    for port, items in by_port.items():
        lldp = [n for n in items if "lldp" in seen_by(n) and n["neighbor_device"]["device_type"] in ("switch", "ap")]
        cdp = [n for n in items if seen_by(n) == ["cdp"]]       # solo CDP: pudo ser reenviado por otro switch
        if len(lldp) == 1 and cdp:
            names = lambda ns: ", ".join(short_name(n["neighbor_device"]["device_id"]) for n in ns)
            rows.append((items[0]["interface"], names(cdp), names(lldp), f"directo: {names(lldp)} · detrás: {names(cdp)}"))
            kept += [n for n in items if n not in cdp]
            dropped += cdp
            behind[short_name(lldp[0]["neighbor_device"]["device_id"])] = cdp
        else:
            kept += items
    kept.sort(key=lambda n: found.index(n))
    return kept, dropped, rows, behind


def drop_transparent_neighbors(found, drv):
    kept, dropped, _, _ = compare_protocols(found, drv)
    return kept, dropped


_ABBR = [(r"^Ten-GigabitEthernet", "XGE"),                       # Comware (FS/H3C): Ten-GigabitEthernet = XGE
         (r"^TenGigabitEthernet", "Te"), (r"^TwentyFiveGigE", "Twe"), (r"^Forty(?:GigabitEthernet|GigE)", "Fo"), (r"^HundredGigE", "Hu"),
         (r"^XGigabitEthernet", "XGE"), (r"^MultiGigabitEthernet", "MGE"), (r"^GigabitEthernet", "Gi"), (r"^FastEthernet", "Fa"),
         (r"^Port-channel", "Po"), (r"^Bridge-Aggregation", "BAGG")]


def _join_sfp(items, key):
    """SFP de varios puertos -> 'LX, SX' (mismo orden que las interfaces; '-' = ese puerto no tiene SFP). None si ninguno tiene."""
    vals = [(i or {}).get(key) for i in (items or [])]
    return ", ".join(v or "-" for v in vals) if any(vals) else None


def short_intf(name):
    """Nombre uniforme de interfaz para el JSON: GigabitEthernet1/0/23 -> Gi1/0/23, TenGigabitEthernet1/1/1 -> Te1/1/1,
    XGigabitEthernet0/0/1 -> XGE0/0/1. Lo que no tiene abreviatura conocida (ge-0/0/1, 10GE1/0/4, MultiGE0/0/0) queda igual."""
    n = (name or "").strip()
    for pat, ab in _ABBR:
        if re.match(pat, n, re.I):
            return re.sub(pat, ab, n, count=1, flags=re.I)
    return n


def abbr_intf(name):
    """Forma comparable (minúsculas) de un puerto: Gi1/0/1 y GigabitEthernet1/0/1 -> 'gi1/0/1'."""
    return short_intf(name).lower()


def dedupe_neighbors(neighbors):
    """Une entradas repetidas del mismo equipo (LACP / EtherChannel) en una sola."""
    seen = {}
    for n in neighbors:
        key = short_name(n["neighbor_device"]["device_id"])
        if key in seen:
            first = seen[key]
            first["discovered_by"] = sorted(set(seen_by(first)) | set(seen_by(n)))   # 'cdp' < 'lldp'; se pasa a texto al final
            first.setdefault("all_interfaces", [first["interface"]])
            first["neighbor_device"].setdefault("all_port_ids", [first["neighbor_device"].get("port_id")])
            if n["interface"] not in first["all_interfaces"]:
                first["all_interfaces"].append(n["interface"])
                first["neighbor_device"]["all_port_ids"].append(n["neighbor_device"].get("port_id"))   # mismo orden que all_interfaces
        else:
            seen[key] = n
    return list(seen.values())


PORT_CHANNEL_RE = re.compile(r"^(?:po\d|port-?channel|eth-trunk|ae\d|bagg|ragg|trunk|lag)", re.I)


def lldp_by_port(found, norm):
    """{puerto normalizado: ['hostname [modelo]', ...]} con lo que LLDP ve en cada puerto (ayuda a reconocer el uplink en el menú)."""
    out = {}
    for n in found:
        if "lldp" not in seen_by(n):
            continue
        d = n["neighbor_device"]
        text = (d.get("device_id") or "?") + (f" [{d.get('model') or d.get('platform')}]" if (d.get("model") or d.get("platform")) else "")
        out.setdefault(norm(n["interface"]), []).append(text)
    return out


def pick_threads(read=input):
    """Menú numerado de hilos (conexiones SSH simultáneas). Enter = la primera opción (predeterminada)."""
    print("\nConexiones SSH simultáneas:")
    for i, n in enumerate(THREAD_CHOICES, 1):
        print(f"  {i}) {n}" + ("  (por defecto)" if i == 1 else ""))
    while True:
        try:
            sel = read("Número de opción (Enter = 1): ").strip()
        except EOFError:
            return THREAD_CHOICES[0]
        if not sel:
            return THREAD_CHOICES[0]
        if sel.isdigit() and 1 <= int(sel) <= len(THREAD_CHOICES):
            return THREAD_CHOICES[int(sel) - 1]
        print(f"[WARN] Escribe un número del 1 al {len(THREAD_CHOICES)}.")


def pick_uplinks(interfaces, lldp=None, norm=lambda x: x):
    """Menú interactivo. 'interfaces' = [(nombre, up)]; 'lldp' = lldp_by_port(...) para mostrar hostname y modelo del vecino LLDP de cada puerto.
    Devuelve los nombres a descartar."""
    interfaces = [(n, up) for n, up in interfaces if not PORT_CHANNEL_RE.match(n)]   # los port-channel no se listan
    names = [n for n, _ in interfaces]
    width = max([len(n) for n in names] or [0])
    print("\nInterfaces del switch raíz ([up] = con enlace activo; a la derecha, el vecino que ve LLDP en ese puerto):")
    for idx, (name, up) in enumerate(interfaces, 1):
        seen = (lldp or {}).get(norm(name))
        print(f"  {idx:>3}) {name:<{width}}  {'[up]' if up else '    '}" + (f"  LLDP: {'; '.join(seen)}" if seen else ""))
    print("""

    Escribe las interfaces Uplink (para descartarlas en la navegación).
    Si el uplink usa varios cables (port-channel), sepáralos con coma. Ejemplos:
    
    48            -> descarta la interfaz nº 48 de la lista
    47,48         -> descarta las nº 47 y 48
    Gi1/0/48      -> también vale el nombre (en Huawei, p. ej. XGE0/0/1)
    (es obligatorio indicar al menos un uplink; se vuelve a preguntar hasta que lo escribas)""")
    known = {norm(n).lower(): n for n in names}
    while True:                              # no hay "ninguna": sin uplink se exploraría hacia arriba sin sentido
        with INPUT_LOCK:
            try:
                sel = input("Uplink(s): ").strip()
            except EOFError:
                sys.exit("[ERROR] No se pudo leer el uplink (entrada cerrada). Ejecuta la aplicación en una consola interactiva.")
        chosen = []
        for tok in filter(None, (t.strip() for t in sel.split(","))):
            if tok.isdigit():
                if 1 <= int(tok) <= len(names):
                    chosen.append(names[int(tok) - 1])
                else:
                    print(f"[WARN] '{tok}' fuera de rango (1-{len(names)}), ignorado.")
            elif not names or norm(tok).lower() in known:
                chosen.append(known.get(norm(tok).lower(), tok))
            else:
                print(f"[WARN] '{tok}' no es una interfaz de la lista, ignorado.")
        if chosen:
            print(f"[INFO] Uplink(s) a descartar: {', '.join(chosen)}")
            return chosen
        print("[WARN] Debes indicar al menos una interfaz uplink.")


# -----------------------
# Descubrimiento
# -----------------------
def run_jobs(jobs, workers, name="explora"):
    """Ejecuta funciones sin argumentos, en paralelo si workers > 1. La espera es por tramos de 0,5 s para que Ctrl+C
    (que en Windows no interrumpe una espera sin plazo) y la cancelación funcionen; al cancelar no se espera a los hilos."""
    if workers <= 1:
        for j in jobs:
            if CANCEL.is_set():
                break
            j()
        return
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix=name)
    try:
        pending = {pool.submit(j) for j in jobs}
        while pending and not CANCEL.is_set():
            done, pending = futures_wait(pending, timeout=0.5)
            for f in done:
                f.result()                                  # propaga cualquier excepción de un hilo
    finally:
        pool.shutdown(wait=not CANCEL.is_set() and sys.exc_info()[0] is None, cancel_futures=True)


def rec(ctx, who, name, t_start):
    """Registra cuánto tardó una fase de un equipo (para el resumen de tiempos de --debug)."""
    if ctx.get("timings") is not None:
        now = time.time()
        ctx["timings"].append((who, name, t_start - ctx.get("t0", t_start), now - t_start))


@contextlib.contextmanager
def phase(ctx, who, name):
    t = time.time()
    try:
        yield
    finally:
        rec(ctx, who, name, t)


@contextlib.contextmanager
def timed_slot(ctx, who):
    """Como slot(), pero registra cuánto se esperó por un cupo de conexión."""
    t, sem = time.time(), ctx.get("sem")
    if sem:
        sem.acquire()
    rec(ctx, who, "espera de cupo", t)
    try:
        yield
    finally:
        if sem:
            sem.release()


PHASE_ORDER = ["espera de cupo", "conexión", "datos del equipo", "vecinos", "menú uplink (espera humana)", "SFP", "PoE", "datos del AP", "cierre (segundo plano)", "bajada a vecinos"]


def print_timings(ctx, total):
    """Resumen de tiempos por equipo y por fase (solo con --debug). 'inicio→fin' es el reloj de pared desde que arrancó la exploración."""
    rows = ctx.get("timings") or []
    if not rows:
        return
    names = ctx.get("tm_names", {})
    by_dev = {}
    for who, name, start, dur in rows:
        by_dev.setdefault(who, []).append((name, start, dur))
    print(f"\n=== Tiempos por equipo (total {total:.1f} s; 'bajada a vecinos' incluye todo lo que hay debajo, no se suma) ===")
    for who, items in sorted(by_dev.items(), key=lambda kv: min(s for _, s, _ in kv[1])):
        a, b = min(s for _, s, _ in items), max(s + d for _, s, d in items)
        parts = " | ".join(f"{n} {sum(d for nn, _, d in items if nn == n):.1f}" for n in PHASE_ORDER if any(nn == n for nn, _, _ in items))
        print(f"  {who:<15} {names.get(who, ''):<28} {a:6.1f}→{b:6.1f} s  {parts}")
    print("=== Suma por fase (segundos acumulados de todos los equipos; con hilos, la suma supera al total) ===")
    for n in PHASE_ORDER:
        if n == "bajada a vecinos":
            continue
        vals = [d for _, nn, _, d in rows if nn == n]
        if vals:
            print(f"  {n:<30} total {sum(vals):7.1f} s   equipos {len(vals):3d}   promedio {sum(vals) / len(vals):5.1f} s   máx {max(vals):5.1f} s")


def close_conn(ctx, conn, who):
    """Cierra la sesión SSH. Con hilos se hace en segundo plano: el cierre de algunos equipos (APs Huawei) tarda segundos y bloqueaba
    al hilo (y su cupo) sin necesidad, porque ya se leyó todo. Sin hilos (secuencial/pruebas) se cierra en el acto."""
    def run():
        t = time.time()
        try:
            conn.disconnect()
        except Exception:
            pass
        rec(ctx, who, "cierre (segundo plano)", t)
    if ctx.get("sem"):
        threading.Thread(target=run, daemon=True, name="cierre").start()
    else:
        run()


def slot(ctx):
    """Cupo de conexiones SSH simultáneas (--threads). Sin cupo en ctx (tests) no limita."""
    return ctx.get("sem") or contextlib.nullcontext()


def lock(ctx):
    return ctx.get("lock") or contextlib.nullcontext()


def resolve_driver(nd, ctx, role="switch"):
    """Vendor conocido por el vecino (CDP/LLDP) o, si no, autodetectado por SSH."""
    vendor = nd.get("vendor")
    if not vendor:
        ip = nd["management_ip"]
        if ip not in ctx["vendor_cache"]:
            with slot(ctx):
                found = ctx["creds"].detect(ip, role)
            if found or ctx["creds"].last_failure != "auth":
                ctx["vendor_cache"][ip] = found   # un rechazo de autenticación NO se cachea: se reintentará
            return get_driver(found), found
        vendor = ctx["vendor_cache"][ip]
    return get_driver(vendor), vendor


# -----------------------
# Fallos de autenticación: se acumulan y se reintentan por rondas
# -----------------------
_ROLE_ES = {"switch": "switches", "ap": "access points"}


def defer_auth_failure(ctx, nd, kind, depth, exclude_ports, is_root, via):
    """Encola un equipo que rechazó la autenticación (NetmikoAuthenticationException) para la siguiente ronda."""
    ip = nd["management_ip"]
    entry = {"nd": nd, "kind": kind, "model": nd.get("model") or nd.get("platform"), "role": kind, "depth": depth, "exclude_ports": list(exclude_ports),
             "is_root": is_root, "via": via, "ip": ip, "vendor": nd.get("vendor"),
             "name": nd.get("device_id") or nd.get("hostname") or ip}
    with lock(ctx):
        ctx.setdefault("deferred", []).append(entry)
        ctx["auth_fail_count"] = ctx.get("auth_fail_count", 0) + 1
        count = ctx["auth_fail_count"]
    print(f"[AUTH-FAIL] #{count} {ip} {entry['name']} ({kind}) vía {via}", file=sys.stderr)


def _summary(e):
    return {"ip": e["ip"], "name": e["name"], "role": e["role"], "vendor": e["vendor"], "model": e.get("model"), "via": e["via"]}


def _what(e):
    """'Huawei AirEngine6776-57T' / 'Cisco C9120AXI' / 'equipo' (lo que se sabe del equipo que rechazó la credencial)."""
    vendor = (e.get("vendor") or "").capitalize()
    return " ".join(x for x in (vendor, e.get("model")) if x) or "modelo desconocido"


def retry_entry(e, ctx):
    if e["kind"] == "ap":
        explore_ap(e["nd"], ctx, via=e["via"])
    else:
        explore_switch(e["nd"], ctx, e["depth"], e["exclude_ports"], e["is_root"], via=e["via"], retry=True)


APP_DIR = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(APP_DIR, "output")


def out_path(name):
    """Ruta de un archivo generado (debug_*.txt, JSON). Siempre dentro de <proyecto>/output/, no en el directorio desde
    donde se lanza el script, y con un .gitignore interno ('*') para que nunca se suba a git. Una ruta con carpeta se respeta."""
    if os.path.dirname(name):
        return name
    os.makedirs(OUT_DIR, exist_ok=True)
    marker = os.path.join(OUT_DIR, ".gitignore")
    if not os.path.exists(marker):
        with open(marker, "w", encoding="utf-8") as fh:
            fh.write("# Salidas del descubrimiento: pueden contener datos sensibles\n*\n")
    return os.path.join(OUT_DIR, name)


def default_ask_password(role, number, max_tries, devices, username):
    """Pide usuario y contraseña para el intento nº 'number'. Devuelve (usuario, password) o None si no hay más."""
    print(f"\n[AUTH] Credencial nº {number} de {max_tries} para {len(devices)} {_ROLE_ES.get(role, role)} que "
          "rechazaron la anterior. Se probará en todos ellos; no se vuelve a preguntar.", file=sys.stderr)
    kinds = {}
    for d in devices:
        kinds[_what(d)] = kinds.get(_what(d), 0) + 1
    print("       Tipos de equipo: " + ", ".join(f"{n} × {k}" for k, n in sorted(kinds.items())), file=sys.stderr)
    with INPUT_LOCK:
        try:
            user = input(f"Usuario [{username}] (Enter = mantener): ").strip() or username
        except EOFError:
            return None
        password = getpass.getpass(f"Password de '{user}' (Enter = no usar más credenciales alternativas): ")
    return (user, password) if password else None


def resolve_auth_failures(ctx, ask_password, report=None, final=True):
    """
    Terminado el recorrido con la(s) credencial(es) configurada(s):
      1) muestra TODOS los equipos que rechazaron la autenticación (y cuántos son);
      2) pide usuario y contraseña siguientes UNA vez por tipo de equipo y la aplica a esos equipos;
      3) repite con la 3.ª contraseña si algunos siguen fallando (tope: max_tries intentos por equipo).
    Devuelve el reporte (sin passwords) que se guarda en el JSON.
    """
    mgr = ctx["creds"]
    report = report if report is not None else {"rounds": [], "unreachable": []}
    round_no = len(report["rounds"])
    if ctx.get("no_more_prompts"):
        ask_password = None
    while ctx.get("deferred"):
        round_no += 1
        pending, ctx["deferred"] = ctx["deferred"], []
        report["rounds"].append({"round": round_no, "failed_count": len(pending),
                                 "failed": [_summary(e) for e in pending]})
        print(f"\n[AUTH] Ronda {round_no}: {len(pending)} equipo(s) rechazaron la autenticación "
              "(NetmikoAuthenticationException):", file=sys.stderr)
        for e in pending:
            print(f"   - {e['ip']:<15} {e['name']:<30} {e['role']:<7} {_what(e):<28} vía {e['via']}", file=sys.stderr)

        revived = set()
        if ask_password:
            for role in sorted({e["role"] for e in pending}):
                devices = [e for e in pending if e["role"] == role and mgr.attempts_left(e["ip"]) > 0]
                if not devices or mgr.extras_count(role) >= mgr.max_tries - 1:
                    continue
                number = mgr.extras_count(role) + 2
                answer = ask_password(role, number, mgr.max_tries, devices, mgr.username_for(role))
                # respuesta: (usuario, password) o solo password (se mantiene el usuario)
                user, password = answer if isinstance(answer, tuple) else (None, answer)
                if not password:                      # Enter vacío: no más credenciales alternativas
                    ask_password = None
                    ctx["no_more_prompts"] = True
                    break
                mgr.add_extra(role, password, user)
                revived.add(role)

        retry = [e for e in pending if e["role"] in revived and mgr.attempts_left(e["ip"]) > 0]
        report["unreachable"] += [_summary(e) for e in pending if e not in retry]
        # los reintentos también van en paralelo; los que vuelvan a fallar quedan en ctx["deferred"] para la siguiente ronda
        run_jobs([lambda e=e: retry_entry(e, ctx) for e in retry], min(ctx.get("threads", 1), len(retry)), "reintento")
        if CANCEL.is_set():
            break
    if final:
        print_unreachable(report)
    return report


def finish_discovery(ctx, ask):
    """Rondas de contraseñas y, después, cuelga los equipos de detrás de los que siguen sin poder explorarse."""
    report = None
    while True:
        report = resolve_auth_failures(ctx, ask, report, final=False)
        if not ctx.get("pending_behind"):
            break
        flush_pending_behind(ctx)
        if not ctx.get("deferred") and not ctx.get("pending_behind"):
            break
    print_unreachable(report)
    return report


def print_unreachable(report):
    if report["unreachable"]:
        print(f"\n[AUTH] Sin acceso por autenticación: {len(report['unreachable'])} equipo(s):", file=sys.stderr)
        for e in report["unreachable"]:
            print(f"   - {e['ip']:<15} {e['name']:<30} {e['role']:<7} {_what(e)}", file=sys.stderr)


def _who(n):
    """Un vecino como (IP)(puerto local)[nombre][modelo] para los mensajes."""
    d = n["neighbor_device"]
    return f"({d.get('management_ip') or '-'})({short_intf(n['interface'])})[{d.get('device_id') or '-'}][{d.get('model') or d.get('platform') or '-'}]"


def explore_ap(nd, ctx, via=""):
    ip, drv = nd["management_ip"], get_driver(nd.get("vendor"))
    if CANCEL.is_set():
        nd["note"] = "cancelado por el usuario"
        return
    if not drv:
        nd["note"] = f"serial de AP no soportado para vendor '{nd.get('vendor') or 'desconocido'}'"
        return
    nd.pop("error", None)
    if ip not in ctx["ap_cache"]:
        with timed_slot(ctx, ip):
            with phase(ctx, ip, "conexión"):
                conn = ctx["creds"].connect(ip, drv, "ap")
            info = None
            if conn:
                try:
                    with phase(ctx, ip, "datos del AP"):
                        info = drv.get_ap_info(conn, known_model=nd.get("model") or nd.get("platform"))
                finally:
                    close_conn(ctx, conn, ip)
        if not conn and ctx["creds"].last_failure == "auth":      # no se cachea: se reintentará con otra contraseña
            nd["serial_number"] = None
            nd["error"] = "authentication failed"
            defer_auth_failure(ctx, nd, "ap", 0, (), False, via)
            return
        ctx["ap_cache"][ip] = info
    info = ctx["ap_cache"][ip]
    if info is None:
        nd["serial_number"] = None
        nd["error"] = "SSH connection failed"
        return
    nd["auth_profile"] = ctx["creds"].good_by_ip.get(ip)
    nd["serial_number"] = info.get("serial_number")
    nd["model"] = info.get("model") or nd.get("model")  # respaldo: modelo anunciado por el vecino
    missing = [k for k in ("serial_number", "model") if not nd.get(k)]
    if missing:
        who = [f"nombre: {nd.get('hostname') or nd.get('device_id')}" if (nd.get("hostname") or nd.get("device_id")) else None,
               f"modelo (LLDP/CDP): {nd.get('model')}" if nd.get("model") else None,
               f"visto desde: {via}" if via else None]
        print(f"[WARN] AP {ip}: no se encontró {' ni '.join(missing)}. " + " | ".join(x for x in who if x)
              + ". Ejecuta con --debug para guardar la salida.", file=sys.stderr)
        if ctx["debug"] and info.get("raw"):
            with open(out_path(f"debug_ap_{ip}.txt"), "w", encoding="utf-8") as fh:
                for cmd, out in info["raw"].items():
                    fh.write(f"##### {cmd} #####\n{out}\n")


def explore_switch(nd, ctx, depth, exclude_ports=(), is_root=False, via="(root)", retry=False):
    """Rellena 'nd' (info del equipo + vecinos) y baja recursivamente."""
    ip = nd.get("management_ip")
    if not ip:
        return
    if CANCEL.is_set():
        nd["note"] = "cancelado por el usuario"
        return
    if depth > ctx["max_depth"]:
        nd["explored"] = False  # límite alcanzado: queda sin serial a propósito, pero ahora se ve
        return
    with lock(ctx):                                    # revisar y reservar la IP en un solo paso: dos padres pueden ver al mismo equipo a la vez
        if ip in ctx["visited_ips"] and not (is_root or retry):
            nd["note"] = "already_visited"
            return
        ctx["visited_ips"].add(ip)
    nd.pop("error", None)
    ctx["creds"].last_failure = None
    drv, vendor = resolve_driver(nd, ctx)
    if not drv:
        if ctx["creds"].last_failure == "auth":        # la autodetección fue rechazada: se reintentará
            nd["error"] = "authentication failed"
            defer_auth_failure(ctx, nd, "switch", depth, exclude_ports, is_root, via)
        else:
            nd["note"] = f"sin driver para vendor '{vendor or 'desconocido'}' (ver drivers/)"
        return

    t_w = time.time()
    ctx["sem"].acquire() if ctx.get("sem") else None           # cupo de conexión: se libera al cerrar la sesión (antes de bajar a los hijos)
    rec(ctx, ip, "espera de cupo", t_w)
    with phase(ctx, ip, "conexión"):
        conn = ctx["creds"].connect(ip, drv, "switch")
    if not conn:
        ctx["sem"].release() if ctx.get("sem") else None
        nd["error"] = "SSH connection failed"
        if ctx["creds"].last_failure == "auth":
            nd["error"] = "authentication failed"
            defer_auth_failure(ctx, nd, "switch", depth, exclude_ports, is_root, via)
        return
    poe, poe_ports = None, {}
    try:
        with phase(ctx, ip, "datos del equipo"):
            info, raw = drv.get_device_info(conn)
        if ctx.get("tm_names") is not None:
            ctx["tm_names"][ip] = info.get("hostname") or ""
        drv.last_sfp_debug = []
        sfp = None
        with phase(ctx, ip, "vecinos"):
            found = tag_antennas(drv.get_neighbors(conn))
        if is_root and ctx["uplinks"] is None:
            with phase(ctx, ip, "menú uplink (espera humana)"):
                ctx["uplinks"] = pick_uplinks(drv.list_interfaces(conn), lldp_by_port(found, drv.norm_intf), drv.norm_intf) if sys.stdin.isatty() else []
        if is_root:
            exclude_ports = ctx["uplinks"] or []
        parent = nd.get("_parent_name")
        if not is_root and parent and getattr(drv, "own_view_uplink", False):
            # El puerto que el padre cree ver (Junos anuncia el ifIndex) no es fiable: el uplink real es el puerto de ESTE equipo
            # donde aparece el switch padre como vecino LLDP.
            mine = [n for n in found if short_name(n["neighbor_device"]["device_id"]) == short_name(parent)]
            # EtherChannel/LAG: varios puertos físicos hacia el padre. Se ordenan igual que las interfaces del padre (por el puerto
            # remoto que anuncia cada uno) para que cada línea del diagrama una la pareja correcta.
            order = {abbr_intf(p): i for i, p in enumerate(nd.get("_parent_ifaces") or [])}
            mine.sort(key=lambda n: order.get(abbr_intf(n["neighbor_device"].get("port_id")), len(order)))
            ups = []
            for n in mine:
                if n["interface"] not in ups:
                    ups.append(n["interface"])
            if ups:
                if nd.get("port_id") != ups[0]:
                    print(f"[INFO] {ip}: uplink hacia {parent} corregido: {nd.get('port_id')} -> {ups[0]}", file=sys.stderr)
                nd["port_id"] = ups[0]
                if len(ups) > 1:
                    nd["all_port_ids"] = ups
                else:
                    nd.pop("all_port_ids", None)
                exclude_ports = list(exclude_ports) + [p for p in ups if p not in exclude_ports]
            else:
                print(f"[WARN] {ip}: no se encontró a {parent} entre los vecinos LLDP; el puerto de uplink puede ser incorrecto.",
                      file=sys.stderr)
        t_sfp = time.time()
        if not is_root and nd.get("port_id"):      # SFP de CADA puerto físico de este switch hacia su padre (EtherChannel = varios)
            sfp = []
            for port in (nd.get("all_port_ids") or [nd["port_id"]]):
                try:
                    sfp.append(drv.get_port_sfp(conn, port, raw) if port else None)
                except Exception as e:             # un fallo aquí no debe impedir seguir descubriendo
                    sfp.append(None)
                    print(f"[WARN] {ip}: no se pudo leer el transceptor de {port}: {type(e).__name__}", file=sys.stderr)
        local_sfp = {}                     # SFP en los puertos de ESTE switch (lado origen); la conexión se cierra al salir
        for n in found:
            if n["neighbor_device"]["device_type"] in ("switch", "antenna") and n["interface"] not in local_sfp:
                try:
                    local_sfp[n["interface"]] = drv.get_port_sfp(conn, n["interface"], raw)
                except Exception as e:
                    local_sfp[n["interface"]] = None
                    print(f"[WARN] {ip}: no se pudo leer el transceptor de {n['interface']}: {type(e).__name__}", file=sys.stderr)
        rec(ctx, ip, "SFP", t_sfp)
        t_poe = time.time()
        # PoE de cada switch (presupuesto, consumo, libre) y consumo de cada AP conectado
        try:
            poe = drv.get_poe(conn, raw)
        except Exception as e:
            print(f"[WARN] {ip}: no se pudo leer el PoE: {type(e).__name__}", file=sys.stderr)
        ap_ports = [m for n in found if n["neighbor_device"]["device_type"] == "ap" for m in (n.get("all_interfaces") or [n["interface"]]) if m]
        if ap_ports:
            try:
                poe_ports = drv.get_poe_ports(conn, ap_ports, raw)
            except Exception as e:
                print(f"[WARN] {ip}: no se pudo leer el PoE por puerto: {type(e).__name__}", file=sys.stderr)
        rec(ctx, ip, "PoE", t_poe)
    finally:
        close_conn(ctx, conn, ip)
        ctx["sem"].release() if ctx.get("sem") else None

    info["model"] = info.get("model") or nd.get("model")  # respaldo: lo que anunció el vecino
    missing = [k for k in ("serial_number", "model") if not info.get(k)]
    if missing:
        print(f"[WARN] No se encontró {' ni '.join(missing)} en {ip} ({drv.name}). "
              "Ejecuta con --debug para guardar la salida.", file=sys.stderr)
        if ctx["debug"]:
            with open(out_path(f"debug_{ip}.txt"), "w", encoding="utf-8") as fh:
                for cmd, out in raw.items():
                    fh.write(f"##### {cmd} #####\n{out}\n")
    if info.get("hostname"):
        with lock(ctx):
            ctx["visited_names"].add(short_name(info["hostname"]))

    main_fields = {"hostname": info.get("hostname"), "management_ip": ip, "vendor": drv.name,
                   "model": info.get("model"), "serial_number": info.get("serial_number"),
                   "software_version": info.get("software_version"),
                   "auth_profile": ctx["creds"].good_by_ip.get(ip)}
    if not is_root:
        main_fields["device_type"] = "switch"
        main_fields["port_sfp_model"] = _join_sfp(sfp, "model")
    if poe:
        main_fields["poe_used_w"] = poe["used_w"]
        main_fields["poe_available_w"] = poe["available_w"]
        main_fields["poe_budget_w"] = poe["budget_w"]
    rest = {k: v for k, v in nd.items() if k not in main_fields and k not in ("device_id", "platform")}
    nd.clear()
    nd.update(main_fields)
    nd.update(rest)

    skip_ports = {drv.norm_intf(p) for p in exclude_ports}
    # los puertos excluidos (uplink indicado por el usuario o por el que llegamos) no se revisan ni se avisan
    unmatched = [u for u in getattr(drv, "last_unmatched", [])
                 if drv.norm_intf(u[0]["interface"]) not in skip_ports and u[0]["neighbor_device"]["device_type"] != "antenna"]
    for cdp_n, same_port, lldp_total in unmatched:
        d = cdp_n["neighbor_device"]
        seen_lldp = (f"Con LLDP veo {'; '.join(_who(l) for l in same_port)}" if same_port
                     else ("Con LLDP no obtuve ningún vecino en todo este switch: 'show lldp neighbors detail' vino vacío o con un formato "
                           "que no reconozco (ejecuta con --debug y revisa output/debug_neighbors_%s.txt)" % ip) if lldp_total == 0
                     else f"Con LLDP no veo nada en ese puerto ({lldp_total} vecino(s) LLDP en total)")
        print(f"[INFO] {ip}: {_who(cdp_n)} se ve con CDP pero no con LLDP. {seen_lldp}.", file=sys.stderr)
    if ctx["debug"] and getattr(drv, "last_sfp_debug", None):
        with open(out_path(f"debug_sfp_{ip}.txt"), "w", encoding="utf-8") as fh:
            for cmd, out in drv.last_sfp_debug:
                fh.write(f"##### {cmd} #####\n{out}\n")
    if ctx["debug"] and getattr(drv, "last_raw", None):
        with open(out_path(f"debug_neighbors_{ip}.txt"), "w", encoding="utf-8") as fh:
            for cmd, out in drv.last_raw.items():
                fh.write(f"##### {cmd} #####\n{out}\n")
            fh.write("##### vecinos solo-CDP sin pareja LLDP #####\n")
            for cdp_n, same_port, _ in unmatched:
                d = cdp_n["neighbor_device"]
                fh.write(f"{d['device_id']} ip={d.get('management_ip')} puerto={cdp_n['interface']} "
                         f"remoto={d.get('port_id')} | LLDP en ese puerto: {[_who(l) for l in same_port]}\n")
    if getattr(drv, "last_lldp_enabled", True) is False:
        print(f"[WARN] {ip} ({drv.name}): LLDP no está activo (en Cisco: 'lldp run'). Sin LLDP no se ven los switches que no "
              "hablan CDP (Juniper, Huawei) y los equipos que hay detrás de ellos pueden quedar colgando de este switch.",
              file=sys.stderr)
    found, behind, _rows, behind_of = compare_protocols(found, drv)
    found = hang_behind_antennas(found, behind_of, drv)
    keep = []
    for n in found:
        d = n["neighbor_device"]
        if drv.norm_intf(n["interface"]) in skip_ports:            # uplink / puerto por el que llegamos
            continue
        if short_name(d["device_id"]) in ctx["visited_names"]:     # el padre u otro ya explorado
            continue
        if n.get("protocol") == "lldp" and d["device_type"] == "unknown" and not ctx["include_unknown"]:
            continue                                               # ruido LLDP: servidores, teléfonos...
        keep.append(n)
    nd["neighbors"] = neighbors = dedupe_neighbors(keep)
    for n in neighbors:
        protocols = seen_by(n)
        n["discovered_by"] = "+".join(protocols)                   # 'cdp', 'lldp' o 'cdp+lldp'
        n["location_confirmed"] = "lldp" in protocols              # LLDP no se reenvía: lo vio directamente en ese puerto
        if n["neighbor_device"]["device_type"] == "ap" and poe_ports:   # consumo PoE (W) de cada puerto físico hacia el AP
            watts = [poe_ports.get(drv.norm_intf(m)) for m in (n.get("all_interfaces") or [n["interface"]])]
            if any(w is not None for w in watts):
                n["interface_poe_w"] = ", ".join("-" if w is None else f"{w:g}" for w in watts)
        if n["neighbor_device"]["device_type"] in ("switch", "antenna"):   # SFP en el puerto de ESTE switch (lado origen; también hacia una antena P2P)
            members = [local_sfp.get(m) for m in (n.get("all_interfaces") or [n["interface"]])]   # un valor por puerto físico, mismo orden
            n["interface_sfp_type"] = _join_sfp(members, "type")
            n["interface_sfp_model"] = _join_sfp(members, "model")

    with phase(ctx, ip, "bajada a vecinos"):
        explore_children(neighbors, depth, ctx, main_fields["hostname"] or ip, behind_of)


def explore_children(neighbors, depth, ctx, parent_name, behind_of=None):
    """Explora cada vecino (AP o switch), en paralelo cuando ctx["threads"] > 1. Si un vecino no se puede explorar,
    los equipos que hay detrás de él (vecinos CDP reenviados por ese equipo) se cuelgan de él como relación inferida."""
    behind_of = behind_of or {}
    jobs, switch_jobs = [], []                             # funciones a ejecutar; los switches aparte (tienen equipos debajo)
    for n in neighbors:
        child = n["neighbor_device"]
        n["_key"], n["_label"] = short_name(child["device_id"]), child["device_id"]   # antes de explorar: explore_switch reescribe el diccionario
        if not child.get("management_ip"):
            if child["device_type"] == "ap" or (child["device_type"] == "switch" and depth + 1 <= ctx["max_depth"]):
                child["note"] = "sin IP de gestión: el vecino no la anuncia por LLDP"
                hint = MGMT_ADDRESS_HINTS.get(child.get("vendor"), "")
                print(f"[WARN] {child['device_id']} ({child.get('vendor') or 'vendor desconocido'}, {child['device_type']}) "
                      f"no anuncia IP de gestión: no se puede explorar. {hint}".rstrip(),
                      file=sys.stderr)
        else:
            child_via = f"{parent_name} {n.get('interface') or ''}".strip()
            if child["device_type"] == "ap":
                jobs.append(lambda child=child, via=child_via: explore_ap(child, ctx, via=via))
            elif child["device_type"] == "switch":
                # En el hijo, el puerto por el que llegamos es 'port_id' (lado del hijo)
                child["_parent_name"] = parent_name         # lo usa explore_switch para ubicar el uplink real (se borra al escribir el JSON)
                child["_parent_ifaces"] = n.get("all_interfaces") or ([n["interface"]] if n.get("interface") else [])
                job = lambda child=child, via=child_via, ex=child.get("all_port_ids") or [child.get("port_id", "")]: explore_switch(child, ctx, depth + 1, exclude_ports=ex, via=via)
                (switch_jobs if ctx.get("threads", 1) > 1 else jobs).append(job)
    jobs = switch_jobs + jobs       # con hilos: primero los switches (de ellos cuelga más árbol; los APs son hojas y caben en los huecos). Secuencial: orden original
    run_jobs(jobs, min(ctx.get("threads", 1), len(jobs)))
    for n in neighbors:                                     # en orden, en el hilo principal de este nivel
        child, child_key, child_label = n["neighbor_device"], n.pop("_key"), n.pop("_label")
        if child["device_type"] == "switch":
            child.setdefault("port_sfp_model", None)
        behind = behind_of.get(child_key)
        if behind and child["device_type"] == "antenna":  # antena P2P: nunca se explora; lo que hay en su puerto está detrás
            attach_inferred(child, behind, depth + 1, ctx, child_label, via_antenna=True, behind_of=behind_of)
        elif behind and "neighbors" not in child:          # el vecino directo no se pudo explorar
            if child.get("error") == "authentication failed":     # puede recuperarse en las rondas de contraseñas
                with lock(ctx):
                    ctx.setdefault("pending_behind", []).append((child, behind, depth + 1, child_label))
            else:
                attach_inferred(child, behind, depth + 1, ctx, child_label)


def attach_inferred(child, behind, depth, ctx, label=None, via_antenna=False, behind_of=None):
    """Cuelga de 'child' (que no se pudo explorar) los equipos que se ven detrás de él por CDP reenviado."""
    kids = [n for n in behind if short_name(n["neighbor_device"]["device_id"]) not in ctx["visited_names"]]
    child["neighbors"] = dedupe_neighbors(kids)
    for n in child["neighbors"]:
        n["discovered_by"] = "+".join(seen_by(n))
        if n["neighbor_device"]["device_type"] == "switch":
            n.setdefault("interface_sfp_type", None)         # puertos de un equipo que no se pudo explorar
            n.setdefault("interface_sfp_model", None)
        n["location_confirmed"] = False                            # deducido por CDP reenviado, no visto directamente
    names = ", ".join(short_name(n["neighbor_device"]["device_id"]) for n in child["neighbors"])
    label = label or child.get("hostname") or child.get("device_id") or "?"
    if via_antenna:
        for n in child["neighbors"]:       # el puerto de salida de la antena no está determinado: el del switch de arriba no es de la antena
            n["interface"], n["interface_sfp_type"], n["interface_sfp_model"] = None, None, None
            n.pop("all_interfaces", None)
        child["neighbors_source"] = "a través de antena P2P (vistos en el mismo puerto; no se entra por SSH a la antena)"
        if child["neighbors"]:
            print(f"[INFO] Antena P2P {label}: detrás de ella {names}.", file=sys.stderr)
    else:
        child["neighbors_source"] = "inferido: CDP reenviado por este equipo (no se pudo explorar)"
        print(f"[INFO] {label}: no se pudo explorar; se cuelgan de él {names} "
              "(vistos por CDP reenviado en su mismo puerto).", file=sys.stderr)
    explore_children(child["neighbors"], depth - 1, ctx, label, behind_of if via_antenna else None)


def flush_pending_behind(ctx):
    """Tras las rondas de contraseñas: los equipos que siguen sin explorar reciben a los que había detrás."""
    items, ctx["pending_behind"] = ctx.get("pending_behind", []), []
    for child, behind, depth, label in items:
        if "neighbors" not in child:
            attach_inferred(child, behind, depth, ctx, label)
    return bool(items)


VIEWER_TEMPLATE = os.path.join(APP_DIR, "templates", "visor.html")


def write_html(data, path):
    """Visor HTML autónomo (árbol plegable tipo JSON Lens: buscar, copiar valores y bloques). Un solo archivo, sin red."""
    with open(VIEWER_TEMPLATE, encoding="utf-8") as fh:
        page = fh.read()
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(page.replace("__DATA__", payload))


def join_interfaces(node):
    """Formato final del JSON: 'interface' (puertos del equipo que descubre) y 'port_id' (puertos del vecino) llevan TODOS los puertos
    físicos separados por coma ('Gi1/0/23, Gi1/0/24'); no hay campos extra para EtherChannel. Mismo orden en ambos lados."""
    norm = lambda v: ", ".join(short_intf(p) for p in re.split(r"\s*,\s*", v or "") if p)
    for n in node.get("neighbors", []):
        if n.get("all_interfaces"):
            n["interface"] = ", ".join(n.pop("all_interfaces"))
        n.pop("all_interfaces", None)
        d = n["neighbor_device"]
        if d.get("all_port_ids"):
            d["port_id"] = ", ".join(p for p in d.pop("all_port_ids") if p)
        d.pop("all_port_ids", None)
        if n.get("interface") is not None:             # None = puerto no determinado (equipos detrás de una antena P2P)
            n["interface"] = norm(n.get("interface"))
        if d.get("port_id"):
            d["port_id"] = norm(d["port_id"])
        join_interfaces(d)


def strip_private(node):
    """Quita las claves internas (prefijo '_') de todo el árbol antes de escribir el JSON."""
    for k in [k for k in node if k.startswith("_")]:
        node.pop(k)
    for n in node.get("neighbors", []):
        strip_private(n["neighbor_device"])


def drop_redundant_platform(node):
    """Quita 'platform' (duplica a 'model') de los vecinos tipo AP y de los switches Juniper. Recorre todo el árbol."""
    for n in node.get("neighbors", []):
        d = n["neighbor_device"]
        if d.get("device_type") in ("ap", "antenna") or (d.get("device_type") == "switch" and d.get("vendor") == "juniper"):
            d.pop("platform", None)
        drop_redundant_platform(d)


def _required(read, prompt, tries=3):
    """Lee un valor no vacío (hasta 'tries' intentos)."""
    for _ in range(tries):
        try:
            value = read(prompt).strip()
        except EOFError:
            break
        if value:
            return value
        print("[WARN] El valor no puede estar vacío.", file=sys.stderr)
    sys.exit("[ERROR] No se ingresó el dato solicitado.")


def build_credentials(args, has_tty, read=input, read_secret=getpass.getpass, env=os.environ):
    """
    Credenciales de acceso. Con terminal: usuario y password por teclado (el password sin eco); si algún
    equipo (p. ej. un AP) las rechaza, resolve_auth_failures pide después la 2.ª y la 3.ª contraseña.
    Sin terminal: variables de entorno. Con --creds-file las credenciales vienen solo de ese archivo.
    """
    if args.creds_file:
        creds = load_credentials_file(args.creds_file)
        if not creds:
            sys.exit(f"[ERROR] {args.creds_file} no define credenciales.")
        return creds
    if has_tty:
        user = _required(read, "Usuario SSH (switch raíz): ")
        creds = [Credential("cli", user, _required(read_secret, f"Password SSH (switch raíz) para '{user}': "))]
        try:                                            # opcional: los APs suelen tener otra credencial; pedirla ahora evita una ronda fallida
            ap_user = read(f"Usuario access point (huawei) (Enter = '{user}'): ").strip() or user
            ap_pw = read_secret("Password access point (huawei) (Enter = la del switch): ").strip() or creds[0].password
            if (ap_user, ap_pw) != (user, creds[0].password):        # igual al del switch: no hace falta otra credencial
                creds.append(Credential("ap-huawei", ap_user, ap_pw, "", "ap:huawei"))
        except EOFError:
            pass
        return creds
    user, pw = env.get("NET_USER"), env.get("NET_PASSWORD")
    if not (user and pw):
        sys.exit("[ERROR] Sin terminal interactiva: define NET_USER y NET_PASSWORD (o usa --creds-file).")
    creds = [Credential("cli", user, pw)]
    if env.get("NET_AP_USER") and env.get("NET_AP_PASSWORD"):
        creds.append(Credential("ap-cli", env["NET_AP_USER"], env["NET_AP_PASSWORD"], env.get("NET_AP_ENABLE", ""), "ap"))
    return creds


def watchdog(ctx, stop, t0, after=WATCHDOG_AFTER):
    """Cada 'after' segundos avisa que la búsqueda sigue y pregunta si se cancela (se guarda lo descubierto hasta ese momento)."""
    while not stop.wait(after):
        if not sys.stdin.isatty():
            continue
        mins = (time.time() - t0) / 60
        print(f"\n[AVISO] La búsqueda lleva {mins:.0f} min ({len(ctx['visited_ips'])} equipos visitados).", file=sys.stderr)
        with INPUT_LOCK:
            if stop.is_set():
                return
            _prompt_open["v"] = True
            try:
                ans = input("¿Seguir esperando? Enter = seguir | c = cancelar y guardar lo descubierto hasta ahora: ").strip().lower()
            except (EOFError, OSError):
                return
            finally:
                _prompt_open["v"] = False
        if ans.startswith("c"):
            print("[CANCELANDO] Se guardará lo descubierto hasta ahora...", file=sys.stderr)
            CANCEL.set()
            return


def settle(seconds=10):
    """Tras cancelar: espera un poco a que los hilos terminen su comando actual (no abren sesiones nuevas)."""
    end = time.time() + seconds
    while time.time() < end and any(t.name.startswith(("explora", "reintento")) for t in threading.enumerate()):
        time.sleep(0.2)


def main():
    ap = argparse.ArgumentParser(description="Descubre vecinos CDP/LLDP a partir de un switch raíz (multivendor)")
    ap.add_argument("ip", nargs="?", help="IP del switch raíz")
    ap.add_argument("--flow", action="store_true", help="Abrir el diagrama del proceso (docs/proceso.html) y salir")
    ap.add_argument("--creds-file", help="YAML con varias credenciales en vez de pedirlas por teclado (ver credentials.example.yaml)")
    ap.add_argument("--max-auth-tries", type=int, default=3,
                    help="Máx. intentos de autenticación por equipo en total, contando las contraseñas pedidas por pantalla. Por defecto 3")
    ap.add_argument("--no-prompt", action="store_true",
                    help="No pedir contraseñas alternativas (solo lista los equipos que rechazaron la autenticación)")
    ap.add_argument("--vendor", choices=sorted(DRIVERS),
                    help="Vendor del switch raíz (obligatorio; si no se indica, se pregunta)")
    ap.add_argument("--uplink", action="append",
                    help="Interfaz uplink a descartar; repetir para cada miembro de un port-channel")
    ap.add_argument("--output", default="cdp_neighbors_filtered.json",
                    help="archivo JSON de salida (nombre simple = dentro de output/; con ruta se usa tal cual)")
    ap.add_argument("--max-depth", type=int, default=MAX_DEPTH)
    ap.add_argument("--threads", type=int, default=None,
                    help=f"Equipos explorados a la vez por SSH (1 = secuencial). Si no se indica, se pregunta al inicio (8 o 16; Enter = {THREADS})")
    ap.add_argument("--include-unknown", action="store_true",
                    help="Incluir vecinos LLDP no clasificados (servidores, teléfonos...). Por defecto se omiten")
    ap.add_argument("--debug", action="store_true",
                    help="Si no se encuentra un serial, guarda la salida cruda en debug_<ip>.txt")
    args = ap.parse_args()
    if args.flow:
        page = os.path.join(APP_DIR, "docs", "proceso.html")
        print(f"Diagrama del proceso: {page}")
        webbrowser.open("file://" + page.replace(os.sep, "/") if os.name != "nt" else "file:///" + page.replace(os.sep, "/"))
        return
    if not args.ip and sys.stdin.isatty():
        args.ip = input("IP del switch raíz: ").strip()          # sin argumentos (doble clic en el .exe): se pregunta
    if not args.ip:
        ap.error("falta la IP del switch raíz (o usa --flow)")

    if not args.vendor:                                   # el vendor del raíz es obligatorio (no se autodetecta)
        if not sys.stdin.isatty():
            ap.error("falta --vendor (obligatorio): " + ", ".join(sorted(DRIVERS)))
        opts = sorted(DRIVERS)
        print("Vendor del switch raíz:")
        for i, v in enumerate(opts, 1):
            print(f"  {i}) {v}")
        while not args.vendor:
            sel = input("Número de vendor: ").strip()
            args.vendor = opts[int(sel) - 1] if sel.isdigit() and 1 <= int(sel) <= len(opts) else None
            if not args.vendor:
                print(f"[WARN] Escribe un número del 1 al {len(opts)}.")

    has_tty = sys.stdin.isatty()
    interactive = has_tty and not args.no_prompt         # pedir contraseñas alternativas por pantalla
    mgr = CredentialManager(build_credentials(args, has_tty), max_tries=args.max_auth_tries)
    vendor = args.vendor

    threads = max(1, args.threads if args.threads is not None else (pick_threads() if has_tty else THREADS))
    ctx = {"creds": mgr, "max_depth": args.max_depth, "threads": threads, "lock": threading.RLock(),
           "sem": threading.BoundedSemaphore(threads) if threads > 1 else None, "ap_cache": {}, "vendor_cache": {},
           "visited_ips": set(), "visited_names": set(), "uplinks": args.uplink,
           "debug": args.debug, "include_unknown": args.include_unknown, "deferred": []}
    t0 = time.time()
    if args.debug:
        ctx.update({"timings": [], "t0": t0, "tm_names": {}})
    root = {"management_ip": args.ip, "vendor": vendor}
    stop = threading.Event()
    threading.Thread(target=watchdog, args=(ctx, stop, t0), daemon=True, name="aviso").start()
    auth_report = {"rounds": [], "unreachable": []}
    try:
        explore_switch(root, ctx, depth=0, is_root=True)
        if not CANCEL.is_set():
            auth_report = finish_discovery(ctx, default_ask_password if interactive else None)
    except KeyboardInterrupt:
        CANCEL.set()
        print("\n[CANCELANDO] Ctrl+C: esperando que terminen las consultas en curso (otro Ctrl+C = salir de inmediato)...", file=sys.stderr)
        try:
            settle()
        except KeyboardInterrupt:
            print("[CANCELADO] Salida inmediata, sin guardar.", file=sys.stderr)
            os._exit(130)
    finally:
        stop.set()
    if CANCEL.is_set():
        settle(3)
    drop_redundant_platform(root)
    strip_private(root)
    join_interfaces(root)
    if root.get("error") or root.get("note"):
        print(f"[ERROR] No se pudo obtener información del switch raíz: {root.get('error') or root.get('note')}")
        sys.exit(1)

    result = {"device_root": root, "auth_report": auth_report, "collected_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    if CANCEL.is_set():
        result["cancelled"] = True                  # resultado parcial: los equipos sin explorar llevan note "cancelado por el usuario"
        print("[CANCELADO] Resultado PARCIAL: solo lo descubierto antes de cancelar.", file=sys.stderr)
    text = None
    for _ in range(5):                               # si aún hay hilos modificando el árbol (cancelación), reintenta
        try:
            text = json.dumps(result, indent=2, ensure_ascii=False)
            break
        except RuntimeError:
            time.sleep(0.5)
    with open(out_path(args.output), "w", encoding="utf-8") as f:
        f.write(text if text is not None else json.dumps(result, indent=2, ensure_ascii=False, default=str))
    print(f"JSON generado en {out_path(args.output)} ({time.time() - t0:.1f}s)")
    print_timings(ctx, time.time() - t0)
    html_file = os.path.splitext(args.output)[0] + ".html"
    html_file = html_file if os.path.dirname(args.output) else out_path(html_file)
    write_html(result, html_file)
    print(f"Visor HTML (ábrelo con el navegador) en {html_file}")
    if CANCEL.is_set() or _prompt_open["v"]:         # hilos con una consulta SSH en curso o un aviso esperando teclado: no bloquear la salida
        sys.stdout.flush(); sys.stderr.flush()
        os._exit(130 if CANCEL.is_set() else 0)


def run_cli():
    for stream in (sys.stdout, sys.stderr):                  # consola de Windows con otra codificación: nunca fallar por un acento o una flecha
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    code = 0
    try:
        main()
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
        if isinstance(e.code, str):
            print(e.code, file=sys.stderr)
    except KeyboardInterrupt:
        code = 130
    except Exception:
        import traceback
        traceback.print_exc()
        code = 1
    sys.exit(code)


if __name__ == "__main__":
    run_cli()
