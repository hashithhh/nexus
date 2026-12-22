# Merlin payments: incident review for 14 February

Invented document for evaluation.

## What happened

At 09:12 on 14 February the Merlin payments service began to reject card payments. The rejection rate rose to 38 percent within ten minutes. Bank transfers were not affected. Engineers restored normal service at 10:55. In total, 5,310 payments failed, and 4,870 of them succeeded when customers tried again later that day.

## Cause

A configuration change released at 09:05 lowered the connection limit of the fraud-check service from 400 to 40. The change was meant for the staging environment. The fraud-check service then ran out of connections, and Merlin treated each timeout as a declined card. The database was healthy throughout. The on-call engineer first suspected the card network, which delayed the diagnosis by about 25 minutes.

## Response

The team rolled back the configuration change at 10:41. An earlier attempt to restart the fraud-check service at 09:50 did not help. Support staff published a notice on the status page at 09:40. No customer was charged twice, and no card details were exposed.

## Follow-up

Configuration releases now need approval from a second engineer. Merlin will report a fraud-check timeout as a temporary error instead of a decline. An alert will fire when the connection pool is more than 80 percent full. The team decided against moving the fraud-check service into Merlin itself, because the two teams release on different schedules. The follow-up work is owned by the platform team and is due by the end of March.
