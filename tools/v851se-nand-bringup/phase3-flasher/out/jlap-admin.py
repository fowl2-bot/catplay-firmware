import argparse
import base64
import subprocess

# Run arbitrary PowerShell on the jLap stage host via the admin channel.
# Mirrors jlap-live.py encoding (UTF-16LE base64, keep < 7500 chars).
# The command is raw PowerShell source; it is base64-encoded, so quotes and
# newlines pass through untouched.
parser = argparse.ArgumentParser()
parser.add_argument('command')
args = parser.parse_args()
code = "$ErrorActionPreference='Stop'; " + args.command
enc = base64.b64encode(code.encode('utf-16le')).decode()
raise SystemExit(subprocess.call(['/data/workspace/git-remotes/bin/jlap', 'admin',
                                  f'powershell -NoProfile -EncodedCommand {enc}']))
