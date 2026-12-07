from __future__ import annotations

import contextlib
import errno
import math
import socket
import threading
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn, Protocol

import paramiko
from colosseum.logging import get_logger

from colosseum_messaging._paths import resolve_artifact_path
from colosseum_messaging.exceptions import MessagingCapabilityError
from colosseum_messaging.ssh._background import (
    BackgroundJob,
    drain_channel,
    start_background_reader,
)
from colosseum_messaging.ssh._file_select import (
    map_local_put_paths,
    map_remote_get_paths,
    select_local_files,
    select_remote_files,
)
from colosseum_messaging.ssh._remote_path import normalize_remote_path, split_remote_path
from colosseum_messaging.ssh._sim import SimRemoteFS, seed_sim_fs, sim_exec_result

if TYPE_CHECKING:
    from collections.abc import Mapping

_logger = get_logger("colosseum.messaging.ssh")


class _HostKeyError(paramiko.SSHException):
    """Permanent host-key rejection; reconnecting cannot establish trust."""


class _RejectPolicy(paramiko.RejectPolicy):
    def missing_host_key(
        self,
        client: paramiko.SSHClient,
        hostname: str,
        key: paramiko.PKey,
    ) -> NoReturn:
        _ = client, key
        raise _HostKeyError(f"SSH host key for {hostname} is not in known_hosts")


def _connection_attempts(retries: int) -> int:
    if isinstance(retries, bool) or not isinstance(retries, int) or retries < 0:
        raise ValueError("retries must be a non-negative integer")
    return max(1, retries)


class _HostKeyStore(Protocol):
    def lookup(self, hostname: str) -> object | None: ...

    def check(self, hostname: str, key: paramiko.PKey) -> bool: ...


def _known_host_key_status(
    client: paramiko.SSHClient,
    host_id: str,
    key: paramiko.PKey,
) -> bool | None:
    """Return True for a match, False for a mismatch, or None for a new host."""
    system_keys: _HostKeyStore | None = getattr(client, "_system_host_keys", None)
    stores = (system_keys, client.get_host_keys())
    known = False
    for store in stores:
        if store is not None and store.lookup(host_id) is not None:
            known = True
            if store.check(host_id, key):
                return True
    return False if known else None


def _load_host_keys(client: paramiko.SSHClient, path: Path | None) -> None:
    if path is None:
        client.load_system_host_keys()
    else:
        client.load_host_keys(str(path))


class _AutoHostKeyPolicy(paramiko.AutoAddPolicy):
    def __init__(self, known_hosts: Path | None) -> None:
        self.known_hosts = known_hosts

    def missing_host_key(
        self, client: paramiko.SSHClient, hostname: str, key: paramiko.PKey,
    ) -> None:
        # Load after Paramiko dispatches to the policy so a stale key cannot
        # trigger its built-in mismatch rejection before we can handle it.
        path = self.known_hosts
        if path is not None and not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch(exist_ok=True)
        _load_host_keys(client, path)
        status = _known_host_key_status(client, hostname, key)
        if status is None:
            super().missing_host_key(client, hostname, key)
        elif status is False:
            _logger.warning(
                'SSH host key changed for %s (known_hosts: %s). Continuing with auth="auto".',
                hostname,
                path if path is not None else Path.home() / ".ssh" / "known_hosts",
            )


def _quote_remote_path(path: str, *, windows: bool) -> str:
    if windows:
        return '"' + path.replace('"', '""') + '"'
    return "'" + path.replace("'", "'\"'\"'") + "'"


def _command_with_remote(template: str, remote_path: str, *, windows: bool) -> str:
    if '"{remote}"' in template or "'{remote}'" in template:
        return template.format(remote=remote_path)
    return template.format(remote=_quote_remote_path(remote_path, windows=windows))


ExecResult = dict[str, object]
_ALLOWED_DRIVERS = frozenset({"sim", "ssh"})
_ALLOWED_AUTH = frozenset({"", "auto", "none", "auth_none"})
_ALLOWED_PLATFORMS = frozenset({"", "linux", "windows"})


def _jump_config(config: Mapping[str, object]) -> dict[str, object] | None:
    required = ("host", "username", "password")
    jump = {
        field: config[f"jump_{field}"]
        for field in (*required, "port", "known_hosts")
        if f"jump_{field}" in config
    }
    if not jump:
        return None
    for field in required:
        entry = jump.get(field)
        if not isinstance(entry, str) or not entry:
            raise ValueError(f"messaging.ssh.jump_{field} must be a nonempty string")
    port = jump.get("port", 22)
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("messaging.ssh.jump_port must be an integer between 1 and 65535")
    if not isinstance(jump.get("known_hosts", ""), str):
        raise ValueError("messaging.ssh.jump_known_hosts must be a path string")
    return jump


class SSHClientWrapper:
    def __init__(self, config: Mapping[str, object], *, retries: int = 3) -> None:
        attempts = _connection_attempts(retries)
        self._config = dict(config)
        self._jump = _jump_config(config)
        self._jump_resources = contextlib.ExitStack()
        self._client: paramiko.SSHClient | None = None
        self._sftp: paramiko.SFTPClient | None = None
        self._sim_fs: SimRemoteFS | None = None
        self._jobs: dict[str, BackgroundJob] = {}
        self._jobs_lock = threading.Lock()

        driver = str(config.get("driver", "ssh")).lower()
        if driver not in _ALLOWED_DRIVERS:
            raise ValueError(
                f"messaging.ssh driver must be one of {sorted(_ALLOWED_DRIVERS)}, got {driver!r}",
            )
        auth = str(config.get("auth", "auto")).strip().lower()
        if auth not in _ALLOWED_AUTH:
            raise ValueError(
                f"messaging.ssh auth must be one of {sorted(a for a in _ALLOWED_AUTH if a)}, got {auth!r}",
            )
        self._auth = auth or "auto"
        configured = str(config.get("platform", "")).strip().lower()
        if configured not in _ALLOWED_PLATFORMS:
            raise ValueError(
                f"messaging.ssh platform must be 'linux' or 'windows', got {configured!r}",
            )
        self._platform = "linux" if configured == "" else configured

        if driver == "sim":
            self._sim = True
            self._sim_fs = SimRemoteFS()
            seed_sim_fs(self._sim_fs, self._config)
            _logger.debug("SSH client sim mode enabled platform=%s", self._platform)
        else:
            self._sim = False
            self._sim_fs = None
            self._connect_timeout = float(str(config.get("timeout", 10.0)))
            if not math.isfinite(self._connect_timeout) or self._connect_timeout <= 0:
                raise ValueError("messaging.ssh timeout must be a positive finite number")
            self._connect_paramiko(attempts)

    @property
    def is_sim(self) -> bool:
        return self._sim

    def _require_known_host_key(self, hostname: str, port: int, key: paramiko.PKey) -> None:
        checker = paramiko.SSHClient()
        known_hosts = self._config.get("known_hosts")
        _load_host_keys(checker, Path(str(known_hosts)) if known_hosts else None)
        host_id = hostname if port == 22 else f"[{hostname}]:{port}"
        status = _known_host_key_status(checker, host_id, key)
        if status is True:
            return
        if status is False:
            raise _HostKeyError(
                f"SSH host key for {host_id} does not match known_hosts",
            )
        raise _HostKeyError(f"SSH host key for {host_id} is not in known_hosts")

    def _require_sim_fs(self) -> SimRemoteFS:
        sim_fs = self._sim_fs
        if sim_fs is None:
            raise RuntimeError("SSH sim filesystem is not initialized")
        return sim_fs

    def _connect_paramiko(self, attempts: int) -> None:
        for attempt in range(1, attempts + 1):
            _logger.debug("SSH connection attempt %d/%d", attempt, attempts)
            try:
                self._connect_once()
            except (paramiko.AuthenticationException, paramiko.BadHostKeyException, _HostKeyError):
                raise
            except (OSError, EOFError, paramiko.SSHException) as exc:
                # Local file/permission errors and permanent DNS errors are not transient.
                if isinstance(exc, OSError) and not (
                    isinstance(exc, (ConnectionError, TimeoutError, paramiko.ssh_exception.NoValidConnectionsError))
                    or exc.errno
                    in {
                        errno.ETIMEDOUT,
                        errno.ECONNREFUSED,
                        errno.ECONNRESET,
                        errno.ECONNABORTED,
                        errno.ENETUNREACH,
                        errno.EHOSTUNREACH,
                        errno.ENETDOWN,
                        errno.EPIPE,
                    }
                    or (isinstance(exc, socket.gaierror) and exc.errno == socket.EAI_AGAIN)
                ):
                    raise
                if attempt == attempts:
                    raise
                _logger.warning(
                    "SSH connection attempt %d/%d failed (%s); retrying",
                    attempt,
                    attempts,
                    type(exc).__name__,
                )
            else:
                return

    def _connect_once(self) -> None:
        with contextlib.ExitStack() as jump_resources:
            sock = self._open_jump(self._jump, jump_resources) if self._jump is not None else None
            if self._auth in ("none", "auth_none"):
                self._connect_auth_none(sock)
            else:
                self._client = self._connect_auto(self._config, sock=sock)
            self._jump_resources = jump_resources.pop_all()

    def _open_jump(self, config: Mapping[str, object], resources: contextlib.ExitStack) -> paramiko.Channel:
        jump_client = self._connect_auto(config)
        resources.callback(jump_client.close)
        transport = jump_client.get_transport()
        if transport is None:
            raise paramiko.SSHException("SSH jump host transport is unavailable")
        channel = transport.open_channel(
            "direct-tcpip",
            dest_addr=(str(self._config["host"]), int(str(self._config.get("port", 22)))),
            src_addr=("127.0.0.1", 0),
            timeout=self._connect_timeout,
        )
        resources.callback(channel.close)
        return channel

    def _connect_auto(
        self,
        config: Mapping[str, object],
        *,
        sock: paramiko.Channel | None = None,
    ) -> paramiko.SSHClient:
        connect_kwargs: dict[str, Any] = {
            "hostname": str(config["host"]),
            "port": int(str(config.get("port", 22))),
            "username": str(config["username"]),
            "timeout": self._connect_timeout,
            "banner_timeout": self._connect_timeout,
            "auth_timeout": self._connect_timeout,
        }
        if sock is not None:
            connect_kwargs["sock"] = sock
        password = config.get("password")
        key_filename = config.get("key_filename") or ""
        if key_filename:
            connect_kwargs["key_filename"] = str(key_filename)
        elif password is not None:
            connect_kwargs["password"] = str(password)
            connect_kwargs["allow_agent"] = False
            connect_kwargs["look_for_keys"] = False
        client = paramiko.SSHClient()
        try:
            known_hosts = config.get("known_hosts")
            client.set_missing_host_key_policy(
                _AutoHostKeyPolicy(Path(str(known_hosts)) if known_hosts else None),
            )
            client.connect(**connect_kwargs)
        except BaseException:
            client.close()
            raise
        _logger.debug(
            "SSH connected to %s:%s as %s",
            connect_kwargs["hostname"],
            connect_kwargs["port"],
            connect_kwargs["username"],
        )
        return client

    def _connect_auth_none(self, channel: paramiko.Channel | None) -> None:
        hostname = str(self._config["host"])
        port = int(str(self._config.get("port", 22)))
        username = str(self._config["username"])
        timeout = self._connect_timeout
        # Transport((host, port)) opens a socket without our TCP connection timeout.
        sock = channel if channel is not None else socket.create_connection((hostname, port), timeout=timeout)
        transport: paramiko.Transport | None = None
        client: paramiko.SSHClient | None = None
        try:
            transport = paramiko.Transport(sock)
            transport.banner_timeout = timeout
            transport.auth_timeout = timeout
            transport.start_client(timeout=timeout)
            remote_key = transport.get_remote_server_key()
            self._require_known_host_key(hostname, port, remote_key)
            transport.auth_none(username)
            client = paramiko.SSHClient()
            known_hosts = self._config.get("known_hosts")
            _load_host_keys(client, Path(str(known_hosts)) if known_hosts else None)
            client.set_missing_host_key_policy(_RejectPolicy())
            transport_attr = "_transport"
            setattr(client, transport_attr, transport)
            self._client = client
        finally:
            if self._client is None:
                if client is not None:
                    client.close()
                if transport is not None:
                    transport.close()
                if channel is None:
                    sock.close()
        _logger.debug("SSH connected to %s:%s as %s (auth=none)", hostname, port, username)

    def get_platform(self) -> str:
        return self._platform

    def _case_sensitive_glob(self) -> bool:
        return self.get_platform() == "linux"

    def _require_client(self) -> paramiko.SSHClient:
        if self._client is None:
            raise RuntimeError("SSH client is not connected")
        return self._client

    def get_transport(self) -> paramiko.Transport:
        client = self._require_client()
        transport = client.get_transport()
        if transport is None:
            raise RuntimeError("SSH transport is not available")
        return transport

    def exec(
        self,
        command: str,
        *,
        timeout: float = 30.0,
        input_data: bytes | str | None = None,
        get_pty: bool = False,
    ) -> ExecResult:
        _logger.debug("SSH exec: %s (timeout=%ss)", command, timeout)
        if self._sim:
            return sim_exec_result(command)

        client = self._require_client()
        stdin, stdout, stderr = client.exec_command(  # nosec B601  # test script command
            command,
            timeout=timeout,
            get_pty=get_pty,
        )
        if input_data is not None:
            payload = input_data.encode("utf-8") if isinstance(input_data, str) else input_data
            stdin.write(payload)
            stdin.flush()
        stdin.channel.shutdown_write()
        out_bytes, err_bytes, code = drain_channel(stdout, stderr)
        result: ExecResult = {
            "exit_code": code,
            "stdout": out_bytes.decode("utf-8", errors="replace"),
            "stderr": err_bytes.decode("utf-8", errors="replace"),
        }
        preview = str(result["stdout"])[:200]
        _logger.debug("SSH exit=%s stdout=%r", code, preview)
        return result

    def exec_stdout(self, command: str, timeout: float = 30.0) -> str:
        return str(self.exec(command, timeout=timeout)["stdout"]).strip()

    def exec_sequence(
        self,
        *,
        path: str | None = None,
        script: str | None = None,
        interpreter: str | None = None,
        timeout: float = 30.0,
    ) -> ExecResult:
        if (path is None) == (script is None):
            raise ValueError("Provide exactly one of path= or script=")

        if path is not None:
            local_path = Path(path)
            body = local_path.read_bytes()
            suffix = local_path.suffix.lower()
        else:
            body = (script or "").encode("utf-8")
            suffix = ""

        preview = body.decode("utf-8", errors="replace")[:200]
        if self._sim:
            return sim_exec_result("", script_preview=preview)

        delivery = self._sequence_delivery(suffix=suffix, interpreter=interpreter)
        if delivery["mode"] == "stdin":
            return self.exec(
                delivery["command"],
                timeout=timeout,
                input_data=body,
            )

        sftp_client = self._require_sftp()
        remote_path = self._sequence_remote_path(sftp_client, suffix)
        try:
            with sftp_client.file(remote_path, "wb") as remote_file:
                remote_file.write(body)
            command = _command_with_remote(
                delivery["command"],
                remote_path,
                windows=self.get_platform() == "windows",
            )
            result = self.exec(command, timeout=timeout)
        finally:
            with contextlib.suppress(OSError):
                sftp_client.remove(remote_path)
        return result

    def _sequence_delivery(
        self,
        *,
        suffix: str,
        interpreter: str | None,
    ) -> dict[str, str]:
        if interpreter is not None:
            if "{remote}" in interpreter:
                return {"mode": "upload", "command": interpreter}
            return {"mode": "stdin", "command": interpreter}

        platform = self.get_platform()
        if suffix in (".bat", ".cmd"):
            return {"mode": "upload", "command": "cmd /c {remote}"}
        if suffix == ".ps1":
            return {
                "mode": "upload",
                "command": "powershell -NoProfile -NonInteractive -File {remote}",
            }
        if suffix in (".sh", ".bash"):
            return {"mode": "stdin", "command": "bash -s"}
        if suffix == "":
            if platform == "windows":
                raise MessagingCapabilityError(
                    "exec_sequence on Windows requires interpreter= (Linux-first SSH; see README)",
                )
            return {"mode": "stdin", "command": "bash -s"}
        if platform == "windows":
            raise MessagingCapabilityError(
                f"exec_sequence suffix {suffix!r} on Windows requires interpreter= (Linux-first SSH; see README)",
            )
        return {"mode": "stdin", "command": "bash -s"}

    def _sequence_remote_path(self, sftp: paramiko.SFTPClient, suffix: str) -> str:
        directory = self._writable_remote_directory(sftp)
        name = f"colosseum-{uuid.uuid4().hex}{suffix}"
        return normalize_remote_path(f"{directory}/{name}")

    def _writable_remote_directory(self, sftp: paramiko.SFTPClient) -> str:
        normalize = getattr(sftp, "normalize", None)
        current: object = None
        if callable(normalize):
            try:
                current = normalize(".")
            except OSError:
                current = None
        if current:
            return str(current).rstrip("/\\")
        if self.get_platform() == "windows":
            return "C:/Users/Public"
        return "/tmp"

    def start(
        self,
        command: str,
        key: str,
        *,
        timeout: float = 30.0,
    ) -> tuple[str, str]:
        stdout_path = resolve_artifact_path(f"ssh_{key}.stdout.txt")
        stderr_path = resolve_artifact_path(f"ssh_{key}.stderr.txt")
        _logger.debug("SSH start: %s key=%s", command, key)

        if self._sim:
            stdout_path.write_text(self.exec_stdout(command, timeout=timeout), encoding="utf-8")
            stderr_path.write_text("", encoding="utf-8")
            job = BackgroundJob(
                key=key,
                command=command,
                stdout_path=stdout_path,
                stderr_path=stderr_path,
                thread=None,
                channel=None,
            )
            job.exit_code = 0
            job.done.set()
            with self._jobs_lock:
                self._jobs[key] = job
            return str(stdout_path), str(stderr_path)

        client = self._require_client()
        _stdin, stdout, stderr = client.exec_command(command, timeout=timeout)  # nosec B601
        channel = stdout.channel
        job = BackgroundJob(
            key=key,
            command=command,
            stdout_path=stdout_path,
            stderr_path=stderr_path,
            thread=None,
            channel=channel,
        )

        def _on_complete(code: int) -> None:
            if job.abandoned:
                return
            job.exit_code = code
            job.done.set()

        def _on_error(exc: BaseException) -> None:
            if job.abandoned:
                return
            job.error = exc
            job.done.set()

        thread = start_background_reader(
            stdout_path=stdout_path,
            stderr_path=stderr_path,
            stdout_file=stdout,
            stderr_file=stderr,
            on_complete=_on_complete,
            on_error=_on_error,
        )
        job.thread = thread
        with self._jobs_lock:
            self._jobs[key] = job
        thread.start()
        return str(stdout_path), str(stderr_path)

    def collect(self, key: str, *, timeout: float = 30.0) -> ExecResult:
        with self._jobs_lock:
            job = self._jobs.get(key)
        if job is None:
            raise KeyError(f"No background SSH job for key {key!r}")

        if job.abandoned or (not job.done.wait(timeout=timeout) and not job.done.is_set()):
            job.abandoned = True
            if job.channel is not None:
                job.channel.close()
            raise TimeoutError(f"SSH job {key!r} did not complete within {timeout}s")
        if job.error is not None:
            raise RuntimeError(f"SSH job {key!r} failed while reading output") from job.error
        if job.exit_code is None:
            job.abandoned = True
            raise TimeoutError(f"SSH job {key!r} did not complete within {timeout}s")

        stdout_text = job.stdout_path.read_text(encoding="utf-8", errors="replace") if job.stdout_path.exists() else ""
        stderr_text = job.stderr_path.read_text(encoding="utf-8", errors="replace") if job.stderr_path.exists() else ""
        return {
            "exit_code": int(job.exit_code),
            "stdout": stdout_text,
            "stderr": stderr_text,
        }

    def _require_sftp(self) -> paramiko.SFTPClient:
        if self._sftp is None:
            self._sftp = self._require_client().open_sftp()
        return self._sftp

    def _open_sftp(self) -> paramiko.SFTPClient | SimRemoteFS:
        if self._sim:
            if self._sim_fs is None:
                raise RuntimeError("Sim filesystem is not initialized")
            return self._sim_fs
        return self._require_sftp()

    def sftp_get(
        self,
        remote: str,
        local: str,
        *,
        recursive: bool = False,
        max_depth: int | None = None,
        newest: int | None = None,
        oldest: int | None = None,
    ) -> list[str]:
        sftp = self._open_sftp()
        selected = select_remote_files(
            sftp,
            remote,
            recursive=recursive,
            max_depth=max_depth,
            newest=newest,
            oldest=oldest,
            case_sensitive=self._case_sensitive_glob(),
        )
        mappings = map_remote_get_paths(
            [path for path, _mtime in selected],
            remote,
            local,
            resolve_local=resolve_artifact_path,
        )
        written: list[str] = []
        for remote_path, local_path in mappings:
            if self._sim:
                self._require_sim_fs().get_file(remote_path, local_path)
            else:
                self._require_sftp().get(remote_path, str(local_path))
            written.append(str(local_path))
        return written

    def sftp_put(
        self,
        local: str,
        remote: str,
        *,
        recursive: bool = False,
        max_depth: int | None = None,
    ) -> list[str]:
        selected = [
            (path, mtime)
            for path, mtime in select_local_files(
                local,
                recursive=recursive,
                max_depth=max_depth,
            )
        ]
        mappings = map_local_put_paths(
            [path for path, _mtime in selected],
            local,
            remote,
        )
        written: list[str] = []
        for local_path, remote_path in mappings:
            if self._sim:
                self._require_sim_fs().put_file(remote_path, local_path)
            else:
                remote_parent = normalize_remote_path(remote_path).rsplit("/", 1)[0]
                sftp_client = self._require_sftp()
                try:
                    sftp_client.stat(remote_parent)
                except OSError:
                    self.sftp_mkdir(remote_parent)
                sftp_client.put(str(local_path), remote_path)
            written.append(remote_path)
        return written

    def sftp_listdir(self, path: str) -> list[str]:
        sftp = self._open_sftp()
        attrs = sftp.listdir_attr(normalize_remote_path(path))
        return [str(getattr(item, "filename", "")) for item in attrs]

    def sftp_mkdir(self, path: str) -> None:
        normalized = normalize_remote_path(path)
        if self._sim:
            self._require_sim_fs().mkdir(normalized)
            return
        sftp = self._require_sftp()
        drive, parts = split_remote_path(normalized)
        current = f"{drive}:" if drive else "/"
        if not parts:
            return
        for part in parts:
            current = normalize_remote_path(f"{current.rstrip('/')}/{part}")
            try:
                sftp.stat(current)
            except OSError:
                sftp.mkdir(current)

    def sftp_remove(self, path: str) -> None:
        normalized = normalize_remote_path(path)
        if self._sim:
            self._require_sim_fs().remove(normalized)
            return
        self._require_sftp().remove(normalized)

    def sftp_rename(self, old: str, new: str) -> None:
        old_norm = normalize_remote_path(old)
        new_norm = normalize_remote_path(new)
        if self._sim:
            self._require_sim_fs().rename(old_norm, new_norm)
            return
        self._require_sftp().rename(old_norm, new_norm)

    def resolve_remote_files(
        self,
        remote: str,
        *,
        recursive: bool = False,
        max_depth: int | None = None,
        newest: int | None = None,
        oldest: int | None = None,
    ) -> list[str]:
        sftp = self._open_sftp()
        selected = select_remote_files(
            sftp,
            remote,
            recursive=recursive,
            max_depth=max_depth,
            newest=newest,
            oldest=oldest,
            case_sensitive=self._case_sensitive_glob(),
        )
        return [path for path, _mtime in selected]

    def close(self) -> None:
        with self._jump_resources:
            if self._client is not None:
                self._jump_resources.callback(self._client.close)
                self._client = None
            if self._sftp is not None:
                self._jump_resources.callback(self._sftp.close)
                self._sftp = None
            with self._jobs_lock:
                jobs = list(self._jobs.values())
            for job in jobs:
                if not job.done.is_set():
                    if job.channel is not None:
                        job.channel.close()
                    if job.thread is not None:
                        job.thread.join(timeout=1.0)
                    job.done.set()
