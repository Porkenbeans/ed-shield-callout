"""Run GitHub CLI with the existing authorized Git credential helper.

Never prints or stores the helper's token. If no account is available, sign in
with GitHub CLI normally rather than reading credential files or browser data.
"""
from __future__ import annotations

import os
import subprocess
import sys


def main():
    if len(sys.argv)<3:
        raise SystemExit("Usage: python tools/github_cli.py PATH_TO_GH ARGS...")
    executable,*args=sys.argv[1:]
    environment={**os.environ,"GIT_TERMINAL_PROMPT":"0","GCM_INTERACTIVE":"Never"}
    if not environment.get("GH_TOKEN") and not environment.get("GITHUB_TOKEN"):
        result=subprocess.run(["git","-c","credential.interactive=never","credential","fill"],
            input="protocol=https\nhost=github.com\n\n",text=True,capture_output=True,env=environment)
        if result.returncode==0:
            fields=dict(line.split("=",1) for line in result.stdout.splitlines() if "=" in line)
            if fields.get("password"):
                environment["GH_TOKEN"]=fields["password"]
    raise SystemExit(subprocess.call([executable,*args],env=environment))


if __name__=="__main__":
    main()
