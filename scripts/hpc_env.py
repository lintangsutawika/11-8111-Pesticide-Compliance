"""Harbor environment that runs each trial in an hpc-sandbox Singularity sandbox.

For clusters without Docker/Podman on compute nodes (e.g. ABCI): each trial gets a
Singularity instance with its own writable root filesystem on node-local scratch
(https://github.com/ApGa/hpc-sandbox), instead of a SAIL VM or a Docker container.

Use with Harbor's custom-environment import path:
    PYTHONPATH=scripts harbor run ... -e hpc_env:HpcSandboxEnvironment \
        --ek image=/abs/path/compliance.sif [--ek scratch_root=/local/...]
and `uvx --with hpc-sandbox==0.7.1` so the library is importable.

The image must already contain the task environment (build it from scripts/compliance.def):
Dockerfile builds are not supported here. Commands run as the job's uid, which owns the
sandbox's root filesystem; commands Harbor runs as root get no-op chown/chgrp, the only
root-only step left in the agents' installs once system packages are baked into the image.
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from harbor.environments.base import BaseEnvironment, ExecResult
from harbor.environments.capabilities import EnvironmentCapabilities
from harbor.models.task.config import EnvironmentConfig
from harbor.models.trial.paths import TrialPaths
from hpc_sandbox import SandboxError, SandboxSpec, SingularityProvider

_PROVIDERS: dict[tuple, SingularityProvider] = {}

# Stagger the first wave of starts: with many trials at once, every sandbox (and the
# agent's in-sandbox server) would otherwise start together and time out on a busy node.
# The k-th start in this process waits k * HPC_ENV_STAGGER_S seconds, for the first
# HPC_ENV_STAGGER_N starts only; later trials start as earlier ones finish.
_STARTS = 0
_STAGGER_S = float(os.environ.get("HPC_ENV_STAGGER_S", "8"))
_STAGGER_N = int(os.environ.get("HPC_ENV_STAGGER_N", "32"))

# Shell prologue for commands Harbor runs as root: the sandbox user already owns every file.
_ROOT_SHIM = "chown() { :; }; chgrp() { :; }; export -f chown chgrp 2>/dev/null; "


def _provider(scratch_root: str | None, timeout_s: float) -> SingularityProvider:
    key = (scratch_root, timeout_s)
    if key not in _PROVIDERS:
        kw = {"default_timeout_s": timeout_s}
        if scratch_root:
            kw["scratch_root"] = scratch_root
        _PROVIDERS[key] = SingularityProvider(**kw)
    return _PROVIDERS[key]


class HpcSandboxEnvironment(BaseEnvironment):
    def __init__(
        self,
        environment_dir: Path,
        environment_name: str,
        session_id: str,
        trial_paths: TrialPaths,
        task_env_config: EnvironmentConfig,
        logger: logging.Logger | None = None,
        image: str | None = None,
        scratch_root: str | None = None,
        default_timeout_s: float | str = 3600,
        **kwargs,
    ):
        self._image = image or os.environ.get("HPC_ENV_IMAGE") or task_env_config.docker_image
        self._scratch_root = scratch_root or os.environ.get("HPC_SANDBOX_SCRATCH")
        self._timeout_s = float(default_timeout_s)
        self._sandbox = None
        super().__init__(
            environment_dir=environment_dir,
            environment_name=environment_name,
            session_id=session_id,
            trial_paths=trial_paths,
            task_env_config=task_env_config,
            logger=logger,
            **kwargs,
        )

    @staticmethod
    def type() -> str:
        return "hpc-sandbox"

    @property
    def capabilities(self) -> EnvironmentCapabilities:
        return EnvironmentCapabilities()

    def _validate_definition(self):
        if not self._image:
            raise FileNotFoundError(
                "HpcSandboxEnvironment needs an image: --ek image=/path/to/task.sif "
                "(or HPC_ENV_IMAGE, or docker_image in task.toml)")

    async def start(self, force_build: bool) -> None:
        global _STARTS
        k, _STARTS = _STARTS, _STARTS + 1
        if k < _STAGGER_N and k and _STAGGER_S > 0:
            await asyncio.sleep(k * _STAGGER_S)
        spec = SandboxSpec(
            image=self._image,
            workdir="/app",
            memory_mb=self.task_env_config.memory_mb,
            cpus=self.task_env_config.cpus,
            labels={"harbor_session": self.session_id[:60]},
        )
        self._sandbox = await _provider(self._scratch_root, self._timeout_s).start(spec)
        # Docker/SAIL environments provide these; the verifier redirects its stdout into
        # /logs/verifier before test.sh runs, so they must exist up front.
        r = await self._sandbox.exec(
            "mkdir -p /logs/agent /logs/verifier /logs/artifacts /app/output", timeout_s=60)
        if r.exit_code != 0:
            raise RuntimeError(f"could not create log dirs in sandbox: {r.stderr}")

    async def stop(self, delete: bool):
        if self._sandbox is None:
            return
        sb, self._sandbox = self._sandbox, None
        # OpenHands leaves a tmux server running, which can outlive `instance stop`.
        try:
            await sb.exec("tmux kill-server >/dev/null 2>&1; true", timeout_s=30)
        except Exception:
            pass
        for attempt in (1, 2):
            try:
                await sb.stop()
                return
            except SandboxError as e:
                if attempt == 2:
                    # The trial's results are already collected; don't fail it over
                    # teardown. `hpc-sandbox janitor` at the end of the job cleans up.
                    self.logger.warning(f"sandbox stop failed, left for the janitor: {e}")
                    return
                await asyncio.sleep(5)

    async def upload_file(self, source_path: Path | str, target_path: str):
        await self._sandbox.upload(str(source_path), target_path)

    async def upload_dir(self, source_dir: Path | str, target_dir: str):
        await self._sandbox.upload(str(source_dir), target_dir)

    async def download_file(self, source_path: str, target_path: Path | str):
        Path(target_path).parent.mkdir(parents=True, exist_ok=True)
        await self._sandbox.download(source_path, str(target_path))

    async def download_dir(self, source_dir: str, target_dir: Path | str):
        Path(target_dir).mkdir(parents=True, exist_ok=True)
        await self._sandbox.download(source_dir, str(target_dir))

    async def exec(
        self,
        command: str,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        timeout_sec: int | None = None,
        user: str | int | None = None,
    ) -> ExecResult:
        user = self.default_user if user is None else user
        as_root = user in (None, "root", 0, "0")
        script = (_ROOT_SHIM if as_root else "") + command
        r = await self._sandbox.exec(
            ["bash", "-c", script],
            timeout_s=float(timeout_sec) if timeout_sec else None,
            env=env or None,
            cwd=cwd,
        )
        return ExecResult(stdout=r.stdout, stderr=r.stderr, return_code=r.exit_code)
