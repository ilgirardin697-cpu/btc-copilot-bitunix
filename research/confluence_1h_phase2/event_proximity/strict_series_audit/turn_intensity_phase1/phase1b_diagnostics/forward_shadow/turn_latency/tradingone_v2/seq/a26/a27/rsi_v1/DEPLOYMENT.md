# Piloto Railway — preparado, NO activado

Actualización confirmada12/12: se mantiene1GB, tres perfiles y cinco segundos.
La política vigente es STORAGE.md: gzip verificado de quotes antiguos,
alertas70/85%, reserva64MiB y pausa enclavada92%. No se amplía el volumen.
GitHub ha confirmado push:true. La validación Linux y el traslado de objetos
Git se ejecutan en una rama auxiliar de Actions; PR58 conserva sus SHA.
La imagen se publicará privada por las licencias y fuentes incluidas. Su pull
requiere una credencial sólo-lectura en la configuración de registro del nuevo
servicio, fuera del entorno del contenedor. Nunca se solicitan claves Bitunix.

Proyecto victorious-energy: 6c6bb439-74e8-44f8-9af8-3777e38ada89.
Entorno existente production: 16363ee1-7337-4d0f-a168-63a88d00dbe8.

Recursos nuevos preparados en el patch 710c7884-43fe-459f-ad97-4332fc49279b:

- Servicio igod-paper-trader: 1ad33c88-747e-4aab-83bd-0630d3cc551c.
- Volumen igod-paper-data: f09c9e01-eb88-4130-8e0e-2964f0a89c11.
- Montaje propio /data, 1.000 MB, europe-west4-drams3a.
- Ninguna fuente conectada; ningún build o despliegue. Cero variables compartidas.
- Los siete servicios previos y sus tres volúmenes mantienen su configuración
  y sus despliegues. El patch sólo crea el nuevo servicio y su volumen.

La API no permite actualizar una instancia que aún sólo existe como creación
pendiente: devuelve Service instance not found. Por eso RAM/CPU/restart están
preparados en deployment.json y **todavía no aplicados**. La región provisional
del servicio vacío es us-west2; debe fijarse a Europa, como su volumen, antes
de conectar código o una imagen.

## Aislamiento

El build exporta 42 archivos permitidos: módulos puros reutilizados, parámetros
y fuentes de indicadores necesarios para sus verificaciones, y el nuevo
adaptador. No copia el repositorio completo, .git, .env, ejecutores, Guardian,
V8, credenciales ni artefactos de usuario. COPY es explícito y existe ignore
específico del Dockerfile.

El arranque comprueba hashes y variables sin imprimir valores secretos;
rechaza BITUNIX/API keys/tokens. Sólo habilita HTTPS al dominio público de datos
y GET a time, klines y bookTicker. Bloquea DNS/red privada, métodos o rutas de
órdenes, cabeceras privadas y procesos externos. Los accesos a ficheros están
limitados a fuentes permitidas, biblioteca Python, certificados y volumen.

El lanzador usa root únicamente para dar al UID10001 la carpeta de su volumen
nuevo; baja a UID/GID10001 antes de cargar el trabajador y de acceder a red.
No hay endpoint público ni servidor de órdenes.
La biblioteca Python se resuelve mediante sysconfig y sys.base_prefix:
stdlib/platstdlib, extensiones y paquetes instalados activos. No se habilita
el prefijo completo del intérprete o del venv, PYTHONPATH ni carpetas arbitrarias.
La prueba crea un venv real y permite importar la stdlib externa mientras
sigue denegando un archivo ajeno situado dentro del propio venv.

La prueba del paquete exportado en un proceso aislado bloquea operaciones
privadas antes de I/O y carga 300 velas con los módulos/configuraciones reales.
Eso es una comprobación de aplicación, no una prueba con el daemon Docker:
este ordenador no tiene Docker instalado. El Dockerfile obliga a pasar el
mismo smoke test dentro de Linux durante el build. No se autoriza arrancar el
piloto si falla, si aparecen credenciales o si faltan verificaciones.

## Imagen y configuración

Se prepara una **imagen privada fijada por digest**, creada a partir del
contexto cerrado exportado. No se conecta automáticamente este monorepo a la
rama de producción. Esto evita heredar el railway.json raíz, cuyo startCommand
es live_auto.py, y evita desplegar automáticamente al modificar otras ramas.

La documentación actual de Railway [sustituye Config as Code por IaC](https://docs.railway.com/infrastructure-as-code).
No se modifica ni migra la configuración de los otros siete servicios.
Los ajustes del nuevo servicio se aplicarán de forma individual por API.
No hay un apply de proyecto completo, nuevas variables privadas ni workflow
de despliegue.

Exportar un contexto a una carpeta corta nueva con ops.ps1 -Action Build.
Con Docker disponible, desde ese contexto:

```text
docker build --platform linux/amd64 -t igod-paper-trader:review .
docker run --rm --network none igod-paper-trader:review --isolation-check
```

El segundo comando sólo comprueba aislamiento y cálculos; no arma cuentas ni
consulta precios. El build ya incluye una comprobación equivalente obligatoria.
Además, una etapa verification ejecuta las 39 pruebas específicas en Python
3.12 y NumPy2.3.5. La etapa runtime depende de su marcador de éxito, por lo que
BuildKit no puede omitirla. Los dos archivos de pruebas y su localizador .git
vacío sólo existen en esa etapa desechada: no se copian al runtime.

La reproducibilidad comprobada es la del ZIP de fuentes: dos exportaciones
son idénticas byte a byte. La imagen Linux aún no se ha construido. El tag
base del Dockerfile debe resolverse y registrarse por digest en el build
revisado; tampoco se presenta como verificada la igualdad binaria de imágenes.

Tras aprobar el build, publicar la imagen en un registro privado y conservar
su digest exacto. Las credenciales de publicación del registro pertenecen al
operador y no se pasan al contenedor. No se ha publicado una imagen en esta fase.

## Procedimiento después de autorización expresa

1. Confirmar GitHub y completar el push normal en PR58. Sin merge ni force.
2. Obtener y auditar los datos nuevos del período fijo; conservar los tres resultados.
3. Pasar pruebas, el build Linux y docker run --isolation-check.
4. Volver a consultar el patch: sólo pueden figurar los dos IDs anteriores,
   sin variables compartidas, modificaciones ni eliminaciones de los siete.
5. Con autorización, confirmar únicamente la creación vacía del servicio y
   volumen. Aún sin fuente, no ejecuta ningún trabajador.
6. Aplicar desiredServiceUpdate de deployment.json al nuevo ID: Europa,
   una réplica, sleep false, restart ALWAYS, overlap0, 0,5GB RAM/0,5vCPU.
   Ningún otro servicio puede aparecer en las llamadas.
7. Configurar el pull privado sólo en el servicio nuevo y conectar,
   de forma pendiente, la imagen por digest validado;
   revisar variables del nuevo servicio, montajes y cambios. No añadir keys.
8. Con autorización de activación ya concedida, confirmar ese despliegue.
   Verificar UID, acceso público a datos, ausencia de credenciales, tres cuentas
   nuevas sin trades históricos y generación de recibos/quotes posteriores.
9. Probar un reinicio del servicio nuevo y verificar deduplicación, continuidad
   del checkpoint y volumen. No tocar los otros siete.
10. Revisar crecimiento del volumen, latencia, gaps, errores, reports y gasto.

No se ejecutó ninguno de los pasos de activación. No se propone cambiar el
método de entrada histórico para mejorar diciembre ni usar sus resultados para
seleccionar perfil.

## Coste incremental estimado

Con [tarifas oficiales de Railway](https://docs.railway.com/pricing/plans):
RAM10 USD/GB-mes, CPU20 USD/vCPU-mes, volumen0,15 USD/GB-mes y egreso0,05 USD/GB.

| Supuesto de uso medio | Estimación mensual |
|---|---:|
| RAM 0,25–0,5 GB | 2,50–5,00 USD |
| CPU media 0,01–0,05 vCPU | 0,20–1,00 USD |
| Volumen hasta 1 GB | hasta 0,15 USD |
| Egreso pequeño de solicitudes públicas | aproximadamente 0,01–0,10 USD |
| Margen de previsión total | **3–7 USD/mes adicionales** |

Es una estimación, pendiente de medir el piloto. No es un límite de gasto.
Si consumiera continuamente los topes propuestos de RAM y CPU, se aproximaría
a 15 USD/mes más almacenamiento/egreso. La cuota y créditos del plan actual se
comparten con los servicios existentes; no se supone una segunda suscripción.
No se ha consultado ni modificado facturación. Revisar ocupación del volumen:
no se borran históricos para encubrir falta de espacio.
El GB inicial es capacidad de piloto, no una garantía de conservación
indefinida: conservar cotizaciones y tres journals cada cinco segundos puede
acumular decenas de MB al día mientras haya exposición. Medir su crecimiento
y ampliar exclusivamente este volumen antes de agotar su capacidad.
La medición de 2.000 cotizaciones con tres cuentas expuestas dio 2.543,616
bytes/cotización: unos 44MB/día a cinco segundos, y menos de 23 días por GB
antes de márgenes. Otra muestra de 500 dio 43,88MB/día y pico working set
Windows de 93,2MB. No son mediciones Linux ni resultados económicos.
Se mantiene1GB por decisión expresa. El archivado reduce respuestas en caliente;
los diarios y los gzip conservados siguen creciendo. Las alertas y la pausa
protegen la información; no se promete retención infinita. No se cambió ningún
volumen en Railway. El coste nominal de almacenamiento sigue hasta0,15USD/mes.

PAPER ONLY. TRADE AUTHORITY NONE. REAL EXECUTION DISABLED. NO ACTIVACIÓN.
