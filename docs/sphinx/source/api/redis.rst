.. _redis-subscription:

Redis subscription and evidence
-------------------------------

Start a Redis endpoint before running a live procedure::

   [messaging.redis]
   redis_id = 1
   host = "127.0.0.1"
   port = 6379
   db = 0
   timeout = 5.0


A missing key returns ``None``. A receive timeout is an error. A live listener records messages under a single evidence key::

   col.messaging.redis.listen(
       redis_id=1, channel="events", key="redis_status",
       fail_pattern=r"\b(ERR|FAULT|offline)\b",
   )
   col.messaging.redis.stop_listen(redis_id=1, key="redis_status")
   col.messaging.redis.verify_listen(key="redis_status", min_received=1)



See :ref:`messaging-delivery-readiness` before a one-shot publication and :doc:`/config_reference` for connection settings.
