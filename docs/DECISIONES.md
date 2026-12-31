# MementoMori — decisiones de diseño

Documento vivo. Lo acordado con el dueño del proyecto desde el 14-12-2026.

## 1. Qué es y por qué
- **Repositorio**: `DioxCorp/MementoMori`, público (HACS) desde la primera beta (15-12-2026), con un historial
  limpio y sin datos de la casa del autor. Licencia MIT, como GausSolar.
- **Nombre**: se escribe **MementoMori**, todo junto y con las dos M en mayúscula (decisión del dueño, 14-12-2026).
  Solo donde HA obliga a minúsculas (dominio de la integración) será `mementomori`.
Integración de Home Assistant para que el **histórico de energía** (estadísticas largas del recorder, las que usa el
panel de Energía) sobreviva a cualquier reinstalación, sin depender de restaurar una copia completa de HA.
- El autor perdió años de histórico en reinstalaciones anteriores y **no se fía de las restauraciones completas de HA**.
  Lo único que de verdad quiere proteger es el histórico de energía; el resto lo reinstala sin problema.
- Debe funcionar **dentro de HA**, sin depender de Claude ni de otra máquina.
- Búsqueda previa en HACS (14-12-2026): «Import Statistics» (klausj1) importa, pero no hace copias programadas ni
  restauración con continuidad; Zeitarchiv tampoco encaja. Por eso, integración propia.

## 2. Copias
- **Qué**: todas las series de estadísticas largas (cientos en una casa con muchos aparatos), filas horarias completas (`sum`, `state`, `mean`,
  `min`, `max`) más los metadatos de cada serie (unidad, `has_sum`, `mean_type`…). Se guardan los ids de entidad tal
  cual, para que la reasignación de la 0.3 sirva también con copias antiguas.
- **No** se copian las estadísticas a corto plazo (5 min): HA no deja volver a importarlas, y mientras existen ya
  están en el propio HA (decisión del dueño, 14-12-2026).
- **Formato portátil**: `statistics.jsonl.gz` (formato propio versionado `mementomori/1`: una línea de cabecera y
  una línea por serie, para leer y escribir serie a serie con poca memoria; las copias de los scripts anteriores
  `statistics.json.gz` se leen como completas) + `csv.zip` (los mismos
  datos en CSV, para abrir con una hoja de cálculo) + `SUMMARY.txt` (resumen legible por serie).

### Esquema de copias (dueño, 14-12-2026)
- **Completa cada 10 días**: todo el histórico, bien comprimido.
- **Diaria**: todo lo cambiado **desde la última completa** (diferencial, no incremental en cadena). Para restaurar
  basta la completa + la diaria del día elegido; si una diaria se estropea, las demás siguen valiendo.
- **Mensual**: la primera completa de cada mes se marca como mensual (no hace falta leer el histórico otra vez).
  Contiene todo el histórico hasta ese día, tal como estaba entonces.
- **Cuántas se guardan**: diarias **20 días**; completas de 10 días **6** (≈ 60 días); mensuales **4 meses**.
  Un fichero que cuenta en dos grupos no se duplica. Del orden de 125 MB para 1,1 millones de filas.
- **Cambios en horas antiguas** (corrección a mano en HA, importaciones): cada copia guarda una huella de todo el
  histórico; si algo antiguo cambió, en vez de la diaria se hace una completa en ese momento.
- Además, copia **bajo demanda** desde el panel.

### Integridad
- Cada copia lleva su **suma de verificación** (SHA-256) en un índice. Nada más escribirla se vuelve a leer y se
  comprueba.
- **Cada semana** se revisan las copias que están en sitios que el propio sistema ve: carpeta local, pendrive o disco
  conectado, almacenamiento montado en la Raspberry/HA o un ordenador de la red local. Se comprueba que estén, que la
  suma coincida y que se puedan abrir; si falta o falla alguna, aviso en HA. Hay que medir cuánto tarda en una
  Raspberry antes de dar la frecuencia por buena.
- **Destinos de copias de HA** (Google Drive, SFTP…; 0.2, dueño, 30-12-2026): también se comprueban solos cada
  semana. Se descarga cada copia, se compara su suma de verificación y se abre; si está dañada y la local está bien,
  se borra allí y se vuelve a subir (sustituye a la idea anterior de que el usuario comprobara la nube a mano).

### Dónde
- **0.1**: carpeta dentro de HA (siempre) + cualquier carpeta que HA vea: almacenamiento de red añadido en HA
  (NAS, carpeta compartida de un PC; `/share/…`) y **pendrive USB** (por comprobar cómo lo expone HA OS).
  **Botón de descarga** en el panel. Lista de las copias que hay en cada destino.
- **0.2** (dueño, 30-12-2026): **siempre las integraciones oficiales que ya existen**. MementoMori usa los
  *destinos de copias de seguridad* de HA (la misma pieza que usan las copias propias de HA): Google Drive, OneDrive,
  Dropbox, SFTP, WebDAV, Synology, S3, Backblaze… sirven todos igual sin programar cada uno. FTP clásico no existe
  como integración oficial, así que no se ofrece (SFTP sí). Se excluyen el disco propio de HA (ya está la carpeta
  local) y Home Assistant Cloud (guarda una sola copia y se perdería la copia real del usuario).
- Pensado para el usuario típico (Raspberry Pi), no solo para la casa del autor: no se puede dar por hecho un NAS.
  Si HA vive en una máquina virtual dentro del propio NAS, una copia solo ahí no basta.

### Si el histórico encoge (dueño, 14-12-2026)
- La copia completa con más filas **no se borra nunca**, para que un HA recién instalado y casi vacío no vaya
  desplazando las copias buenas.
- Si una completa nueva tiene claramente menos filas que la anterior, **aviso en HA y se sigue copiando** con
  normalidad (no se para).

### Tiempos
- Cada copia guarda cuánto ha tardado cada paso (leer, escribir, verificar, copiar a cada destino) y lo enseña en
  HA, para medir en máquinas reales (Raspberry Pi) sin herramientas aparte.

### Informe de rendimiento (solo betas; dueño, 14-12-2026)
- Las versiones **beta** tienen un botón que genera un informe de rendimiento; las estables no lo tienen.
- Contiene solo: versión de MementoMori, versión e instalación de HA, hardware simplificado (modelo de placa o
  tipo de CPU, arquitectura, memoria), número de series y filas, tamaños, tiempos de cada paso, historial de
  tiempos de las últimas copias y errores (tipo de error, sin rutas).
- **Nunca**: valores de energía, ids de entidades, nombres, rutas, direcciones IP, ubicación ni nada que
  identifique la casa.
- En GitHub, un formulario de issue «Informe de rendimiento (beta)» para pegarlo o adjuntarlo, con campos
  sencillos (tipo de almacenamiento: tarjeta SD, SSD, USB…; comentarios).
- Idea aplicable también a otras integraciones (GausSolar).
- Se envía **a mano**: el usuario lo descarga, lo puede leer y lo manda él. Nada sale de casa solo (dueño).
- Canal: un **Google Forms** del dueño, sin cuenta ni registro para el usuario; las respuestas van a una hoja de
  cálculo suya. Un solo formulario para todas sus integraciones. El formulario de issue de GitHub queda como
  alternativa para quien tenga cuenta. Más adelante, el botón puede abrir el formulario ya rellenado (el usuario
  solo revisa y pulsa Enviar).
- Formulario (creado el 14-12-2026, dos preguntas: informe obligatorio y comentarios):
  https://docs.google.com/forms/d/e/1FAIpQLSfWMJexLiN761ji3tfbNEXGCeeFTQ8QGo4F3HxyiMSG3ZuQXA/viewform
  Campos para el envío directo: informe `entry.1978371948`, comentarios `entry.641393680`. Probado: acepta
  respuestas sin iniciar sesión, también enviadas desde fuera del navegador.
- El tipo de disco donde vive HA (tarjeta SD, USB/SSD, NVMe…) lo detecta la integración en HA OS; no se pregunta.
- El informe incluye también el **espacio libre** de cada destino (total y libre, tipo: local/red/USB).

### Espacio libre
- La integración enseña en HA el espacio libre de cada destino y cuánto ocupan sus copias.
- Antes de escribir, comprueba que cabe (la copia más el temporal, con margen). Si no cabe, no escribe, avisa y
  **no** borra copias buenas para hacer sitio.

### Otros
- Escritura segura: fichero temporal y luego renombrar; permisos privados; estado de la última copia visible en HA
  (fecha, series, filas, destinos correctos o con error) y aviso si falla.
- Los scripts actuales leen por websocket con un usuario de HA propio, no administrador y solo local («Copias
  histórico»); la integración, al vivir dentro de HA, leerá directamente del recorder.

## 3. Restauración (lo que se ha probado)
- **HA vacío**: importar todas las series tal cual (`recorder/import_statistics`, en bloques de 5.000 filas).
  Probado en Docker: 1.291 de 1.293 valores mensuales idénticos; las 2 diferencias son contadores de ciclos del BMS
  que en el HA viejo eran de tipo media.
- **HA que ya tiene datos**: importar solo las filas **anteriores** a la primera hora que HA grabó él mismo y después
  `recorder/adjust_sum_statistics` desde ese corte, para que el contador siga sin salto. **No** desplazar las sumas
  antiguas a negativo (salen barras negativas el primer mes).
- Siempre: copia nueva justo antes, ensayo en un HA de prueba y verificación después (ninguna hora negativa, unión
  suave, totales por año iguales, horas propias de HA idénticas).
- La escritura del recorder es asíncrona: esperar a que termine antes de comprobar.

## 4. Importar histórico de fuera (hecho a mano en la casa del autor, candidato a función)
- **SMA ennexOS / Sunny Portal** (CSV «Mes/Semana/Día»): unificar, elegir la fuente más fina por día, corregir
  huecos con reglas acordadas con el dueño, repartir los totales diarios por horas con la curva típica del mes
  (con topes por hora y por inversor) e importarlo como si lo hubiera grabado HA, en las entidades reales.
- **Dinero del panel de Energía**: reconstruir las series de coste/compensación = kWh de cada hora × precio de su época
  (periodos de precio que da el usuario), sin tocar lo que HA ya calculó.

## 5. Procesado opcional: suavizar picos tras cortes
Decisión del dueño: **los datos de HA se dejan tal cual los graba HA**; no se arreglan en el HA. Pero la integración
podrá ofrecer, como **opción que el usuario activa**:
- detectar horas que faltan seguidas de una hora con el pico acumulado (HA reiniciado, inversor sin comunicación;
  el corte puede ser corto o de días);
- repartir ese pico con la curva del mismo día o de los días vecinos, **sin cambiar el total**;
- enseñar antes lo que va a cambiar y hacer copia antes de tocar nada.

**Picos fantasma** (31-12-2026, dueño; hecho en 0.4.0b1): un aparato que se reinicia manda un dato erróneo un
momento (el cargador del coche mandó el total de su contador como energía de la sesión: 267 kWh en una hora el
25-12-2026). Opción *Configurar → Corregir picos imposibles*:
- Pico = hora con más de 10 veces la hora alta normal de su serie (la mayor tras quitar el 2 % más alto, mínimo 3
  horas; hace falta un historial de 48 horas con movimiento). No marca los picos de recuperación tras un corte
  (son reales y de otro tamaño).
- No siempre hay contador total: si otra serie midió lo mismo (sus horas coinciden ±2 % en una ventana de ±30 días
  alrededor del pico, al menos 3 horas y el 90 %, y en ese momento es normal), se ofrece la **medida precisa**; si
  no, solo la **estimada** (media de justo antes y justo después). El usuario elige por pico: precisa, estimada o
  no tocar. Se ofrecen hasta 10 por pasada, los más recientes primero.
- Se corrige solo el tramo de 5 minutos malo mientras HA guarda esos datos (unos 10 días); si no, la hora. Con
  `async_adjust_statistics` (lo mismo que *Herramientas para desarrolladores → Estadísticas*): las horas
  siguientes se recolocan. Copia completa antes; se comprueba leyendo la hora después.
- Es la única función que cambia horas grabadas por HA, y solo con la elección y confirmación explícitas.
- Ensayo con los datos reales del cargador en el HA de pruebas: propuso precisa 1.384 Wh (estimada 1.326 Wh); tras
  corregir, la hora quedó en 1.384 Wh, el tramo de 5 minutos en 140 Wh como el contador y las horas siguientes
  intactas. Con 3 días de ventana no encontraba el contador (el coche carga pocas horas): por eso 30 días.

## 6. Hoja de ruta (dueño, 14-12-2026)
- **0.1** (con sus betas): hacer la copia, guardarla y restaurarla. Es el núcleo; nada más.
- **0.2**: guardar las copias en la nube.
- **0.3** (cambiado el 30-12-2026): primera versión **estable** y petición para entrar en la lista oficial de
  HACS. Restaurar y descargar se quedan en el menú *Configurar* (sin panel propio en la barra lateral, decisión del
  dueño); para que se encuentre, la página del dispositivo lleva un enlace *Visitar* a la integración, y el README
  lo explica con capturas.
- **0.4**: corregir picos fantasma (0.4.0b1); mejor panel de configuración. Leer lo que HA ya tiene en la pestaña de Energía (red, fotovoltaica,
  batería, generadores…) y proponer esas series; el usuario confirma cuáles añadir. Si la instalación cambia
  (ampliación, sensores con otro nombre), poder **reasignar** desde el panel qué serie antigua corresponde a qué
  entidad nueva, para que el histórico siga en su sitio.
- **Más adelante**: recuperación/importación de históricos de fuera: un proceso lo más automático posible para los
  CSV de SMA ennexOS / Sunny Portal, y probar otras plataformas para traer históricos más largos que la propia
  instalación de HA.
- Principio: **la integración no necesita ninguna IA**. Lo que hoy se ha hecho a mano con ayuda de IA (elegir series,
  reasignar nombres, importar ennexOS) debe quedar como pasos fijos y explicados en el panel; si hiciera falta una IA,
  no tendría sentido hacer la integración.

## 7. Primera beta 0.1.0b1 (15-12-2026)
- Carpeta local: `/config/mementomori` (privada). Al estar en `/config`, las copias propias de HA (y su
  subida a Google Drive) ya las incluyen.
- Hora de la copia diaria elegible al instalar (por defecto 03:30). La comprobación semanal se hace justo
  después de la copia diaria cuando han pasado 7 días.
- Restaurar: acción «Restaurar histórico». Sin «Aplicar» solo enseña qué haría con cada serie; al aplicar,
  hace antes una copia completa, importa, espera al recorder y relee cada serie para comprobarla. Busca la
  copia en la carpeta local y en las demás. Las filas de series que cambiaron de tipo (media → contador) no
  se pueden importar en el tipo nuevo: se saltan.
- Comprobación semanal con reparación: si una copia de otro destino (pendrive, NAS) está dañada y la de la carpeta
  local está bien, se vuelve a copiar sola desde la local (solo copias de MementoMori; dueño, 15-12-2026).
- Botón «Descargar la última copia»: zip de la última completa (+ su última diaria), enlace de 1 hora.
- Botones «Copiar ahora» y «Comprobar copias ahora»; en las betas, «Informe de rendimiento (beta)».
- Avisos (notificaciones de HA): copia fallida, destino que falla o sin espacio, copias dañadas, histórico
  que encoge. Sensor «Problema» encendido mientras haya algo que mirar.

## 8. Segunda beta 0.2.0b1: destinos de copias de HA (30-12-2026)
- En la configuración, lista con los destinos de copias de HA disponibles; el usuario marca los que quiera.
- Cada copia viaja como un único `.tar` sin comprimir (lo de dentro ya va comprimido) con el nombre de la copia.
  La suma de verificación del tar, el tipo y la completa de la que depende van en los metadatos del destino.
- En la lista de copias de HA (Ajustes → Sistema → Copias de seguridad) aparecen con un nombre claro:
  «MementoMori 2026-12-30 03.30 completa (solo histórico de energía)». No llevan configuración, base de datos,
  carpetas ni complementos; la limpieza automática de HA no las borra (no van marcadas como suyas) y
  MementoMori solo borra las suyas.
- Una diaria se sube con su completa si esa completa todavía no está allí. Mismas reglas de conservación que en
  local. Si un destino falla, la copia sigue hecha en local y en las carpetas; aviso en HA.
- Restaurar: si la copia ya no está en esta máquina, se descarga del destino, se comprueba y luego se restaura.
- Probado en el HA de pruebas (30-12-2026) con la integración oficial SFTP Storage contra un servidor SFTP de pruebas y
  el histórico real de pruebas (333 series, 1,1 M filas): completa subida en 0,5 s (18,8 MB), diaria sola; copia
  dañada en el servidor detectada y vuelta a subir; tras borrar las copias de la máquina y del pendrive, la
  restauración las descarga del servidor, las comprueba y prepara las 333 series. Si se intenta restaurar una copia
  de MementoMori desde la pantalla de copias de HA, HA la rechaza con un error y no toca nada.
- Google Drive en la casa del autor: integración oficial con credenciales propias de Google Cloud (proyecto
  «Home Assistant»); la aplicación de Google sigue en modo «Prueba» (la conexión caduca a los 7 días) hasta
  poner una página principal y de privacidad para publicarla.

### Beta 0.2.0b2 (30-12-2026)
- Primera copia real en la casa del autor con Google Drive: correcta (21 MB en Drive en 7 s), pero tardó 35 min
  porque HA tenía un hilo atascado gastando un núcleo entero (se arregló reiniciando HA; tras el reinicio, la
  completa tarda ~66 s, lectura 9 s).
- Fallo encontrado con esa copia lenta: mientras leía, HA cerró una hora nueva y unas series quedaron con ella y
  otras sin ella; la copia siguiente lo tomó por un cambio y fue completa. Ahora cada copia fija al empezar su hora
  de corte (la última hora terminada, con 15 min de margen) y no lee nada posterior.
- Compresión nivel 6 en vez de 9: 31 % menos de procesador por un 5 % más de tamaño.

### Beta 0.2.0b3: menú «Configurar», restaurar sin accidentes e icono (dueño, 30-12-2026)
- «Configurar» abre un menú: **Ajustes**, **Descargar una copia** y **Restaurar el histórico**. Un botón no puede
  abrir una descarga en el navegador, por eso la descarga va en el menú, con el enlace allí mismo.
- Restaurar: eliges una copia de la lista (de todos los sitios, también Google Drive) **o subes un fichero**
  (.zip descargado de MementoMori o .tar del destino). Primero se lee y se analiza sin escribir nada: series que se
  añadirán, que se completarán y que ya están, filas a escribir, y **entidades de la copia que ya no existen**. Solo
  se escribe si se marca a propósito «Sí, quiero escribir este histórico». Antes, copia completa de seguridad; al
  terminar, aviso con el resultado.
- Icono: cerebro de perfil con ramas de circuito por dentro (estilo de las ramas de HA, dibujo propio), azul
  #18BCF2; versión final simplificada por el dueño, con el interior blanco y fondo transparente (se ve bien en tema claro y oscuro). Fuente en `docs/images/logo.svg`; HA lo lee de `custom_components/mementomori/brand/`.

## 9. Versión 0.3.0 estable (30-12-2026)
- El dueño no encontraba la restauración: estaba en *Configurar* y él buscaba en la página del dispositivo. HA no
  deja poner en esa página un botón que abra el menú, así que se añade `configuration_url`
  (`homeassistant://config/integrations/integration/mementomori`): HA muestra *Visitar* y lleva a la integración.
- Comprobaciones automáticas en GitHub (pruebas, HACS y hassfest). Hassfest pedía declarar `http` (enlace de
  descarga) en las dependencias y `hassio` (solo el informe de rendimiento) en `after_dependencies`.
- Al ser estable, el botón del informe de rendimiento desaparece (solo existe en betas).

## 10. Pendiente de decidir con el dueño
- Primer beta tester: Raspberry Pi 4 con un medidor de 3 pinzas (casa real, pocas series), instalado por HACS;
  manda el informe de rendimiento.
