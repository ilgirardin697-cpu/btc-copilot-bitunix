# I-GOD Paper Trader continuo — prospectivo, separado del replay

12/12: política de1GB confirmada en STORAGE.md. El archivado gzip es verificado
antes de retirar originales; todos los diarios y las velas siguen en SQLite.
GitHub dispone de escritura. ci.yml es una plantilla de la rama auxiliar de
Actions para transferir los commits auditados sin reescribirlos y validar
Linux/Python3.12, datos de diciembre e imagen privada. Nunca activa Railway.
NOTICE.txt conserva licencias y atribuciones; no se publica una imagen abierta.

Tres cuentas: LOW27_ALMA4, LOW29_EMA4 y LOW27_SMA4, 10.000 USDT virtuales
cada una. No se selecciona ganador. El replay y la evidencia f19aa1c siguen
intactos. Guardian, V8, indicadores operativos, PR53/54 y Divergence
Intelligence no se modifican.

El trabajador está implementado. En Railway sólo están preparados el servicio
vacío y el volumen; no hay código conectado ni instancia activa.

## Ejecución prospectiva

- Un cierre H1 recibido y verificado produce LONG, SHORT o WAIT.
- Se registran el cierre de mercado, la recepción real y la decisión.
- Se confirma la decisión en SQLite **antes** de solicitar bookTicker.
- LONG usa el ask recibido y SHORT el bid recibido, después de la decisión,
  con comisión 0,1% y slippage adverso 0,05% originales. No usa un open anterior.
- El adaptador de cotizaciones hereda seq.Paper y reutiliza su apertura,
  dimensionamiento, contabilidad, fills, coste del BE y control de drawdown.
  La entrada se hace con un punto de precio; no se aporta un high/low futuro.
- SL, TP1 1% al 50%, BE con costes, trailing 1,5 ATR y timeout 24h conservan
  sus parámetros. Se gestionan con cotizaciones recibidas, no velas recuperadas.
  El BE se aplica tras el parcial independientemente del ATR. El ATR válido
  sólo habilita el trailing. Ninguna actualización puede aflojar el stop.
- Tras una desconexión, el primer precio nuevo puede producir una salida con
  gap. La trayectoria no observada queda como desconocida. Las señales
  recuperadas se registran y rechazan para una entrada prospectiva.
  La primera actualización tras reiniciar, una interrupción de la fuente o
  un hueco de reloj mayor a dos ciclos se clasifica como recuperación, incluso
  si el cruce tiene menos de 15 minutos. La continuidad vuelve a establecerse
  sólo después de verificar la actualización.

Los recibos REST de bookTicker no aportan timestamp de mercado; se conserva el
intervalo solicitud/recepción de nuestro servidor. Son fills virtuales
modelados sobre bid/ask observado, no fills reales ni profundidad garantizada.
El spread observado se añade al slippage original. No se presenta el nuevo
modo como idéntico al replay de opens M15.
Cada entrada y fill de salida conserva cantidad modelada, lado del libro,
cantidad visible, cantidad ya modelada en esa cotización y suficiencia del
saldo visible. Una insuficiencia se etiqueta expresamente y aparece en el
resumen diario. No se presupone profundidad adicional ni ejecución garantizada;
no se introduce un filtro de liquidez retrospectivo.

Los controles técnicos se fijaron antes de operar: antigüedad de señal H1
menor a 15 minutos; primera cotización solicitada después de la decisión,
latencia de respuesta <=10s y antigüedad de procesamiento <=10s. No son filtros
de indicadores y no se ajustan tras ver resultados.

## Datos y contexto

Sólo GET unsigned a data-api.binance.vision: time, klines y ticker/bookTicker.
Es el dominio de [datos públicos sin autenticación de Binance](https://developers.binance.com/docs/binance-spot-api-docs/faqs/market_data_only).
Velas cerradas, una vela de solapamiento para detectar revisiones y descarga
exclusivamente del tramo pendiente. M15 mantiene pivotes de cinco barras
equivalentes a Frame; H1 se recalcula sólo al cambiar su último cierre.

Cada nueva normalización se deriva de las respuestas originales retenidas,
con hash, URL y tiempos de solicitud/recepción. También se vuelven a verificar
los datos normalizados persistidos contra los originales al reiniciar.

Cada decisión conserva AO, ADX/DMI, pececillos, tendencia, tiburones, roja,
BBWP, FE27/HMA5 ya auditado y línea/velocidad de Trend Speed. Todo es contexto
descriptivo; no se añade ninguna condición de entrada.

El mercado sigue etiquetado BINANCE_SPOT / SYNTHETIC_DIRECTIONAL_PAPER.
Futuros siguen bloqueados: este piloto no dispone de un modelo verificado
completo de contrato, mark price, funding y costes de futuros/préstamo.

## SQLite y funcionamiento

Base propia /data/igod-paper-v1.sqlite, WAL/FULL, tres cuentas y eventos
confirmados juntos. Los snapshots contienen estado y pendientes; los
históricos se guardan una vez, en tablas incrementales. No se reescribe una
copia de todos los trades/marks en cada tick.

Una exclusión de escritor SQLite impide dos procesos simultáneos. Un cierre
abrupto libera el bloqueo del proceso. Hay verificación de recibos, cadena de
eventos, checkpoints y coherencia. Una corrupción o cambio de implementación
detiene el arranque; nunca se reinicia automáticamente una cuenta.

Cotizaciones cada 5s cuando hay posición o entrada pendiente. Sin exposición
se consulta el reloj público cada 60s y se ingieren los nuevos cierres.
Se conserva cada WAIT, cruce, entrada, rechazo, salida, TP, parcial, SL, BE y
actualización del trailing. Ninguna descarga histórica genera fills prospectivos.

## Resumen diario

/data/reports/YYYY-MM-DD.json y resumen estructurado en logs, por cuenta:
posiciones abiertas/cerradas, equity neta, cambio neto del día, neto de trades
cerrados, costes, drawdown, decisiones y motivos de rechazo. Un día previo al
arranque se etiqueta NOT_ARMED; se indican día parcial, marks obsoletos y
errores de fuente. No se envían mensajes Telegram.
El proceso emite además métricas horarias del tamaño de SQLite/WAL, crecimiento,
CPU y pico RSS de Linux. Las mediciones sintéticas locales se conservan en
RESOURCES.json y RESOURCE_RSS.json; no sustituyen las mediciones de Railway.

## Operaciones de preparación

Desde PowerShell, ops.ps1 tiene acciones explícitas y ninguna activa el piloto:

- Verify: pruebas del módulo.
- Publish: push normal de la rama de PR58, sin merge ni force.
- Compare: períodos congelados 27/11–11/12 y extensión 18/11–11/12.
- Build: exporta el contexto Docker permitido a una ruta corta nueva.

Compare conserva el ancla/calientamiento previsto para cada replay. Verifica
que la extensión no cambie ningún registro del ledger original. No selecciona
perfil ni optimiza parámetros. La comparación fija de diciembre ya se ejecutó
en Actions: datos, recibos y operaciones están conservados y verificados.
El registro privado sigue siendo un requisito pendiente; DEPLOYMENT.md recoge
los resultados y la intervención mínima necesaria. Railway continúa inactivo.

[Procedimiento Railway y coste](DEPLOYMENT.md). [Plan fijado](PLAN.md).
[Configuración propuesta](deployment.json).

PAPER ONLY. TRADE AUTHORITY NONE. REAL EXECUTION DISABLED.
