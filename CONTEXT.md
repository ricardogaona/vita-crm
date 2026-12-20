# Vita CRM

Language for the salon: the people it serves, the visits it records, and the follow-up that belongs to each visit.

## Language

**Clienta**:
A person registered to receive services at the salon.
_Avoid_: cliente, paciente

**Clienta inactiva**:
A clienta the salon has withdrawn from current care while keeping her history.
_Avoid_: eliminada

**Servicio**:
A catalog item the salon offers. An atención records the servicios actually performed, each with a quantity.
_Avoid_: tratamiento, producto

**Atención**:
A visit in which the salon actually served a clienta. It may be linked to the reserva that booked that visit, and then it falls on the same calendar day as that reserva.
_Avoid_: servicio, servicios realizados, turno, cita

**Reserva**:
An appointment booked for a clienta. It occupies the agenda for its duration. It may be linked to the atención that served that booking.
_Avoid_: turno, cita

**Agenda**:
The salon's single schedule of reservas. Two reservas of different clientas still compete for the same time. A reserva confirmada or a reserva atendida occupies the agenda; a reserva cancelada or a reserva ausente does not.
_Avoid_: calendario, disponibilidad

**Reserva confirmada**:
A reserva the salon accepted and has not marked as attended, cancelled, or missed. It occupies the agenda.
_Avoid_: reserva pendiente

**Reserva atendida**:
A reserva marked as served. Recording its atención marks it as served. It occupies the agenda.
_Avoid_: reserva cerrada

**Reserva cancelada**:
A reserva the salon withdrew. It does not occupy the agenda.
_Avoid_: reserva eliminada

**Reserva ausente**:
A reserva whose clienta did not come. It does not occupy the agenda.
_Avoid_: no-show, falta

**Reserva futura**:
A reserva confirmada dated today or on a later calendar day.
_Avoid_: reserva abierta

**Seña**:
The amount a clienta already left with the salon when booking a reserva. It is optional, zero or positive, recorded by the salon, and not calculated by the system. A blank seña means nothing was left in advance. An atención with no reserva has no seña.
_Avoid_: depósito, anticipo, pago

**Saldo a cobrar**:
The amount still due at an atención after subtracting the seña of its reserva. It is never negative. The atención still keeps its total.
_Avoid_: resto, deuda, vuelto

**Servicios previstos**:
The catalog servicios, each with a quantity of at least one, that the salon expects to perform at a reserva. They are optional, carry no price, and are not an atención. The same servicio may appear more than once.
_Avoid_: servicios de la reserva, servicios opcionales

**Ciclo de seguimiento**:
The span that one atención opens for a clienta and that her next atención closes. It admits a single contacto.
_Avoid_: campaña, follow-up

**Contacto**:
The record that the salon reached a clienta about the atención that opened that ciclo de seguimiento.
_Avoid_: seguimiento, mensaje

**Elegible**:
A clienta activa whose latest atención is old enough to follow up, and who has no reserva futura.
_Avoid_: pendiente, contactada

**Pendiente**:
The current ciclo de seguimiento of an elegible clienta when it has no contacto yet.
_Avoid_: elegible

**Contactada**:
The current ciclo de seguimiento of an elegible clienta when it already has its contacto.
_Avoid_: cerrada, notificada

**Consentimiento de marketing**:
A clienta's acceptance of promotional communications from the salon.
_Avoid_: autorización, opt-in
