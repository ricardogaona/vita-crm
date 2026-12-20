# Calendario de reservas

El spec publicado está en https://github.com/ricardogaona/vita-crm/issues/12. Este documento es el detalle de implementación acordado en la sesión.

Especificación del calendario del módulo de Reservas. El listado actual se mantiene. El calendario es una vista de las reservas que ya existen.

## Objetivo

Permitir ver la agenda del local por mes, por semana y por día, identificar qué días y horas tienen reservas, y abrir la ficha de una reserva desde el calendario.

## Alcance

El calendario muestra reservas confirmadas y atendidas. Cada reserva muestra la hora, la clienta y el estado. La vista del día muestra además las observaciones.

Queda fuera de este alcance:

- servicio previsto, seña, pago, profesional y duración
- horario del local, días cerrados, horarios especiales y disponibilidad
- crear una reserva tocando un día o un hueco vacío del calendario
- editar, mover o eliminar una reserva desde el calendario
- buscar una clienta desde el calendario

El encabezado del calendario tiene el botón «Nueva reserva», que abre el mismo formulario de alta que el listado. La edición y la baja siguen en el listado y en el formulario. Un hueco vacío no crea una reserva. La búsqueda por nombre, teléfono o documento sigue en el listado.

No hay modelo nuevo ni migración. El glosario no cambia: el calendario es una vista de la reserva.

## Datos

Una reserva entra al calendario cuando su estado es `confirmed` o `attended`. Las canceladas y las ausentes no aparecen. Una confirmada de un día ya pasado sigue apareciendo como confirmada.

La fecha y la hora se leen en `America/Argentina/Buenos_Aires`, la zona del sistema. El día de una reserva es la fecha local de `scheduled_at`. La hora mostrada es la hora local, en formato `H:i`.

El nombre de la clienta es el del sistema: apellido, nombre.

El orden es cronológico: `scheduled_at` ascendente y, si la hora coincide, `pk` ascendente. Las tres vistas usan ese orden.

La consulta del período visible trae solo las reservas de esas fechas y de esos dos estados. No se pagina.

## Acceso y dirección

La vista exige la misma sesión que el resto de la aplicación. Sin sesión, redirige al login del admin.

La dirección es `/reservas/calendario/`, nombre `reservas:calendario`.

| Parámetro | Valores | Si falta o no es válido |
| --- | --- | --- |
| `vista` | `mes`, `semana`, `dia` | Se abre `mes` |
| `fecha` | `YYYY-MM-DD` | Se abre el mes de hoy |

Si `fecha` no es válida, se abre el mes de hoy aunque `vista` sea válida. Si `vista` no es válida y `fecha` sí lo es, se abre el mes de esa fecha.

Ejemplo: `/reservas/calendario/?vista=dia&fecha=2026-12-18`.

La ruta `calendario/` se registra antes de `<int:pk>/`.

## Navegación

El menú lateral «Reservas» abre el calendario del mes de hoy y permanece activo en el listado, porque la ruta pertenece al mismo módulo. El listado, en `/reservas/`, suma el botón «Calendario». Ese botón abre el mes de hoy. El calendario tiene el enlace «Listado», que vuelve a `/reservas/`, y a su derecha el botón «Nueva reserva», que abre `/reservas/nueva/`.

El calendario tiene una fecha de referencia. Mes muestra el mes de esa fecha. Semana muestra la semana de lunes a domingo que contiene esa fecha. Día muestra esa fecha.

Controles:

- Mes, Semana y Día cambian la vista y conservan la fecha de referencia.
- Anterior y Siguiente mueven un mes, una semana o un día, según la vista.
- Hoy pone la fecha de referencia en la fecha de hoy y conserva la vista actual.

Al mover un mes, si el día de referencia no existe en el mes destino, la fecha pasa al último día de ese mes. El 31 de enero, Siguiente en la vista de mes abre febrero con fecha de referencia el último día de febrero.

Tocar el número de un día, en el mes o en la semana, abre la vista de ese día. Un día vacío también se abre.

La línea de una reserva abre su ficha. El enlace lleva `volver` con la dirección del calendario desde el que se abrió, incluida la vista y la fecha. En el listado, el enlace de la ficha lleva `volver` con la dirección actual del listado, incluidos la búsqueda, la fecha, el estado y el tamaño de página. La ficha, cuando `volver` es una dirección de este calendario o de este listado, usa esa dirección como camino de vuelta. Si `volver` falta o no es una de esas direcciones, la ficha vuelve al calendario del mes de hoy. Guardar el alta abre el mes de la fecha de la reserva. Cancelar el alta y eliminar una reserva vuelven al mes de hoy. La edición sigue volviendo a la ficha. El contenido de la ficha no cambia. `volver` solo acepta esas direcciones internas.

El día de hoy se distingue en las tres vistas. El número de hoy se ve marcado. Las reservas de ese día no cambian.

## Vista de mes

El mes es el mes calendario de la fecha de referencia, de lunes a domingo. Los días del mes anterior y del mes siguiente aparecen solo para completar la primera y la última semana. Esos días se ven más tenues. Si tienen reservas confirmadas o atendidas, se listan igual que las del mes.

Cada día muestra su número y todas sus reservas, sin recorte ni «+N más». La celda crece con el contenido. Cada reserva muestra la hora, la clienta y el estado. Las observaciones no se muestran en el mes.

Un día sin reservas confirmadas ni atendidas muestra solo el número del día.

## Vista de semana

La semana va de lunes a domingo y contiene la fecha de referencia.

Si la semana tiene al menos una reserva confirmada o atendida, las filas son horas enteras, desde la hora de la primera reserva de esa semana hasta la hora de la última. Las horas intermedias sin reservas también se muestran. Una reserva a las 09:30 queda en la fila de las 09:00. Si en esa fila y ese día hay más de una reserva, se apilan en el orden cronológico.

Cada reserva muestra la hora, la clienta y el estado. Las observaciones no se muestran en la semana.

Un día sin reservas deja la columna vacía, con el número del día visible.

Si la semana no tiene ninguna reserva confirmada ni atendida, se ven los siete días y el aviso «No hay reservas esta semana.». No se dibujan filas de horas.

No hay un horario fijo de apertura. La grilla nace de las reservas de esa semana.

## Vista de día

El día muestra las reservas confirmadas y atendidas de la fecha de referencia, en orden cronológico. Cada una muestra la hora, la clienta, el estado y las observaciones. Si no hay observaciones, no se muestra un renglón vacío.

La fecha de atención y la atención vinculada siguen en la ficha.

Si el día no tiene reservas confirmadas ni atendidas, se muestra «No hay reservas este día.».

## Presentación

Las páginas se renderizan en el servidor con Django Templates, Tabler y el layout existente. No se agrega una librería de calendario. Cambiar de vista, de período o de día es una navegación normal.

El estado usa la misma insignia que el listado: azul para confirmada y verde para atendida. Si la celda es angosta, la insignia pasa a la línea de abajo.

En una pantalla angosta, el mes y la semana se desplazan de costado. Cada día conserva un ancho legible. Las reservas siguen listadas todas. La vista del día es una sola columna.

Los estilos propios van en `static/css/app.css`.

Textos de la pantalla:

- título: Calendario
- vistas: Mes, Semana, Día
- período: Anterior, Siguiente, Hoy
- vuelta: Listado
- alta: Nueva reserva
- semana vacía: No hay reservas esta semana.
- día vacío: No hay reservas este día.

## Pruebas

Las pruebas viven en `reservations/tests.py`, con el mismo estilo que el resto del módulo. Cubren:

- las tres vistas muestran una reserva confirmada y una atendida, con hora, clienta y estado
- la vista del día muestra las observaciones
- una reserva cancelada y una ausente no aparecen
- una URL sin `vista` ni `fecha`, o con una fecha inválida, abre el mes de hoy
- una `vista` inválida abre el mes
- Anterior, Siguiente, Hoy y el cambio de vista conservan la fecha acordada
- tocar el número de un día abre la vista de ese día
- la ficha abierta desde el calendario vuelve a esa vista y esa fecha
- la ficha abierta desde el listado vuelve a ese listado
- la ficha abierta sin `volver` válido vuelve al calendario del mes de hoy
- una semana sin reservas muestra los siete días y el aviso, sin filas de horas
- un día sin reservas muestra el aviso de la vista de día
- dos reservas a la misma hora quedan en orden de creación
- el mes incluye los días vecinos que completan la primera y la última semana
- el calendario muestra el botón «Nueva reserva» y no muestra la búsqueda
- sin sesión, el calendario redirige al login

La zona de las pruebas es la del sistema, Buenos Aires.
