"""Liga e desliga o início da AURA junto com o Windows (atalho na pasta Inicializar do próprio usuário)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from config import BASE_DIR

LAUNCHER = BASE_DIR / "iniciar_em_segundo_plano.vbs"
STARTUP_DIR = Path(os.getenv("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/Startup"
SHORTCUT_NAME = "AURA 2 CORP.lnk"


def is_supported() -> bool:
    return os.name == "nt" and STARTUP_DIR.is_dir() and LAUNCHER.is_file()


def is_enabled() -> bool:
    return (STARTUP_DIR / SHORTCUT_NAME).is_file()


def set_enabled(enabled: bool) -> bool:
    shortcut = STARTUP_DIR / SHORTCUT_NAME
    if not enabled:
        shortcut.unlink(missing_ok=True)
        return False
    if not is_supported():
        raise ValueError("Iniciar com o Windows só funciona na AURA instalada neste PC.")

    def quoted(value: Path | str) -> str:
        return "'" + str(value).replace("'", "''") + "'"

    script = (
        "$ErrorActionPreference='Stop'; $s=(New-Object -ComObject WScript.Shell).CreateShortcut(" + quoted(shortcut) + "); "
        "$s.TargetPath=\"$env:SystemRoot\\System32\\wscript.exe\"; "
        "$s.Arguments=" + quoted(f'"{LAUNCHER}"') + "; $s.WorkingDirectory=" + quoted(BASE_DIR) + "; "
        "$s.Description='Inicia a AURA em segundo plano'; $s.Save()"
    )
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, timeout=20)
    if not is_enabled():
        raise ValueError("O Windows não deixou criar o atalho de inicialização.")
    return True
