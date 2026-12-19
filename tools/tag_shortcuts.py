"""Gives the Lector shortcuts the app ID that launch.pyw gives the window, so Windows treats shortcut, pinned
icon and window as one app, separate from other Edge app windows (like Deutsch lernen). Run by make_shortcut.ps1."""
import os
import sys

import pythoncom
from win32com.propsys import propsys, pscon
from win32com.shell import shell

APP_ID = "ZaradaHoldingsGroup.Lector"


def tag(path):
    link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
    link.QueryInterface(pythoncom.IID_IPersistFile).Load(path, 2)  # STGM_READWRITE
    store = link.QueryInterface(propsys.IID_IPropertyStore)
    store.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(APP_ID))
    store.Commit()
    link.QueryInterface(pythoncom.IID_IPersistFile).Save(path, 0)
    print(f"Tagged {path}")


if __name__ == "__main__":
    for p in sys.argv[1:]:
        if os.path.exists(p):
            tag(p)
