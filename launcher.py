import asyncio
import os
import sys
import tkinter as tk

# Evita errores de codificación (cp1252) con emojis en consolas de Windows.
if sys.platform == "win32":
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

# Asegura que los módulos locales se resuelvan aunque la instalación editable
# de setuptools esté desactualizada (por ejemplo, tras añadir módulos nuevos).
_PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
if _PROJECT_DIR not in sys.path:
    sys.path.insert(0, _PROJECT_DIR)


def main():
    args = [a.lower() for a in sys.argv[1:]]
    if "cli" in args or "--cli" in args:
        from main import TerminalApp
        app = TerminalApp()
        asyncio.run(app.main_loop())
        return

    from app import GhostDesktopApp
    root = tk.Tk()
    app = GhostDesktopApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
