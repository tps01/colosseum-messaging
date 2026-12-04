.. _messaging-ssh-usage:

SSH connection and execution
----------------------------

The same ``messaging.ssh`` row serves SSH, SFTP and SCP; there is no separate
``messaging.scp`` table. For a live lab host::

   [messaging.ssh]
   ssh_id = 1
   host = "bench.example"
   username = "test"
   auth = "auto"
   key_filename = "C:/bench/keys/id_ed25519"
   known_hosts = "C:/bench/keys/known_hosts"
   timeout = 10.0
   platform = "linux"

.. warning::

   ``auth="auto"`` accepts previously unseen SSH host keys. A ``known_hosts``
   file is not an enrollment barrier in this mode: unknown keys are added.
   Pre-enroll the expected key through a trusted channel when server identity
   must be checked on the first connection. The plugin does not currently offer
   a strict-key policy with ordinary password/key authentication; ``auth="none"``
   rejects unknown keys but also requires the server's none-auth support.

``auth="auto"`` (the default) connects to both known and first-seen hosts.
It uses Paramiko's ``AutoAddPolicy`` to accept new host keys automatically;
when ``known_hosts`` names a file, new keys are saved there (the file and its
parent directories are created when needed). Without an explicit
file, newly accepted keys are kept for the connection's lifetime. Existing
known keys are checked against the server's key.
If a key changes, the connection fails. Verify the replacement fingerprint
through a trusted channel before updating that host's entry in the configured
``known_hosts`` file (or ``~/.ssh/known_hosts`` by default).

``key_filename`` selects key authentication; otherwise a configured ``password``
disables agent/key discovery. Without either, Paramiko's normal agent/key lookup
applies. ``auth="none"`` is an explicit mode for hosts that support it and still
requires a trusted host key, not a fallback after failed authentication. Paths
in the config are process-relative unless absolute.

Connection setup makes up to three attempts by default. SSH calls that acquire
a connection accept ``retries=3``: this counts **total attempts**, including the
first. ``retries=1`` or ``retries=0`` makes one attempt; negative values and
non-integers are rejected. The row's ``timeout`` defaults to **10 seconds** and
bounds TCP connection, banner exchange and authentication separately in both
normal and ``auth="none"`` modes. Three TCP timeouts therefore take about 30
seconds; DNS and successive handshake phases can add time. Explicit row timeouts
are preserved. API ``timeout=`` continues to control command execution or job
collection independently.

Only connection establishment is retried. Authentication rejection, mismatched
known keys, untrusted keys in ``auth="none"`` mode, and invalid local
files/configuration fail immediately. Failed clients
are closed; successful clients are cached. A later call reuses the cached client
without reconnecting. Commands and file transfers are never replayed after an
operation starts, including when the connection drops.

In a CLI-managed ``main`` with that row loaded::

   col.messaging.ssh.exec(ssh_id=1, command="printf 'ready\\n'", timeout=5.0, key="ready")
   col.messaging.ssh.verify_exit(key="ready", expected=0)
   col.messaging.ssh.verify_stdout_match(key="ready", pattern=r"ready")
   col.messaging.ssh.exec_sequence(ssh_id=1, script="printf 'step1\\n'\nprintf 'step2\\n'\n", timeout=5.0, key="steps")
   col.messaging.ssh.verify_exit(key="steps", expected=0)

``exec`` / ``exec_sequence`` / ``collect`` record dictionaries with
``exit_code``, ``stdout`` and ``stderr``. ``measure_stdout`` instead records only
stripped stdout. ``exec`` accepts ``input=`` and ``get_pty=`` when the remote
program needs stdin or a terminal. Nonzero exit codes need ``verify_exit``;
successful transport execution alone does not establish product acceptance.

For background work, pair one start and collect with the same key::

   col.messaging.ssh.start(ssh_id=1, command="sleep 1; echo done", key="job", timeout=5.0)
   col.messaging.ssh.collect(ssh_id=1, key="job", timeout=10.0)
   col.messaging.ssh.verify_exit(key="job", expected=0)

``start`` creates ``ssh_job.stdout.txt`` and ``ssh_job.stderr.txt`` under the
active run directory and needs artifacts enabled. ``collect`` waits for the job
and records its result. Timeout exceptions should not be treated as completed
results. Do not assume an abandoned or timed-out job was stopped remotely.

Windows remote hosts use ``platform="windows"`` and Windows paths. For inline
PowerShell, supply an interpreter explicitly::

   col.messaging.ssh.exec_sequence(ssh_id=1, script="Write-Output ready\n", interpreter="powershell -NoProfile -NonInteractive -Command -", key="windows_steps")

For local ``path=`` scripts, ``.bat``/``.cmd`` use cmd, ``.ps1`` uses PowerShell,
and ``.sh``/``.bash`` use bash. An interpreter containing ``{remote}`` selects
upload-and-execute: the script is written under a writable remote temporary
directory, keeps its ``.ps1``, ``.bat``, or ``.cmd`` suffix, and is removed
after the command. The substituted path is quoted for the selected interpreter.
Otherwise the script is sent over stdin. Do not assume bare inline scripts get
POSIX shell semantics on Windows.


See :ref:`sftp-transfers` for SFTP and :doc:`/config_reference` for connection keys.
The ``timeout`` in TOML bounds connection phases; the call's ``timeout=``
bounds command execution or collection. A completed nonzero exit requires an
explicit ``verify_exit`` check to fail acceptance.

.. _ssh-jump-host:

Connect through a jump host
~~~~~~~~~~~~~~~~~~~~~~~~~~~

Add the jump host's settings to the endpoint's SSH row.

.. code-block:: toml

   [messaging.ssh]
   ssh_id = 1
   host = "target.internal"
   username = "target-user"
   password = "target-password"

   jump_host = "jump.example"
   jump_username = "jump-user"
   jump_password = "jump-password"

Use the same ``ssh_id`` for SSH commands, SFTP, and SCP. The jump host opens
the forwarded connection to ``target.internal`` and must allow TCP forwarding.
Each hop checks host keys under its own hostname and port. The jump host uses
the ``auto`` host-key policy described above and reads the optional
``jump_known_hosts`` file. A connection retry opens a fresh connection to each hop.

When the jump host already has its own SSH row, reference its ``ssh_id`` from
the endpoint row.

.. code-block:: toml

   [[messaging.ssh]]
   ssh_id = 1
   host = "jump.example"
   username = "jump-user"
   password = "jump-password"

   [[messaging.ssh]]
   ssh_id = 2
   host = "target.internal"
   username = "target-user"
   password = "target-password"
   jump_id = 1

Connect to the endpoint with ``ssh_id=2``. Colosseum reads the jump host's
credentials from row 1 and opens a single hop to the endpoint.

Discover SSH hosts from ARP
~~~~~~~~~~~~~~~~~~~~~~~~~~~

In a CLI-managed ``main``, populate the active SSH configuration from ARP
traffic on the Linux or Windows host running Colosseum::

   store = col.messaging.ssh.autoconfig(
       source="Xilinx",
       username="test",
       blacklist=["eth1", "192.168.100.10", "10.42.0.0/16"],
       listen_timeout=15.0,
   )
   print(store.list_items("messaging.ssh"))

``source`` is required. It matches a case-insensitive substring of the
Ethernet source MAC address or its registered IEEE vendor name. The listener
uses the sender IPv4 address from each ARP request or reply. On Linux the
capture host needs raw socket access (``CAP_NET_RAW``). On Windows, install
`Npcap <https://npcap.com/>`_ separately and ensure its service is running.
Run Colosseum elevated if Npcap is configured for administrators only. If
capture is unavailable, use explicit ``[messaging.ssh]`` configuration.

Blacklist entries accept interface names, local IPv4 addresses, and IPv4
CIDRs. Windows accepts the adapter's friendly name or GUID. An interface
name or local address excludes the associated subnets.
The capture window defaults to 10 seconds, and the ICMP reply timeout defaults
to one second per host and interface. The lowest measured round-trip time
gets ``ssh_id=1``. Hosts without an ICMP reply follow responsive hosts.
Equal or unavailable times are ordered by numeric IPv4 address.

The generated rows replace the active ``messaging.ssh`` section and are
immediately available to SSH, SFTP and SCP. The local username is used when
``username`` is omitted. If the listener observes no eligible sender, it
raises ``ConfigError`` before applying any config changes.

.. _sftp-transfers:

SFTP transfers and evidence
---------------------------

Prepare a local ``settings.json`` and a writable remote scratch directory before
using this live SFTP fragment::

   col.messaging.ssh.mkdir(ssh_id=1, path="/tmp/colosseum-example")
   col.messaging.ssh.put(ssh_id=1, local="settings.json", remote="/tmp/colosseum-example/settings.json")
   col.messaging.ssh.listdir(ssh_id=1, path="/tmp/colosseum-example", key="files")
   col.messaging.ssh.get(ssh_id=1, remote="/tmp/colosseum-example/*.json", local="sftp", newest=1, key="download")
   col.messaging.ssh.remove(ssh_id=1, path="/tmp/colosseum-example/settings.json")


Uploads use local files. Downloads save paths under the run output directory
and record the path list as measurement evidence. ``listdir`` records names.

``recursive=True`` descends directories; ``max_depth`` bounds descent.
``newest`` / ``oldest`` select by remote modification time and are mutually
exclusive. Globs are resolved by the plugin, not a remote shell. A glob matches
file basenames throughout the selected tree and does not filter directory
names. Windows drive paths are accepted and matching is platform-aware. This
is selection of files, not a guarantee that a producer has finished writing
them.

Verification-only reuses recorded responses/results for row-based verifiers.
It does not contact a server to repeat skipped acquisitions, download missing
files, or recover background jobs. Keep downloaded files accessible if later
checks read their contents.


See :doc:`/api/scp` for the SCP alternative and :doc:`/config_reference` for SSH settings.

Connection retries and timeouts
-------------------------------

SSH connection setup defaults to three total attempts with a 10-second
timeout per connection phase. Pass ``retries=`` to SSH operations to
override the attempt count (``0`` or ``1`` makes one attempt). The SSH
config row’s ``timeout`` overrides the connection timeout; command
``timeout=`` is independent. Only connection setup is retried; remote
operations are never replayed.
