# Paper Trader R3: software verificado, activación bloqueada por registro privado

PAPER ONLY. TRADE AUTHORITY NONE. REAL EXECUTION DISABLED.

PR58 conserva la rama original y los commits auditados, sin merge ni force push.
No se han modificado Guardian, V8, indicadores operativos, PR53/54, Divergence
Intelligence ni los siete servicios existentes.

Las tres cuentas siguen separadas: LOW27 ALMA4, LOW29 EMA4 y LOW27 SMA4.
Se conservan gestión, parámetros y consultas cada cinco segundos con exposición.
Los resultados son históricos Spot sintéticos; todavía no hay una instancia
prospectiva activa ni operaciones nuevas de Railway.

## Validación reproducible

Linux Python 3.12.16 / NumPy 2.3.5: 51 pruebas específicas satisfactorias;
regresión completa: 1.551 pruebas, cero fallos, una omisión del ensayo de
empaquetado que requiere root. El Dockerfile ejecuta obligatoriamente las 51
pruebas y el aislamiento dentro del contenedor. La omisión del host no evita
esas comprobaciones.

[Regresión y construcción](https://github.com/ilgirardin697-cpu/btc-copilot-bitunix/actions/runs/49008637415).
El paso de publicación de ese run terminó bloqueado por visibilidad; los tests,
build, aislamiento, inventario y consulta pública habían pasado.

La imagen tiene 45 archivos de fuentes permitidos y un manifiesto, Python3.12,
sin tests ni .git de la etapa descartada. No contiene ejecutores, credenciales
Bitunix, Guardian, V8 ni el monorepo. La stdlib se resuelve con sysconfig y
sys.base_prefix. Se conserva el guard de archivos y red; es aislamiento de
aplicación, no una garantía de sandbox frente a código nativo hostil.

El ensayo real de Docker deniega antes de I/O DNS/socket privados, órdenes
HTTP/GET, procesos, archivos privados y escrituras fuera del volumen. También
carga 300 velas. La consulta pública real comprobó time y bookTicker con cero
cuentas armadas. bookTicker no acredita el instante de mercado; cada fill
registra bid/ask, cantidad visible y suficiencia como limitación explícita.

La base del build auditado:
python@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64.
La receta fijada y los logs se conservan en los artefactos de Actions.
El ZIP de fuentes es determinista entre Windows y Linux. No se afirma
reproducibilidad binaria de imágenes.

## Comparación histórica terminada

Intervalo fijo [27/11/2026 00:00 UTC, 11/12/2026 00:00 UTC).
Capital inicial: 10.000 USDT virtuales por cuenta. Sin selección ni optimización.

| Perfil | Cerradas | Neto USDT | Comisiones USDT | Drawdown máximo |
|---|---:|---:|---:|---:|
| LOW27 ALMA4 | 11 | -129,0202 | 54,2682 | 2,0098% |
| LOW29 EMA4 | 10 | -138,3244 | 48,7080 | 2,0459% |
| LOW27 SMA4 | 11 | -129,0202 | 54,2008 | 2,0098% |

EMA y SMA conservan una señal pendiente al corte, sin inventar su entrada.
No quedan posiciones abiertas. ALMA y SMA coinciden en neto, pero sus cuentas,
comisiones, decisiones y diarios son independientes.

La continuación del 18/11 al mismo corte conserva exactamente los prefijos
sellados de f19aa1c: 1.025, 1.023 y 1.024 registros. Neto por cuenta: +46,9684,
-16,6714 y -46,7997 USDT, respectivamente. No se suman ambos períodos como
muestras independientes. No es evidencia de rentabilidad.

Los 107 archivos del artefacto están preservados fuera de su caducidad temporal:
rama igod-paper-evidence-20261212, ci-evidence/december-20261212.
SHA256 exterior: 6844f69aa7d702bb7f4a4d35dac9ec2b4bc621ffe8ff1a7d29cc230efcfd017a.
Cada parte base64, ZIP y archivo interior ha sido verificado también localmente.
Las 3.912 H1 y 2.016 M15 del tramo pendiente, y 3.757 H1 / 2.880 M15 de la
continuación, coinciden exactamente con las respuestas REST originales.
Cantidades de salida, comisiones, gross/net y capital marcado están conciliados.
Los ZIP anteriores f19aa1c y R2 no se han sobrescrito.

## Un GB, preservación y recursos

STORAGE.md fija gzip de cotizaciones antiguas, conservando bytes exactos y
metadatos. Verifica archivo, hashes y correspondencia con SQLite antes de
retirar originales. Velas, eventos, WAIT, fills, trades y cadenas quedan
conservados. Un fallo de custodia detiene la operación.

Alertas duraderas al 70% y 85%; pausa enclavada al 92% o antes si la reserva
física/lógica es inferior a64MiB. No se liquida ficticiamente una posición.
La pausa persiste tras reiniciar. No se borran archivos gzip automáticamente.

Ensayo sintético Linux: 2.000 cotizaciones, tres posiciones, 103.841.792 bytes
de pico RSS, 0,00219 vCPU medios extrapolados a5s, 43.918.295 bytes/día de
crecimiento de SQLite antes del archivado. No incluye recálculo H1, red ni
reportes. No es una medición de Railway; el GB tiene capacidad finita y se
mantiene la parada segura. El registro original del ensayo conserva una frase
heredada de Windows; platform=linux y peak_rss_bytes_linux acreditan el entorno.

Estimación incremental: 3–7 USD/mes, suponiendo RAM media0,25–0,5GB,
CPU0,01–0,05vCPU, volumen1GB y poco egreso. No es un límite ni una factura
medida. Tarifas: https://docs.railway.com/pricing/plans.

## Bloqueo del registro y publicación controlada

La primera imagen de prueba quedó pública pese al destino previsto privado.
Se retiró el paquete exacto y se comprobó que su digest ya no se descarga.
No contenía secretos ni ejecutores; no se puede garantizar que nadie descargara
una imagen mientras estuvo pública. La causa de la visibilidad automática no
se da por resuelta.

Dos ensayos posteriores sólo publicaron imágenes scratch sin código ni datos.
La API y el pull anónimo confirmaron visibilidad pública incluso sin etiqueta
de repositorio. No se volvió a subir contenido de aplicación a esos destinos.
Las comprobaciones de privacidad permanecen estrictas; no se autoriza usar
un paquete público para eludir este bloqueo.

ci.py image-check construye y valida sin publicar. ci.py image exige una
credencial exclusiva de publicación y primero comprueba una imagen vacía:
metadatos private y descarga anónima denegada. Sólo entonces puede subir
el simulador. Después verifica nuevamente private, pull autorizado por digest
y rechazo del pull anónimo. El config digest local NO sustituye un digest de
manifiesto del registro.

La plantilla ci.yml tiene publicación desactivada. Un operador debe proporcionar
un registro privado verificable. Si se usa GHCR, el secreto de Actions previsto
es IGOD_PAPER_GHCR_PUBLISH_TOKEN, sólo para publicar paquetes; nunca se copia
al build, imagen, volumen o entorno del trabajador. No enviar el token por
chat. Una credencial de lectura distinta debe configurarse en el plano de
control de Railway para el pull. El conector Railway no admite esas credenciales.
No se presenta todavía una referencia de registro como imagen definitiva.

## Railway pendiente, sin activación

Proyecto victorious-energy:6c6bb439-74e8-44f8-9af8-3777e38ada89.
Entorno production:16363ee1-7337-4d0f-a168-63a88d00dbe8.
Patch:710c7884-43fe-459f-ad97-4332fc49279b.

Sólo crea:
- igod-paper-trader:1ad33c88-747e-4aab-83bd-0630d3cc551c.
- igod-paper-data:f09c9e01-eb88-4130-8e0e-2964f0a89c11,1000MB,/data,Europa.

No hay fuente, despliegue, variables privadas, referencias compartidas ni dominio.
La comparación con el inventario inicial confirma siete servicios y tres volúmenes
existentes idénticos. No se ha llamado accept-deploy.

La API no permite configurar una instancia que sólo existe en el patch. Tras
autorización final se crea vacía, se fija Europa igual que el volumen, una réplica,
sleep false, restart ALWAYS, overlap0, drain30s y límites0,5GB/0,5vCPU.
La región provisional del servicio vacío sigue us-west2; no se conecta una fuente
hasta corregirla. deployment.json contiene las llamadas concretas previstas.

Antes de solicitar activación deben completarse: privacidad/pull del registro,
digest inmutable publicado y pull privado de Railway. Después se revisa el patch
y se pide autorización para arrancar exclusivamente este servicio. Esa
autorización no se presupone. Tras arrancar: comprobar tres cuentas nuevas,
tiempos reales, persistencia y un reinicio sin duplicados; la desconexión nunca
se contabiliza como ejecución prospectiva.
