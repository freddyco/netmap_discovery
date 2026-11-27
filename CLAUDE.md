# multivendor_discovery

Herramienta en Python (Netmiko) que entra por SSH a un switch raíz, descubre vecinos (CDP/LLDP), explora recursivamente
switches y APs y escribe un árbol JSON (hostname, model, serial_number, software_version, management_ip, vendor).
Idioma de trabajo con el usuario: español.

## Cómo se usa
- `python app.py [ip] --vendor cisco|huawei|juniper|fs [--uplink Gi1/0/48] [--max-depth N] [--threads N] [--output x.json] [--debug] [--flow]`
- Usuario y password se piden por teclado (no como argumento). También `NET_USER`/`NET_PASSWORD`, `--creds-file` (YAML, permisos 0600).
- Tests offline (sin equipos): `for t in tests/test_*.py; do python3 $t; done` — deben terminar en "... OK".
- Salidas (JSON, visor HTML y `debug_*.txt`) van siempre a `output/` (ignorada por git). El visor (`write_html`, plantilla `templates/visor.html`) dibuja la topología izquierda→derecha (caja por equipo con solo los campos que existen en el JSON (nunca filas vacías con "—"), hostnames de vecinos completos (el ancho de la caja se adapta por columna) e interfaces con nombre abreviado unificado (Gi, Te, XGE...), una línea independiente por cada interfaz con vecino (con la interfaz del equipo de origen escrita sobre la línea, justo antes de entrar a la caja del vecino), SFP junto a cada interfaz, panel de detalle con copiar) y una pestaña JSON; el usuario no quiso CSV ni solo árbol JSON.

## Arquitectura
- `app.py`: motor. `explore_switch` / `explore_children` / `explore_ap`, comparación CDP vs LLDP (`compare_protocols`),
  deduplicación LACP (`dedupe_neighbors`), rondas de credenciales (`resolve_auth_failures`, `finish_discovery`), `out_path`.
- `credentials.py`: `CredentialManager` (roles switch/ap, máx. 3 intentos por equipo, credenciales alternativas compartidas).
- `drivers/`: un archivo por vendor (`cisco`, `huawei`, `juniper`, `fs`) con el contrato de `drivers/base.py`:
  `norm_intf`, `get_device_info`, `get_neighbors`, `list_interfaces`, `get_port_sfp`, `get_ap_info`. Plantilla: `drivers/_plantilla.py`.
  Registro en `drivers/__init__.py` (`DRIVERS`, `detect_vendor`; `hp_comware` se mapea a `fs`).
- `docs/proceso.html`: diagrama del proceso paso a paso (mantenerlo al día si cambia el flujo).

## Decisiones acordadas con el usuario (no revertir sin preguntar)
- Exploración en paralelo (`--threads`; sin el argumento, con teclado, `pick_threads` muestra un menú numerado `THREAD_CHOICES` = 8 (Enter/por defecto) o 16, DESPUÉS de las credenciales; sin tty = 8; 1 = secuencial; si hay fallos de conexión pasajeros bajar a 4): los hermanos de cada nivel se exploran con hilos (`explore_children`);
  `ctx["sem"]` limita las sesiones SSH simultáneas (solo mientras la sesión está abierta, no mientras se espera a los hijos) y `ctx["lock"]` protege
  `visited_ips` (revisar+reservar atómico), `visited_names`, `deferred`. `get_driver` devuelve una instancia NUEVA por llamada (los drivers guardan
  estado `last_*`) y `CredentialManager.last_failure` es por hilo. Las preguntas por teclado (uplinks del raíz, rondas de contraseñas) siguen en el hilo
  principal. Cancelación: `CANCEL` (Event global) la activan Ctrl+C o responder `c` al aviso de duración (`watchdog`, cada 180 s, pregunta por teclado bajo `INPUT_LOCK`); `run_jobs` espera por tramos de 0,5 s (en Windows una espera sin plazo no responde a Ctrl+C), nadie abre sesiones nuevas y se guarda un JSON/HTML PARCIAL (`cancelled: true`; equipos sin explorar con `note: cancelado por el usuario`); segundo Ctrl+C = salir sin guardar. Errores de conexión pasajeros (banner SSH / timeout, p. ej. WinError 10038 en Windows con muchas sesiones) se reintentan 2 veces en `CredentialManager._attempt` sin gastar intentos de contraseña; timeouts de conexión/banner mínimo 20 s. Si un equipo lo ven dos padres a la vez, el padre que lo explora primero es no determinista (antes dependía del orden del recorrido).
- Antenas P2P (NanoBeam, NanoStation, PowerBeam, LiteBeam, airFiber: `ANTENNA_WORDS` en app.py): `device_type: "antenna"`, `vendor: "ubiquiti"` (CDP las anuncia como Cisco/AP, incorrecto).
  Aparecen en el JSON pero NUNCA se entra por SSH. Un switch/AP visto en el MISMO puerto que UNA antena se alcanza a través de ella: cuelga de la antena
  (`neighbors_source: "a través de antena P2P..."`) y se explora normalmente. El puerto de SALIDA de la antena no está determinado: esos vecinos llevan `interface: null`
  (sin SFP) y el diagrama dibuja la línea desde el borde de la caja sin fila de puerto ni etiqueta; sí se conserva el `port_id` (uplink) del switch de abajo. El puerto del switch
  de arriba HACIA la antena sí lleva `interface_sfp_*`. Con VARIAS antenas en el puerto (los dos extremos del enlace RF) se encadenan
  padre -> antena -> antena -> switch (`hang_behind_antennas`); el orden entre antenas es irrelevante (confirmado por el usuario).
- LLDP tiene prioridad sobre CDP: LLDP no se reenvía entre switches, así que confirma la adyacencia directa. Un vecino CDP en el
  mismo puerto que uno LLDP está "detrás" de él. Si el vecino directo no se puede explorar, los de detrás se cuelgan de él como
  inferidos (`neighbors_source: "inferido: ..."`).
- Campos por vecino: `discovered_by` es un STRING (`cdp`, `lldp`, `cdp+lldp`), `location_confirmed` es true solo si LLDP lo vio directo.
- Sin paso de ARP/DNS para completar IP de gestión (el raíz suele ser L2).
- `platform` se elimina en APs y en switches Juniper (duplica a `model`).
- Credenciales: si la primera falla, se listan TODOS los equipos con NetmikoAuthenticationException y luego se piden
  usuario y password UNA vez por tipo de equipo (switch/ap) y se aplican a todos los que fallaron. Máximo 3 intentos por equipo.
  El listado de fallos y el aviso del 2.º/3.er intento indican vendor y modelo de cada equipo (p. ej. "Huawei AirEngine6776-57T"). Al iniciar (con teclado) se pregunta, de forma OPCIONAL y en este orden, usuario y password de los Access Points HUAWEI (solo ese vendor usa otra credencial): Enter = la misma del switch; si se ingresa, queda como credencial `ap-huawei` con scope `ap:huawei` (scope por vendor: solo APs de ese vendor, se prueba antes que las del rol; los demás APs y switches nunca la usan). Decisión del usuario: no usar credentials.yaml/chmod. No preguntar password por equipo.
- SFP: `interface_sfp_type`/`interface_sfp_model` (puerto del switch que descubre, incluye el raíz) y `port_sfp_model` (puerto del vecino,
  solo si se pudo explorar). En EtherChannel cada puerto físico informa su propio SFP: string separado por coma, mismo orden que `interface`/`port_id`, "-" = ese puerto sin SFP, null si ninguno tiene. NO existe `port_sfp_type` (el usuario lo pidió eliminar). Tipos: SX, LX (incluye LH), LR, TX; otros crudos.
- Uplink de un switch hijo Juniper (`own_view_uplink` en el driver): el `port_id` que anuncia a su padre no es fiable (ifIndex), así que
  se recalcula con el `show lldp neighbors` del propio Juniper buscando el nombre del switch padre (comparando `short_name`). Ese puerto
  también se excluye de la exploración y se usa para leer su SFP. Las claves `_*` internas se borran antes de escribir el JSON.
- EtherChannel/LAG como uplink: siempre se muestran los puertos FÍSICOS (nunca Po/ae/Eth-Trunk). Formato FINAL del JSON (`join_interfaces`):
  el campo `interface` del neighbor y el `port_id` de `neighbor_device` llevan TODOS los puertos en el mismo campo, como string separado por coma
  ("Gi1/0/23, Gi1/0/24"), mismo orden en ambos lados; no hay campos `all_interfaces`/`all_port_ids` en la salida (solo internos durante el
  descubrimiento: dedupe_neighbors los arma y Juniper ordena por el puerto remoto). El diagrama separa por coma: una línea y una fila `↑ Uplink` por puerto.
- Nombres de interfaz uniformes en el JSON final (`short_intf`, aplicado en `join_interfaces` a `interface` y `port_id`): GigabitEthernet→Gi, TenGigabitEthernet→Te,
  XGigabitEthernet y Ten-GigabitEthernet (Comware)→XGE, FortyGig→Fo, HundredGig→Hu, FastEthernet→Fa. Juniper (ge-0/0/1), Huawei (10GE1/0/4, MultiGE0/0/0) quedan igual.
- Consumo PoE por AP (en cada switch): `Driver.get_poe_ports(conn, ports, raw)` -> {norm_intf: W}; se guarda en el vecino como `interface_poe_w` (una cifra por puerto físico, '-' sin dato) y el visor dibuja la columna 'PoE (W)' en 'Interfaces con vecino'. Otros equipos (teléfonos, cámaras) se ignoran. Comandos: Cisco `show power inline` (tabla por puerto), Huawei `display poe power slot N` (CURPW, mW), FS/Comware `display poe interface power`, Juniper `show poe interface`. Huawei documentado en la referencia oficial pero SIN verificar en equipo real; el resto también sin verificar.
- Tiempos (`--debug`): `rec`/`phase`/`timed_slot` en app.py llenan `ctx['timings']`; `print_timings` imprime tabla por equipo y suma por fase al final. Solo se registran con --debug (ctx sin 'timings' = no-op).
- Cierre de sesiones SSH (`close_conn`): con hilos (`ctx['sem']`) `conn.disconnect()` se hace en un hilo daemon en segundo plano y se registra como fase 'cierre (segundo plano)' en --debug; se descubrió (tabla de tiempos del usuario) que cerrar la sesión de un AP Huawei tardaba ~7 s y bloqueaba al hilo y su cupo. Sin hilos se cierra en el acto. Hipótesis a confirmar con la columna 'cierre' de la próxima medición.
- `--vendor` del raíz es OBLIGATORIO (sin autodetección; si falta y hay tty se muestra un menú numerado y se escribe solo el número, sin tty `ap.error`). Los vecinos sí se autodetectan.
- El uplink del raíz es OBLIGATORIO: `pick_uplinks` ya no acepta Enter vacío ni nombres que no estén en la lista; repite la pregunta hasta tener uno (EOF = sale con error). Con `--uplink` no se pregunta. Sin tty (no interactivo) y sin `--uplink` queda `[]`.
- PoE de cada switch: `Driver.get_poe(conn, raw)` -> `{used_w, available_w}` (disponible = vatios LIBRES = presupuesto - consumo); campos JSON `poe_used_w`/`poe_available_w`/`poe_budget_w` (`poe_budget_w` = 'Power Budget' = potencia PoE total: Cisco suma `Available`, Huawei `Power Max Value`, Comware used+remaining, Juniper `Maximum power`) (se omiten si no hay PoE o falla), filas 'PoE utilizado/disponible' en el visor. Comandos: Cisco `show power inline`, Huawei `display poe information` (mW), FS/Comware `display poe interface`, Juniper `show poe controller`. Parsers en `tests/test_poe.py`; solo Cisco tiene el formato bien conocido, Huawei/Comware/Juniper SIN verificar en equipo real.
- Menú de uplinks del raíz (`pick_uplinks`): cada puerto muestra a la derecha `LLDP: hostname [modelo]` del vecino que ve LLDP en él (solo LLDP, no CDP), para reconocer el uplink rápido; los vecinos se leen ANTES de mostrar el menú.
- Ejecución en Windows sin VS Code: `iniciar.bat` (doble clic o desde CMD con argumentos; busca `.venv`, `CDP_PYTHON`, entorno conda `cdp_cisco` o crea `.venv`) (`crear_acceso_directo.bat` se eliminó a pedido: redundante con clic derecho > Enviar a > Escritorio).
  El intento de empaquetar un `.exe` con PyInstaller se descartó (el usuario no pudo ejecutarlo: bloqueo de red/seguridad del equipo); NO volver a proponerlo. Ambos .bat NO se han probado en Windows.
  Sin IP en los argumentos, `main()` la pregunta por teclado; `run_cli()` evita fallos de codificación de la consola.
- Huawei `software_version` = solo el código de release (p. ej. `V600R022C10SPC500`). FS: `7.1.070, Release 6618P08`.
- El usuario rechaza recomendaciones no pedidas: hacer lo solicitado, sin añadir extras.

## Estado por vendor (verificado con salidas reales del usuario)
- Cisco: version/inventory/CDP/LLDP verificados (IOS-XE C9200L, C2960X).
- Huawei (S5735 CloudEngine/YunShan; SFP solo con `display interface transceiver`, vacío = sin módulos; NO existe `display transceiver interface`): `display version`, `display device board`, `display device esn`, `display interface transceiver`
  verificados. APs Huawei: serial con `display esn` (`ESN of device: ...`); APs nuevos (AirEngine6776-57T) con `display devm all` (JSON: serial-number, name, software-version).
- Juniper EX2200 (Junos 12.3): `show lldp neighbors` + detalle por interfaz (`Management Info`, `MED Model name`) verificados.
- FS (Comware 7, TSN3220-10S-U): verificados `display version`, `display device manuinfo` y `display lldp neighbor-information verbose`.

## Pendiente / no verificado en equipos reales
- FS: `display transceiver interface` y `display interface brief`.
- Huawei: lista de interfaces del menú de uplinks = unión de `display interface brief` (incompleto en algunas versiones de VRP, p. ej. S5735 V600R023C00SPC500) y `display interface description` (este último sin verificar en equipo real).
- Cisco y Juniper: lectura de SFP (`show inventory` por interfaz; `show chassis hardware` líneas Xcvr). Si sale null con SFP puesto,
  pedir salida con `--debug` (`output/debug_sfp_<ip>.txt`).
- Juniper: `device_id` apareció con prefijo "J " (p. ej. "J SW-C2.lab"). Se cambió a usar `System name` del detalle LLDP;
  sin confirmar. Si persiste, pedir la fila de `show lldp neighbors` y el detalle de esa interfaz.
- LACP/SFP por puerto físico (`_join_sfp`): implementado y probado offline, sin verificar en un EtherChannel real.
- Pendiente sugerido: mover las salidas reales (anonimizadas) de los tests a `tests/fixtures/`.

## Al agregar un vendor
1. Pedir al usuario una salida real de cada comando; 2. escribir el parser contra ella; 3. test en `tests/`; 4. registrar en
`drivers/__init__.py`, `_VENDOR_HINTS` (base.py) y README; 5. marcar lo no verificado aquí.

- Orden de exploración con hilos: en `explore_children` los switches se lanzan antes que los APs (hojas); secuencial conserva el orden original. Medido: cerrar sesión de un AP Huawei ~6,8 s (ahora en segundo plano).
