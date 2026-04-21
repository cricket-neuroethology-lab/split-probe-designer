from __future__ import annotations

# [P0011] begin
import os
import subprocess
from dataclasses import dataclass
from typing import Mapping, Sequence


@dataclass(slots=True)
class ProcessResult:
    returncode: int
    stdout: str
    stderr: str

    @property
    def combined_output(self) -> str:
        text = "\n".join(part for part in (self.stdout.strip(), self.stderr.strip()) if part).strip()
        return text


def run_command(
    args: Sequence[str],
    timeout_sec: int = 20,
    env: Mapping[str, str] | None = None,
) -> ProcessResult:
    merged_env = os.environ.copy()
    if env:
        merged_env.update({str(key): str(value) for key, value in env.items()})

    completed = subprocess.run(
        list(args),
        capture_output=True,
        text=True,
        timeout=timeout_sec,
        check=False,
        env=merged_env,
    )
    return ProcessResult(
        returncode=int(completed.returncode),
        stdout=completed.stdout or "",
        stderr=completed.stderr or "",
    )
# [P0011] end
