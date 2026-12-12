# Colosseum Messaging

[![CI](https://github.com/tps01/colosseum-messaging/actions/workflows/ci.yml/badge.svg?branch=develop)](https://github.com/tps01/colosseum-messaging/actions/workflows/ci.yml?query=branch%3Adevelop)

## Documentation

API reference (GitHub Pages): <https://tps01.github.io/colosseum-messaging/>

[Getting started](https://tps01.github.io/colosseum-messaging/guides/getting_started.html) ·
[Config reference](https://tps01.github.io/colosseum-messaging/config_reference.html) ·
[Protocol workflows](https://tps01.github.io/colosseum-messaging/guides/protocol_workflows.html) ·
[Framework hub](https://tps01.github.io/colosseum-core/)

First-party Colosseum plugin providing `col.messaging.*` (HTTP, Redis, ZMQ,
MQTT, SSH, SCP) in one wheel.

## Install

Download the wheel from [GitHub Releases](https://github.com/tps01/colosseum-messaging/releases)
and install it in the same environment as core. Replace `<version>` with the
version number in the downloaded filename. For development, use
`python -m pip install -r requirements.txt`.

```bash
python -m pip install "./colosseum_messaging-<version>-py3-none-any.whl"
```

This requires `colosseum-core` `>=0.18,<0.19` and registers the `messaging`
namespace through the `colosseum.plugins` entry point.

## Usage

```python
import colosseum as col

def main() -> None:
    col.messaging.http.get(http_id=1, path="/health", key="health")
    col.messaging.http.verify_status(key="health", expected=200)
```

See [Getting started](https://tps01.github.io/colosseum-messaging/guides/getting_started.html)
for config and SSH.

## License

HTTP uses the Python standard library (`http.client`) so the default install
stays on the project license allowlist. Third-party clients: `redis` (MIT),
`pyzmq` (BSD-3; bundled libzmq is LGPL unmodified), `paho-mqtt` under
**EDL-1.0** (BSD-3 equivalent; dual-licensed EPL-2.0 OR EDL-1.0), and
`paramiko` and `scp` (LGPL unmodified).

## Results

The plugin uses Colosseum's standard run artifacts. See the
[core output guide](https://tps01.github.io/colosseum-core/guides/output_artifacts.html)
for summaries, evidence queries, and opt-in reports.

## Develop

```bash
pip install -e ../colosseum-core
pip install -r requirements.txt
pytest
ruff check .
mypy
```

See [starter fuzz testing](https://github.com/tps01/colosseum-messaging/blob/main/tests/fuzz/README.md)
for seed replay and optional Atheris runs.
