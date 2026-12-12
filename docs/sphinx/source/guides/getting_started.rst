Getting started
===============

Install the ``colosseum-messaging`` wheel into the same virtual environment as
``colosseum-core``. Transports: HTTP, Redis, ZMQ, MQTT, SSH/SCP.

1. Config
---------

Save **config.messaging.sim.toml** beside your script (see
``examples/configs/config.messaging.sim.toml`` for all transports)::

   [messaging.http]
   http_id = 1
   base_url = "http://127.0.0.1:8080"
   driver = "sim"

   [messaging.ssh]
   ssh_id = 1
   host = "127.0.0.1"
   username = "sim"
   driver = "sim"

Each row has an integer id, a driver (``sim`` or live), and address fields
(``base_url``, ``host``/``port``, ``endpoint``, ``topic``, …). SSH may also set
``platform``.

2. Procedure + verification
---------------------------

**HTTP** — save **msg_http.py**::

   import colosseum as col

   def main() -> None:
       col.messaging.http.get(http_id=1, path="/health", key="health")
       col.messaging.http.verify_status(key="health", expected=200)

**SSH** — save **msg_ssh.py** (same config file)::

   import colosseum as col

   def main() -> None:
       col.messaging.ssh.measure_stdout(ssh_id=1, command="uname -a", key="uname")
       col.messaging.ssh.verify_stdout_match(key="uname", pattern=r".+")
       col.messaging.ssh.exec(ssh_id=1, command="echo ok", key="exec_ok")
       col.messaging.ssh.verify_exit(key="exec_ok", expected=0)

3. Run
------

::

   colosseum run msg_http.py -g config.messaging.sim.toml
   colosseum run msg_ssh.py -g config.messaging.sim.toml

Framework docs: `core hub <https://tps01.github.io/colosseum-core/>`__.

Expected: exit 0 with a PASS HTTP status check (or SSH stdout/exit checks).
These are simulated responses, not live authentication or network tests. See
:doc:`/api/http`, :ref:`messaging-delivery-readiness`, :doc:`/api/ssh`, and
:ref:`sftp-transfers` for live workflows.
