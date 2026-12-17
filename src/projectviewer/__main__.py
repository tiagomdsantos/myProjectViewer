"""Ponto de entrada: ``python -m projectviewer [arquivo.mpp]``."""
from __future__ import annotations

import sys


def main() -> int:
    from PySide6.QtWidgets import QApplication

    from . import APP_NAME
    from .ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("projectviewer")
    window = MainWindow()
    window.show()
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    if "--sample" in sys.argv:
        window.open_sample()
    elif args:
        window.open_file(args[0])
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
