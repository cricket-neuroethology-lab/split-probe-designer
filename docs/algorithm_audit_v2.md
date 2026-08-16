# Algorithm Audit v2

対象リポジトリ: `split-probe-designer_public_release_v1.2`(P315実装後、現行コードのみを根拠とする)
方針: 本監査は現行コードのみをsource of truthとする。`docs/split_probe_algorithm.md`および`docs/phase1_audit_*.md`は根拠として使用していない(過去文書との比較は行っていない。ただし、コード中のコメントがそれらの文書を引用している箇所は、コメントの主張ではなくコメントが指すコード自体を独立に確認した)。

## 監査ステータス: **PASS**

初回実施(P315実装前)ではSection 13でclass-D(未接続)パラメータが2件確定し、監査はFAILしていた。ユーザー承認のP315(D-1/D-2の修正 + Primer3 Tm sentinel validation追加 + 回帰テスト追加)を実装した後、Section 13を含む全17セクションを再監査し、以下の結果でPASSと判定する。

---

## 0. P315で実施した修正の要約

| ID | 内容 | 修正方式 | 検証 |
|---|---|---|---|
| P315-1 | `half_len_pref_nt` が未接続(class D) | 公開UIから除去(min/maxのみ残す)。エンジンへの新規接続はしない(科学的根拠のないarm-length preference scoringを新規導入しない、というユーザー方針どおり)。legacy working JSON/presetのキーはロード時に無視して例外を出さない。 | `tests/test_p315_audit_gate_cleanup.py::HalfLenPrefRemovalTests`(3 tests) |
| P315-2 | `bowtie2_report_all_alignments` が未接続(class D) | 公開UIから除去。`_run_bowtie2()`は`-a`を追加しない。`-k`契約を維持。`max_alignments_for_tile_screen`に明示的な下限2を追加(`_resolved_max_alignments_for_tile_screen`)。 | `tests/test_p315_audit_gate_cleanup.py::Bowtie2ReportAllRemovalTests`(5 tests) |
| P315-3 | Primer3 Tm sentinel/非有限値が未検証(Section 5で発見した非対称性) | `base_left_tm`/`base_right_tm`に対し、8構造メトリクスと共通の`_is_valid_primer3_metric`を用いた明示的validationを追加。無効時は`eval_status="invalid_primer3_tm"`, `primer3_tm_valid=False`とし、tm_min/tm_max range filterによる`left_empty`/`right_empty`とは別の診断として区別する。sentinelを0へ置換しない。過去run DBは書き換えない。 | `tests/test_p315_audit_gate_cleanup.py::Primer3TmSentinelValidationTests`(7 tests) |
| P315-4 | UI→engine mappingがCIをすり抜けていた原因(「run_contextに届く」ことしか検証していなかった) | UI値→`_collect_sections`→`run_context`スナップショット→実際のengine reader関数(`_candidate_generation_config`, `_primer3_cfg_from_run_context`, `_score_contract_config`, 実際に構築されるBLAST/Bowtie2コマンド, `_resolve_requested_full_probe_qc_engines`)まで一気通貫でトレースする回帰テストを追加。 | `tests/test_p315_audit_gate_cleanup.py::UiToEngineConsumptionGateTests`(7 tests) |

全23件の新規テストを含む、テストスイート全体(165 tests)がグリーンであることを確認済み(下記「17. 検証結果」参照)。

---

## 1. Input contract

- ターゲット配列: `RunSetupTab._write_design_run_files`(`run_setup_tab.py:918-1022`)が、UIで読み込み/生成された`effective_targets`(`TargetRecord`のリスト)を`targets.tsv`および`targets.fasta`としてrunのoutput_dirへ直接書き出す(`targets.fasta`: `>{target_id} {target_name}` + 配列そのもの)。`design_run_stub.py`はこれらのファイル名を固定パスとして読み込む(`design_run_stub.py:198,245`)。
- ゲノムリソース: `run_context.json`の`resolved_bowtie2_index_prefix`/`resolved_blast_db_prefix`(`run_setup_tab.py:957-958`、selector_state由来)が、`main()`で必須値として読み出され(`design_run_stub.py:4111-4117`、欠落時は`ValueError`)、Bowtie2/BLASTコマンド構築にそのまま使われる。
- アダプター: `selected_adaptor_pair`/`adaptor_records`/`adaptor_5p_id`/`adaptor_3p_id`(`run_setup_tab.py:983-986`)が`run_context.json`に凍結され、`_selected_adaptor_sequences_for_primer3`経由でPrimer3の`SEQUENCE_TEMPLATE`構築に使われる(P0086: 5'アダプターは左腕の外側、3'アダプターは右腕の外側に付与)。
- アノテーション: `target_annotations`(`run_setup_tab.py:944-949,988`)がrun作成時点でasset_dbから読み出され`run_context.json`へ凍結される(P312: 後からアノテーションエディタで編集してもrun作成後は影響しない、reproducibility契約)。
- 全て「UI操作時点でファイル/run_context.jsonへ書き出され、design_run_stub.pyがそれを読む」という一方向・凍結型の契約であり、実行中にasset_db/history_dbへ動的に問い合わせることはない。

## 2. Candidate generation

`_generate_split_probe_candidates`(`design_run_stub.py:3253`、全文確認済み):
- Gapスイープ: `range(half_len_min_nt, seq_len - gap_nt - half_len_min_nt + 1, anchor_step_nt)`
- アーム長スイープ: 左右それぞれ独立に`range(half_len_min_nt, half_len_max_nt + 1)`(P315-1確定: `half_len_pref_nt`は一切関与しない)
- 座標系: 内部0-based、構築箇所でinline `+1`。
- `left_seq`/`right_seq`は`_reverse_complement`によりantisenseとして構築。
- アダプター/スペーサー衝突は`_gap_spacer_filter_result`によりanchor単位で全体reject。
- ID命名: `anchor_id = f"{target_id}__A{anchor_index:06d}"`、`candidate_id = f"{anchor_id}__L{left_len}_R{right_len}"`。
- アノテーション除外(exclude_design)は、安価な配列品質フィルタの後、BLAST/Bowtie2投入用FASTA書き出しの前に候補全長スパンへ適用。除外候補も`reject_reason="excluded_annotation"`として行が残る。
- Tile-spanは生成関数内では計算されず、`_select_qc_candidate_subset`側で計算。

## 3. Hard filters

| フィルタ | 生値 | 閾値/パラメータ源 | reject_reason | 下流挙動 |
|---|---|---|---|---|
| Tm範囲 | `left_tm`/`right_tm` | `tm_min`/`tm_max`(UI) | `left_empty`/`right_empty` | グループ全体reject |
| Primer3 Tm sentinel/非有限値(P315-3で新規追加) | `base_left_tm`/`base_right_tm` | `_is_valid_primer3_metric` | `eval_status="invalid_primer3_tm"` | `eval_status != "completed"`となり選抜対象から除外 |
| Primer3構造メトリクス sentinel/非有限値 | 8構造メトリクス | `_is_valid_primer3_metric` | `eval_status="invalid_primer3_metric"` | 同上 |
| GC含量 | 配列GC比率 | `gc_min_fraction`/`gc_max_fraction`(UI) | 候補非生成 | 候補が生成されない |
| Homopolymer | 最大連続塩基数 | `max_homopolymer_nt`(UI) | 同上 | 同上 |
| Low-complexity | Shannon dinucleotide entropy | `low_complexity_entropy_min`(UI) | 同上 | 同上 |
| Repeat motif | 2/3/4-mer反復回数 | `repeat_motif_min_repeats_{2,3,4}mer`(UI) | 同上 | 同上 |
| アノテーション除外 | 候補全長スパンとの重複 | `exclude_design`区間(UI/asset_db) | `excluded_annotation` | 候補行は残るがpass_pair=0 |
| Off-target(Bowtie2 tile) | hit_count | 固定`hit_count <= 1`(非UI) | — | tile screen不合格 |
| Off-target(BLAST half-arm) | hit_count(exact-match定義) | 固定`hit_count <= 1`(非UI) | — | screen不合格 |

## 4. Off-target screening

- `_run_blast_short`/`_run_bowtie2`のコマンド構築を全文確認。全パラメータは`search_defaults`辞書由来で、UIから到達することを`tests/test_p315_audit_gate_cleanup.py::UiToEngineConsumptionGateTests::test_all_editable_blast_fields_reach_generated_command`/`test_all_editable_bowtie2_fields_reach_generated_command`で固定した。
- `-a`/`report_all_alignments`はP315-2でUIから除去済み、`_run_bowtie2`は`-a`を絶対に追加しない(`test_generated_bowtie2_command_never_contains_dash_a`で3パターン確認)。
- `-k`(`max_alignments_for_tile_screen`)は下限2が明示的に保証される(`_resolved_max_alignments_for_tile_screen`、`test_max_alignments_for_tile_screen_below_2_floors_to_2`)。screening目的(hit_count<=1判定)に対し2が理論的下限であることをコード内コメントで明記。
- Exact-match定義(`_is_full_length_exact_half_screen_hit`): `query_start==1 and query_end==query_len_nt and alignment_length==query_len_nt and mismatch_count==0 and gapopen_count==0`。
- Bowtie2/BLASTは同一パイプライン内の逐次ステージ。

## 5. Primer3 evaluation

- 8構造メトリクスのsentinel保護(`_is_valid_primer3_metric`、penalty加算ループの前に位置)を確認済み。
- **P315-3で解消した非対称性**: 初回監査(P315実装前)で発見した「`base_left_tm`/`base_right_tm`が`_is_valid_primer3_metric`の検証対象外」という非対称性は、専用のTm sentinel validationブロック(`design_run_stub.py`、`base_left_tm`/`base_right_tm`パース直後・8メトリクス検証より前)を追加して解消した。無効時は`eval_status="invalid_primer3_tm"`, `primer3_tm_valid=False`となり、tm_min/tm_max range filterによる`left_empty`/`right_empty`(実在するが範囲外のTm)とは明確に区別される診断となる。DBスキーマにも`primer3_tm_valid INTEGER`列を追加(`candidate_primer3_eval`テーブル)。
- 実データ監査(read-only、下記15節参照)で、この修正が過去run(全て本修正以前に生成)のDBを書き換えていないことを確認済み。

## 6. weighted_score_v1

`_weighted_final_score`(`design_run_stub.py:3219-3254`、全文確認済み)から数式を再構築:

```
mandatory component (tm, primer3, repeat) のいずれかが None
    → eligible=False, selection_score=None

それ以外:
  weighted_sum = Σ (weight_i * quality_i)  (quality_i が not None かつ weight_i > 0 の component のみ)
  weight_total = Σ weight_i                (同上)
  weight_total <= 0 の場合 → eligible=False, selection_score=None
  selection_score = round(100 * weighted_sum / weight_total, 4)
```

- `tm_quality`: `_tm_arm_quality`の左右平均、tm_pref からの距離ベースの[0,1]正規化。
- `primer3_quality`: `clamp(1 - primer3_penalty / primer3_penalty_reference_max, 0, 1)`。`primer3_penalty_reference_max`はデフォルト150.0(P314A実データ監査によるempirical multi-run p95、`primer3_normalization_method="fixed_reference"`として明示的にprovenance記録)。
- `repeat_quality`: Shannon dinucleotide entropyベース、理論最大`log2(16)=4.0`(`_DINUCLEOTIDE_ENTROPY_MAX_BITS`)を上限とする正規化。
- `structure_quality`: `selection_score`には一切含まれない(下記7-9節参照)。

## 7. Candidate subset selection

- `eligible_for_ranking`の代入箇所は`_select_qc_candidate_subset`内の1箇所のみ(`design_run_stub.py:2059`)。
- 非重複選抜は`_weighted_interval_schedule_rows`による古典的DP(重み最大化)。`subset_weight`/`tile_start_1based`/`tile_end_1based`に基づく。
- `rank_index`の代入も`_select_qc_candidate_subset`内の1箇所のみ(`design_run_stub.py:2157-2165`)。Structure QCフェーズはこれを一切変更しない(下記9節参照)。
- Single source of truthであることを`test_weighted_candidate_scoring.py`の再現性テスト(同一入力→同一出力)で確認済み(既存)。

## 8. Structure QC

main()内の呼び出し順序をfreshに確認(`design_run_stub.py`内の行番号):
1. `_select_qc_candidate_subset`(4435)→ selection_score/rank_index確定
2. `_insert_candidate_score_rows`(4442)→ `structure_status="not_requested"`で初期挿入
3. full_probe_qc adapter dispatch(4513-4527、RNAfold/RNAstructure等の外部エンジン呼び出し)
4. `_update_candidate_score_structure_result`(4596, 4623)→ 選抜済み候補のみへの事後更新

Structure QCは選抜済みsubsetの候補にのみ実行され、選抜より前には一切実行されない。P314Bの実測コスト(全候補にRNAfoldを実行した場合、実運用最大runで約13時間 vs 現状約1.5秒)から、全候補への適用が非現実的であることは既に実測ベースで確認済み(P314B、今回のP315作業では変更なし)。

### 8.1 P317-2: history_db_path欠落時のsilent failureを解消(実runで確認)

P316の実run検証(`docs/P316_real_run_validation.md`セクション6.1)で、`full_probe_qc_engine`がrequestedされていても`history_db_path`が空/無効な場合、選抜済み候補が`structure_status="not_requested"`のまま静かに残る(要求されたが実行されなかったことが候補単位で判別できない)というsilent failureを発見した。P314で確定した「no silent fallback」契約(3状態: not_requested/completed/engine_failed)と不整合であったため、P317-2として以下を実装した:

- `candidate_score`テーブルに`structure_status_reason TEXT`列を追加(`design_run_stub.py`のCREATE TABLE、`_update_candidate_score_structure_result`の全呼び出し経路)。
- main()内の`elif executed_full_probe_qc_engines:`(history_db_path欠落かつengineがrequestedされているケース、既存の`full_probe_qc_summary.json`用ログ生成箇所と同じ分岐)に、選抜subsetの各候補へ`_update_candidate_score_structure_result(structure_status="engine_failed", structure_status_reason="history_db_unavailable")`を呼ぶ処理を追加。
- `engine=='none'`のケースは`executed_full_probe_qc_engines`が空リストになるため、この分岐にも既存の成功分岐にも入らず、insert時のデフォルト`not_requested`(reason=NULL)のまま — 変更なし。
- `selection_score`/`rank_index`/`display_candidate_subset`は一切変更しない(既存の`_update_candidate_score_structure_result`が`structure_status`系列のみを更新する契約を維持)。

実run(P316の合成genome/target、`history_db_path=""`に戻して再実行)で、選抜された12件全てが`structure_status="engine_failed"`, `structure_status_reason="history_db_unavailable"`, `structure_component_score`/`structure_adjusted_score`はNULLのまま記録されることを確認した。同じrunを`history_db_path`を正しく設定して再実行すると、従来どおり12件全てが`structure_status="completed"`(reason=NULL)になることも確認済み — 通常経路は無変更。`display_candidate_subset`のrank_index/selection_scoreはP317前後で完全一致(差分0件)。

## 9. structure_adjusted_score

`_update_candidate_score_structure_result`(`design_run_stub.py:1652-1700`、全文確認済み)のUPDATE文が更新する列は`structure_status`, `structure_component_score`, `structure_adjusted_score`, `component_weights_json`, `stage`のみ。`selection_score`・`rank_index`・`eligible_for_ranking`は一切含まれない。engine_failed時は`structure_component_score`/`structure_adjusted_score`をNULLのままとし、Tm+Primer3+Repeatのみのフォールバック値を代入することを明示的に禁止するdocstringが付与されている。

## 10. Results contract

`results_tab.py`の`_TABLE_COLUMNS`(実コード確認、569-578行):
`select` / `final_rank_display`("Rank") / `selection_score_display`("Score") / `target_display`("Target") / `tile_display`("Tile") / `probe_pair_display`("Probe Pair") / `metrics_display`("Metrics") / `structure_qc_display`("Structure QC")。

ソートkind定義(`_TABLE_SORT_KINDS`)も確認済み: Rank/Score/Tileは数値ソート、Target/Probe Pair/Metrics/Structure QCはテキストソート。`results_tab.py`はSQL書き込み文を一切含まない(grep結果0件)ことを確認 — 完全に読み取り専用。

### 10.1 P317-1: `set_history_context()`の`history_db_path`無効化バグを修正(実runで確認)

P316の実run検証(`docs/P316_real_run_validation.md`セクション8.1)で、`ResultsTab.set_history_context(history_db_path=..., run_id=...)`を呼んでも、`refresh_results()`の先頭が無条件に`_apply_auto_history_db_path()`を呼んでデフォルトpathへ上書きしてしまい、`history_db_path`引数が実質無効化されるバグを発見した(`run_id`引数は生き残るため、指定run_idがデフォルトhistory DBに存在しない場合、無関係な「最新run」が代わりに表示される)。このメソッドは実運用コードから一度も呼ばれていない(`grep -rn "set_history_context(" src/`で0件)ため実害はゼロだったが、P317-1として以下を修正した:

- `ResultsTab`に`_explicit_history_db_path`インスタンス変数を追加。
- `set_history_context()`が明示的パス(空でない場合)をこの変数へ保存する。
- `refresh_results()`は`_explicit_history_db_path`が設定されている場合はそれを使用し、デフォルトpathへの自動解決をスキップする。未設定の場合のみ従来どおり`_apply_auto_history_db_path()`を呼ぶ(現行の全実呼び出し経路 — `on_tab_activated`、Saved Runs dialog等 — はこの変数を一度も設定しないため、挙動は完全に不変)。
- `_apply_auto_history_db_path()`/`_apply_auto_context()`は明示的にデフォルトへ戻したい呼び出し元(Saved Runs / Restore Targets)のために、呼ばれるたびに`_explicit_history_db_path`をクリアする。

`tests/test_p317_runtime_contract_hardening.py::ExplicitHistoryDbPathTests`(4 tests)で、明示pathがrefresh後も維持されること、明示pathなしではデフォルトが使われ続けること、空文字列を渡した場合はデフォルトへフォールバックすることを確認。既存の`on_tab_activated`/Saved Runs経路を使う`tests/test_results_table_sorting_qt.py`は無変更のまま全件パスすることも確認済み(現行実運用経路の非破壊を担保)。

## 11. Legacy run contract

- `_read_candidate_scores()`が`(rows_by_candidate_id, table_exists: bool)`を返し、`table_exists=False`の場合は`_prepare_unified_rows`が旧来の`primer3_penalty`昇順経路にフォールバックする(P314C修正、`test_legacy_run_without_candidate_score_table_still_shows_candidates`で確認)。
- 過去runへの遡及計算は一切ない(results_tab.pyが読み取り専用であることは上記10節で確認済み)。
- 実データ監査(下記15節)で、実運用の151 run中145件が読み取り可能で、その**全件**が`candidate_score`テーブルを持たないlegacy runであることを確認 — legacy経路は理論上の保険ではなく、現状の実運用データそのものが依存している経路である。

## 12. Reproducibility

- run単位で`run_context.json`(全パラメータのスナップショット)、`run_db.sqlite3`(候補・評価・スコアの実行結果)が output_dir に永続化されることを実データで確認(`RUN_20260713T133148696550Z`のディレクトリ一覧で確認)。
- `candidate_score`テーブルの`normalization_params_json`/`component_weights_json`列(`_select_qc_candidate_subset`内で構築)が、selection_score計算に使われた正規化パラメータ・重みをper-candidateで記録する。
- パイプライン内に`random`/`numpy.random`/`uuid4`等の非決定的要素は見当たらない(grep 0件)。外部ツール(BLAST/Bowtie2/Primer3/RNAfold)自体の環境依存的な浮動小数点差異は本リポジトリのコードの管理範囲外。
- 結論: 同一の`run_context.json`と同一の入力データ(ターゲット配列・ゲノムリソース)があれば、同一の`selection_score`/subset構成を再現できる構造になっている。ただし実運用データは全てP313以前のlegacy runであるため、この再現性契約は今回まだ実データで直接検証されたことはなく、新規run生成時にのみ適用される(legacy runには遡及されない、11節と整合)。

## 13. UI parameter ↔ engine mapping(PASS/FAIL gate)— **PASS**

P315実装後、以下を再確認:
- `DesignParametersDialog`の現存する全editable widget(`half_len_min/max`, `scan_step`, `gap_nt`, `max_homopolymer_nt`, `low_complexity_entropy_min`, `repeat_motif_{2,3,4}mer`, `percent_identity`, `query_coverage`, `max_hsps`, `bowtie2_no_unaligned`, `bowtie2_alignment_mode`, `bowtie2_sensitivity_preset`, `blast_dust`, `blast_soft_masking`, `tm_min/pref/max`, `gc_min/max`, `full_probe_qc_engine_combo`, `structure_alert_threshold`, `structure_score_reference`, `tm/primer3/repeat/structure_quality_weight`, `primer3_penalty_reference_max`)を全てgrepで列挙し(29ウィジェット)、`tests/test_p315_audit_gate_cleanup.py::UiToEngineConsumptionGateTests`で実際のengine reader関数/生成コマンドまで値レベルで到達することを自動テスト化した。
- `half_len_pref`(D-1)と`bowtie2_report_all_alignments`(D-2)はウィジェット自体が存在しないことを`hasattr`で確認(`test_algorithm_audit_v2_section_13_class_d_count_is_zero`)。
- `DesignSearchSettingsDialog`は引き続き到達不能(`DesignSearchSettingsDialog(`のインスタンス化はsrc/testsのどこにも存在しない、P310時点から不変)。
- **D(UI editable but engine-unused)の件数: 0件。**

**Section 13の判定: PASS。**

## 14. Known internal constants

UI設定不可、コード内ハードコードの主な値:

| 定数 | 値 | 根拠/所在 |
|---|---|---|
| Off-target hit_count 閾値 | `<= 1` | `design_run_stub.py`内4箇所(2623,2661,2716,4200相当)、非UI |
| `max_alignments_for_tile_screen`下限 | 2(P315-2で明示化) | `_resolved_max_alignments_for_tile_screen`、非UI(呼び出し元search_defaultsにも到達経路なし) |
| Subset candidate limit | 50 | `_resolve_subset_candidate_limit`。4つのlegacy override keyはコード内コメントで「どのUIからも書き込まれない」ことが既に自己文書化されている、意図的な固定spec |
| `_DINUCLEOTIDE_ENTROPY_MAX_BITS` | 4.0 (`log2(16)`) | 数学的定数、repeat_quality正規化の理論上限 |
| `primer3_normalization_method` | `"fixed_reference"` | `_collect_sections`内の固定文字列(provenance、UIから変更不可) |
| `primer3_reference_basis` | `"empirical_multi_run_p95_v1"` | 同上 |
| Primer3 sentinel閾値 | `abs(value) > 1.0e6` または非有限 | `_is_valid_primer3_metric`、8構造メトリクス+Tm(P315-3)共通 |
| BLAST/Bowtie2の一部フォールバック | task=blastn-short, outfmt文字列, threads(`_default_tool_thread_count`= cpu_count-1基準) | search_defaultsに該当キーが無い場合のみ使用されるPythonレベルのデフォルト |

## 15. 実データ read-only sanity audit

`~/.split-probe-designer/run_history_store/runs/`を`mode=ro`で読み取り専用オープンし、実データを一切変更せずに実施:

- 総run数151、うち読み取り可能145件。**145件全てが`candidate_score`テーブルを持たないlegacy run**(P313以前に生成)であることを確認 — 実運用データは現時点で100% legacy経路に依存している。
- 直近の実運用run(`RUN_20260713T133148696550Z`)の`candidate_primer3_eval`テーブルを確認: `primer3_metrics_valid`/`primer3_tm_valid`列は存在しない(このrunがP314A0/P315-3以前に生成されたことと整合、旧schemaのまま凍結されており正しい)。`eval_status`の値は`completed`(4328件)/`constraint_failed`(12351件)/`skipped_screen_fail`(11521件)の3種のみで、新設された`invalid_primer3_metric`/`invalid_primer3_tm`は存在しない(このrun生成時点でこれらの契約が未実装だったことと整合)。
- `primer3_penalty`(completed行、n=4328)の分布: min=0.0, max=209.53, avg=69.40 — P314Aの実データ監査で報告された分布(median 58-83, p95 127-157, max 191-249)の範囲内で、異常値は確認されなかった。
- `run_context.json`, `run_db.sqlite3`が実際に個別runのディレクトリに存在することを確認(reproducibility契約の実在性を裏付け)。
- 実データの書き換えは一切行っていない(`mode=ro`URIによる接続のみ)。

## 16. PASS/FAIL 判定

1. Input contractがコードから再構築可能 → **PASS**(1節)
2. Candidate generationの数式が完全に再構築可能 → **PASS**(2節)
3. 全hard filterのraw値/閾値/reject_reason/下流挙動が表形式で確認可能 → **PASS**(3節)
4. Off-target screeningのUI値がコマンドまで値レベルで到達することを自動テストで確認 → **PASS**(4節)
5. Primer3 sentinel値が新規runの算術に混入しないことを構造メトリクス・Tm双方で確認 → **PASS**(5節、P315-3で解消)
6. weighted_score_v1の数式がコードから完全再構築可能 → **PASS**(6節)
7. Candidate subset selectionが単一のsource of truthであることを確認 → **PASS**(7節)
8. Structure QCが選抜後にのみ実行されることをコード順序で確認 → **PASS**(8節)
9. structure_adjusted_scoreがmembership/Rank/デフォルト順序を変更しないことを確認 → **PASS**(9節)
10. Results contractの実際のカラム名・ソート・書き込み権限を確認 → **PASS**(10節)
11. Legacy run contractが実データで検証され、遡及計算がないことを確認 → **PASS**(11節)
12. Reproducibilityの構造的成立を確認(実データはlegacyのため新規run生成時のみ適用という限定付き) → **PASS**(12節)
13. UI↔engine mappingでclass D = 0 → **PASS**(13節、ゲート)
14. Known internal constantsを一覧化 → **PASS**(14節)
15. 実データread-only sanity auditをlegacy run含めて実施、書き換えなし → **PASS**(15節)
16. 本判定 → **PASS**
17. 新しいバグ・未接続parameter・説明不能な挙動が残っていない → 初回監査で発見したD-1/D-2/Tm sentinel非対称性はP315で全て解消済み。P316の実run検証で新たに発見した2件(`set_history_context`の`history_db_path`無効化、history_db_path欠落時のStructure QC silent failure)もP317で解消済み(8.1, 10.1節)。新たな未解決の発見はない。

## 16.1 P316: 実runによるend-to-end検証

Unit testだけでなく、現在の実装で実際に1件の新規Design Run(合成genome/target、real bowtie2/blastn/primer3_core/RNAfold subprocess)をend-to-endで実行し、run_context.json契約・run_db.sqlite3の全テーブル・Primer3 sentinel validation・candidate_score分布・ranking/DP非重複契約・Structure QCのrank不変性・annotation exclusion・Results GUI表示・legacy run共存の10項目を実データで検証した。詳細は`docs/P316_real_run_validation.md`を参照。全項目PASS。この過程で発見した2件の問題(コード変更なしで報告)はP317で修正済み(8.1, 10.1節、下記16.2)。

## 16.2 P317: Runtime-contract hardening

P316で発見した2件を最小修正した:
1. `ResultsTab.set_history_context()`の`history_db_path`が`refresh_results()`により無条件上書きされていた問題(10.1節)。
2. `history_db_path`欠落時にStructure QCが要求されていても`structure_status="not_requested"`のまま静かに残っていた問題(8.1節)。

scoring formula・candidate generation・off-target・annotation exclusion・Structure QC数式・legacy rankingには一切触れていない(scope限定を維持)。修正後、P316の合成genome/targetを使って両シナリオ(history_db_path有効/無効)を再実行し、`display_candidate_subset`のrank_index/selection_scoreがP317前後で完全一致することを確認した。

## 17. 検証結果

```
python3 -m py_compile $(find src scripts tests -name "*.py")
→ PY_COMPILE OK

PYTHONPATH=src PYTHONDONTWRITEBYTECODE=1 QT_QPA_PLATFORM=offscreen \
  python3 -m unittest discover tests
→ Ran 172 tests in 1.446s — OK(P317時点、165→172はP317の7新規テスト追加分)

QT_QPA_PLATFORM=offscreen python3 scripts/launch_app.py (5秒起動確認後terminate)
→ クラッシュ・tracebackなし

git diff --check
→ 空(warning無し)

P316実runの主要契約(history_db_path有効/無効の両シナリオ)を再検証 → 維持を確認(16.2節)
```

## 18. 最終結論

**Algorithm Audit v2: PASS(P317時点)。**

Algorithm Description(研究者向けアルゴリズム解説文書)の作成に進んでよい状態にある。

## 19. Documentation / publication status (P320)

- Researcher-facing HTML documentation (`docs/index.html`, `docs/algorithm_description_for_experimental_researchers_en.html`) has been generated from the audited Markdown and separately audited -- see `docs/html_publication_audit.md`.
- GitHub Pages deployment is deferred while the repository remains private (current GitHub plan does not support Pages for a private repository under this account). This is a hosting/process status, not a documentation-quality or algorithm-correctness finding.
- Deployment status does not affect the Algorithm Audit v2 **PASS** verdict above (Sections 1-18) -- no algorithm, scoring, off-target, Structure QC, or other audited content changed as part of this note.
- A future transition of this repository to public should trigger the Pages publication activation procedure and re-audit documented in `docs/html_publication_audit.md`.
