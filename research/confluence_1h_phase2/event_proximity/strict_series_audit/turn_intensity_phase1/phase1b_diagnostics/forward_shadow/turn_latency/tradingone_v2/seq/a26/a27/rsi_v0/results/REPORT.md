# I-GOD RSI PAPER V0 — resultados virtuales y estado de integración

Integración preparada localmente para PR58. Publicación bloqueada por permisos 403 del conector y falta de red del proceso local.
No se ha desplegado ningún servicio ni modificado ningún archivo productivo o evidencia anterior.

## Operaciones efectivamente simuladas

BTCUSDT Binance Spot: 18/11/2026 00:00–26/11/2026 07:00 UTC. Tres cuentas independientes de 10.000 USDT virtuales.
Se reutilizaron capturas públicas históricas verificadas, no datos recién descargados. El periodo se fijó por disponibilidad antes de calcular sus resultados.
3.404 velas H1, 1.468 M15 (incluido calentamiento), 367 horas de solapamiento verificadas y 796 M15 de evaluación. Ancla inicial H1 fija: 3.204.

| Perfil | Entradas | Cerradas L/S | Neto realizado USDT | Neto marcado USDT | Comisiones totales USDT | DD máximo marcado |
|---|---:|---:|---:|---:|---:|---:|
| LOW27_ALMA4 | 6 | 2/3 | 104.758442 | 93.584043 | 31.781261 | 0.3831% |
| LOW29_EMA4 | 6 | 2/3 | 53.302149 | 42.184653 | 34.880642 | 0.8699% |
| LOW27_SMA4 | 6 | 2/3 | 97.456843 | 79.550598 | 31.718166 | 0.5774% |

Cada perfil conserva una posición LONG abierta al corte; no se fuerza su cierre ni se oculta su pérdida no realizada. ALMA y SMA rechazan un cruce por posición ya abierta; EMA no tiene ese rechazo.
Son 18 entradas virtuales y 15 operaciones cerradas entre las tres cuentas; no constituyen una cartera conjunta ni operaciones reales.

CSV completos:
- [LOW27_ALMA4: operaciones](LOW27_ALMA4_trades.csv), [entradas](LOW27_ALMA4_entries.csv), [equity](LOW27_ALMA4_equity.csv), [decisiones](LOW27_ALMA4_decisions.csv), [rechazos](LOW27_ALMA4_rejections.csv), [fills](LOW27_ALMA4_fills.csv).
- [LOW29_EMA4: operaciones](LOW29_EMA4_trades.csv), [entradas](LOW29_EMA4_entries.csv), [equity](LOW29_EMA4_equity.csv), [decisiones](LOW29_EMA4_decisions.csv), [rechazos](LOW29_EMA4_rejections.csv), [fills](LOW29_EMA4_fills.csv).
- [LOW27_SMA4: operaciones](LOW27_SMA4_trades.csv), [entradas](LOW27_SMA4_entries.csv), [equity](LOW27_SMA4_equity.csv), [decisiones](LOW27_SMA4_decisions.csv), [rechazos](LOW27_SMA4_rejections.csv), [fills](LOW27_SMA4_fills.csv).

## Integración y validación

Los cruces RSI H1 cerrados generan planes que entran en el broker original seq.Paper al siguiente open M15 modelado. No se usa persistencia del color ni se convierten AO/ADX/DMI/BBWP/Konkorde/TSA en filtros.
Perfiles auditados LOW27 ALMA4, LOW29 EMA4 y LOW27 SMA4, percentiles con ancla inicial congelada. Sin FE ni cooldown adicionales, optimización o elección de ganador.
Regresión final: **1496 pruebas, cero fallos/errores**. Incluye las cuatro del ZIP y quince adicionales. Las diez comprobaciones históricas de aislamiento pasan sin cambios.
El primer intento detectó una ampliación de workflow no permitida y ausencia local de tzdata. Se eliminó el workflow y se confinó todo el addendum nuevo bajo seq/a26/a27/rsi_v0. Se verificó el wheel tzdata de la caché contra su SHA256 oficial de PyPI y se usó sólo en la ruta local de dependencias de pruebas.
Repeticiones independientes producen resúmenes idénticos y CSV byte a byte idénticos. Todos los ledgers se verificaron por hash y toda entrada remite a un cruce; ningún fill precede a su entrada.
Reinicio real del proceso/adaptador en el corte 22/11: idénticos ledgers y economía en los tres perfiles. Repetir el último lote no duplica operaciones. SQLite integrity_check: ok.

## Persistencia y datos nuevos

Adaptador preparado, sin arrancar como servicio: SQLite WAL/FULL, checkpoint atómico de las tres cuentas, posiciones, pendientes, costes, bloqueo por drawdown, barras cerradas, hashes y cadena de recibos.
Revisiones de historia, huecos, datos futuros/obsoletos, corrupción y cambios del código detienen el proceso. No se reinicia automáticamente una cuenta dañada.
El polling sólo utiliza GET públicos de klines/time. Las pruebas bloquean rutas de órdenes/cuentas. No hay credenciales, SDK de ejecución, Telegram ni despliegue.
Cada lote enlaza los rangos de ledger y el instante real de recepción. Más de una vela acumulada se clasifica como recuperación histórica; los fills a open son supuestos del modelo, incluso al ingerir datos nuevos.
Se entrega el checkpoint en el ZIP de revisión. Para la continuación se conserva el código exacto y los datos. El adaptador refetch completo e historia creciente requieren un piloto controlado, no se presentan como servicio escalado.
La adquisición nueva y la comparación 27/11–11/12 del PLAN.md siguen pendientes por el bloqueo de acceso, sin sustituir sus fechas o presentar la caché como datos nuevos.

## Costes, límites y conclusiones anteriores

Broker original sin cambios: riesgo modelado 0,5%, exposición máxima 1x, TP1 1% al 50%, BE con costes + trailing ATR, timeout 24h y halt DD 5%. Comisión 0,1% y slippage adverso 0,05% por fill.
Resolución M15 adverse-first. SHORT es aritmética direccional sintética, no préstamo Spot ni simulación completa de futuros/funding. No son fills observados en el mercado. Gaps pueden exceder el riesgo.
Muestra pequeña, histórica y reutilizada; no demuestra ventaja económica ni paridad privada Bitman. Los resultados negativos y artefactos sellados anteriores permanecen intactos y no quedan refutados por estos resultados de entradas distintas. Divergence Intelligence excluido; PR53/54 sin reactivación.

Fuentes y hashes: [manifest de capturas](manifest.json), [validación](VALIDATION.json), [reinicio](restart.json), [resumen](summary.json).
Documentación del proveedor: [Binance Spot market data](https://developers.binance.com/docs/binance-spot-api-docs/rest-api/market-data-endpoints).

**PAPER TRADING ONLY — TRADE AUTHORITY NONE — REAL EXECUTION DISABLED — NO DEPLOYMENT.**

Archivo completo con datos, recibos originales, ledgers y checkpoint: [evidence.zip](../evidence.zip). Extraer en una ruta corta de caché para evitar el límite de rutas de Windows.
