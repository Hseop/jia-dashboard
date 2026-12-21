"""Install or remove this user's local login agent. No credentials in the plist."""
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time

LABEL = "local.jia.dashboard"
DOMAIN = "gui/"+str(os.getuid())
PLIST = Path.home()/"Library"/"LaunchAgents"/(LABEL+".plist")
ROOT = Path(__file__).resolve().parent
FILES = ("accounting.py api_probe.py app.py manual_book.py collector.py daily.py keychain.py lab.py ledger.py "
         "ledger_audit.py ledger_history.py ledger_reconcile.py ledger_snapshot.py ledger_web.py "
         "domestic.py macro.py monitor.py p1_probe.py performance.py portfolio.py statement_close.py statement_csv.py trade_performance.py reconstruction.py market_history.py kis_history.py "
         "app.js index.html jia.svg").split()


def launch(*args, check=True):
    return subprocess.run(["/bin/launchctl",*args],check=check,stdout=subprocess.DEVNULL).returncode


def stop():
    if not launch("print",DOMAIN+"/"+LABEL,check=False):
        launch("bootout",DOMAIN+"/"+LABEL)
        # bootout can return before launchd has released the service label.
        time.sleep(2)


def install():
    base = Path.home()/"Library"/"Application Support"/"JIA Connection Lab"
    base.mkdir(mode=0o700,parents=True,exist_ok=True)
    target = Path(tempfile.mkdtemp(prefix="runtime-",dir=base))
    for name in FILES:
        shutil.copyfile(ROOT/name,target/name)
    config = dict(Label=LABEL,ProgramArguments=["/usr/bin/python3","-E","-s",str(target/"app.py")],
                  RunAtLoad=True,KeepAlive=True,ThrottleInterval=60,Umask=0o077,
                  StandardOutPath="/dev/null",StandardErrorPath="/dev/null")
    PLIST.parent.mkdir(parents=True,exist_ok=True)
    old = PLIST.read_bytes() if PLIST.exists() else None
    stop()
    try:
        PLIST.write_bytes(plistlib.dumps(config))
        launch("bootstrap",DOMAIN,str(PLIST))
    except Exception:
        if old is not None:
            PLIST.write_bytes(old)
            launch("bootstrap",DOMAIN,str(PLIST))
        raise


if __name__=="__main__":
    os.umask(0o077)
    if sys.argv[1:]==["install"]:
        install()
    elif sys.argv[1:]==["remove"]:
        stop()
        if PLIST.exists():
            PLIST.unlink()
    else:
        raise SystemExit("service.py install | remove")
