import argparse
import base64
import subprocess

parser = argparse.ArgumentParser()
parser.add_argument('action', choices=('read', 'send', 'status'))
parser.add_argument('value')
args = parser.parse_args()
key = 'File' if args.action == 'send' else 'Command'
safe = args.value.replace("'", "''")
code = (r"$ErrorActionPreference='Stop'; & 'C:\ProgramData\CatPlay\phase2-ro\phase3-live.ps1' "
        f"-Action {args.action} -{key} '{safe}'")
enc = base64.b64encode(code.encode('utf-16le')).decode()
raise SystemExit(subprocess.call(['/data/workspace/git-remotes/bin/jlap','admin',f'powershell -NoProfile -EncodedCommand {enc}']))
