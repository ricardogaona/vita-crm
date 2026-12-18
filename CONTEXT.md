# Vita CRM

Language for the salon: the people it serves, the visits it records, and the follow-up that belongs to each visit.

## Language

**Clienta**:
A person registered to receive services at the salon.
_Avoid_: cliente, paciente

**Clienta inactiva**:
A clienta the salon has withdrawn from current care while keeping her history.
_Avoid_: eliminada

**Atención**:
A visit in which the salon actually served a clienta.
_Avoid_: servicio, turno, cita

**Reserva**:
An appointment booked for a clienta.
_Avoid_: turno, cita

**Reserva confirmada**:
A reserva the salon accepted and has not marked as attended, cancelled, or missed.
_Avoid_: reserva pendiente

**Reserva futura**:
A reserva confirmada dated today or on a later calendar day.
_Avoid_: reserva abierta

**Ciclo de seguimiento**:
The span that one atención opens for a clienta and that her next atención closes. It admits a single contacto.
_Avoid_: campaña, follow-up

**Contacto**:
The record that the salon reached a clienta about the atención that opened that ciclo de seguimiento.
_Avoid_: seguimiento, mensaje

**Elegible**:
A clienta activa with consentimiento de marketing, whose latest atención is old enough to follow up, and who has no reserva futura.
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
