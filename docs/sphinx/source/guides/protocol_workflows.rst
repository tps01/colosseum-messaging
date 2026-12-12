Messaging workflows
===================

Choose a workflow according to the endpoint you need:

* :doc:`/api/http`: requests, response checks, and transport errors.
* :ref:`messaging-delivery-readiness`: Redis, ZMQ, MQTT, continuous capture, and subscription readiness.
* :doc:`/api/ssh`: host keys, connection setup, commands, and background collection.
* :doc:`/api/scp`: SFTP/SCP selection and saved-file evidence.

Offline smoke
-------------

Run from the repository root::

   colosseum run examples/test_messaging_sim.py -g examples/configs/config.messaging.sim.toml

This uses in-memory clients for HTTP, Redis, ZMQ, MQTT, SSH and SCP. Expected
exit: 0, with response/exec/download measurement rows and PASS verifications.
Background SSH creates stdout/stderr files, and SFTP/SCP downloads are saved
under the run directory. The simulator teaches API flow and does not validate
network timing, broker behavior, authentication or a real server.

.. literalinclude:: ../../../../examples/test_messaging_sim.py
   :language: python


Failure categories
------------------

.. list-table::
   :header-rows: 1

   * - Event
     - Interpretation
   * - Connection refused, handshake failure, or broken transport
     - The operation cannot complete; normally ERROR and an exception.
   * - Completed HTTP error response or SSH nonzero exit
     - Recorded response/result; verify status or exit code explicitly.
   * - Response does not meet expected content
     - Verification FAIL; later steps continue.
   * - Receive or collection timeout
     - No completed result within the wait; do not interpret as an empty success.
   * - Listener/sender worker fails
     - Stop/join the worker and inspect its error. Starting a worker does not
       establish that its background work succeeded.

Optional behavior follows :doc:`api_conventions`. Normal CLI runs save
response evidence in ``execution.sqlite`` and failures in ``summary.txt``.
Downloads and SSH background stdout/stderr files are additional artifacts.
Contributor-only pump details are in :doc:`development`.

Continuous pub/sub
------------------

``listen`` leaves a subscriber thread running. Each message it takes off the
socket is a ``messaging`` measurement, command ``zmq.listen``, ``mqtt.listen``,
or ``redis.listen``, with value ``{"topic", "payload"}``. ``fail_pattern``
sets that row to ``FAIL`` when the payload matches and ``PASS`` otherwise.
``stop_listen`` joins the thread and drains the write queue. ``verify_listen``
reads those rows: ``max_silence_s`` is the longest gap between stored
timestamps after the first message, and ``min_received`` requires that many
device rows. One-shot ``send`` / ``receive`` / ``verify_payload_match`` remain
the calls for a single message.

.. _messaging-delivery-readiness:

Establish readiness before testing delivery
-------------------------------------------

MQTT's ``listen`` starts a worker; its return is not a SUBACK barrier.

**MQTT readiness** (imports: ``time``, ``Event`` from ``threading``,
``colosseum as col``). With a live broker configured as in
:ref:`mqtt-subscription`, use a probe topic included by the listener,
confirm a probe was received, and only then stimulate the DUT::

   import time
   from threading import Event

   import colosseum as col

   ready = Event()
   def on_probe(message):
       if message["payload"] == "probe":
           ready.set()

   col.messaging.mqtt.listen(mqtt_id=1, key="mqtt_ready", topic="docs/ready", on_message=on_probe)
   try:
       deadline = time.monotonic() + 5.0
       while True:
           col.messaging.mqtt.publish(mqtt_id=1, topic="docs/ready", payload="probe")
           if ready.wait(0.1):
               break
           if time.monotonic() >= deadline:
               raise TimeoutError("MQTT subscription did not receive a readiness probe")
       # The subscription is now demonstrated ready for this topic.
       # Trigger the DUT and check its messages under a separate evidence key.
   finally:
       col.messaging.mqtt.stop_listen(mqtt_id=1, key="mqtt_ready")

This is a live-fixture recipe, not a simulated guarantee of broker timing.
Do not count probe traffic as DUT acceptance evidence. For a real DUT listener,
use a separate readiness topic/connection or distinguish probe payloads.

**ZMQ readiness** (same imports). Configure the PUB/SUB rows in
:ref:`zmq-subscription`, then demonstrate the subscription before a one-shot
stimulus::

   import time
   from threading import Event

   import colosseum as col

   ready = Event()
   def on_probe(message):
       if message["payload"] == "ready-probe":
           ready.set()

   col.messaging.zmq.listen(zmq_id=2, key="zmq_ready", on_message=on_probe)
   col.messaging.zmq.start_sender(zmq_id=1)
   try:
       deadline = time.monotonic() + 5.0
       while True:
           col.messaging.zmq.enqueue(zmq_id=1, topic="events", payload="ready-probe")
           if ready.wait(0.1):
               break
           if time.monotonic() >= deadline:
               raise TimeoutError("ZMQ subscription did not receive a readiness probe")
       # Only now trigger the one-shot stimulus under test.
   finally:
       col.messaging.zmq.stop_sender(zmq_id=1)
       col.messaging.zmq.stop_listen(zmq_id=2, key="zmq_ready")

The sender owns the PUB socket and the listener owns the SUB socket. A fixed
sleep is not proof of subscription propagation. Exclude readiness probes from
DUT acceptance evidence and use distinct keys for later acquisitions.

An external fixture that reports MQTT SUBACK or ZMQ subscription readiness can
provide a stronger barrier. Redis similarly needs an established subscription
before a one-shot publication. See :doc:`/api/mqtt`, :doc:`/api/zmq`,
:doc:`/api/redis`, and :doc:`/config_reference` for exact call arguments.
