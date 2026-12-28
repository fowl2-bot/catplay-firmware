#!/usr/bin/env python3
"""Push a local file to the jLap stage host via chunked base64 over the admin
PowerShell channel. Verifies SHA-256 remotely after decode."""
import base64
import hashlib
import subprocess
import sys

from pathlib import Path

CHUNK = 2000  # base64 chars per admin call (keeps EncodedCommand < 7500)


def run_ps(code: str) -> str:
    enc = base64.b64encode(code.encode('utf-16le')).decode()
    if len(enc) >= 7500:
        raise ValueError('encoded command too long')
    out = subprocess.run(['/data/workspace/git-remotes/bin/jlap', 'admin',
                          f'powershell -NoProfile -EncodedCommand {enc}'],
                         capture_output=True, text=True, timeout=180)
    if out.returncode != 0:
        raise RuntimeError(f'jlap call failed rc={out.returncode}: {out.stdout}{out.stderr}')
    return out.stdout


def push(local: Path, remote_dir: str, name: str) -> str:
    data = local.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    b64 = base64.b64encode(data).decode()
    staging = rf'{remote_dir}\{name}.staging.b64'
    target = rf'{remote_dir}\{name}'
    run_ps(f"$ErrorActionPreference='Stop'; Set-Content -LiteralPath '{staging}' -Value '' -Encoding ASCII")
    for i in range(0, len(b64), CHUNK):
        run_ps(f"$ErrorActionPreference='Stop'; Add-Content -LiteralPath '{staging}' -Value '{b64[i:i + CHUNK]}' -Encoding ASCII")
    return run_ps(
        "$ErrorActionPreference='Stop'; "
        f"$raw = Get-Content -LiteralPath '{staging}' -Raw; "
        "$bytes = [Convert]::FromBase64String(($raw -replace '\\s','')); "
        f"[IO.File]::WriteAllBytes('{target}', $bytes); "
        f"Remove-Item -LiteralPath '{staging}'; "
        f"$h = (Get-FileHash -LiteralPath '{target}' -Algorithm SHA256).Hash.ToLowerInvariant(); "
        f"if ($h -ne '{sha}') {{ throw ('HASH MISMATCH remote=' + $h) }}; "
        "Write-Output ('PUSH_OK ' + $h)").strip()


def main():
    if len(sys.argv) not in (2, 3, 4):
        raise SystemExit(f'usage: {sys.argv[0]} LOCAL [REMOTE_DIR] [REMOTE_NAME]')
    local = Path(sys.argv[1])
    remote_dir = sys.argv[2] if len(sys.argv) > 2 else r'C:\ProgramData\CatPlay\diag-bt1500-368fbe11'
    name = sys.argv[3] if len(sys.argv) > 3 else local.name
    print(push(local, remote_dir, name))


if __name__ == '__main__':
    main()
