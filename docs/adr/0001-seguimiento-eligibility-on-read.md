---
status: accepted
---

# Calculate seguimiento eligibility when the screen opens

Vita needs a seguimiento list of clientas whose latest atención is old enough and who have no reserva futura. A stored queue would go stale as soon as a clienta books, returns, or loses consentimiento de marketing.

Eligibility is calculated with the ORM each time the screen opens. The only new record is a contacto, one per atención. Staff open a wa.me link themselves and mark the contacto by hand. There is no cron, worker, database view, settings table, or WhatsApp Business API.

## Considered options

- A scheduled job that fills a queue of clientas due for contact. Rejected: a reserva futura, a new atención, or a withdrawn consentimiento would leave that queue stale, and this salon does not run a worker for seguimiento.
- WhatsApp Business API, so sending the message records the contacto. Rejected: opening the chat is not proof the message was sent. Staff mark the contacto by hand.
- Contacting the same atención again every 30 days. Rejected: a ciclo de seguimiento admits one contacto and closes when the next atención is recorded.

## Consequences

- Deleting an atención deletes its contacto. The previous atención, if any, becomes the current ciclo.
- A clienta already contacted stays on the screen as contactada until a reserva futura or a newer atención takes her out. She is pendiente again only after that newer atención is old enough.
- Removing a contacto returns that ciclo to pendiente. The history that remains is one standing contacto per atención that still exists.
