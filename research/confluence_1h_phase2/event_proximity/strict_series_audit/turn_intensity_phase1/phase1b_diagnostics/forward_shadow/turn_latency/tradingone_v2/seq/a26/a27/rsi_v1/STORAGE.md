# Custodia del volumen de 1GB

Se conserva el volumen confirmado de 1.000MB. No se modifican la frecuencia
de cinco segundos, perfiles, entradas, salidas ni indicadores.

El archivo de una jornada UTC contiene respuestas bookTicker con más de
48 horas. Se conservan bytes exactos, metadatos de solicitud/recepción, SHA256
y receipt IDs. Las velas, todos los eventos, posiciones, fills, decisiones,
WAIT y cadenas hash permanecen íntegros en SQLite. El último quote queda
fijado en caliente. Book.receipt(id) consulta datos calientes o el gzip verificado.

La compresión corre en un hilo independiente. Publica el fichero mediante
rename atómico después de fsync, vuelve a leerlo y compara cada byte contra
SQLite, valida los recibos y publica su hash e índice completo antes de borrar
cualquier original. La retirada usa transacciones cortas de 200 recibos.
Un corte entre publicación y retirada deja duplicados recuperables: al reiniciar
se verifica el archivo y se completa la retirada sin alterar operaciones.
Un archivo corrupto detiene el arranque; una verificación fallida no retira datos.
Los gzip no se purgan automáticamente. Los recibos originales de cada operación
y la trayectoria observada siguen disponibles; no se recrean precios ausentes.

Se mide todo /data, incluyendo SQLite, WAL, archivos, informes y temporales.
Se comprueban tanto el presupuesto nominal de 1.000.000.000 bytes como el espacio
físico libre. Alertas estructuradas STORAGE_ALERT al 70% y 85% se conservan en
storage-state.json y health. La pausa se enclava al 92% o antes si quedan menos
de 64MiB físicos o presupuestarios. Ninguna pausa liquida posiciones virtuales.

STORAGE_STOP.json conserva la causa y el checkpoint de posiciones cuando
está disponible. El trabajador cierra SQLite y permanece sin HTTP ni escrituras.
Un reinicio no elimina ese estado. Para reanudar, el operador debe verificar
custodia y capacidad, resolver el espacio, reconocer explícitamente el marcador
y reiniciar sólo igod-paper-trader. No debe borrar archivos de evidencia.

La compresión reduce la parte de respuestas originales; los diarios completos
siguen creciendo. No se promete retención infinita con 1GB. Una pausa de
almacenamiento se informa como discontinuidad, sin entradas recuperadas.
