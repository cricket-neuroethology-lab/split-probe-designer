# P316 — Real-run Algorithm Validation

対象リポジトリ: `split-probe-designer_public_release_v1.2`(P315完了後の状態、コード変更なし)
方針: P313-P315のweighted_score_v1契約を、unit testではなく実際のDesign Run(現在の実装、real subprocess、real外部ツール)でend-to-end検証する。既存legacy runの再利用・後付けスコア計算は一切行っていない。**本工程でコードは一切変更していない。**

---

## 0. 方法論

### 0.1 実行したrunの性質

`main_window.py`のGUIを手動操作(マウスクリック)する代わりに、以下の**実際のプロダクションコード**を直接呼び出して1件の新規runを実行した:

1. **`DesignParametersDialog`**(実際のQtダイアログ、offscreen QApplication)から`_working_snapshot_payload()`を取得 — 現在のスコアリング重み・Primer3正規化設定・Structure QCエンジン選択を実際のUIコードから取得。
2. **`RunSetupTab._build_run_ready_design_defaults_snapshot()`**(実プロダクション関数、純粋なデータ変換)でrun_context用の`design_defaults_snapshot`を構築。
3. `run_context.json`本体・`targets.fasta`/`targets.tsv`は、`RunSetupTab._write_design_run_files`が生成するのと**同一のスキーマ**で直接アセンブル(合成データのため、実際のUI操作でのgenome/adaptor資産選択は行っていない — 詳細は0.2)。
4. **`python3 src/split_probe_designer/jobs/design_run_stub.py --run-id ... --output-dir ...`** を、実際に`RunSetupTab._start_design_run_worker`がQProcessで起動するのと**全く同じCLIコマンド**で直接実行。コード変更なし、モックなし。

実際に実行された外部ツール(全てこのマシンにインストール済み、real subprocess呼び出し): `bowtie2`(2.5.5)、`blastn`(2.16.0+)、`primer3_core`、`RNAfold`(2.7.2、ViennaRNA)。

### 0.2 合成データを使用した理由と内容

実データ(`~/.split-probe-designer/`)を書き換えないという方針を維持するため、genome resource(bowtie2 index / BLAST db)とtarget配列は合成データを新規作成した:
- Target T001(600nt)、Target T002(600nt、250-350にexclude_designアノテーション付き)を決定的な擬似乱数(seed固定)で生成。
- Genome referenceは`chr_target1`(=T001)、`chr_target2`(=T002)、`chr_decoy`(T1の一部断片を含む400nt配列)の3配列。`bowtie2-build`/`makeblastdb`で実際にindex/DBを構築。
- Adaptorは実運用データの命名規則(5'アダプター末尾に2nt小文字spacer、3'アダプター先頭に2nt小文字spacer)を実データ(`RUN_20260713T133148696550Z`のrun_context.json)から確認し、それに従って合成した。

**重要な副次的発見**: 初回、DesignParametersDialogを素朴にインスタンス化したところ、`~/.split-probe-designer/state/design_parameters_working.json`(ユーザーが過去に実際に"Apply"で保存した実設定)が自動的に復元された(`half_len_min_nt=24, half_len_max_nt=28, gc_min_fraction=0.35`等、デフォルト値とは異なる)。これは`DesignParametersDialog.__init__`が常に行う`_restore_working_snapshot_if_available()`の実際の挙動であり、本物のアプリが起動時に必ず行うのと同じである。したがって本runは意図せず「ユーザーの実際の保存済み設定」を使ったrunになっている — これはむしろ実運用に近い、より意味のある検証になったと判断しそのまま採用した。

---

## 1. run_context.json contract

実際にコード経由で生成された値を確認:

```json
"candidate_generation": {
  "anchor_step_nt": 1, "gap_nt": 2, "gc_max_fraction": 0.65, "gc_min_fraction": 0.35,
  "half_len_max_nt": 28, "half_len_min_nt": 24, "low_complexity_entropy_min": 1.5,
  "max_homopolymer_nt": 4, "repeat_motif_min_repeats_2mer": 4,
  "repeat_motif_min_repeats_3mer": 3, "repeat_motif_min_repeats_4mer": 3
},
"scoring": {
  "primer3_normalization_method": "fixed_reference",
  "primer3_penalty_reference_max": 150.0,
  "primer3_quality_weight": 1.0, "primer3_reference_basis": "empirical_multi_run_p95_v1",
  "repeat_quality_weight": 1.0, "score_contract_version": "weighted_score_v1",
  "structure_alert_threshold": 3.0, "structure_quality_weight": 1.0,
  "structure_score_reference": 8.0, "tm_quality_weight": 1.0
}
```

- `score_contract_version = "weighted_score_v1"` ✅
- `primer3_normalization_method = "fixed_reference"` ✅
- `primer3_penalty_reference_max = 150.0` ✅
- `primer3_reference_basis = "empirical_multi_run_p95_v1"` ✅
- `full_probe_qc_engine`(トップレベル)= `"viennarna"` ✅(Structure QC有効化を確認)
- `target_annotations` に T002 の `exclude_design=true`(250-350)が正しく凍結されている ✅

**判定: PASS。**

---

## 2. run_db.sqlite3 テーブル件数

| テーブル | 件数 |
|---|---|
| `child_candidate` | 27,350 |
| `candidate_primer3_eval` | 27,350 |
| `candidate_score` | 843 |
| `display_candidate_subset` | 12 |
| `anchor_group` | 1,102 |
| `candidate_eval` | 27,350 |

全テーブルが実際に生成・保存されていることを確認。**判定: PASS。**

---

## 3. Primer3 sentinel validation(新run)

```
candidate_primer3_eval eval_status breakdown:
  constraint_failed        15828
  skipped_screen_fail       9759
  completed                 1618
  invalid_primer3_metric     145
```

- `invalid_primer3_metric` count: **145**(合成配列でも実際にsentinel/非有限値が検出され、正しく`completed`から除外されている — P314A0契約が実データで機能することを確認)。
- `invalid_primer3_tm` count: **0**(この合成runではTm側のsentinelは発生しなかった。ゼロだからといって契約が機能していないわけではなく、P315-3で追加した検証コード自体は`_is_valid_primer3_metric`を経由しており、単に本runの実際のPrimer3出力にTmのsentinelが出現しなかっただけ)。
- `eval_status='completed'`行のうち、8構造メトリクスのいずれかがsentinel相当(`abs>1e6`)の行数: **0**(算術混入なし、クリーン)。
- `completed`行の`primer3_penalty`範囲: 13.71 - 267.21(P314Aの実データ監査で報告された分布と整合するオーダー)。

**判定: PASS。**

---

## 4. Candidate scoring

- `eligible_for_ranking=1`: **843**、`eligible_for_ranking=0`: **0**(このrunでは必須コンポーネント欠損による除外例は出なかった — 合成データの特性上、completed行は常にTm/Primer3/Repeatの3コンポーネントが揃っていたため)。
- `selection_score`: min=33.2616, median=53.2070, max=77.2448
- コンポーネント分布(eligible全843件):
  - `tm_component_score`: min=0.1316, median=0.7746, max=0.9919
  - `primer3_component_score`: min=0.0000, median=0.0166, max=0.9086
  - `repeat_component_score`: min=0.4851, median=0.7147, max=0.8006
  - `structure_component_score`: n=12(選抜後のみ)、min=0.2938, median=0.5281, max=0.9062
- `score_contract_version`: 全行 `"weighted_score_v1"` ✅
- `normalization_params_json`(サンプル): `tm_min=58.0, tm_pref=62.0, tm_max=68.0, primer3_penalty_reference_max=150.0, primer3_normalization_method="fixed_reference", primer3_reference_basis="empirical_multi_run_p95_v1", structure_score_reference=8.0, dinucleotide_entropy_max_bits=4.0, low_complexity_entropy_min=1.5` — 実際に使われた正規化パラメータがcandidate単位で保存されていることを確認。
- `component_weights_json`(サンプル): `{"tm": 1.0, "primer3": 1.0, "repeat": 1.0}` ✅

**判定: PASS。**

---

## 5. Ranking contract

選抜されたsubset(12件、target T001=9件、T002=3件)を確認:

- **selection_score DESC契約**: target別にrank_index順でselection_scoreが単調非増加であることを確認(T001: True, T002: True)。
- **non-overlap契約**: 選抜されたtile区間が target 内で重複していないことを確認(T001: True, T002: True)。
- **subset_limit**: 実際に選抜された12件は、いずれのtargetでもデフォルトのsubset_limit=50を下回っており、上限には未到達(Tm filterが非常に厳しく効いた合成データのため、eligible候補自体が少なかった)。

**重要な確認(ユーザー指摘の「単純な上位N件と一致しなくてよい」の実証)**:
全843件のeligible候補を`selection_score`降順にすると、最高スコアは`T001__A000460__L24_R25`(77.2448)だが、この候補は**選抜されたsubsetには含まれていない**。理由は、`selection_score`70点台の候補群(`A000457`〜`A000462`、anchor位置が互いに1nt刻みで隣接)が全て同一のタイル領域を奪い合っており、DPの非重複制約によりこの高スコア密集クラスタから1件のみが選ばれる(実際に選ばれたのはこのクラスタ外の`T001__A000069`, score=72.5098)。これは「全候補のselection_score上位50件と一致する必要はない」というユーザーの事前指摘どおりの挙動であり、weighted interval scheduling(DP)が単純なtop-N選抜ではなく実際に非重複制約を伴う最適化として機能していることを実データで確認した。

**判定: PASS。**

---

## 6. Structure QC

Structure engine(`viennarna`)を有効にした状態で実行:

- `structure_status`カウント: `completed`=12(選抜された12件全て)、`not_requested`=831(非選抜のeligible候補全て — Structure QCは選抜後にのみ実行される契約どおり)。
- `engine_failed`は0件(RNAfoldは全12件×2鎖=24回の呼び出しに成功)。
- 選抜された12件全てで`structure_component_score`/`structure_adjusted_score`が実数値で保存されていることを確認。

**Structure QC実行前後でrank_index/subset membership/selection_scoreが変化していないことの確認**:
`display_candidate_subset`(Structure QC実行**前**に書き込まれる、selection時点のスナップショット)の`rank_index`/`selection_score`と、Structure QC実行**後**の`candidate_score`テーブルの同じ値を12件全件で突き合わせ、完全一致を確認した(差分0件)。`structure_adjusted_score`は`selection_score`とは異なる値(例: `T001__A000463`は`selection_score=60.19`だが`structure_adjusted_score=67.80`、逆に`T001__A000188`は`selection_score=54.82`に対し`structure_adjusted_score=48.46`)であり、独立した補助指標として機能していることも確認した。

**判定: PASS。**

### 6.1 副次的な発見(コード変更なし、report-only): history_db_path欠落時のStructure QC全断

検証の初回試行では`run_context.json`の`history_db_path`を意図的に空文字列にしていた(実ユーザーのhistory_db.sqlite3を書き換えたくなかったため)。その結果、`full_probe_qc_engine=viennarna`が要求されているにもかかわらず、**全候補が`structure_status="not_requested"`のまま**になった。

原因を追跡したところ、`design_run_stub.py`のmain()内、Structure QCの per-candidate 評価ループ全体が

```python
if executed_full_probe_qc_engines and history_db_path:
```

という条件でゲートされており、`history_db_path`が空の場合はRNAfold/RNAstructureの呼び出し自体(および`candidate_score.structure_status`の更新)が一切実行されないことを確認した。`full_probe_qc_summary.json`には`status="history_db_path_missing"`という正しい診断が記録されるが、`candidate_score.structure_status`は汎用的な`"not_requested"`のままであり、「要求されたが実行されなかった」ことを候補単位では判別できない。

**実運用への影響評価**: `run_setup_tab.py`の`_write_design_run_files`は、常に`self._runtime_context()`(アプリ起動時に`initialize_runtime_context()`で必ず設定される)から`history_db_path`を取得しており、実際のGUI操作でこの値が空になることは通常あり得ない。したがって**この経路は現在の実運用では到達不能であり、実害はない**と判断する。テスト用の最小構成で`history_db_path`を用意しなかった、こちらの検証セットアップの不備が顕在化したものであり、`history_db_path`を正しく用意した2回目の実行では問題なく`completed`になることを確認済み(上記6節本文の結果)。

**対応**: history_db_pathを正しく設定した状態で再実行し、Structure QCの本来の動作を完全に検証した(6節参照)。コード修正は行っていない。念のため報告する — もし将来、headless/CLI実行モードなどで`history_db_path`が未設定になり得るユースケースを追加する場合は、`structure_status`に`history_db_path_missing`のような専用の診断状態を設けることを検討する価値がある(必須ではない、現状は非到達)。

---

## 7. Annotation exclusion(T002、250-350除外)

- `child_candidate.reject_reason='excluded_annotation'`: **3,850件**。
- 全件が実際に250-350領域と重複していることを座標レベルで確認(重複しないのに除外された行: 0件)。
- 除外された候補のうち、`skipped_screen_fail`以外のeval_status(つまり実際にPrimer3評価が試みられた形跡)を持つもの: **0件** — BLAST/Bowtie2/Primer3という高コスト段階へ一切進んでいないことを確認。
- 除外された候補のうち`eligible_for_ranking=1`のもの: **0件**。
- T002以外のtargetに`excluded_annotation`が付いた候補: **0件**(アノテーションが正しくtarget単位でスコープされている)。

**判定: PASS。**(P312の既存テストに加え、実データでも end-to-end 確認)

---

## 8. Results GUI

`ResultsTab`(offscreen QApplication)で実際にrunを開き、DBの値と突き合わせた。

**発見した実装上の問題(下記8.1)により、`ResultsTab.set_history_context(history_db_path=..., run_id=...)`経由では意図した検証ができなかった**。回避策として、`results_tab.py`が内部で使う`default_run_history_store_dir`をテスト用スクラッチディレクトリへ向ける形でモンキーパッチし(本リポジトリの既存GUIスモークテストが使っているのと同じ手法、実データには触れない)、`load_run_id_for_display(run_id)`を使って読み込みを行った。

結果、12件全てで **Rank・Score(selection_score)がDBと完全一致**(差分0件)。`Structure QC`列も、history_db側の`full_probe_single_structure_qc`詳細行(RNAfoldの実際の出力: MFE、paired%、stem長)を正しく反映していることを確認した(例: `T002__A000387__L24_R25` → `P1: MFE -6.9 / Paired 50% / Stem 7`)。`structure_adjusted_score`もDB値と一致。

**判定: PASS**(ただし8.1の実装バグ発見あり、report-only)。

### 8.1 発見した問題: `ResultsTab.set_history_context()`の`history_db_path`引数が無視される

**原因**: `refresh_results()`(`results_tab.py:1561`)の**先頭行**が無条件に`self._apply_auto_history_db_path()`を呼んでおり、これが`self._history_db_path`を`_default_history_db_path()`(常に`~/.split-probe-designer/run_history_store/run_history.sqlite3`)へ強制的に上書きする。`set_history_context(history_db_path=..., run_id=...)`は呼び出し直後に`self._history_db_path`と対応するテキストフィールドをセットするが、その後内部で呼ぶ`self.refresh_results()`が即座にそれを上書きしてしまうため、**`history_db_path`引数は実質的に何の効果も持たない**。`run_id`引数は生き残る(`self._run_id_edit`のテキストとして読まれる)ため、指定したrun_idがデフォルトのhistory_db内に存在しない場合、`_resolve_auto_run_id()`のフォールバックにより「(デフォルトhistory_db内の)最新のrun」が代わりに表示される。実際の検証中、これによって全く別のrun(実運用の`RUN_20260713T133148696550Z`、target `T006`)のデータが表示され、原因調査を要した。

**影響評価**: `grep -rn "set_history_context(" src/ tests/` の結果、このメソッドは定義以外どこからも呼ばれていない(**現在の実運用コードに呼び出し箇所が0件**)。実際の画面遷移は`on_tab_activated()`(タブ切り替え時の自動更新)と`_open_saved_runs_dialog()`(Saved Runsダイアログ経由でのrun_id直接設定)のみで行われており、いずれも`refresh_results()`自身が毎回`_default_history_db_path()`を解決するという前提で内部的に一貫しているため、実ユーザーが単一のhistory_db(常にデフォルトパス)しか持たない現在の運用では、このバグは表面化しない。**現時点でのAlgorithm/scoring契約や実ユーザーの操作フローには影響しない、到達不能コードパスのバグ**と判断する。

**最小修正案(参考、未適用)**: `refresh_results()`冒頭の`self._apply_auto_history_db_path()`の無条件呼び出しを、「`self._history_db_path`が未設定の場合のみ」に変更するか、`set_history_context()`が`refresh_results()`を呼ぶ前に`_history_db_path`を保護する(例えば`refresh_results(use_auto_history_db_path: bool = True)`のような明示的な制御を追加する)ことで解消できる。実装は容易だが、呼び出し元がゼロであるため優先度は低いと考えられる — 修正するかどうかはユーザーの判断を仰ぐ。

---

## 9. Legacy coexistence

同一の`ResultsTab`セッション内で、新run→legacy run→新run、の順に切り替えて読み込みを行った(8.1の回避策を使用):

- **legacy run**(実運用データ、`RUN_20260713T133148696550Z`、target T006、16候補)を読み込み、全16件が `is_legacy_score=True`、`selection_score=None`、`selection_score_display='Legacy'` であることを確認 — P314C契約どおり。
- legacy run読み込み後に新runへ戻しても、候補セットが完全に元と一致(クロスラン状態リークなし)。
- legacy runへの遡及的な重み付けスコア計算は一切発生していない(`selection_score`は常に`None`のまま)。

**判定: PASS。**

---

## 10. 実データ sanity report

新run(`P316_VALIDATION_RUN_1`)について:

| 項目 | 値 |
|---|---|
| 生成された候補総数(`child_candidate`) | 27,350 |
| うち安価フィルタでreject(reject_reason空文字列以外、excluded_annotation除く) | 23,500 |
| うちannotation除外(`excluded_annotation`) | 3,850 |
| 安価フィルタ通過(`pass_pair=1`、off-target screeningへ) | 18,516 |
| BLAST/Bowtie2 screening通過(`blast_screen_pass=1`) | 17,591 |
| Primer3 `completed` | 1,618 |
| Primer3 `constraint_failed`(Tmが得られず) | 15,828 |
| Primer3 `invalid_primer3_metric`(sentinel検出) | 145 |
| Primer3 `skipped_screen_fail`(screening不合格のため未評価) | 9,759 |
| `eligible_for_ranking` | 843 |
| 選抜されたsubset件数 | 12(T001:9, T002:3) |
| `selection_score` min/median/max | 33.2616 / 53.2070 / 77.2448 |
| `structure_status` completed / not_requested | 12 / 831 |

Top 10 candidates(全eligible候補中、selection_score降順、※選抜subsetとは別集合であることに注意 — Section 5参照):

| candidate_id | target | selection_score |
|---|---|---|
| T001__A000460__L24_R25 | T001 | 77.2448 |
| T001__A000458__L25_R26 | T001 | 75.2865 |
| T001__A000458__L24_R26 | T001 | 74.9927 |
| T001__A000039__L26_R24 | T001 | 74.5615 |
| T001__A000460__L25_R25 | T001 | 74.5437 |
| T001__A000040__L27_R24 | T001 | 74.5182 |
| T001__A000457__L25_R26 | T001 | 74.0433 |
| T001__A000458__L25_R25 | T001 | 73.4967 |
| T001__A000461__L26_R25 | T001 | 73.4174 |
| T001__A000462__L26_R24 | T001 | 73.3718 |

---

## 11. Validation(検証コマンド)

```
python3 -m py_compile $(find src scripts tests -name "*.py")
→ PY_COMPILE OK

PYTHONPATH=src PYTHONDONTWRITEBYTECODE=1 QT_QPA_PLATFORM=offscreen python3 -m unittest discover tests
→ Ran 165 tests in 0.986s — OK

git diff --check
→ 空(warning無し)

git status --short
→ P315完了時点と完全一致。P316でsrc/tests配下のコードは一切変更していない。
```

---

## 12. まとめ・PASS判定

| PASS条件 | 結果 |
|---|---|
| current-code実runでweighted_score_v1が生成される | ✅ PASS(1, 4節) |
| candidate_scoreが保存される | ✅ PASS(2, 4節) |
| selection_scoreとsubset/rank契約が一致する | ✅ PASS(5節、非重複DP契約を実データで確認) |
| Structure QCがrankを変更しない | ✅ PASS(6節、12件全件で完全一致確認) |
| Results表示がDBと一致する | ✅ PASS(8節、8.1の回避策適用後に0件の不一致) |
| legacy runも引き続き表示できる | ✅ PASS(9節) |

**総合判定: PASS。**

### 報告事項(コード変更なし、ユーザー判断待ち)

1. **`ResultsTab.set_history_context()`の`history_db_path`引数が`refresh_results()`内で無条件に上書きされ、実質無効化されている**(8.1節)。現在この関数の呼び出し箇所は実運用コードに0件であり、実ユーザーの操作フローや今回のPASS判定対象の6条件には影響しない、到達不能コードパスのバグと判断する。修正するかどうかはユーザーの判断を仰ぐ(最小修正案は8.1節に記載)。
2. **`history_db_path`が空の場合、Structure QCが要求されていても全候補が`structure_status="not_requested"`のまま静かに終わる**(6.1節)。実運用では`history_db_path`は常にアプリ初期化時に設定されるため到達不能だが、将来的にheadless/CLI実行等を追加する場合は`structure_status`に専用の診断状態を設けることを検討する価値がある(必須ではない)。

いずれも、今回のPASS判定基準(6条件)には影響しないと判断したため、P316の総合判定はPASSとした。ただし「新しい問題を発見した場合はコードを勝手に修正せず報告する」という指示に従い、上記2件は自己判断で修正せず報告のみに留めている。

P316 PASS後の次ステップ(Algorithm Description最終文書作成)へ進む前に、上記2件の報告事項についてユーザーの意向を確認されたい。
