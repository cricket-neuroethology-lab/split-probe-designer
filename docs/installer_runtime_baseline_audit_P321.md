# P321 — Installer / Conda Runtime Baseline Audit

対象リポジトリ: `split-probe-designer_public_release_v1.2`(v2.0.0リリース時点、commit `d37161d15112d9f16bc5d0a6b90fbab12bb5c132`)
方針: read-only監査。コード変更は一切行っていない。

---

## 1. Repository内のenvironment specification

| ファイル | 内容 | 状態 |
|---|---|---|
| `environment.yml` | conda環境定義。`name: split-probe-designer`、channels: conda-forge/bioconda/defaults。`python=3.11`, `pip`, `pyqt=5.15`, `pyyaml`, `sqlite`, `bowtie2=2.5.5`, `blast=2.17.0`, `primer3=2.6.1`, `primer3-py=2.3.0`, `viennarna`(バージョン未固定)。末尾に`pip: -r requirements.txt`。 | canonical spec |
| `requirements.txt` | コメントのみ、pip専用パッケージは現在0件。 | 空(現状不要) |
| `pyproject.toml` | `name="split-probe-designer"`, `version="0.1.0"`(**v2.0.0タグと不一致、更新されていない**), `requires-python=">=3.10"`, `dependencies=["PyQt5>=5.15"]`。`[project.scripts]`/`[project.gui-scripts]`は**定義なし**(pip install可能なCLI/GUIエントリポイントが存在しない)。 | 存在するが不完全 |
| `setup.py` / `setup.cfg` | 存在しない。 | N/A(pyproject.tomlのみ) |
| README installation instructions | `## Requirements`〜`## Installation`節に、`conda env create -f environment.yml` → `conda activate split-probe-designer` → `python3 scripts/launch_app.py` という手順が明文化済み。RNAstructureは別途手動インストールと明記。Supported platforms: macOS / Linux(Windows非対応)。 | 十分詳細、native launcher記述なし |

**Canonical env specの有無 → 存在する。`environment.yml`が単一のsource of truthとして機能しており、名前は`split-probe-designer`で固定。**

---

## 2. 既存installer / launcher scripts

| 種別 | 検索結果 |
|---|---|
| `scripts/install*` | **存在しない** |
| `scripts/launch*` | `scripts/launch_app.py` のみ |
| `*.desktop` | **存在しない**(Linux XDGデスクトップエントリ未整備) |
| `*.app` 関連(Info.plist等) | **存在しない**(macOS .appバンドル未整備) |
| shell scripts (`*.sh`) | **存在しない** |
| icon assets (`.icns`/`.ico`等) | **存在しない** |

**現状、OSネイティブlauncher関連資産は`scripts/launch_app.py`(Pythonスクリプト、要手動`python3`実行)のみ。P322はこれを土台にゼロから構築する必要がある。**

---

## 3. 現在のcanonical launch path

`scripts/launch_app.py`(全19行、フル読了済み):

```python
REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from split_probe_designer.app import main
...
raise SystemExit(main())
```

- **PYTHONPATH要件**: 環境変数`PYTHONPATH`には依存しない。`__file__`基準の相対パスで`src/`を`sys.path`へ動的追加している。→ **working directoryに依存しない**(Finder/XDGからの起動でCWDが不定でも動作する設計、この点はnative launcher化に有利)。
- **package entry point**: `pyproject.toml`に`[project.scripts]`定義なし。`pip install -e .`しても`split-probe-designer`のようなコマンドは生成されない。現状は`python3 scripts/launch_app.py`の直接実行のみが正式な起動経路。
- **QApplication creation**: `src/split_probe_designer/app.py::main()`内。`QApplication(sys.argv)` → `app.setApplicationName/setOrganizationName` → `initialize_runtime_context()`(失敗時は`QMessageBox.critical`表示後`return 1`、`app.exec_()`前なのでクラッシュにならない) → `MainWindow()` → `window.show()` → `app.exec_()`。
- **working-directory assumption**: `src/split_probe_designer/paths.py::get_app_base_dir()`が`Path.home() / ".split-probe-designer"`を返す。`Path.home()`はCWDに依存しないため、**ユーザーデータ保存先もworking-directory非依存**。ここも native launcher化に有利な既存設計。

---

## 4. 現在のconda環境

- 環境名: `split-probe-designer`(README/environment.ymlと一致)
- Python: `3.11.15`(`environment.yml`の`python=3.11`と互換)
- `conda list`実測(主要パッケージ):

| パッケージ | environment.yml declared | 実際にactivateされた環境 | 差分 |
|---|---|---|---|
| python | 3.11 | 3.11.15 | 整合 |
| pyqt | 5.15 | pyqt5 5.15.11(pip経由でインストールされている点に注意、condaのpyqt=5.15パッケージではなくPyPI版) | **インストール経路が宣言と異なる可能性**(下記参照) |
| bowtie2 | 2.5.5 | 2.5.5 | 整合 |
| blast | **2.17.0** | **2.16.0** | **不一致(バージョンドリフト)** |
| primer3 | 2.6.1 | 2.6.1 | 整合 |
| primer3-py | 2.3.0 | 2.3.0 | 整合 |
| viennarna | (バージョン未固定) | 2.7.2 | 未固定なので矛盾ではないが、再現性の観点では固定推奨 |
| pyyaml | 宣言あり | `conda list`/`pip list`双方で確認要(下記import監査参照) | **未使用の可能性が高い** |

`pip list`確認: `PyQt5 5.15.11`, `PyQt5-Qt5 5.15.18`, `PyQt5_sip 12.18.0`, `primer3-py 2.3.0` — いずれも`pypi`チャンネル経由(`conda list`の出力で`pyqt5`/`primer3-py`の行が`pypi`チャンネルと表示されている)。つまり**現在activate中の環境は、`environment.yml`が指定する`conda-forge`の`pyqt=5.15`パッケージそのものではなく、pip経由でPyPIから入ったPyQt5である可能性が高い**。動作上は互換だが、`environment.yml`を素の状態から`conda env create`した場合と、現在の実環境とで、パッケージの出自(conda-forge vs PyPI)が異なりうる。新規環境構築時の検証項目とすべき。

### import監査との突き合わせ

`src/`全体をfreshに`import`文でgrep(トップレベル・インデント付き双方):

- サードパーティimportは実質**`PyQt5`ただ1つ**。他は全て標準ライブラリ(`argparse`, `collections`, `csv`, `dataclasses`, `datetime`, `hashlib`, `io`, `json`, `logging`, `math`, `os`, `pathlib`, `re`, `shlex`, `shutil`, `sqlite3`, `subprocess`, `sys`, `tempfile`, `time`, `traceback`, `typing`, `uuid`)。
- `results_tab.py`に`PySide6`/`PyQt6`への`try/except`フォールバックimportが存在する(1731-1741行付近)が、これは防御的コードであり、現環境ではPyQt5が常に先に成功するため実行されない。**実質的な追加依存ではない**。
- **`pyyaml`(`yaml`モジュール)は`src/`のどこからも`import`されていない**(`.yml`/`.yaml`というファイル名文字列を除き0件)。`environment.yml`に宣言されているが現在未使用の依存関係。
- `tests/`もサードパーティは`PyQt5`のみ(インデント付きlocal import多数、offscreen QApplication構築パターン)。標準ライブラリの`unittest`/`importlib`等を除き追加依存なし。

**→ 現在の実装が実際に必要とするPythonパッケージは`PyQt5`のみ。`pyyaml`は宣言されているが未使用(dead declared dependency)。**

---

## 5. Runtime dependencies分類

| 分類 | 内容 |
|---|---|
| **A. GUI起動必須** | Python 3.10+(pyproject.toml宣言、実質3.11で運用)、PyQt5>=5.15、標準ライブラリ一式(sqlite3含む、追加インストール不要) |
| **B. Design engine必須** | Bowtie2, BLAST+(blastn/makeblastdb), Primer3(primer3_core), primer3-py — `_generate_split_probe_candidates`〜`_select_qc_candidate_subset`の実行に必須。欠落時は`_run_bowtie2`/`_run_blast_short`/`_run_primer3_boulder_records`がsubprocess失敗する。 |
| **C. Optional external tools** | ViennaRNA(RNAfold/RNAduplex) — Structure QC engine=`viennarna`選択時のみ必須。RNAstructure(Fold/efn2/bifold) — engine=`rnastructure`選択時のみ必須、`environment.yml`には含まれず別途インストールが前提(README記載どおり)。engine=`none`の場合はいずれも不要。 |
| **D. Test-only** | 追加パッケージなし。`unittest`(標準ライブラリ)のみで完結。pytest等の追加テストランナーへの依存は確認されなかった(`python3 -m unittest discover tests`が本セッション全体を通じてcanonicalな実行方法として機能している)。 |
| **E. Documentation/dev-only** | `pyyaml` — 現状コードから未参照(上記4節)。将来使用予定か、過去の名残で不要になった宣言かは本監査だけでは判別できない(report-only、削除はP321のスコープ外)。 |

---

## 6. External binaries

| ツール | 現在の解決方式 | 備考 |
|---|---|---|
| Bowtie2(`bowtie2`, `bowtie2-build`) | `src/split_probe_designer/external/tool_resolver.py`の`TOOL_NAMES`に含まれ、`test_tools_conda_env`/`test_tools_explicit_paths`両モードに対応 | `--version`で疎通確認 |
| BLAST(`blastn`, `makeblastdb`) | 同上 | `-version`で疎通確認 |
| Primer3(`primer3_python`経由、実体は`primer3-py`) | `_test_python_with_primer3`が実際に`import primer3`を試みてバージョン/パスを取得する専用ロジック(単なるバイナリ疎通ではなくPythonモジュールレベルの検証) | primer3_core自体を直接subprocess実行する経路は`design_run_stub.py`側にあり、`primer3_core`実行ファイル名を`_resolve_primer3_core_executable()`で解決(本監査ではこの関数の内部までは未確認、対象外) |
| RNAfold / ViennaRNA | `resolve_viennarna_conda_paths()`が`conda run -n <env> python -c "shutil.which(...)"`経由で`RNAfold`/`RNAduplex`のパスを解決する専用ロジック(`install_mode="conda_env"`時) | `install_mode="external_path"`の場合は素の`_test_versioned_executable`(`--version`確認) |
| RNAstructure | `resolve_rnastructure_dir_paths(executable_dir)`が`Fold`/`efn2`/`bifold`をディレクトリ内で個別に存在確認(`--version`は呼ばない、`_test_path_only_executable`でファイル存在チェックのみ) | conda配布されないため、`external_path`(ディレクトリ指定)のみが現実的なmode |

**現在のtool resolver(`tool_resolver.py`, 611行、全文確認済み)は、すでにPATH解決 vs 絶対パス設定の両方を抽象化した「conda_env」/「external_path」の2モード切り替えを実装済み**(`_normalize_tool_mode`, `get_external_tool_configs`, asset_db内`install_mode_key`/`conda_env_key`/`executable_dir_key`による永続化)。これはGUI内の「Assets/Settings」タブから疎通テストを行うための既存インフラであり、P322のインストーラ/ランチャーがゼロから設計する必要はなく、**このモジュールの`find_conda_candidates`/`test_tools_conda_env`/`test_tools_explicit_paths`をそのまま再利用できる**。

**PATH vs configured absolute path**: `_resolve_conda_executable(config)`は「asset_db上の`conda_executable_path`設定が明示されていればそれを優先、なければ`shutil.which("conda")`」という順序。`shutil.which`はプロセスの`PATH`環境変数に依存するため、Finder/XDGランチャー環境(後述8節)ではこの経路が失敗しうる — その保険として`find_conda_candidates()`が`~/anaconda3`, `~/miniconda3`, `~/mambaforge`, `~/miniforge3`, `/opt/conda`という固定候補パスを追加で列挙する設計に**既になっている**(90-117行、全文確認済み)。

---

## 7. 既存env reuse feasibilityの3状態判定

現行コードには「env削除」「env新規作成」ロジックは存在しない(`tool_resolver.py`含め全文grepで削除/作成コマンドは0件)。ただし、判定に使える既存部品は揃っている:

1. **env exists and complete**: `find_conda_executable()`で有効なconda実行ファイルを発見 → `test_tools_conda_env(config)`で`TOOL_NAMES`全件(`primer3_python`, `bowtie2`, `bowtie2-build`, `blastn`, `makeblastdb`, `RNAfold`, `RNAduplex`)の`ToolTestResult.available`が全てTrue → `summarize_test_results()`が`"success"`を返す。
2. **env exists but repair required**: conda実行ファイルは見つかるが、`conda_env_name`に対応する環境が存在しない、または一部ツールのみ`available=False`(`summarize_test_results`が`"warning"`、部分成功/部分失敗)。この場合、「envは存在するが特定パッケージが欠落」を`conda list -n <env>`相当のチェック(現状未実装、P322で追加余地)で細分化できる。
3. **env missing**: `find_conda_executable()`が空文字を返す(conda自体が見つからない)、または`conda env list`相当で対象envが存在しない(**この判定ロジック自体は現状実装されていない**、P322で新規追加が必要)。

**→ 「ツールごとの疎通確認」は既存インフラで十分カバーされているが、「conda環境そのものの存在有無」を判定する専用関数(`conda env list`のパースなど)はP321時点でコードベースに存在しない。P322での新規実装対象。**

---

## 8. Cross-platform constraints

### macOS

- conda path discovery: `find_conda_candidates()`は`~/anaconda3`, `~/miniconda3`, `~/mambaforge`, `~/miniforge3`をmacOS/Linux共通で候補にしており、macOS固有の`/opt/homebrew`配下等は現状候補に含まれていない(Homebrew経由でminicondaを入れているユーザーは想定外になりうる、要検討事項)。
- Finder/Applications launch environment: Finderからの起動(`.app`ダブルクリック相当)では、ログインシェルの`.zshrc`/`.bash_profile`が一切読まれないため`PATH`が最小限になる。`run_command()`(`process_utils.py`)は`os.environ.copy()`をそのまま使う設計であり、シェル初期化を代替する仕組みは持っていない → **`find_conda_candidates()`の固定パス列挙が、Finder起動時にconda検出できる唯一の手段**である点を明確に認識しておく必要がある。
- no interactive shell initialization assumption: 現状のコードはこの前提を**すでに満たしている**(shell初期化に依存する箇所は発見されなかった)。

### Ubuntu

- conda path discovery: 同じ`find_conda_candidates()`が適用される(Linux固有の候補、例えば`/usr/share/miniconda`やsystem-wide `/opt/conda`は`/opt/conda/bin/conda`のみ候補に含まれている)。
- XDG desktop launch environment: `.desktop`ファイル経由の起動は、Finder同様に最小限の環境変数しか継承しない(`Exec=`行に指定したコマンドが直接execされ、シェル初期化ファイルは読まれない)。現状`.desktop`ファイル自体が存在しないため、これはP322で新規作成する際に踏まえるべき制約として記録するのみ。
- no interactive shell initialization assumption: macOSと同様、既存コードはこの前提を満たしている。

**共通化可能部分**: `find_conda_candidates()`/`validate_conda_executable()`/`find_conda_executable()`はOS分岐なしの純粋なPythonロジックであり、そのままmacOS/Ubuntu両対応。`get_app_base_dir()`(`Path.home()`ベース)も同様にOS非依存。差が出るのはネイティブランチャーの「殻」の部分(`.app`のInfo.plist/起動シェルスクリプト vs `.desktop`ファイルの`Exec=`/`Icon=`定義)のみで、その内側で呼び出すPythonロジックは完全に共有できる設計になっている。

---

## 9. Installer safety

現状のコードベースを全文確認した結果:

- **existing envを自動削除しない**: `conda env remove`/`conda remove`に相当する呼び出しはリポジトリ全体に0件。安全。
- **conda未導入時に勝手にinstallerをdownload/installしない**: `find_conda_executable()`は未検出時に空文字とエラーメッセージを返すのみ(`"Conda executable could not be auto-detected."`)。ネットワークアクセスやインストーラのダウンロード処理は`tool_resolver.py`はじめリポジトリ全体で0件。安全。
- **missing packageのみrepair可能か**: 現状、個別パッケージ単位の`conda install`/`pip install`実行ロジックはコードベースに存在しない(疎通テストのみ)。「repair」を自動化するには、P322で`conda env update -f environment.yml -n <env>`相当の新規実装が必要(ticket範囲外、report-only)。
- **canonical environment specをsource of truthにできるか**: できる。`environment.yml`は単一ファイルで完結しており(`requirements.txt`はpip専用パッケージ0件、`pyproject.toml`はPyQt5>=5.15のみでenvironment.ymlのスーパーセットではなく別経路)、`conda env create -f environment.yml -n split-probe-designer`一発で再現可能な設計になっている。ただし4節で確認したバージョンドリフト(`blast=2.17.0`宣言 vs 実環境`2.16.0`)は、canonical specとして扱う前に解消(またはドリフトを許容する方針の明文化)が望ましい。

---

## 10. Recommendation(最終報告)

### 現行installation assets一覧

- `environment.yml`(canonical conda spec、`split-probe-designer`という固定env名)
- `requirements.txt`(pip専用、現状空)
- `pyproject.toml`(`PyQt5>=5.15`のみ宣言、entry point定義なし、version文字列が古い)
- `scripts/launch_app.py`(唯一の起動スクリプト、working-directory非依存の設計)
- README.md(手動`conda env create`+`conda activate`+`python3 scripts/launch_app.py`手順を明文化)
- **native launcher資産(`.app`/`.desktop`/icon/install script)は0件**

### Canonical env specの有無

存在する(`environment.yml`)。ただし`blast`のバージョンドリフト(宣言2.17.0 / 実環境2.16.0)と、未使用の`pyyaml`宣言という2点の軽微な不整合がある。

### Current envとdeclared dependenciesの差

| 項目 | 差分 |
|---|---|
| blast | 宣言2.17.0、実際2.16.0 |
| pyyaml | 宣言あり、`src/`から未import |
| pyqt5/primer3-py | condaパッケージとしてではなく`pypi`チャンネル経由でインストールされている(動作は互換だが出自が異なる) |
| viennarna | バージョン未固定(2.7.2が実際に入っているが、再現性のため固定を検討する余地あり) |

### New env作成に必要な最小package

`PyQt5`(GUI必須)+ `bowtie2`/`blast`/`primer3`/`primer3-py`(design engine必須)。`viennarna`はStructure QC engine=`none`運用なら省略可能(ただしREADME/environment.ymlのcanonical構成には既定で含まれている)。`pyyaml`は現状のコードからは不要(削除するかは別途判断、report-only)。

### Repair strategy(案、P322実装対象)

1. `find_conda_executable()`(既存)でconda自体の有無を判定。
2. conda環境一覧(`conda env list --json`相当、**新規実装が必要**)で`split-probe-designer`envの存在を判定。
3. 存在する場合、`test_tools_conda_env()`(既存)で個別ツールの疎通を確認し、`summarize_test_results()`の`"warning"`/`"failed"`を検出したツールのみを対象に`conda install`または`conda env update -f environment.yml`を実行する差分repairを新規実装。
4. 存在しない場合のみ`conda env create -f environment.yml -n split-probe-designer`をフルで実行。
5. どちらの場合も既存envの削除は行わない(9節の安全方針を維持)。

### Conda discovery strategy

既存の`find_conda_candidates()`/`validate_conda_executable()`/`find_conda_executable()`(`tool_resolver.py`)をそのまま再利用可能。Finder/XDGランチャー環境で`PATH`が最小化される前提(8節)を踏まえ、固定候補パスの列挙は必須要素として維持する。macOS固有の追加候補(例: Homebrew配下の`/opt/homebrew/Caskroom/miniconda/*`)を追加候補に含めるかはP322での検討事項。

### Mac/Ubuntu共通化可能部分

conda discovery、`get_app_base_dir()`によるユーザーデータパス解決、`scripts/launch_app.py`本体、`run_command()`によるsubprocess実行は完全にOS非依存でそのまま共有可能。差分が生じるのはネイティブランチャーの「殻」(`.app`バンドル構造/Info.plist vs `.desktop`ファイル)のみで、その内部から呼び出すPythonロジック・conda検出ロジックは100%共通化できる設計になっている。

### P322実装案

1. `.app`(macOS)と`.desktop`(Linux)それぞれの最小ランチャー殻を新規作成し、いずれも内部で`scripts/launch_app.py`相当のPythonエントリを、解決済みのconda env pythonで実行する形にする。
2. conda env存在判定の新規実装(`conda env list`パース)を`tool_resolver.py`に追加し、既存の3関数(`find_conda_candidates`/`validate_conda_executable`/`find_conda_executable`)と統合する。
3. 差分repair(`conda env update -f environment.yml`)の新規実装。ユーザー確認なしの自動実行は避け、GUI起動前のプリフライトチェック結果をユーザーに提示してから実行する設計を推奨(9節の安全方針と整合)。
4. `environment.yml`の`blast`バージョン宣言(2.17.0)を実環境(2.16.0)に合わせて修正するか、ドリフトを許容する方針を明文化するかを別途決定(P321では未決定のまま報告のみ)。
5. `pyyaml`の要否を確認し、不要なら`environment.yml`から削除(P321スコープ外、report-only)。
6. `pyproject.toml`の`version`をv2.0.0系に更新し、可能であれば`[project.gui-scripts]`にエントリポイントを追加してpipインストール経由の起動も選択肢に加えることを検討。

---

## この監査で変更したファイル

**なし。** 本ドキュメント(`docs/installer_runtime_baseline_audit_P321.md`)の新規作成のみ。`src/`・`tests/`・`scripts/`・既存`docs/`配下ファイルは一切変更していない。
