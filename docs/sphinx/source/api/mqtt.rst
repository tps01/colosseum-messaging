.. _mqtt-subscription:

MQTT broker and subscriptions
-----------------------------

Run a live broker before using this bench row::

   [messaging.mqtt]
   mqtt_id = 1
   host = "127.0.0.1"
   port = 1883
   client_id = "colosseum-bench"
   topic = "device/status"


Use ``publish`` for direct publication while a listener records messages::

   col.messaging.mqtt.listen(
       mqtt_id=1, key="mqtt_status", topic="device/#",
       fail_pattern=r"\b(ERR|FAULT|offline)\b",
   )
   col.messaging.mqtt.stop_listen(mqtt_id=1, key="mqtt_status")
   col.messaging.mqtt.verify_listen(key="mqtt_status", max_silence_s=0.5, min_received=1)


See :ref:`messaging-delivery-readiness` before a one-shot publication and :doc:`/config_reference` for connection settings.
