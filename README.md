# Project Viewer

Visualizador multiplataforma (Linux, Windows e macOS) de cronogramas do
MS Project: `.mpp`, `.mpt`, `.mpx` e MSPDI `.xml`.

- Tabela de tarefas em árvore (ID, nome, duração, início, término, % concluído,
  predecessoras, recursos), com indicador 📝 nas tarefas que têm notas
- Gráfico de Gantt sincronizado com a tabela: barras com progresso, tarefas
  críticas em vermelho, tarefas de resumo, marcos e vínculos entre tarefas
- Painel de notas da tarefa selecionada (F4 mostra/oculta)
- Zoom (Ctrl + roda do mouse, Ctrl +/−), escalas de dias, semanas e meses, linha de "hoje"
- Busca por nome ou conteúdo das notas (Ctrl+F), arquivos recentes, arrastar e soltar
- Edição: nova tarefa (Insert), novo marco (Ctrl+Shift+M), excluir (Delete),
  indentar (Tab) e recuar (Shift+Tab), editar nome, duração, início, término e
  % concluído na própria tabela (duplo clique, F2 ou começar a digitar),
  desfazer/refazer (Ctrl+Z / Ctrl+Y). Tarefas com subtarefas viram resumo
  automaticamente.
- Vínculos: digite as predecessoras na coluna (`2`, `3II+1 dia`, `4TT-2d`,
  tipos TI/II/TT/IT) ou selecione várias tarefas (Ctrl/Shift + clique) e use
  Ctrl+F2 para vincular e Ctrl+Shift+F2 para desvincular. As sucessoras são
  reagendadas o mais cedo possível; vínculos em resumos valem para as
  subtarefas; referências circulares são recusadas. Digitar um início cria a
  restrição "Não iniciar antes de". F9 reagenda o projeto inteiro.
- Recursos: coluna editável (nomes separados por vírgula, com autocompletar)
- Notas: edite direto no painel de notas
- Salvar em XML do MS Project (Ctrl+S); o MS Project abre esse arquivo e pode
  salvá-lo como .mpp. Calendário usado nas edições: seg–sex, 08h–17h.

## Arquitetura

```
src/projectviewer/
  model.py            modelo de dados próprio (Project, Task, Dependency)
  editing.py          operações de edição, calendário, desfazer/refazer
  io/mpxj_writer.py   gravação em MSPDI XML via MPXJ
  io/mpxj_reader.py   leitura dos arquivos via MPXJ  ->  model
  io/sample.py        projeto de exemplo
  ui/task_model.py    QAbstractItemModel em árvore sobre o model
  ui/gantt_view.py    Gantt desenhado com QPainter, alinhado à QTreeView
  ui/main_window.py   janela principal
```

A interface conhece só o `model.py`, nunca o MPXJ. A edição (criar, indentar
tarefas, marcos) pode ser feita depois sobre esse modelo. A gravação pode usar
o MPXJ para exportar MSPDI XML, que o MS Project abre. O MPXJ **não grava
`.mpp`**: nenhuma biblioteca aberta grava esse formato.

### Por que Java?

O `.mpp` é um formato binário fechado. A única biblioteca aberta e madura que
o lê é o [MPXJ](https://www.mpxj.org), escrito em Java. O pacote `mpxj` do PyPI
já traz os jars e usa o JPype para chamá-lo do Python. Por isso o programa
precisa de um **Java Runtime 11+**.

## Como rodar (desenvolvimento)

Requisitos: Python 3.10+ e Java 11+.

```bash
# Linux (Debian/Ubuntu)
sudo apt install openjdk-17-jre
# Windows/macOS: instale o Eclipse Temurin JRE (https://adoptium.net)

python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'      # Windows: .venv\Scripts\pip ...

.venv/bin/projectviewer arquivo.mpp     # ou: python -m projectviewer
.venv/bin/projectviewer --sample        # projeto de exemplo, não precisa de Java
.venv/bin/pytest
```

O Java é procurado nesta ordem: pasta `jre/` ao lado do executável, `JAVA_HOME`,
e por fim a detecção automática do JPype.

## Distribuição

Os pacotes levam o Python, o Qt e um Java Runtime reduzido. Quem usa só
precisa descompactar e abrir o executável `ProjectViewer` (`ProjectViewer.exe`
no Windows). Não é preciso instalar Python nem Java.

### Gerar localmente

```bash
pip install -e '.[dev]' pyinstaller
python empacotar.py
```

O script gera o executável com o PyInstaller (`--onedir`). Ele cria o JRE com
o `jlink`, que exige um JDK 11+ no `PATH` ou em `JAVA_HOME`, e o coloca em
`_internal/jre`. Depois roda o executável com `--autoteste` (abre a janela sem
tela e grava e relê um XML pelo MPXJ) e compacta o resultado em
`dist/ProjectViewer-<sistema>-<arquitetura>.tar.gz` (ou `.zip` no Windows).
Sem JDK, use `python empacotar.py --jre /caminho/do/java`, que copia um Java já
instalado (o pacote fica maior).

### Pipeline (GitHub Actions)

`.github/workflows/build.yml` roda em Linux (Ubuntu 22.04) e Windows:

- **pull request**: só os testes;
- **push na main/master ou execução manual**: testes e pacotes, que ficam
  disponíveis em *Actions › execução › Artifacts*;
- **tag `v*`**: além disso, cria uma Release com os dois pacotes anexados.

```bash
git tag v0.1.0
git push origin v0.1.0
```

## Licenças

As bibliotecas usadas pelo projeto e embutidas nos pacotes têm estas licenças:

| Componente | Uso | Licença |
|---|---|---|
| [Qt](https://www.qt.io) / [PySide6](https://pypi.org/project/PySide6/) | interface gráfica | LGPL v3 |
| [MPXJ](https://www.mpxj.org) | leitura e gravação dos arquivos do MS Project | LGPL v2.1 |
| [JPype](https://github.com/jpype-project/jpype) | ponte entre Python e Java | Apache 2.0 |
| [OpenJDK](https://openjdk.org) / [Eclipse Temurin](https://adoptium.net) | Java Runtime embutido | GPL v2 com Classpath Exception |
| [Python](https://www.python.org) | interpretador embutido | PSF License |
| [PyInstaller](https://pyinstaller.org) | empacotamento (só no build) | GPL v2 com exceção para o bootloader |

As bibliotecas LGPL (Qt e MPXJ) ficam como arquivos separados dentro do pacote
(`_internal/`), então podem ser substituídas por outras versões, como a LGPL
exige. O JRE gerado pelo `jlink` traz os avisos legais do Java em
`_internal/jre/legal/`. O MPXJ inclui outras bibliotecas Java (Apache POI, entre
outras), cada uma com a própria licença, distribuídas junto com os jars dele.

## Próximos passos

- Criar vínculos arrastando entre barras no Gantt
- Calendário do arquivo (feriados, jornadas diferentes) no reagendamento
- Calendários de trabalho, linha de base, colunas configuráveis, impressão/PDF

---

Microsoft e MS Project são marcas registradas da Microsoft Corporation. Este
projeto não é afiliado, patrocinado ou endossado pela Microsoft.
