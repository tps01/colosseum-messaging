.. _scp-transfers:

SCP transfers
-------------

Live SCP needs SSH and the remote SCP program. Configure the SSH connection
using :doc:`/config_reference` and reuse its ``ssh_id``. With a local file and
a writable remote scratch directory::


   col.messaging.scp.put(ssh_id=1, local="settings.json", remote="/tmp/colosseum-example/settings.json")
   col.messaging.scp.get(ssh_id=1, remote="/tmp/colosseum-example/settings.json", local="scp/settings.json", key="scp_download")


See :ref:`sftp-transfers` for shared glob, selection, evidence, and replay rules.
