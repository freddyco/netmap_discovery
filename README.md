# Descubrimiento de vecinos multivendor (CDP / LLDP)

Vendors soportados: **Cisco** (IOS / IOS-XE), **Huawei** (VRP, p. ej. S5735-L24P4XE-A-V2) y **Juniper** (Junos, p. ej. EX2200).

```bash
pip install -r requirements.txt
python app.py 10.0.0.1                             # pide vendor, usuario y password por teclado (el vendor del raíz es obligatorio)
python app.py 10.0.0.1 --vendor huawei --uplink XGE0/0/1 --debug
NET_USER=netops NET_PASSWORD=... python app.py 10.0.0.1 --output red.json   # sin terminal (tareas programadas)
for t in tests/test_*.py; do python $t; done   # pruebas sin red
```

## Credenciales (varias, para switches y APs)

El usuario y el password **se piden por teclado** (el password no se muestra y no queda en el historial).
Antes se pregunta (opcional, Enter = la misma del switch) el password de los Access Points Huawei (los únicos con otra credencial), para que no tengan que fallar primero. Si algún equipo (por ejemplo un AP) rechaza la contraseña, el script pide después la 2.ª y la 3.ª (ver *Fallos de
autenticación por rondas*); no hace falta indicarlo de antemano.

```bash
python app.py 10.0.0.1                             # prompts de usuario/password
python app.py 10.0.0.1 --creds-file credentials.yaml   # varias credenciales desde un archivo (no pide nada)
```
Sin terminal interactiva (tareas programadas) se leen `NET_USER` / `NET_PASSWORD` y, opcionalmente, una credencial
distinta para APs en `NET_AP_USER` / `NET_AP_PASSWORD` / `NET_AP_ENABLE`.

- Orden: para un AP se prueban primero las credenciales con `scope: ap`; para un switch, las `switch`; luego las `any`.
- Se recuerda la que funcionó (por IP y por rol) y se prueba primero. Solo se pasa a la siguiente si el equipo
  **rechaza la autenticación**; un timeout corta de inmediato. Tope: `--max-auth-tries` (3) por equipo, sin repetir
  una credencial ya rechazada en esa IP, para no bloquear cuentas.
- **Fallos de autenticación por rondas:** primero se recorre toda la red con la(s) credencial(es) configurada(s). Cada
  `NetmikoAuthenticationException` se muestra al instante (`[AUTH-FAIL] #n ip nombre (rol) vía padre puerto`) y el equipo
  queda en espera. Al terminar el recorrido se imprime la **lista completa y el total** de equipos afectados y *recién
  entonces* se pide la 2.ª contraseña (una sola vez por tipo de equipo: switches / access points). Se prueba solo en esos
  equipos y el recorrido continúa bajo los que se recuperan. Los que sigan fallando forman la ronda siguiente, que pide la
  3.ª contraseña (también una vez). Máximo 3 intentos por equipo (`--max-auth-tries`). Enter vacío = no pedir más.
  `--no-prompt` (o sin terminal) solo lista los equipos afectados. El JSON incluye `auth_report` (rondas, equipos y
  los que quedaron sin acceso; nunca passwords).
- Los passwords no se imprimen ni van al JSON ni a `--debug`; el JSON solo trae `auth_profile` (la etiqueta usada).
- Mejor aún: una cuenta de solo lectura en TACACS+/RADIUS válida en todos los equipos; así se necesita una sola clave.

**Diagrama del proceso:** `python app.py --flow` abre `docs/proceso.html` (cada paso con su función, puntos débiles e ideas de mejora).

## Cómo se descubre cada vendor

| Vendor | Protocolo | Comandos |
|--------|-----------|----------|
| Cisco  | CDP + LLDP | `show version`, `show inventory` (respaldo del serial), `show cdp neighbors detail`, `show lldp neighbors detail` |
| Juniper | LLDP      | `show version`, `show chassis hardware` (serial y modelo), `show lldp neighbors` + `show lldp neighbors interface <if>` (detalle por puerto: en Junos 12.3 no existe `detail`), `show interfaces terse` |
| Huawei | LLDP       | `display version`, `display device board` (modelo), `display device esn` (serial; respaldos: `display esn`, `display device manufacture-info`), `display lldp neighbor`, `display interface brief` |

**Modelo en Huawei:** LLDP solo anuncia la familia (p. ej. `S5735`), no el modelo completo. El modelo sale de
`display device board` (columna *Type*; en stack, la fila Master) y, si no está, de `display device` / `display version`. Un vecino que NO se explora por SSH
(más allá de `--max-depth`) solo tendrá `model` si el propio LLDP lo anuncia; en Cisco, CDP sí lo entrega.

**Access points vistos por LLDP:** un AP Cisco suele anunciar solo la capacidad `bridge`, así que además se mira la
descripción (`Cisco AP Software`, `C91xx`, `AIR-AP...`, etc., ver `AP_DESC_RE` en `drivers/base.py`). Del AP se obtienen
serial y modelo con `show version` (`Product/Model Number` y `Top Assembly Serial Number`).

**Juniper:** un EX/QFX visto por LLDP desde Cisco o Huawei se reconoce como `switch` aunque no anuncie la capacidad
*bridge* (se mira la descripción `Juniper Networks, Inc. ex2200-...`). En Junos, LLDP viene **apagado** de fábrica
(`set protocols lldp interface all`) y la IP de gestión que anuncia es la de `me0`/`vme` o la configurada con
`set protocols lldp management-address <ip>`; sin IP de gestión el switch aparece pero no se puede explorar por SSH.

**Vecino sin IP de gestión (`management_ip: null`):** si un switch/AP no anuncia su IP por LLDP no se puede entrar por SSH:
queda con `note: "sin IP de gestión..."` y se avisa por pantalla. La solución es que el vecino la anuncie; en Junos:
`set protocols lldp management-address <IP>`. (No se completa por ARP/DNS: el equipo raíz suele ser L2 y no tiene esa tabla.)
Si ese vecino tenía equipos detrás vistos por CDP reenviado (S1 → S2 sin IP → S3), esos equipos se cuelgan de él con
`neighbors_source: "inferido..."` y se exploran igual; el vecino queda sin serial ni vecinos propios.

**Jerarquía con switches que no hablan CDP (S1 Cisco → S2 Juniper → S3 Cisco):** Junos/Huawei no procesan CDP y lo reenvían,
así que S1 vería a S3 por CDP en el mismo puerto donde ve a S2 por LLDP. Se descubre con ambos protocolos y se comparan
puerto por puerto dando prioridad a LLDP (no se reenvía): los vecinos CDP de un puerto donde hay un vecino LLDP switch/AP se
descartan en ese nivel (tabla `[INFO]`) y aparecen bajo S2 al explorarlo. Requiere `lldp run` en los switches Cisco; si LLDP
está apagado el script lo avisa (`[WARN] ... LLDP no está activo`).

**Requisito para redes mixtas:** Huawei no habla CDP, así que Cisco↔Huawei solo se ven por LLDP.
El switch Cisco necesita `lldp run`. Si no, el Huawei no aparece como vecino del Cisco.

## Cómo leer la ubicación de cada vecino
- `discovered_by`: protocolo(s) que vieron al vecino, como texto: `cdp`, `lldp` o `cdp+lldp`.
- `location_confirmed`: `true` si LLDP lo vio directamente en ese puerto (LLDP no se reenvía). `false` si solo lo vio CDP (el script imprime `[INFO] … solo se vio por CDP` con lo que LLDP vio en ese puerto; con `--debug` guarda `debug_neighbors_<ip>.txt` con la salida cruda de ambos comandos)
  (puede ser reenviado por un switch intermedio) o si la relación es `inferido`: úsalo para saber qué nodos revisar a mano.

## Campos nuevos en el JSON
`vendor` (por equipo), `protocol` (`cdp`/`lldp`, por vecino), `all_interfaces` (enlaces LACP unidos),
`explored: false` (fuera del límite de profundidad) y `note` (p. ej. vendor sin driver).

## Cómo agregar otro vendor
1. Copia `drivers/_plantilla.py` a `drivers/<vendor>.py` y completa los 4 métodos.
2. Regístralo en `drivers/__init__.py` (una línea).
3. Agrega una prueba con una salida real en `tests/`.

El motor (`app.py`) no cambia: recursión, uplinks, deduplicación LACP, visitados y `--debug` son comunes.


## Tipo de SFP del puerto (`interface_sfp_type`)

Para cada vecino `device_type: switch` que se logra explorar por SSH, el script lee en **ese** switch el transceptor de su `port_id`
(el puerto hacia el padre) y agrega:

- `interface_sfp_type`: `SX`, `LX` (incluye LH), `LR`, `TX` (SFP de cobre) u otros reconocidos (`SR`, `ER`, `ZR`, `ZX`, `EX`, `BX`, `LRM`);
  `"otro"` si hay SFP pero no se pudo clasificar; `null` si el puerto es fijo, no se pudo leer, o el switch no fue explorado.
- `port_sfp_model`: PID/tipo crudo (p. ej. `GLC-SX-MMD`).

Comandos usados: Cisco `show inventory` (PID/DESCR por interfaz), Huawei `display interface transceiver` (una sola vez por switch; respaldo por puerto `display transceiver interface <puerto> verbose`),
Juniper `show chassis hardware` (líneas `Xcvr`). Los parsers están basados en documentación y muestras parciales; si un equipo
real no entrega el dato, ejecuta con `--debug` y revisa esas salidas.

### Lado origen y lado destino

Cada vecino `switch` queda con el SFP de **ambos extremos**:

- `interface_sfp_type` / `interface_sfp_model` (junto a `interface`): SFP en el puerto del switch que lo descubrió (incluye el switch raíz).
- `port_sfp_model` (dentro de `neighbor_device`, junto a `port_id`): SFP en el puerto del propio vecino; requiere poder explorarlo por SSH.
- Con EtherChannel, cada puerto físico informa su propio SFP: los tres campos van como lista separada por coma, en el mismo orden que `interface` / `port_id` (`"LX, SX"`); `"-"` = ese puerto no tiene SFP; `null` si ninguno tiene.

Si el vecino no se puede explorar, el lado destino queda `null` y el lado origen sí se informa.

## Vendor FS (Comware 7, p. ej. TSN3220-10S-U)

`--vendor fs`. Comandos: `display version` (modelo y `software_version`, p. ej. `7.1.070, Release 6618P08`),
`display device manuinfo` (serial), `display lldp neighbor-information verbose` (vecinos),
`display transceiver interface` (SFP), `display interface brief` (menú de uplinks).
Verificados con salidas reales: `display version` y `display device manuinfo`. Los otros tres siguen la sintaxis estándar de
Comware 7 pero no se han probado en un FS real: si algo sale vacío, ejecuta con `--debug` y envía esas salidas.
Autodetección: cualquier equipo que Netmiko reconozca como `hp_comware` se trata como `fs`.

## Archivos generados

El JSON de salida y los `debug_*.txt` se guardan siempre en la carpeta `output/` del proyecto (junto a `app.py`), sin importar
desde dónde ejecutes el script. `output/` tiene su propio `.gitignore` (`*`), así que `git add .` nunca los incluye.
Con `--output /ruta/archivo.json` se respeta la ruta indicada.

## Visor HTML (diagrama de topología)

Junto al JSON se genera un `.html` con el mismo nombre (por defecto `output/cdp_neighbors_filtered.html`). Un solo archivo, se abre
con cualquier navegador y sin conexión a internet. Pestaña **Diagrama** (de izquierda a derecha, raíz a la izquierda): cada equipo es una
caja (azul = switch, verde = AP, gris = otro; borde rojo punteado = error o sin explorar) con modelo, serial, versión, IP, plataforma,
credencial, protocolo de descubrimiento, notas, su puerto de subida (**↑ Uplink**, con el modelo de SFP) y la lista de **interfaces con
vecino**; cada interfaz tiene su propio conector y su propia línea hacia el equipo vecino, con el nombre de la interfaz de origen (y su tipo de SFP) escrito sobre la línea, a la entrada de la caja del vecino (un LACP genera una línea por cada miembro).
Junto a cada interfaz va el tipo y modelo de SFP (`[LX] GLC-LX-SM-RGD`). Línea continua = confirmado por LLDP, punteada = solo CDP o inferido.
Clic en una caja para ver todos sus datos y copiarlos (equipo, equipo con sus vecinos, o un valor); buscador; arrastrar para moverse,
rueda del mouse (zoom hacia el cursor) o botones para acercar/alejar. Pestaña **JSON**: árbol plegable con búsqueda y botón Copiar por bloque.
Los datos van embebidos en el HTML: no lo subas a git ni lo compartas.

## EtherChannel / LAG como uplink

Cuando dos switches se unen con varios cables (EtherChannel/LACP) el JSON muestra las interfaces físicas, no el nombre del port-channel,
dentro del mismo campo y separadas por coma, en el mismo orden en ambos lados:

```json
{ "interface": "Gi1/0/23, Gi1/0/24",
  "neighbor_device": { "port_id": "Gi1/0/1, Gi1/0/2", ... } }
```

`interface` = puertos del equipo que descubre; `port_id` = puertos del vecino. Con un solo cable queda un único nombre, como siempre.
El diagrama dibuja una línea por cada pareja de puertos.

## Nombres de interfaz

En el JSON final los nombres se unifican en su forma abreviada: `GigabitEthernet1/0/23` → `Gi1/0/23`, `TenGigabitEthernet1/1/1` → `Te1/1/1`,
`XGigabitEthernet0/0/1` y `Ten-GigabitEthernet` (Comware/FS) → `XGE...`, `FortyGigabitEthernet` → `Fo`, `HundredGigE` → `Hu`, `FastEthernet` → `Fa`.
Los que ya vienen abreviados o no tienen forma larga (`ge-0/0/1` de Juniper, `10GE1/0/4` y `MultiGE0/0/0` de Huawei) no cambian.

## Velocidad (`--threads`)
Los equipos de un mismo nivel se exploran en paralelo por SSH. Al iniciar (después de las credenciales) se elige con un número: 1) 8 (por defecto, Enter) o 2) 16 conexiones simultáneas. `--threads N` fija el valor y no pregunta; `--threads 1` vuelve al modo secuencial. Si ves fallos de conexión (banner SSH, timeouts) usa menos hilos (`--threads 4`). El orden de los vecinos en el JSON no cambia.

## Cancelar una búsqueda larga
- **Ctrl+C**: termina las consultas en curso (unos segundos), no abre sesiones nuevas y guarda el resultado **parcial** (JSON y HTML con `cancelled: true`; los equipos sin explorar llevan `note: cancelado por el usuario`). Un segundo Ctrl+C sale de inmediato sin guardar.
- **Aviso a los 3 minutos** (y cada 3 minutos después): indica cuánto lleva y cuántos equipos visitó; `Enter` sigue esperando, `c` cancela y guarda lo descubierto.

## Ejecutar en Windows sin abrir VS Code
- **Doble clic en `iniciar.bat`** (si quieres un icono en el Escritorio: clic derecho sobre `iniciar.bat` > Enviar a > Escritorio (crear acceso directo)): pregunta la IP del switch raíz y deja la ventana abierta al terminar.
- **Desde CMD / PowerShell**, con los argumentos de siempre: `iniciar.bat 10.1.1.1 --vendor huawei --threads 4`.
- No hace falta activar ningún entorno: `iniciar.bat` usa, en este orden, la carpeta `.venv` del proyecto, la variable `CDP_PYTHON` (ruta a un `python.exe`), el entorno conda `cdp_cisco` si existe y, si no hay ninguno, crea `.venv` e instala las dependencias la primera vez (requiere Python 3.10+ y acceso a pip).
- Los resultados (JSON, HTML, debug) se guardan en la carpeta `output` del proyecto.

## Uplink del raíz y PoE de cada switch

- El menú de uplinks exige escribir al menos una interfaz (no hay opción "ninguna"); se vuelve a preguntar hasta que se indique.
- Para cada switch (raíz y los de abajo) se agregan `poe_used_w` (PoE utilizado) y `poe_available_w` (PoE disponible = vatios libres) y `poe_budget_w` ("Power Budget": potencia PoE total del switch; en Huawei es `Power Max Value`), también visibles en el diagrama. Si el equipo no tiene PoE o el comando no se puede interpretar, los campos se omiten.
- En "Interfaces con vecino" de cada switch, cada Access Point muestra su consumo PoE actual en vatios (`interface_poe_w` en el JSON). Otros equipos con PoE (teléfonos, cámaras) no se muestran. Huawei: `display poe power slot N`.

## Dónde se va el tiempo (`--debug`)

Con `--debug`, al final se imprime una tabla por equipo (inicio→fin y segundos por fase: espera de cupo, conexión, datos del equipo, vecinos, SFP, PoE, datos del AP, bajada a vecinos) y una suma por fase. "Bajada a vecinos" incluye todo lo que hay debajo, por eso no se suma. El tiempo del menú de uplink es espera humana.
