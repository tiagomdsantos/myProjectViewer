"""Ponto de entrada: ``python -m projectviewer [arquivo.mpp]``."""
from __future__ import annotations

import sys


def autotest() -> int:
    """Verifica um pacote gerado: Qt, janela principal e Java/MPXJ.

    Abre o projeto de exemplo, salva em XML pelo MPXJ e relê o arquivo.
    Usado pelo empacotamento (``empacotar.py``) com ``QT_QPA_PLATFORM=offscreen``.
    """
    import tempfile
    from pathlib import Path

    from PySide6.QtWidgets import QApplication

    from .io.mpxj_reader import read_project
    from .io.mpxj_writer import write_mspdi
    from .io.sample import sample_project
    from .ui.main_window import MainWindow

    app = QApplication(sys.argv)
    window = MainWindow()
    window.open_sample()
    app.processEvents()

    project = sample_project()
    expected = len(list(project.walk()))
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "autoteste.xml"
        write_mspdi(project, path)
        loaded = read_project(path)
    found = len(list(loaded.walk()))
    window.close()
    if found != expected:
        print(f"Autoteste falhou: {found} tarefas relidas, esperadas {expected}.")
        return 1
    print(f"Autoteste ok: {found} tarefas gravadas e relidas pelo MPXJ.")
    return 0


def main() -> int:
    if "--autoteste" in sys.argv:
        return autotest()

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
