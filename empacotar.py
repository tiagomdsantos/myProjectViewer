"""Gera o pacote do Project Viewer para o sistema atual e testa se ele funciona.

    python empacotar.py              # cria o JRE com jlink (JDK 11+ necessário)
    python empacotar.py --jre PASTA  # usa um Java já existente, sem jlink

Resultado em dist/, por exemplo:
    dist/ProjectViewer-linux-x86_64.tar.gz
    dist/ProjectViewer-windows-x86_64.zip

O pacote é uma pasta (PyInstaller --onedir) com o executável, as bibliotecas e
um Java Runtime reduzido em _internal/jre, então o usuário não precisa instalar
Java. Não é um arquivo único: com o Java dentro, um --onefile teria que extrair
dezenas de MB a cada abertura.

O mesmo script é usado pela pipeline do GitHub (.github/workflows/build.yml).
O PyInstaller só gera pacotes para o sistema em que está rodando, por isso a
pipeline roda este script uma vez em Linux e outra em Windows.
"""
from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
NOME = "ProjectViewer"
DIST = RAIZ / "dist"
BUILD = RAIZ / "build"
SISTEMAS = {"Linux": "linux", "Windows": "windows", "Darwin": "macos"}
ARQUITETURAS = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "arm64", "aarch64": "arm64"}

# Módulos Java que o MPXJ (e as bibliotecas que ele traz, como POI e Jackcess)
# usa. java.desktop entra por causa de classes do java.awt usadas nas leituras.
MODULOS_JAVA = [
    "java.base", "java.desktop", "java.logging", "java.management", "java.naming",
    "java.prefs", "java.scripting", "java.sql", "java.xml", "jdk.charsets",
    "jdk.crypto.ec", "jdk.unsupported", "jdk.zipfs",
]


def nome_do_pacote() -> str:
    sistema = SISTEMAS.get(platform.system(), platform.system().lower())
    maquina = platform.machine().lower()
    return f"{NOME}-{sistema}-{ARQUITETURAS.get(maquina, maquina)}"


def achar_jlink() -> str | None:
    exe = "jlink.exe" if os.name == "nt" else "jlink"
    if os.environ.get("JAVA_HOME"):
        candidato = Path(os.environ["JAVA_HOME"]) / "bin" / exe
        if candidato.is_file():
            return str(candidato)
    return shutil.which("jlink")


def criar_jre(destino: Path, jre_existente: Path | None) -> None:
    if destino.exists():
        shutil.rmtree(destino)
    if jre_existente is not None:
        print(f"Copiando o Java de {jre_existente}")
        shutil.copytree(jre_existente, destino, symlinks=False)
        return
    jlink = achar_jlink()
    if jlink is None:
        sys.exit("jlink não encontrado: instale um JDK 11+ (defina JAVA_HOME) "
                 "ou use --jre com a pasta de um Java já instalado.")
    print(f"Gerando o JRE reduzido com {jlink}")
    base = [jlink, "--add-modules", ",".join(MODULOS_JAVA), "--strip-debug",
            "--no-header-files", "--no-man-pages", "--output", str(destino)]
    # JDK 21+ usa --compress=zip-6; versões anteriores, --compress=2.
    if subprocess.run(base + ["--compress=zip-6"]).returncode != 0:
        shutil.rmtree(destino, ignore_errors=True)
        subprocess.run(base + ["--compress=2"], check=True)


def empacotar(jre_existente: Path | None) -> Path:
    import PyInstaller.__main__

    BUILD.mkdir(exist_ok=True)
    entrada = BUILD / "entrada.py"
    entrada.write_text(
        "import sys\nfrom projectviewer.__main__ import main\nsys.exit(main())\n",
        encoding="utf-8",
    )
    PyInstaller.__main__.run([
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",  # sem janela de terminal no Windows
        "--name", NOME,
        "--paths", str(RAIZ / "src"),
        "--collect-data", "mpxj",  # os .jar do MPXJ
        "--distpath", str(DIST),
        "--workpath", str(BUILD),
        "--specpath", str(BUILD),
        str(entrada),
    ])
    pasta = DIST / NOME
    criar_jre(pasta / "_internal" / "jre", jre_existente)
    return pasta


def autotestar(pasta: Path) -> None:
    """Roda o executável sem tela (Qt offscreen) com o Java embutido."""
    executavel = pasta / (NOME + (".exe" if os.name == "nt" else ""))
    ambiente = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    # Sem JAVA_HOME, para garantir que é o Java do pacote que está sendo usado.
    ambiente.pop("JAVA_HOME", None)
    resultado = subprocess.run([str(executavel), "--autoteste"], env=ambiente, timeout=300)
    if resultado.returncode != 0:
        sys.exit(f"Autoteste do executável falhou (código {resultado.returncode}).")


def compactar(pasta: Path) -> Path:
    nome = nome_do_pacote()
    if os.name == "nt":
        arquivo = DIST / f"{nome}.zip"
        with zipfile.ZipFile(arquivo, "w", zipfile.ZIP_DEFLATED) as z:
            for item in sorted(pasta.rglob("*")):
                z.write(item, Path(nome) / item.relative_to(pasta))
    else:
        arquivo = DIST / f"{nome}.tar.gz"
        with tarfile.open(arquivo, "w:gz") as t:
            t.add(pasta, arcname=nome)
    return arquivo


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--jre", type=Path, help="pasta de um Java já instalado, copiada em vez de usar o jlink")
    opcoes = parser.parse_args()

    pasta = empacotar(opcoes.jre)
    autotestar(pasta)
    arquivo = compactar(pasta)
    print(f"\nPacote pronto e testado: {arquivo} ({arquivo.stat().st_size / 1e6:.0f} MB)")
