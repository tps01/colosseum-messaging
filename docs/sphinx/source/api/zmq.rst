.. _zmq-subscription:

ZMQ peers and subscriptions
---------------------------

Assign separate PUB and SUB rows::

   [[messaging.zmq]]
   zmq_id = 1
   endpoint = "tcp://127.0.0.1:5555"
   socket = "pub"
   mode = "bind"

   [[messaging.zmq]]
   zmq_id = 2
   endpoint = "tcp://127.0.0.1:5555"
   socket = "sub"
   mode = "connect"
   topic = "events"


ZMQ PUB and SUB are different configured ids. The listen thread owns the SUB
socket, and the send thread owns the PUB socket::

   col.messaging.zmq.listen(
       zmq_id=2, key="status", fail_pattern=r"\b(ERR|FAULT|offline)\b",
   )
   # stimulate the unit while the listen thread records each broadcast
   col.messaging.zmq.stop_listen(zmq_id=2, key="status")
   col.messaging.zmq.verify_listen(key="status", max_silence_s=0.5, min_received=1)

   col.messaging.zmq.start_sender(zmq_id=1)
   col.messaging.zmq.enqueue(zmq_id=1, payload="arm", topic="cmd")
   col.messaging.zmq.stop_sender(zmq_id=1)


See :ref:`messaging-delivery-readiness` before a one-shot publication and :doc:`/config_reference` for connection settings.
